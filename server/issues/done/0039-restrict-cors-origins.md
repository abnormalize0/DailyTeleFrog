---
id: 0039
title: Ограничить CORS разрешёнными origin через переменную окружения
areas: [api, deploy, tests]
date: 2026-11-23
---

# 0039. Ограничить CORS разрешёнными origin через переменную окружения

## Проблема
Политика CORS открыта для любого внешнего origin (`*`), что позволяет сторонним сайтам выполнять кросс-доменные запросы к API от имени браузера пользователя.

## Как возникает и к чему приводит
- *Как возникает:* в `src/api/shared.py` задано `cors = CORS(app)` без списка разрешённых источников.
- *Негативный эффект:*
  - любой сайт получает `Access-Control-Allow-Origin: *` и может обращаться к API сервера;
  - в e2e-тестах (`tests/helpers.py::assert_preflight_allows`) проверяется только разрешение `http://client.test`, но не отказ посторонним origin.

## Желаемое поведение
- Читать список разрешённых origin из переменной окружения `CORS_ORIGINS` (строка через запятую с обрезкой пробелов); если переменная не задана или пуста — передавать пустой список `[]` (fail-closed, чтобы случайно не открыть `*` в продакшне).
- В тестовом запуске (`tests/conftest.py`) задавать `CORS_ORIGINS=http://client.test` для работы `assert_preflight_allows`.
- Добавить e2e-проверку: разрешённый origin получает `Access-Control-Allow-Origin`, а неразрешённый (например, `http://evil.test`) — не получает.
- Последствия для клиента: в `.env` при локальной разработке и деплое нужно явно прописать origin фронтенда в `CORS_ORIGINS`.

## Готово, когда
- `CORS(app)` настраивается из `CORS_ORIGINS` со значением по умолчанию `[]`.
- E2e-тесты проверяют как разрешённый, так и запрещённый origin.
- Прогнан `black` и полный `make test` проходит.


## Итог
- **Ветка:** `issue-0039-restrict-cors-origins`
- **Что сделано:**
  - `src/api/shared.py`: добавлена `parse_cors_origins(raw)` (разбор через запятую с `strip()` и отбрасыванием пустых элементов; при пустом/отсутствующем значении возвращает `[]`); `CORS(app)` настраивается с `origins=parse_cors_origins(os.getenv("CORS_ORIGINS"))`.
  - `tests/conftest.py`: в фикстуре `server` тестовому процессу явно передаётся `CORS_ORIGINS=http://client.test` поверх `os.environ`.
  - Добавлены unit-тесты `src/api/tests/test_cors.py` (4 теста: парсинг `CORS_ORIGINS`, fail-closed поведение приложения по умолчанию, разрешение только заданных origin, защита от regex-точки) и e2e-тесты `tests/routes/test_cors.py` (2 теста: разрешённый `http://client.test` и запрещённый `http://evil.test` на GET и preflight OPTIONS).
  - `README.md`: добавлено описание переменной `CORS_ORIGINS` в раздел «Конфигурация».
- **Причины и решения:** `CORS(app)` без `origins` по умолчанию открывал доступ для всех внешних origin (`*`); передача пустого списка `[]` в `flask-cors` 6.x даёт fail-closed (заголовок `Access-Control-Allow-Origin` не выставляется). Для локальной разработки и деплоя origin фронтенда нужно явно указать в `.env` (`CORS_ORIGINS`). Независимое ревью (`dailytelefrog-self-review`): `APPROVE`, проблем не обнаружено.
