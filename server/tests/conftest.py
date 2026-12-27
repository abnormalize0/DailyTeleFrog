"""
Этот файл служит для хранения общих fixtures pytest для защищённых категорий в
`tests/` (`spec`, `security`, `infra`, `quality`): автопроставления маркеров по
пути файла, доступа к тестовой БД (`db_engine`, `session`, `commit_rows`),
управления процессом тестового WSGI-сервера Gunicorn (`server`) и фабрик
тестовых сущностей.

Фикстура `server` здесь НЕ помечена `autouse=True`, чтобы быстрые и DB-only
категории (`spec/contracts`, `security/db`, `infra/perf`, `infra/ops`, `quality`)
не перезапускали Gunicorn впустую. Автозапуск сервера включён локально в
`tests/spec/routes/conftest.py` и `tests/security/e2e/conftest.py`.
"""

import contextlib
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Generator, Mapping, Sequence
from pathlib import Path

import pytest
import requests
from sqlalchemy import Engine, text
from sqlalchemy.engine.row import Row
from sqlalchemy.orm import Session

from src.conftest import CommitRows
from src.db import scheme
from src.tests.db_guard import create_guarded_test_engine, reset_test_schema
from src.tests.helpers import user_row
from tests.helpers import (
    LOCALHOST,
    REQUEST_TIMEOUT_S,
    WORKDIR,
    AddArticleFixture,
    AddCommentFixture,
    AddUserFixture,
    FailWriteFixture,
    LikeArticleFixture,
    ReadAllRowsFixture,
    assert_ok,
    auth_headers,
)

SERVER_ROOT = Path(__file__).resolve().parent.parent
SERVER_START_TIMEOUT_S = 30
SERVER_STOP_TIMEOUT_S = 10

_PATH_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("tests/spec/", ("spec",)),
    ("tests/security/", ("security",)),
    ("tests/infra/perf/", ("infra", "perf")),
    ("tests/infra/", ("infra",)),
    ("tests/quality/", ("quality",)),
)

_MARKER_DESCRIPTIONS: tuple[str, ...] = (
    "spec: Группа 1 — требования из server/specs/ и decisions/ (защищена)",
    "security: Группа 2 — безопасность, атомарность и конкурентность (защищена)",
    "infra: Группа 3 — инфраструктура, окружение и производительность (защищена)",
    "perf: Подгруппа 3a — производительность SQL и сериализации (защищена)",
    "quality: Группа 4 — статические и контрактные проверки качества кода (защищена)",
    "internal: Группа 5 — внутренние unit-тесты реализации в src/**/tests/",
)


