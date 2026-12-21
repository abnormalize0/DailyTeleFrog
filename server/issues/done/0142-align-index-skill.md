---
id: 0142
title: Согласовать правила индексирования со схемой и ADR 0002
areas: [docs, db, skills]
date: 2026-12-15
priority: P2
audit: "0120"
findings: [AUD-024]
---

# 0142. Согласовать правила индексирования со схемой и ADR 0002

## Цель

Уточнить рекомендации для колонок, уже покрытых составным индексом.

## Проблема

[Аудит 0120](0120-full-audit-v1-2026-12-14.md) · P2 · AUD-024.

`.agents/skills/dailytelefrog-db-schema/SKILL.md:58` требует одиночных индексов. `src/db/tests/test_scheme.py:103,115–116` исключает их для `comments.article_id`, `articles.author_username` и `articles.creation_date`.

## Инварианты

Рекомендации по FK и сортировке соответствуют действующим составным индексам и не требуют избыточных одиночных индексов.

## Первопричина

Общее правило в скилле не учитывает покрытие первой колонкой составного индекса и равенство по его префиксу для сортировки.

## Область изменений

Раздел 8 скилла схемы БД, `src/db/scheme/article.py`, `comment.py`, `src/db/tests/test_scheme.py`, ADR 0002.

## Ограничения

Изменить только документацию. Схему БД и тестовые запреты сохранить.

## Критерии приёмки

- [x] AC-01 (AUD-024). Правило различает покрытый FK, непокрытый FK и сортировку с условием на ведущую колонку.
- [x] AC-02 (AUD-024). Три примера согласованы с моделями, ADR и утверждениями об отсутствии одиночных индексов.

## Проверочные сценарии

- AC-01. Для `comments.article_id` и `articles.author_username` назвать покрывающий индекс. Для FK вне ведущей позиции показать необходимость отдельного покрытия.
- AC-02. Для `articles.creation_date` проверить порядок колонок с `is_deleted` и `id`. Сверить все примеры с `test_scheme.py:98–116`.

## Перед закрытием

Проверить ссылки и выполнить `make verify`.

## Итог

- **Ветка** — `issue-0142-align-index-skill`.
- **Что сделано** — обновлён раздел `## 8. Индексы` в `.agents/skills/dailytelefrog-db-schema/SKILL.md`: правило разделено на покрытый FK, непокрытый FK и сортировку с условием равенства на ведущую колонку; три примера (`comments.article_id`, `articles.author_username`, `articles.creation_date`) приведены в соответствие с составными индексами из `src/db/scheme/comment.py`, `src/db/scheme/article.py`, `decisions/0002-db-write-pattern-and-indexes.md` и проверками отсутствия одиночных индексов в `src/db/tests/test_scheme.py`.
- **Причины и решения** — ранее раздел 8 требовал одиночных `index=True` для всех трёх колонок и любого FK вне первой позиции PK, не учитывая покрытие ведущей колонкой составного индекса (`ix_comments_article_id_creation_date_id`, `ix_articles_author_username_is_deleted`) и сортировку при равенстве на префиксе (`ix_articles_is_deleted_creation_date_id`). Изменена только документация по согласованию с пользователем (`ALLOW_PROTECTED_PATHS`), схема БД и тесты не трогались.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | Проверка `.agents/skills/dailytelefrog-db-schema/SKILL.md` (раздел 8): явно разведены покрытый FK (`comments.article_id` → `ix_comments_article_id_creation_date_id`, `articles.author_username` → `ix_articles_author_username_is_deleted`, `tag_relations.username` в PK), непокрытый FK (`comments.author_username`, `comments.parent_id`, `article_tags.article_id`, `article_reactions.username` с `index=True`) и сортировка с условием равенства на ведущую колонку (`articles.creation_date` → `ix_articles_is_deleted_creation_date_id`). | PASS |
| AC-02 | Сверка всех трёх примеров в `.agents/skills/dailytelefrog-db-schema/SKILL.md` с `src/db/scheme/comment.py`, `src/db/scheme/article.py`, `decisions/0002-db-write-pattern-and-indexes.md` и `src/db/tests/test_scheme.py:98-116` (порядок колонок `(is_deleted, creation_date, id)` и явное указание на отсутствие одиночных индексов); прогон `ALLOW_PROTECTED_PATHS=".agents/skills/dailytelefrog-db-schema/SKILL.md" make verify` — `GUARD PASSED`, `64 passed`, `QUALITY GATE PASSED`. | PASS |

**Проверенные аналогичные места** — поиск по `.agents/`, `docs/`, `ARCH_INVARIANTS.md`, `AGENTS.md` и `decisions/` (`grep -rn "index=True"` и `grep -rn -i "индекс"`): других противоречащих формулировок правил индексирования не обнаружено; в `decisions/0002-db-write-pattern-and-indexes.md` правило уже учитывает покрытие составным ключом.
