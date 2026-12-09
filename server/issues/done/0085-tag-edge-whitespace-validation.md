---
id: 0085
title: Запретить или нормализовать крайние пробелы в тегах
areas: [api, articles, subscriptions, tests]
date: 2026-12-08
---

# 0085. Запретить или нормализовать крайние пробелы в тегах

## Задача
Закрыть баг с ведущими и хвостовыми пробелами в именах тегов (`"RPG "` / `" RPG"`), из-за которого визуально одинаковые теги фрагментируются в БД, проходят проверку дубликатов и обходят подписки и чёрный список тегов.

## Что известно
- MySQL 8 с collation `utf8mb4_0900_ai_ci` использует правило `NO PAD`: строки `"RPG"` и `"RPG "` считаются разными ключами в `article_tags` и `tag_relations`.
- Текущая валидация (`TAG_ITEM_EXTRA` в `src/api/schemas/base.py` и `TagsRelationQuery` в `src/api/schemas/tags.py`) проверяет только `not_blank` и запрет управляющих символов (`NO_CONTROL_CHARS_PATTERN`), пропуская крайние пробелы и невидимые символы по краям.
- В результате статья с тегами `["RPG", "RPG "]` публикуется с `201`, а пользователь, заблокировавший `"RPG"` через `PUT /tags/blacklist?tag=RPG`, всё равно видит в ленте статьи с тегом `"RPG "`.
- Перед реализацией коротко согласовать на grill поведение (явно отклонять теги с крайними пробельными/невидимыми символами с `422` vs молча триммить на границе API; предпочтителен явный отказ `422` или явная нормализация по единому правилу в `decisions/0007-input-rules.md`).

## Готово, когда
- Выбранное правило для крайних пробелов в тегах зафиксировано в `decisions/0007-input-rules.md`.
- Единое правило действует во всех точках записи тегов (`POST /articles`, `PUT`/`DELETE /tags/subscription`, `PUT`/`DELETE /tags/blacklist`) и согласовано с фильтрами `GET /articles`.
- Перегенерирован `server/openapi.json` (`make openapi`), добавлены негативные/граничные unit- и e2e-тесты (включая проверку обхода чёрного списка и дубликатов с пробелами).
- `make verify` и полный `make test` проходят.

## Итог
- **Ветка:** `issue-0085-tag-edge-whitespace-validation`
- **Что сделано:**
  - В `src/api/text_rules.py` выделен общий предикат `_is_invisible_or_blank_char` (используется и в `is_blank`) и добавлена функция `has_edge_whitespace(value)` для проверки ведущих и хвостовых пробельных и невидимых символов (`_BLANK_CATEGORIES` + `_INVISIBLE_CHARS`).
  - В `src/api/schemas/base.py` добавлен `make_no_edge_whitespace_validator(item_level=...)` (подключён как `AfterValidator` с `json_schema_extra` `"x-no-edge-whitespace": True` к `TagItem`, `TagScalar` и новому `TagFilterItem`).
  - В `src/api/schemas/articles.py` поля `include_tags` и `exclude_tags` в `ArticlesGetQuery` переведены на `list[TagFilterItem]`.
  - Обновлены докстринги ручек (`src/api/routes/articles.py`, `src/api/routes/tags_subscription.py`, `src/api/routes/tags_blacklist.py`), перегенерирован `server/openapi.json` и обновлена запись `decisions/0007-input-rules.md`.
  - Добавлены unit-тесты (`src/api/tests/test_tag_edge_whitespace.py`) и e2e-тесты (`tests/routes/test_tag_edge_whitespace.py`), включая проверку невозможности дубликатов `["RPG", "RPG "]` и обхода чёрного списка.
- **Причины и решения:**
  - Выбран явный отказ `422` (без тихого тримминга), чтобы сохранить строгий контракт API (`decisions/0007`, `decisions/0025`) и исключить скрытые коллизии при дублировании тегов; клиент обязан триммить ввод до отправки.
  - Валидатор подключён как `AfterValidator`, чтобы сохранить приоритет существующих ошибок (`max_length`, `not_blank`, `NO_CONTROL_CHARS_PATTERN`).
  - Для `include_tags`/`exclude_tags` в `GET /articles` введён `TagFilterItem` (только запрет крайних пробелов/невидимых символов, без `max_length=64` и `not_blank`), чтобы не ломать существующий тест обрезки длинной query-строки `tests/routes/test_logging.py`.