def pytest_configure(config: pytest.Config) -> None:
    """Регистрирует маркеры категорий (работает и в Docker без pyproject.toml)."""
    for line in _MARKER_DESCRIPTIONS:
        config.addinivalue_line("markers", line)


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Автоматически проставляет pytest-маркеры категорий по пути файла."""
    for item in items:
        try:
            rel = Path(str(item.path)).resolve().relative_to(SERVER_ROOT).as_posix()
        except ValueError:
            continue
        for prefix, markers in _PATH_MARKERS:
            if rel.startswith(prefix):
                for marker_name in markers:
                    item.add_marker(getattr(pytest.mark, marker_name))
                break


def pytest_sessionstart(session: pytest.Session) -> None:
    """Хук pytest: убивает сервер, оставшийся от прошлого некорректно завершенного
    прогона тестов. Достаточно сделать это один раз в начале сессии, а не перед
    каждым тестом, так как это может произойти только между прогонами pytest.

    Args:
        session: сессия pytest (не используется).

    Returns:
        None
    """
    # Проверяется сам файл, а не WORKDIR: папку создаёт сервер при запуске, а pid
    # записывается только после того, как он ответил. Если сервер упал на старте,
    # папка уже есть, а файла ещё нет.
    pid_path = os.path.join(WORKDIR, "lastpid.txt")
    if os.path.exists(pid_path):
        with open(pid_path) as pid_file:
            pid = pid_file.readline()
        with contextlib.suppress(OSError, ValueError):
            os.killpg(int(pid), signal.SIGKILL)
        with contextlib.suppress(OSError, ValueError):
            os.kill(int(pid), signal.SIGKILL)
        with contextlib.suppress(FileNotFoundError):
            os.remove(pid_path)

    if session.config.option.collectonly:
        return
    # Очищаем логи предыдущего запуска, чтобы в test_logs/ не оставался старый мусор.
    for folder in ("log", "per_test"):
        shutil.rmtree(os.path.join(WORKDIR, folder), ignore_errors=True)


@pytest.fixture(scope="session")
def db_engine() -> Generator[Engine, None, None]:
    """Загружает `server/.env` (без перезаписи уже заданных переменных),
    проверяет безопасность цели, создаёт SQLAlchemy engine к тестовой БД один
    раз на сессию и освобождает пул соединений при её завершении.

    Args:
        None

    Yields:
        sqlalchemy.Engine: engine, подключённый к MVP_DB_URL_TEST.
    """
    engine = create_guarded_test_engine(dotenv_path=SERVER_ROOT / ".env")
    try:
        yield engine
    finally:
        engine.dispose()


def _wait_for_server(process: subprocess.Popen[bytes], log_path: str) -> None:
    """Ждёт, пока сервер начнёт отвечать по HTTP. Настоящий запрос вместо чтения
    его вывода: так тест не зависает, если сервер упал при запуске, и не ждёт
    лишнего, если сервер поднялся быстро.

    Args:
        process: процесс тестового сервера.
        log_path: путь к файлу перенаправленного вывода процесса сервера.

    Returns:
        None; если сервер упал или не поднялся вовремя, тест проваливается.
    """
    deadline = time.monotonic() + SERVER_START_TIMEOUT_S
    while time.monotonic() < deadline:
        if process.poll() is not None:
            output = (
                Path(log_path).read_text(encoding="utf-8", errors="replace")
                if os.path.exists(log_path)
                else ""
            )
            pytest.fail(f"Server exited on startup:\n{output}")
        try:
            requests.options(LOCALHOST + "/users", timeout=1)
            return
        except (requests.ConnectionError, requests.Timeout):
            # Master Gunicorn открывает сокет до прогрева воркера: соединение
            # уже принимается, но первый ответ может задержаться дольше 1 с.
            time.sleep(0.05)
    with contextlib.suppress(ProcessLookupError):
        os.killpg(process.pid, signal.SIGKILL)
    process.kill()
    pytest.fail(f"Server did not start in {SERVER_START_TIMEOUT_S} s")


def _save_test_log(nodeid: str) -> None:
    """Переносит лог текущего теста в `WORKDIR/per_test/<nodeid>_<hash>.log`.

    Args:
        nodeid: полный идентификатор теста pytest (`request.node.nodeid`).

    Returns:
        None
    """
    source = os.path.join(WORKDIR, "log", "server_api.log")
    if not os.path.exists(source):
        return
    per_test_dir = os.path.join(WORKDIR, "per_test")
    os.makedirs(per_test_dir, exist_ok=True)
    # Короткий хеш от nodeid исключает коллизии санитайзера и укладывается в лимит.
    digest = hashlib.sha256(nodeid.encode()).hexdigest()[:8]
    safe_name = re.sub(r"[^A-Za-z0-9_.-]+", "_", nodeid).strip("_")[:120]
    shutil.move(source, os.path.join(per_test_dir, f"{safe_name}_{digest}.log"))


@pytest.fixture(scope="session")
def _schema_ready(db_engine: Engine) -> None:
    """Гарантирует, что таблицы тестовой БД созданы для DB-only тестов в `tests/`."""
    reset_test_schema(db_engine)


@pytest.fixture
def session(db_engine: Engine, _schema_ready: None) -> Generator[Session, None, None]:
    """Даёт сессию с откатом транзакции для DB-тестов (`contracts`, `security/db`,
    `infra/perf`, `infra/ops`) без запуска Gunicorn.

    Args:
        db_engine: fixture engine тестовой БД.
        _schema_ready: гарантирует инициализацию таблиц схемы.

    Yields:
        sqlalchemy.orm.Session: сессия SQLAlchemy.
    """
    del _schema_ready
    with Session(db_engine) as db_session:
        yield db_session


@pytest.fixture
def add_user(session: Session) -> Callable[[str], str]:
    """Создаёт пользователя прямой ORM-вставкой в текущей сессии для DB-тестов.

    В e2e-папках (`tests/spec/routes/`, `tests/security/e2e/`) переопределяется
    локальным `conftest.py` на HTTP-фикстуру `e2e_add_user`.

    Args:
        session: fixture сессии.

    Returns:
        Функция `(username) -> username`.
    """

    def _add_user(username: str) -> str:
        session.add(user_row(username))
        session.flush()
        return username

    return _add_user


@pytest.fixture
def commit_rows(
    session: Session, db_engine: Engine
) -> Generator[CommitRows, None, None]:
    """Коммитит строки из отдельной транзакции (имитация параллельного запроса)
    и пересоздаёт тестовую схему после завершения теста.

    Args:
        session: fixture сессии, её транзакция откатывается до `DROP TABLE`.
        db_engine: fixture engine тестовой БД.

    Yields:
        CommitRows: функция `(*rows)`.
    """

    def _commit_rows(*rows: scheme.Base) -> None:
        with Session(db_engine) as rival_session:
            rival_session.add_all(rows)
            rival_session.commit()

    yield _commit_rows

    session.rollback()
    reset_test_schema(db_engine)


@pytest.fixture
def server(
    db_engine: Engine, request: pytest.FixtureRequest
) -> Generator[subprocess.Popen[bytes], None, None]:
    """Пересоздает с нуля тестовую БД, очищает `WORKDIR/log` и поднимает
    тестовый WSGI-сервер Gunicorn перед каждым тестом, а после остановки
    переносит лог в `WORKDIR/per_test/`.

    Args:
        db_engine: fixture engine тестовой БД.
        request: контекст текущего теста pytest.

    Returns:
        Generator[subprocess.Popen[bytes], None, None]: процесс тестового сервера.
    """
    reset_test_schema(db_engine)
    shutil.rmtree(os.path.join(WORKDIR, "log"), ignore_errors=True)
    log_dir = os.path.join(WORKDIR, "log")
    os.makedirs(log_dir, exist_ok=True)
    log_path = os.path.join(log_dir, "server_api.log")

    # Явно задаём CORS_ORIGINS для тестового сервера: assert_preflight_allows
    # и e2e-тесты CORS проверяют работу с http://client.test независимо от .env.
    # Сервер пишет логи в StreamHandler (stdout/stderr), поэтому перенаправляем
    # вывод процесса в файл внутри WORKDIR для read_server_log() и test_logs/.
    # 1 воркер с 8 потоками (gthread) быстро стартует и обеспечивает параллельность
    # для tests/security/e2e/test_concurrency.py
    # (см. decisions/0023-gunicorn-wsgi-server.md).
    # --no-control-socket отключает создание .gunicorn/gunicorn.ctl в рабочей папке.
    server_env = {**os.environ, "CORS_ORIGINS": "http://client.test"}
    pid_path = os.path.join(WORKDIR, "lastpid.txt")
    with open(log_path, "w", encoding="utf-8") as log_file:
        process = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "gunicorn",
                "--workers",
                "1",
                "--threads",
                "8",
                "--bind",
                "127.0.0.1:5000",
                "--error-logfile",
                "-",
                "--timeout",
                "30",
                "--no-control-socket",
                "src.api.wsgi:create_app(server_mode='test')",
            ],
            cwd=str(SERVER_ROOT),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            env=server_env,
            start_new_session=True,
        )
        try:
            _wait_for_server(process, log_path)

            with open(pid_path, "w+") as pid_file:
                pid_file.write(str(process.pid))

            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=SERVER_STOP_TIMEOUT_S)
                except subprocess.TimeoutExpired:
                    # Следующий тест не сможет занять порт, пока воркеры Gunicorn живы.
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            # Удаляем lastpid.txt после штатной остановки, чтобы следующий прогон
            # не отправил SIGKILL по устаревшему (и возможно переиспользованному) PID.
            with contextlib.suppress(FileNotFoundError):
                os.remove(pid_path)
    _save_test_log(request.node.nodeid)


@pytest.fixture
def e2e_add_user(server: subprocess.Popen[bytes]) -> AddUserFixture:
    """Дает функцию для регистрации нового тестового пользователя через POST
    /users и немедленного входа через POST /auth/login.

    Args:
        server: fixture тестового сервера (гарантирует порядок запуска).

    Returns:
        Функция без аргументов, возвращающая
        (username, password, nickname, email, access_token, refresh_token)
        очередного нового пользователя.
    """
    del server
    user_count = 0

    def _add_user() -> tuple[str, str, str, str, str, str]:
        nonlocal user_count
        username = f"tester_username_{user_count}"
        nickname = f"tester_nickname_{user_count}"
        # Не совпадает с helpers.DEFAULT_VALUES: иначе проверка, что пароль не
        # попал в лог, срабатывала бы на значениях других строковых полей.
        password = "tester_password"
        email = f"test_{user_count}@test.test"
        answer = requests.post(
            LOCALHOST + "/users",
            json={
                "username": username,
                "nickname": nickname,
                "password": password,
                "email": email,
            },
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(answer, 201)
        user_count += 1

        login_answer = requests.post(
            LOCALHOST + "/auth/login",
            json={"username": username, "password": password},
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(login_answer)
        login_data = login_answer.json()
        access_token = login_data["access_token"]
        refresh_token = login_data["refresh_token"]
        assert isinstance(access_token, str)
        assert isinstance(refresh_token, str)
        return (username, password, nickname, email, access_token, refresh_token)

    return _add_user


@pytest.fixture
def add_article(server: subprocess.Popen[bytes]) -> AddArticleFixture:
    """Дает функцию для публикации тестовой статьи через POST /articles.

    Args:
        server: fixture тестового сервера (гарантирует порядок запуска).

    Returns:
        Функция (access_token, tags=None, preview_text=None, preview_image=None,
        body=None) -> article_id; автор статьи — владелец access_token.
    """

    def _add_article(
        access_token: str,
        tags: Sequence[str] | None = None,
        preview_text: str | None = None,
        preview_image: str | None = None,
        body: Sequence[Mapping[str, object]] | None = None,
    ) -> int:
        # is None, а не `not`: явно переданные пустые значения нельзя подменять.
        if preview_text is None and preview_image is None:
            preview_text = "test preview"
        if tags is None:
            tags = ["tag1", "tag2"]
        if body is None:
            body = [{"type": "text", "content": "text"}]
        payload: dict[str, object] = {
            "title": "test_name",
            "tags": list(tags),
            "body": [dict(block) for block in body],
        }
        if preview_text is not None:
            payload["preview_text"] = preview_text
        if preview_image is not None:
            payload["preview_image"] = preview_image
        response = requests.post(
            LOCALHOST + "/articles",
            json=payload,
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(response, 201)
        article_id = response.json()["article_id"]
        assert isinstance(article_id, int)
        return article_id

    return _add_article


@pytest.fixture
def add_comment(server: subprocess.Popen[bytes]) -> AddCommentFixture:
    """Дает функцию для добавления тестового комментария верхнего уровня через
    POST /articles/{id}/comments.

    Args:
        server: fixture тестового сервера (гарантирует порядок запуска).

    Returns:
        Функция (access_token, article_id) -> id комментария;
        автор комментария — владелец access_token.
    """

    def _add_comment(access_token: str, article_id: int) -> int:
        response = requests.post(
            f"{LOCALHOST}/articles/{article_id}/comments",
            json={"text": "text", "parent": -1},
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(response, 201)
        comment_id = response.json()["id"]
        assert isinstance(comment_id, int)
        return comment_id

    return _add_comment


@pytest.fixture
def like_article(server: subprocess.Popen[bytes]) -> LikeArticleFixture:
    """Дает функцию для лайка статьи через PUT /articles/{id}/like.

    Args:
        server: fixture тестового сервера (гарантирует порядок запуска).

    Returns:
        Функция (article_id, access_token); лайк ставится от имени
        владельца access_token.
    """

    def _like_article(article_id: int, access_token: str) -> None:
        response = requests.put(
            f"{LOCALHOST}/articles/{article_id}/like",
            headers=auth_headers(access_token),
            timeout=REQUEST_TIMEOUT_S,
        )
        assert_ok(response, 204)

    return _like_article


@pytest.fixture
def fail_write(db_engine: Engine) -> FailWriteFixture:
    """Дает функцию, из-за которой заданная запись в таблицу падает на стороне MySQL.

    Сбой вызывается триггером, а не моком: сервер работает в отдельном процессе, а
    транзакция откатывается настоящей базой (см. decisions/0009-api-atomicity.md).
    Триггер исчезает вместе с таблицей, когда fixture `server` пересоздаёт схему.

    Args:
        db_engine: fixture engine тестовой БД.

    Returns:
        Функция (operation, table), где operation равен "INSERT", "UPDATE"
        или "DELETE". Запись, не затронувшая ни одной строки, триггер не вызывает.
    """

    def _fail_write(operation: str, table: str) -> None:
        with db_engine.begin() as connection:
            connection.execute(
                text(
                    f"CREATE TRIGGER fail_{operation}_{table} "
                    f"BEFORE {operation} ON {table} FOR EACH ROW "
                    "SIGNAL SQLSTATE '45000' SET MESSAGE_TEXT = 'Injected failure'"
                )
            )

    return _fail_write


@pytest.fixture
def read_all_rows(db_engine: Engine) -> ReadAllRowsFixture:
    """Дает функцию, читающую все строки всех таблиц схемы.

    Таблицы берутся из метаданных, а не перечисляются: новая таблица сразу попадёт
    под проверку атомарности, и тест не может забыть служебную таблицу вроде
    user_name_history, которую по HTTP видно только косвенно.

    Args:
        db_engine: fixture engine тестовой БД.

    Returns:
        Функция без аргументов, возвращающая словарь
        {имя таблицы: список строк, упорядоченный по первичному ключу}.
    """

    def _read_all_rows() -> dict[str, Sequence[Row[tuple[object, ...]]]]:
        with db_engine.connect() as connection:
            return {
                table.name: connection.execute(
                    table.select().order_by(*table.primary_key.columns)
                ).all()
                for table in scheme.Base.metadata.sorted_tables
            }

    return _read_all_rows
