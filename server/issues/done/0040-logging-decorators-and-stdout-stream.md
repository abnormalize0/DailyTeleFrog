---
id: 0040
title: Исправить порядок декораторов логирования, добавить functools.wraps и перевести логи на stdout/stderr
areas: [api, logging, tests]
date: 2026-11-23
---

# 0040. Исправить порядок декораторов логирования, добавить functools.wraps и перевести логи на stdout/stderr

## Проблема
При 500-ошибке не логируются HTTP-результат и время выполнения запроса, декораторы затирают метаданные функций, а файловый логгер без ротации небезопасен при многопроцессном запуске под Gunicorn.

*(Задача не дублирует `issues/0007-sensible-logging.md`: `0007` отвечает за содержимое логов и `MAX_CONTENT_LENGTH`, а `0040` — за механику декораторов и вывод логов.)*

## Как возникает и к чему приводит
- *Как возникает:*
  - во всех `src/api/routes/*.py` декораторы стоят в порядке `@safe_api` → `@log_request` → `@log.timer(...)`;
  - в `src/log.py` (`timer`) и `src/api/decorators.py` (`log_request`, `safe_api`) декораторы копируют только `wrapper.__name__ = func.__name__` вместо `@functools.wraps(func)`;
  - в `start.py::standard_configuration` используется `logging.FileHandler` без ротации.
- *Негативный эффект:*
  - при необработанном исключении `@safe_api` перехватывает его снаружи, поэтому `Result: 500 ...` и `Processed request in ...` не попадают в лог;
  - теряются `__doc__`, `__annotations__` и сигнатура декорируемых обработчиков;
  - `FileHandler` растёт бесконечно и при нескольких воркерах Gunicorn (см. `0036`) параллельная запись/ротация файла приводит к потере или повреждению логов.

## Желаемое поведение
- Переставить `@safe_api` внутрь `@log_request` и `@log.timer(...)` во всех файлах `src/api/routes/*.py` и зафиксировать порядок декораторов в докстринге `src/api/api.py` (и в скиле `dailytelefrog-new-api-method`, если там указан порядок).
- Использовать `@functools.wraps(func)` в `timer` (`src/log.py`), `log_request` и `safe_api` (`src/api/decorators.py`).
- Перевести логирование приложения на `logging.StreamHandler` (`stdout`/`stderr`) вместо `FileHandler` во всех режимах (в продакшне ротацией управляет Docker); в `tests/conftest.py` перенаправлять вывод процесса тестового сервера в файл внутри `WORKDIR`, а в `tests/helpers.py::read_server_log()` читать этот файл (сохраняя копирование в `test_logs/` в `Makefile`).

## Готово, когда
- При 500 в лог попадают и traceback, и `Result: 500`, и время выполнения (проверено unit-тестом).
- Декораторы в `src/log.py` и `src/api/decorators.py` сохраняют `__doc__` и сигнатуру (`functools.wraps`).
- `FileHandler` заменён на `StreamHandler`, а e2e-тесты чтения логов (`read_server_log`) работают с выводом процесса.
- Прогнан `black` и полный `make test` проходит.

## Итог

- **Ветка:** `issue-0040-logging-decorators-and-stdout-stream`
- **Что сделано:**
  - В `src/log.py` (`timer`) и `src/api/decorators.py` (`log_request`, `safe_api`) ручное присваивание `wrapper.__name__` заменено на `@functools.wraps(func)`.
  - Во всех 18 файлах маршрутов `src/api/routes/*.py` (27 обработчиков) переставлены декораторы в порядок `@app.route(...)` → `@log_request` → `@log.timer(config.log_server_api)` → `@safe_api`.
  - Порядок декораторов зафиксирован в докстринге `src/api/api.py` и в скиле `.agents/skills/dailytelefrog-new-api-method/SKILL.md`.
  - В `start.py` `logging.FileHandler` заменён на `logging.StreamHandler(sys.stdout)`, убрано создание директории `log/`, CLI-запуск вынесен в `main()` под `if __name__ == "__main__":`.
  - В `tests/conftest.py` вывод (`stdout` и `stderr`) процесса тестового сервера перенаправлен в `WORKDIR/log/server_api.log`, а диагностика падения на старте читает этот файл.
  - Добавлены unit-тесты в `src/api/tests/test_decorators.py` и `src/tests/test_log.py` (метаданные `functools.wraps`, логирование traceback + времени + `Result: 500` на исключении, AST-проверка порядка декораторов во всех маршрутах, `StreamHandler` в `start.set_up_loggers()`).
  - Дополнительно по запросу пользователя в `AGENTS.md` зафиксировано правило зачёркивать выполненные пункты в `issues/ROADMAP.md`, и зачёркнуты выполненные пункты `0037`, `0039`, `0040`.
- **Причины и решения:**
  - `@safe_api` перенесён внутрь `@log.timer` и `@log_request`, чтобы 500-ответ после перехвата исключения возвращался через внешние декораторы и не терял время выполнения и `Result: 500 ...`.
  - `StreamHandler(sys.stdout)` выбран для совместимости с Docker/Gunicorn (12-factor, без гонок записи и ручной ротации); в `tests/conftest.py` сохранён путь `WORKDIR/log/server_api.log`, благодаря чему `tests/helpers.py::read_server_log()`, `tests/routes/test_errors.py` и `Makefile` (`test_logs/`) работают без изменений.
