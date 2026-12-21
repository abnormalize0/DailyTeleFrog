---
id: 0146
title: Закрыть открытые замечания из REJECT_LOG и усилить правила агента
areas: [api, db, tests, quality, docs]
date: 2026-12-21
---

# 0146. Закрыть открытые замечания из REJECT_LOG и усилить правила агента

## Цель

Закрыть практичные открытые замечания из [REJECT_LOG.md](../REJECT_LOG.md) (`0143`, `0090`, `0128`), зафиксировать фактический статус уже закрытых ранее пунктов (`0007`, `0091`, `0105`) и обновить правила работы агента, чтобы системно предотвращать два повторяющихся паттерна ошибок: мягкие ассерты в тестах и рассинхрон документации после рефакторингов.

## Проблема

Разбор 27 записей [REJECT_LOG.md](../REJECT_LOG.md) за `2026-12-06` — `2026-12-21` показал:
1. Три пункта со статусом `нет` уже фактически закрыты в других задачах, но это не отражено в журнале:
   - `0007` (`src/api/decorators.py`, 413 для не-JSON с `Content-Length > MAX_CONTENT_LENGTH`) — закрыто в `0132`.
   - `0091` (`deployment/code_server.dockerfile`, `--no-control-socket` для Gunicorn 27+) — закрыто в `0097`.
   - `0105` (`quality/audit_prep.py`, директивы `-r` в `requirements*.txt`) — закрыто в `0134`.
2. Остаётся ряд открытых `MINOR`-замечаний, которые не ломают текущий продакшн, но ослабляют защиту от будущих регрессий (особенно перед стартом продуктовых фич `0086`–`0003`):
   - `0143` (тесты и gate): `deployment/scoped_env.py` не имеет автоматизированных unit-тестов в репозитории и не входит в пути `quality/quality_gate.py`.
   - `0090` (`src/api/schemas/base.py`): в `_StrictInputModel` не задан `allow_inf_nan=False`, проверка NUL/суррогатов в `list` проверяет только элементы верхнего уровня, а принудительное приведение `list[Enum]` в field-level `BeforeValidator` теряет индекс элемента в `loc` и отдаёт `"invalid enum value"` вместо `"must be one of [...]"`.
   - `0128` (`src/db/tests/test_article_feed.py`, `src/db/tests/test_scheme.py`): проверка `int(key_len) > 1` не ловит потерю вторичного ключа `id` (`key_len=9` вместо `13`), а `EXPLAIN ANALYZE` с `lower_rating=0` гоняется по пустой `article_reactions` без проверки `loops`, без `sort_direction="ascending"` и без одиночного `upper_rating`.
   - `0143` (тесты и документация): в `src/tests/test_db_guard.py::test_create_guarded_test_engine_loads_prod_url_from_dotenv` нет явной проверки, что `MVP_DB_URL_PRODUCTION` не утекает в `os.environ`; остались устаревшие комментарии про `--env-file .env` / `override=False` (`tests/helpers.py`, `.dockerignore`, `src/tests/test_db_guard.py`) и отсутствует заметка о пересоздании старого контейнера `db` через `make stop && make run`.
3. В журнале проявились два устойчивых повторяющихся паттерна (18 из 27 записей):
   - **Мягкие ассерты в тестах** (`tests` — 11/27, 41%): тесты проверяют слабый прокси-признак (`!= 422`, `> 1`, статус `200` без CORS-заголовков, рукописный SQL вместо ORM), который не падает при реальной регрессии.
   - **Рассинхрон документации и комментариев после рефакторинга** (`docs` — 7/27, 26%): после переименования/удаления символов или смены механизма остаются устаревшие ссылки в ADR, скиллах и комментариях, а также неотмеченные чекбоксы `- [ ]` в ADR.

## Инварианты

