---
id: 0025
title: Убрать повторную JSON-сериализацию body и preview при публикации статьи
areas: [api, db, articles, tests]
date: 2026-11-23
---

# 0025. Убрать повторную JSON-сериализацию body и preview при публикации статьи

## Проблема
При обработке `POST /articles` поля `body` (размером до 16 МБ) и `preview` (до 64 КБ) трижды подряд сериализуются через `json.dumps(..., ensure_ascii=False)` и дважды кодируются в UTF-8, хотя нужен ровно один готовый сериализованный результат.

## Как возникает и к чему приводит
- *Как возникает:* в ходе одного запроса `POST /articles` выполняются три независимые сериализации одного и того же `dict`:
  1. `src/api/text_rules.py::is_valid_text` вызывает `json.dumps(value, ensure_ascii=False).encode("utf8")` для проверки валидности UTF-8 и отбрасывает результат;
  2. `src/api/text_rules.py::stored_size` (из проверки `max_bytes` при валидации модели) снова вызывает `json.dumps(value, ensure_ascii=False).encode("utf8")` для проверки `max_bytes` и снова отбрасывает результат;
  3. `src/db/article.py::post` третий раз вызывает `json.dumps(body, ensure_ascii=False)` (и то же для `preview`) для записи в БД.
- *Негативный эффект:* на крупной статье (близкой к пределу 16 МБ) сервер тратит втрое больше CPU и создаёт десятки мегабайт лишних временных аллокаций (`str` + `bytes`) в памяти на каждый `POST /articles`, повышая задержку и пиковое потребление памяти.

## Желаемое поведение
- При обработке `POST /articles` сериализация `body` и `preview` в JSON (`ensure_ascii=False`) и проверка UTF-8 / `max_bytes` выполняются **ровно один раз**, а полученная JSON-строка переиспользуется при сохранении в `articles.body` и `article_preview.preview_content`.
- Внешнее поведение API (все проверки валидности UTF-8, `not_blank`, `max_bytes` и формат сохранённого JSON в БД) остаётся полностью неизменным.
- Прямые вызовы `backend.post_article` и `article.post` с `dict` (включая существующие unit-тесты) продолжают работать без изменений.

## Готово, когда
- В `POST /articles` поля `body` и `preview` сериализуются в JSON не более одного раза за запрос (объединены проверка валидности/размера и запись в БД).
- Все проверки валидации (`must be valid Unicode text`, `must be at most ... bytes`, `must not be blank`) работают как прежде.
- Полный `make test` проходит.

## Итог
- **Ветка:** `issue-0025-avoid-triple-body-serialization`
- **Что сделано:**
  - В `src/api/text_rules.py` добавлена функция `serialize_valid_json`, совмещающая проверку текстовых инвариантов (NUL, non-finite float, UTF-8) с однократной сериализацией в JSON (`ensure_ascii=False, allow_nan=False`) и подсчётом длины в байтах; `check_field_limits` / `_check_string_and_bytes` принимают опциональный `byte_size` для переиспользования уже вычисленного размера.
  - В `src/db/article.py` введён тип `SerializedJson = NewType("SerializedJson", str)`; `article.post` и `backend.post_article` принимают как `Mapping[str, object]`, так и готовый `SerializedJson` без повторного `json.dumps`.
  - В `src/api/schemas/base.py` (`StrictBodyModel`) добавлено приватное поле `_serialized_json_fields` (`PrivateAttr`) с методами `set_serialized_json_fields` / `get_serialized_json`; `src/api/validation.py` заполняет его при валидации `dict`-полей, а `src/api/routes/articles.py::api_articles_post` передаёт готовые строки `body` и `preview` в `backend.post_article`.
  - Добавлен набор тестов `src/api/tests/test_article_serialization.py`, проверяющий однократность `json.dumps` через `sys.setprofile`, сохранение всех правил валидации и обратную совместимость прямых вызовов с `dict`.
- **Причины и решения:** использование `PrivateAttr` на `StrictBodyModel` не затрагивает JSON Schema / OpenAPI и `extra="forbid"`, а `NewType("SerializedJson", str)` исключает случайную подстановку обычных строковых полей (`title`, `author`) вместо сериализованного JSON при сохранении полной обратной совместимости для прямых вызовов `backend.post_article` и `article.post` с `dict`.
