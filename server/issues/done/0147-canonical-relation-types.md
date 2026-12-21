---
id: 0147
title: Обеспечить канонические значения типов связей в MySQL
areas: [db, users, feeds, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-regression-audit-v1"
findings: [AUD-20261221-574fa5f-001]
---

# 0147. Обеспечить канонические значения типов связей в MySQL

## Цель

Согласовать ограничения хранения `relation_type` в `user_relations` и `tag_relations` с интерпретацией значений во всех SQL-фильтрах и Python-проекциях (по образцу [0133](0133-canonical-reaction-types.md)).

## Проблема

[Регрессионный аудит 2026-12-21](../audits/2026-12-21-regression-audit-v1.md) · P2 · `AUD-20261221-574fa5f-001`.

`src/db/scheme/user_relation.py:36-46`, `src/db/scheme/tag_relation.py:31-41`, `src/db/user.py:1185-1197`. При наследовании `utf8mb4_0900_ai_ci` MySQL `CHECK (relation_type IN ('subscription', 'blacklist'))` пропускает неканонические значения (`'BLACKLIST'`, `'SUBSCRIPTION'`, диакритику, хвостовые пробелы). При этом одиночные чтения (`_get_user_list_field`) и фильтрация ленты при `include_nonsub=True` (`article_feed.apply_exclude_filters`) сравнивают `relation_type` в SQL без учёта регистра и диакритики, а добавленное в `0126` парное чтение `_get_relation_pair` классифицирует строки в Python через точное `==`.

В результате строка `'BLACKLIST'` возвращается в `get_blacklist_user`/`get_blacklist_tag` и скрывает статьи при `include_nonsub=True`, но молча пропадает из `get_user_relations`/`get_tag_relations` и перестаёт блокировать автора/тег в `article.feed_get(..., include_nonsub=False)`.

## Инварианты

Строка, которую принимает БД в `user_relations.relation_type` и `tag_relations.relation_type`, однозначно интерпретируется как один и тот же тип связи во всех одиночных, парных и ленточных запросах.

## Первопричина

Колонка `relation_type` (`String(16)`) наследует табличную collation `utf8mb4_0900_ai_ci`, из-за чего `CHECK` допускает неканонические варианты регистра и диакритики, тогда как `_get_relation_pair` сравнивает полученные строки в Python регистро- и диакритико-зависимо.

## Область изменений

- Модели `src/db/scheme/user_relation.py` и `src/db/scheme/tag_relation.py` (`collation="utf8mb4_0900_bin"` на `relation_type`).
- Читатели связей в `src/db/user.py` (`_get_relation_pair`, `get_user_relations`, `get_tag_relations`, `_get_user_list_field`) и `src/db/article_feed.py` (`apply_exclude_filters`).
- Unit-тесты в `src/db/tests/` (по образцу `src/db/tests/test_canonical_reaction_types.py`).
- Документация: `decisions/0021-unified-subscription-blacklist-tables.md` (описание бинарной collation, парного чтения и влияния на существующую схему/данные).

## Ограничения

Не менять глобальную collation `utf8mb4_0900_ai_ci` для `username`, `target_username` и `tag_name`. Сохранить составные первичные ключи, канонические значения `RelationType` (`'subscription'`, `'blacklist'`), контракт API и однократный `SELECT` для парных чтений из `0126`.

## Критерии приёмки

- [x] AC-01 (AUD-20261221-574fa5f-001). Таблицы `user_relations` и `tag_relations` отклоняют в MySQL неканонические значения `relation_type` (регистр, диакритика, хвостовые пробелы, пустая и неизвестная строка), сохраняя приём канонических `'subscription'` и `'blacklist'`.
- [x] AC-02 (AUD-20261221-574fa5f-001). Одиночные чтения (`get_sub_*`, `get_blacklist_*`), парные чтения (`get_user_relations`, `get_tag_relations`) и `article.feed_get` (`include_nonsub=True` и `include_nonsub=False`) интерпретируют `relation_type` одинаково, включая унаследованную схему `utf8mb4_0900_ai_ci` с неканонической строкой; влияние на существующую схему и данные описано в ADR `0021`.

## Проверочные сценарии

- AC-01. Прямой вставкой в MySQL проверить набор неканонических вариантов (`'SUBSCRIPTION'`, `'BLACKLIST'`, `'blácklist'`, `'blacklist '`, `''`, `'unknown'`) для обеих таблиц; после отказа убедиться, что `COUNT(*) == 0`. Проверить принятие канонических `'subscription'` и `'blacklist'`.
- AC-02. Проверить согласованность одиночных, парных чтений и `article.feed_get` (`include_nonsub=True` и `False`) на штатных данных и на изолированной унаследованной CI-схеме (`ALTER TABLE ... utf8mb4_0900_ai_ci` с восстановлением схемы в `finally`) при наличии `'BLACKLIST'`/`'SUBSCRIPTION'`.

## Перед закрытием

Выполнить `make verify` и полный `make test`.

## Итог

- **Ветка** — `issue-0147-canonical-relation-types`.
- **Что сделано** — на колонке `relation_type` в `src/db/scheme/user_relation.py` и `src/db/scheme/tag_relation.py` задана локальная бинарная `NO PAD` collation `utf8mb4_0900_bin` (без изменения `utf8mb4_0900_ai_ci` на `username`, `target_username` и `tag_name`); в `src/db/user.py::_get_relation_pair` классификация `relation_type` перенесена в SQL (`type_column == RelationType.SUBSCRIPTION.value`, `type_column == RelationType.BLACKLIST.value`) с сохранением однократного `SELECT` и единого MVCC-снимка; добавлен набор MySQL-тестов `src/db/tests/test_canonical_relation_types.py`; обновлён `decisions/0021-unified-subscription-blacklist-tables.md` (бинарная collation, парное чтение и влияние на существующую схему и данные).
- **Причины и решения** — ранее `relation_type` наследовала `utf8mb4_0900_ai_ci`, из-за чего MySQL `CHECK` пропускал `'SUBSCRIPTION'`, `'BLACKLIST'` и варианты с диакритикой, а `_get_relation_pair` сравнивала строки в Python через `==` в отличие от SQL-фильтров `_get_user_list_field` и `article_feed.apply_exclude_filters`. Локальная `utf8mb4_0900_bin` на `relation_type` закрывает сохранение неканонических значений на уровне БД без влияния на сравнение имён и тегов, а перенос классификации в SQL гарантирует согласованность всех читателей даже на унаследованной CI-схеме до её пересоздания или `ALTER TABLE`. При обновлении существующей БД на месте перед `ALTER TABLE` необходимо нормализовать возможные неканонические значения `relation_type` (зафиксировано в ADR `0021`).

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 | `src/db/tests/test_canonical_relation_types.py::test_relation_type_rejects_noncanonical_values_in_mysql` (12 вариантов регистра, диакритики, хвостовых пробелов, пустая и неизвестная строка отклоняются в обеих таблицах, `COUNT(*) == 0`), `test_relation_type_accepts_canonical_values_in_mysql` (`'subscription'` и `'blacklist'` принимаются) и `test_relation_columns_collation_preserves_ci_for_identifiers` (`information_schema.COLUMNS`: `utf8mb4_0900_bin` только на `relation_type`, `utf8mb4_0900_ai_ci` на `username`/`target_username`/`tag_name`) — PASSED в `make test` (750 unit + 155 e2e) | PASS |
| AC-02 | `src/db/tests/test_canonical_relation_types.py::test_canonical_relations_consistent_across_single_pair_and_feed_reads` и `test_legacy_ci_noncanonical_relation_row_consistent_across_readers` (совпадение `get_sub_*`, `get_blacklist_*`, `get_user_relations`, `get_tag_relations` и `article.feed_get` при `include_nonsub=True`/`False` на штатных данных и на унаследованной `utf8mb4_0900_ai_ci` схеме с `'SUBSCRIPTION'`/`'subscrïption'`/`'BLACKLIST'`/`'blácklist'`) + `src/tests/test_consistent_reads.py` — PASSED в `make test`; влияние на схему и данные описано в `decisions/0021-unified-subscription-blacklist-tables.md` | PASS |

**Проверенные аналогичные места** — `src/db/user.py::_get_user_list_field` (`get_sub_user`, `get_blacklist_user`, `get_sub_tag`, `get_blacklist_tag`), `_remove_user_relation`, `_remove_tag_relation` и `src/db/article_feed.py::apply_exclude_filters` уже выполняют сравнение `relation_type` на стороне SQL; `_set_user_relation` / `_set_tag_relation` пишут канонические `RelationType.value`; `src/db/article.py::feed_get` при `include_nonsub=False` делегирует в `get_user_relations` / `get_tag_relations`; `src/backend.py::get_user_data` делегирует в те же функции; среди всех таблиц `src/db/scheme/` единственные остальные строковые `CheckConstraint` — `article_reactions` и `comment_reactions`, где `utf8mb4_0900_bin` и SQL-классификация уже внедрены в `0133`.