- `deployment/scoped_env.py` проверяется автоматически в `make verify` (форматирование, линтинг, `mypy --strict`) и unit-тестами.
- `_StrictInputModel` отвергает `NaN`/`Infinity` в скалярных `float`, рекурсивно отвергает NUL/суррогаты во вложенных `list`/`dict`, и для `list[Enum]` сохраняет индекс элемента в `loc` с сообщением `"must be one of [...]"`.
- Тесты плана выполнения ленты (`test_article_feed.py`, `test_scheme.py`) падают при потере вторичного ключа `id` в составном индексе и проверяют реальный план подзапроса реакций, направление `ascending` и фильтр `upper_rating`.
- Загрузка `.env` в `create_guarded_test_engine` гарантированно не добавляет `MVP_DB_URL_PRODUCTION` в `os.environ`, что подтверждено явным `assert`.

## Первопричина

- Приёмка `MINOR`-замечаний без немедленного исправления накопила мелкий долг по краям валидации, тестам планов запросов и новому скрипту `deployment/scoped_env.py`.
- В правилах агента (`AGENTS.md` и скиллах) не было явного чек-листа на «мутационную проверку» ассертов тестов и обязательный `grep` по старым именам/механизмам в документации и комментариях после рефакторинга.

## Область изменений

- `issues/REJECT_LOG.md` — фиксация фактически закрытых пунктов (`0007`→`0132`, `0091`→`0097`, `0105`→`0134`, а также закрываемых в этой задаче `0090`, `0128`, `0143`).
- `deployment/scoped_env.py`, новые unit-тесты (например, `quality/tests/test_scoped_env.py` или `tests/`/`deployment/tests/`), `quality/quality_gate.py`, `Makefile` — покрытие `scoped_env.py` автотестами и включение в `make verify`.
- `src/api/schemas/base.py` и unit-тесты схем (`src/api/tests/`) — 3 правки валидации из `0090`.
- `src/db/tests/test_article_feed.py`, `src/db/tests/test_scheme.py` — усиление проверок `key_len` и `EXPLAIN ANALYZE` из `0128`.
- `src/tests/test_db_guard.py`, `tests/helpers.py`, `.dockerignore`, `docs/dev-commands.md` (и/или `Makefile`) — явный `assert` неутечки `os.environ`, чистка устаревших комментариев и заметка о `make stop && make run` из `0143`.
- `AGENTS.md` и (при необходимости) `.agents/skills/dailytelefrog-backend/SKILL.md` / `.agents/skills/dailytelefrog-self-review/SKILL.md` — правила против мягких ассертов и рассинхрона документации.

## Ограничения

- В рамках задачи затрагиваются защищённые пути (`AGENTS.md`, `.agents/skills/**`, `quality/quality_gate.py`, `Makefile`, `issues/REJECT_LOG.md` и существующие тестовые файлы): при реализации потребуется явное согласование `ALLOW_PROTECTED_PATHS` и `ALLOW_TEST_CHANGES_PATHS`.
- Не включаются в эту задачу: пункты `0138` (`test_engine_init.py`), `0144` (двойной сбой `mv` в `Makefile`) и общая перестройка контроля `deployment/` (инфраструктурный паттерн оставляется на потом).
- Публичный контракт текущих API-эндпоинтов и `openapi.json` не должны ломаться.

## Критерии приёмки

