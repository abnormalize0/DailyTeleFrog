# Базовый образ по умолчанию совпадает с OS_IMAGE в Makefile и может
# переопределяться через --build-arg OS_IMAGE=<custom> для изолированных сборок.
ARG OS_IMAGE=os_server:1.0

# Промежуточный слой: очищает src/ от unit-тестов и conftest.py до копирования
# в prod-образ, чтобы тестовые файлы не попадали даже в промежуточные слои prod
# (см. decisions/0010-unit-tests.md).
FROM ${OS_IMAGE} AS prod-src

COPY src /app/src
RUN find /app/src -type d -name tests -prune -exec rm -rf {} + \
    && rm -f /app/src/conftest.py

# Продакшн-образ: только код сервера поверх базового ${OS_IMAGE}
# (по умолчанию os_server:1.0) без тестовых зависимостей, unit-тестов,
# dev-скрипта start.py и файла .env
# (переменные роли передаются при запуске через deployment/scoped_env.py).
# Процессы Gunicorn работают от непривилегированного пользователя appuser;
# без --preload, чтобы каждый воркер создавал собственный пул SQLAlchemy после fork
# (см. decisions/0023-gunicorn-wsgi-server.md).
FROM ${OS_IMAGE} AS prod

RUN groupadd --system appuser && useradd --system --gid appuser --home-dir /app appuser

WORKDIR /app
# Код принадлежит root:root и остаётся read-only для непривилегированного appuser.
COPY --from=prod-src /app/src /app/src
COPY openapi.json /app/openapi.json

ENV PYTHONPATH=/app
USER appuser

# В образе нет curl/wget — используем встроенный urllib.request.
# При 503 от /health urlopen бросает HTTPError и завершает проверку с кодом 1.
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python3", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=3)"]

# --no-control-socket: Gunicorn 27+ по умолчанию создаёт control socket в
# /app/.gunicorn/gunicorn.ctl, что падает с PermissionError при read-only /app.
# --worker-tmp-dir /dev/shm: heartbeat-файлы воркеров пишутся в RAM, а не на
# overlayfs диска контейнера (избегает ложных таймаутов под I/O-нагрузкой).
CMD ["gunicorn", "--workers", "4", "--bind", "0.0.0.0:5000", "--access-logfile", "-", "--error-logfile", "-", "--timeout", "30", "--worker-tmp-dir", "/dev/shm", "--no-control-socket", "src.api.wsgi:create_app()"]

# Тестовый образ: доустанавливает pytest/requests/python-dotenv до копирования
# кода, чтобы кэш pip не сбрасывался при правках в src/.
FROM ${OS_IMAGE} AS test

WORKDIR /app
COPY deployment/requirements-test.txt /app/requirements-test.txt
RUN ["pip", "install", "--no-cache-dir", "-r", "/app/requirements-test.txt"]

COPY src /app/src
COPY openapi.json /app/openapi.json
COPY start.py /app/start.py

ENV PYTHONPATH=/app
CMD ["sleep", "infinity"]
