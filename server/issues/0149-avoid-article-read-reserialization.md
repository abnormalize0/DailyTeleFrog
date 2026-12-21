---
id: 0149
title: Устранить повторную пересериализацию body и preview при чтении статей
areas: [api, db, articles, tests]
date: 2026-12-21
priority: P1
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-001]
---

# 0149. Устранить повторную пересериализацию `body` и `preview` при чтении статей

## Цель

Убрать 5-проходный цикл `json.loads` → рекурсивной Pydantic-валидации `JsonValue` → `model_dump` → `json.dumps` для уже сериализованных JSON-полей `Article.body` и `ArticlePreview.preview_content` на путях чтения (`GET /articles/{id}`, `GET /articles` и аналогичном `GET /articles/{id}/data`), устранив измеренную деградацию CPU и памяти (по аналогии с [0025](done/0025-avoid-triple-body-serialization.md) для пути записи).

## Проблема

[Полный аудит 2026-12-21](audits/2026-12-21-full-audit-v1.md) · P1 · `AUD-20261221-0456784-001`.

`src/backend.py:150`, `src/db/article.py:553,981`, `src/api/routes/articles_item.py:178-186`, `src/api/routes/articles.py:262-263`. Уже провалидированный на `POST /articles` и сохранённый в MySQL JSON (`Article.body` до `ARTICLE_BODY_MAX_BYTES = 16_777_215`, `ArticlePreview.preview_content` до `TEXT_MAX_BYTES = 65_535`) на каждом чтении проходит `json.loads`, рекурсивную валидацию каждого узла против `dict[str, JsonValue]` в `ArticleItemResponse.model_validate` / `ArticlesFeedResponse.model_validate`, `.model_dump(mode="json")`, повторный `json.dumps` и строковую склейку.

По E1-замерам на Python 3.12 / Pydantic 2.14.4:
- `GET /articles/{id}` с `4.03 МБ` `body`: `998.7 мс` CPU, `37.5 МБ` пиковой RAM;
- `GET /articles/{id}` с `15.12 МБ` `body`: `3 929.3 мс` CPU, `140.5 МБ` пиковой RAM (4 одновременных гостевых запроса блокируют все 4 синхронных воркера Gunicorn на ~4 с);
- `GET /articles` с `50 × 60 КБ` `preview_content`: `492.3 мс` CPU, `18.5 МБ` пиковой RAM.

## Инварианты

- Контракт HTTP-ответов и `server/openapi.json` (`body`/`preview`/`preview_content` как JSON-объекты) не меняются.
- Все метаданные статьи, превью-списка, `author_preview`, `comments` и поля пагинации продолжают строго валидироваться Pydantic (`extra="forbid"`).
- Повреждённый (невалидный JSON / не JSON-объект) контент в БД не может привести к отдаче синтаксически битого HTTP JSON.
- В прямых Python-вызовах `backend.get_article`, `backend.feed_get` и `article.previews_by_ids` сохраняется совместимость либо явно оформляется типизированная передача сырого JSON (`SerializedJson` и т.п.).

## Первопричина

При переводе ответов на `ArticleItemResponse.model_validate` и `ArticlesFeedResponse.model_validate` (`0056`/`0090`) тяжёлые JSON-поля оставили внутри рекурсивного `dict[str, JsonValue]` поверх `json.loads` из БД, хотя для дерева `comments` в том же `articles_item.py` уже используется прямая вставка сериализованного JSON.

## Область изменений

- `src/db/article.py` (`get`, `previews_by_ids`, `preview` / `SerializedJson`), `src/backend.py` (`get_article`, `feed_get`, `get_article_data`).
- `src/api/routes/articles_item.py`, `src/api/routes/articles.py`, `src/api/routes/articles_data.py`.
- `src/api/schemas/articles.py` (при сохранении неизменной JSON Schema в `server/openapi.json`).
- Тесты: `src/api/tests/test_article_serialization.py` (или новый unit-тест чтения), `src/api/tests/test_openapi.py`, e2e-тесты `tests/routes/test_articles*.py`.

## Ограничения

- Не ослаблять валидацию записи `POST /articles` и не менять внешний JSON-формат ответов и `openapi.json`.
- Не допускать отдачи невалидного JSON в HTTP-ответе (если сырая строка вставляется напрямую, гарантировать минимальную проверку валидности JSON-объекта или строгое соблюдение инварианта `SerializedJson` без рекурсивного обхода `JsonValue`).
- Не добавлять внешние зависимости в `deployment/requirements.txt` без отдельного обоснования.

## Критерии приёмки

- [ ] AC-01 (AUD-20261221-0456784-001). При обработке `GET /articles/{id}` поля `body` и `preview` не проходят через рекурсивную валидацию `JsonValue` и цикл `json.loads` + `json.dumps`; для `body` размером `15 МБ` (структурированный блочный JSON из аудита) время сборки ответа ≤ `150 мс` и пиковая память (`tracemalloc`) ≤ `3×` размера тела (вместо `3 929 мс` / `140.5 МБ`).
- [ ] AC-02 (AUD-20261221-0456784-001). При обработке `GET /articles` (`limit=50`) поле `preview_content` не проходит рекурсивную валидацию `JsonValue` и двойную сериализацию; время сборки ответа на `50 × 60 КБ` снижено кратно (≤ `100 мс`).
- [ ] AC-03 (AUD-20261221-0456784-001). Проверен аналогичный путь `GET /articles/{id}/data` (`preview`); все прочие поля ответов по-прежнему строго валидируются Pydantic, `server/openapi.json` остаётся неизменным (`make openapi` без diff), а битый JSON в БД не приводит к отдаче синтаксически некорректного JSON-ответа (возвращается контролируемая `500` через `@safe_api`).

## Проверочные сценарии

- AC-01. Unit-тест с трассировкой вызовов (`sys.setprofile`, по образцу `src/api/tests/test_article_serialization.py`) на `GET /articles/{id}` подтверждает отсутствие `json.loads`/`json.dumps` для `body` и `preview` + замер времени и `tracemalloc` на `15 МБ` блочном JSON и сравнение распарсенного HTTP-ответа с эталонным объектом.
- AC-02. Unit-тест с трассировкой вызовов и замером на `GET /articles` (`50 × 60 КБ` `preview_content`) подтверждает отсутствие рекурсивной валидации `JsonValue` и точность итогового JSON-ответа.
- AC-03. Негативный тест: при повреждённой (невалидной JSON / не-dict) строке в `articles.body` или `article_preview.preview_content` ручка не отдаёт `200` с битым JSON, а корректно завершается `500 /errors/internal-error`. Проверить `test_openapi.py` и все e2e-тесты статей.

## Перед закрытием

Выполнить `make verify` и полный `make test`.