- [x] AC-01. В [REJECT_LOG.md](../REJECT_LOG.md) явно зафиксировано, какие ранее открытые пункты фактически закрыты (`0007` в `0132`, `0091` в `0097`, `0105` в `0134`, а также закрытые в `0146`: `0090`, `0128`, `0143`).
- [x] AC-02. Для `deployment/scoped_env.py` добавлены автоматизированные unit-тесты (позитивные и негативные кейсы по ролям, обязательным/опциональным/маппируемым переменным и изоляции), а сам модуль и его тесты включены в `make verify` (`quality_gate.py`).
- [x] AC-03. В `src/api/schemas/base.py`: задан `allow_inf_nan=False` у `_StrictInputModel`; проверка NUL/суррогатов в `list` работает рекурсивно для вложенных списков и словарей; для `list[Enum]` ошибка валидации элемента содержит индекс в `loc` и сообщение `"must be one of [...]"`. Все три случая покрыты тестами (включая негативные).
- [x] AC-04. В `src/db/tests/test_article_feed.py` и `src/db/tests/test_scheme.py` проверка `key_len` гарантированно отличает использование вторичного ключа `id` от его потери (`key_len=13` vs `9`), а `EXPLAIN ANALYZE` проверяет непустую `article_reactions` с контролем `loops`, направление `sort_direction="ascending"` и одиночный `upper_rating`.
- [x] AC-05. В `src/tests/test_db_guard.py::test_create_guarded_test_engine_loads_prod_url_from_dotenv` добавлена явная проверка отсутствия `MVP_DB_URL_PRODUCTION` в `os.environ`; удалены устаревшие комментарии про `--env-file .env` и `override=False` (`tests/helpers.py`, `.dockerignore`, `src/tests/test_db_guard.py`); в документации отмечено пересоздание контейнера `db` через `make stop && make run` при обновлении с версии до `0143`.
- [x] AC-06. В правилах работы агента (`AGENTS.md` и затронутых скиллах) добавлены конкретные и проверяемые требования, закрывающие два паттерна: (а) запрет мягких ассертов в тестах (проверка точного статуса/структуры/плана и обязательная проверка, что тест падает при целевой поломке); (б) обязательный `grep` по старым именам символов/механизмов в `decisions/`, `.agents/skills/`, `docs/`, `Makefile` и комментариях при рефакторинге + актуализация чекбоксов `- [ ]` в затронутых ADR.

## Проверочные сценарии

- AC-01. Чтение [REJECT_LOG.md](../REJECT_LOG.md) → статусы `0007`, `0091`, `0105`, `0090`, `0128`, `0143` отражают фактическое закрытие с указанием номера закрывшего тикета.
- AC-02. Запуск `make verify` → `deployment/scoped_env.py` и его тесты проходят `black`, `ruff`, `mypy --strict` и `pytest`; при намеренной утечке переменной роли или отсутствии обязательного ключа тест падает.
- AC-03. Валидация тестовых моделей на базе `_StrictInputModel`: `float("nan")` / `float("inf")` → ошибка валидации; `[["ok", "bad\x00"]]` и `[{"k": "bad\ud800"}]` → ошибка валидации; `list[MyEnum]` с невалидным элементом на индексе `1` → `loc` содержит `1`, сообщение содержит `"must be one of [...]"`.
- AC-04. Запуск `test_article_feed.py` и `test_scheme.py` в `make test` → проходят проверки `key_len` с учётом `id`, `EXPLAIN ANALYZE` на непустой `article_reactions` с проверкой `loops`, `sort_direction="ascending"` и одиночный `upper_rating`.
- AC-05. Запуск `test_db_guard.py` → подтверждает отсутствие `MVP_DB_URL_PRODUCTION` в `os.environ`; `grep` по `tests/helpers.py`, `.dockerignore`, `src/tests/test_db_guard.py` не находит устаревших упоминаний `--env-file .env` / `override=False`; в `docs/dev-commands.md` присутствует инструкция по `make stop && make run`.
- AC-06. Проверка текста `AGENTS.md` и обновлённых скиллов + прогон `make verify` и `make test` (с согласованными белыми списками `ALLOW_PROTECTED_PATHS` / `ALLOW_TEST_CHANGES_PATHS`) → все проверки зелёные.

## Итог

- **Ветка** — `issue-0146-close-reject-log-findings`.
- **Что сделано** —
  - В `issues/REJECT_LOG.md` отмечены фактически закрытые ранее пункты (`0007` → `0132`, `0091` → `0097`, `0105` → `0134`) и закрытые в `0146` (`0090` ×3, `0128` ×2, `0143` ×4).
  - Добавлены unit-тесты `quality/tests/test_scoped_env.py` (13 тестов, включая сквозной CLI-запуск без моков) и включён `deployment/scoped_env.py` в `quality/quality_gate.py`, `quality/quality_checks.py` (с `S603` в `pyproject.toml` и обновлением `quality/tests/test_quality_scripts.py`).
  - В `src/api/schemas/base.py`, `src/api/text_rules.py` и `src/api/validation.py` закрыты 3 замечания `0090`: `allow_inf_nan=False`, итеративная рекурсивная проверка `contains_invalid_text` для вложенных `list`/`dict`, и сохранение индекса `loc` + `"must be one of [...]"` для `list[Enum]`; добавлены тесты `src/api/tests/test_base_invariants.py`.
  - В `src/db/tests/test_article_feed.py` и `src/db/tests/test_scheme.py` усилена проверка `key_len == 13`, добавлено наполнение `article_reactions` с проверкой `loops <= 21`, направление `ascending` и одиночный `upper_rating`.
  - В `src/tests/test_db_guard.py` добавлен явный `assert "MVP_DB_URL_PRODUCTION" not in os.environ`, убраны устаревшие комментарии про `--env-file .env` / `override=False` (`tests/helpers.py`, `.dockerignore`, `src/tests/test_db_guard.py`) и добавлена заметка про `make stop && make run` в `docs/dev-commands.md`.
  - В `AGENTS.md` и `.agents/skills/dailytelefrog-backend/SKILL.md` добавлены правила против мягких ассертов в тестах и обязательный `grep`-чек документации/комментариев + чекбоксов ADR при рефакторинге, а команда `black` синхронизирована с `deployment/scoped_env.py`.
- **Причины и решения** — для `list[Enum]` в `strict=True` оставляем невалидный элемент без раннего `raise` в field-level валидаторе, чтобы Pydantic сам сформировал ошибку на уровне индекса `loc`, а `validation._map_error_detail` для `is_instance_of` у `Enum` при совпадении примитивного типа возвращает `"must be one of [...]"`; для `list` написан итеративный `contains_invalid_text` без `json.dumps`, чтобы безопасно работать со списками `Enum`-объектов. В `quality_checks.py` путь `deployment/scoped_env.py` подключается через `_deployment_targets()` при наличии файла, чтобы не ломать изолированные `tmp_path`-тесты в `test_quality_scripts.py`.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `issues/REJECT_LOG.md`: обновлены статусы `0007` (`0132`), `0091` (`0097`), `0105` (`0134`), `0090`/`0128`/`0143` (`0146`); подтверждено независимым ревьюером | PASS |
| AC-02 | `quality/tests/test_scoped_env.py` (13 passed) + `make verify` (`77 passed`, `QUALITY GATE PASSED` с `deployment/scoped_env.py` в `black`/`ruff`/`mypy`/`vulture`) | PASS |
| AC-03 | `src/api/tests/test_base_invariants.py` (Red: 9 failed → Green: 11 passed в `make test` и локальном `pytest`) | PASS |
| AC-04 | `src/db/tests/test_article_feed.py` и `src/db/tests/test_scheme.py` в `make test` (unit + 155 e2e passed): `key_len == 13`, непустая `article_reactions`, `loops <= 21`, `ascending`, одиночный `upper_rating` | PASS |
| AC-05 | `src/tests/test_db_guard.py::test_create_guarded_test_engine_loads_prod_url_from_dotenv` (passed в `make test`), чистка `tests/helpers.py`/`.dockerignore`/`test_db_guard.py`, заметка в `docs/dev-commands.md` | PASS |
| AC-06 | Обновлены `AGENTS.md` и `.agents/skills/dailytelefrog-backend/SKILL.md`; `make verify` и `make test` зелёные, ревьюер: `APPROVE` | PASS |

**Проверенные аналогичные места** — `src/api/schemas/` (нет других подклассов, переопределяющих `model_config` `_StrictInputModel`), `src/db/tests/` (оставшихся проверок `key_len > 1` нет), `tests/`/`src/`/`.dockerignore`/`docs/`/`../decisions/` (устаревших упоминаний `--env-file .env` и `override=False` не осталось), `quality/quality_checks.py` (все потребители `iter_source_files()` совместимы с `deployment/scoped_env.py`).
