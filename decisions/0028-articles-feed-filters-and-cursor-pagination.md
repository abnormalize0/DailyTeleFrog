---
id: 0028
title: Расцепление фильтров, доступ гостя к include_nonsub и cursor-пагинация GET /articles
status: superseded
implementation: done
scope: [backend, frontend]
areas: [api, db, articles, feeds]
files: [server/src/api/routes/articles.py, server/src/api/schemas/articles.py, server/src/api/validation.py, server/src/backend.py, server/src/db/article.py, server/src/db/article_feed.py, server/src/config.py, server/openapi.json]
date: 2026-12-09
updated: 2026-12-27
superseded_by: 0035
supersedes:
---

# 0028. Расцепление фильтров, доступ гостя к `include_nonsub` и cursor-пагинация `GET /articles`

## Правило для агента
В `GET /articles` всегда применяй `lower_date`/`upper_date` (к `articles.creation_date`, до вычисления рейтинга при `sort_column="rating"`) и `lower_rating`/`upper_rating` независимо от `sort_column` с включительными границами (`>=`/`<=`) и ошибкой `422` при `lower > upper`. При `include_nonsub=false` требуй валидный access-токен (`401 /errors/invalid-token` для гостя). Пагинацию ленты веди через дизъюнктивный keyset/cursor (`limit` 1..50, по умолчанию 20; `cursor`) с ответом `{articles, next_cursor, has_more}` без `OFFSET`, без словаря `pages` и без производной таблицы `rated_articles` при `sort_column="creation_date"`.

## Контекст
В исходном контракте `GET /articles` накопилось три концептуальных дефекта (задача `0083`):
1. Диапазоны `lower_date`/`upper_date` и `lower_rating`/`upper_rating` были жёстко привязаны к `sort_column` — при сортировке по рейтингу фильтр по периоду молча игнорировался, что не позволяло собрать главную ленту «Популярная за период» из [0014](0014-feeds-rating-and-ignore-list.md).
2. `include_nonsub=false` без заголовка `Authorization` молча пропускал фильтр подписок и возвращал гостю всю общую ленту `200`, противореча [0014](0014-feeds-rating-and-ignore-list.md) («Своя лента» только для залогиненных) и запрету на тихие фолбэки.
3. Пагинация через `indexes` (до 10 произвольных неотрицательных номеров страниц) со скрытым `config.articles_per_page = 5` создавала вектор усиления нагрузки (до 10 глубоких `OFFSET`-запросов за один неавторизованный запрос), не сообщала клиенту о наличии следующей страницы и приводила к дубликатам/пропускам при публикации новых статей.

## Решение
1. **Расцепление фильтров и включительные границы:**
   - `lower_date` и `upper_date` применяются к `articles.creation_date` при любом `sort_column` (`creation_date >= lower_date`, `creation_date <= upper_date`). При `sort_column="rating"` фильтр дат применяется **до** производной таблицы расчёта рейтинга (`rated_articles`), чтобы сузить выборку через индекс `ix_articles_is_deleted_creation_date_id`.
   - `lower_rating` и `upper_rating` применяются к рейтингу при любом `sort_column` (`rating >= lower_rating`, `rating <= upper_rating`). При `sort_column="rating"` рейтинг вычисляется один раз на отфильтрованную строку в производной таблице `rated_articles`, после чего применяются границы рейтинга и курсор. При `sort_column="creation_date"` производная таблица `rated_articles` не строится: если задан хотя бы один из `lower_rating`/`upper_rating`, границы применяются напрямую в `WHERE` через коррелированный скалярный подзапрос (`rating_expression()`: `BETWEEN` при обеих границах для сохранения одного подзапроса либо `>=`/`<=` при одной границе), что сохраняет обход по `ix_articles_is_deleted_creation_date_id` с позиции курсора без материализации и `Using filesort`.
   - Инвертированные диапазоны (`lower_date > upper_date` или `lower_rating > upper_rating`) отклоняются на уровне валидации query-схемы с `422 /errors/validation`.
2. **Доступ к `include_nonsub=false`:**
   - При `include_nonsub=false` эндпоинт `GET /articles` использует `require_auth`: запрос без валидного access-токена получает `401 /errors/invalid-token`.
   - На уровне `src/db/article.py` передача `include_nonsub=False` при `username=None` также запрещена (`ValueError`), чтобы исключить тихий фолбэк в обход API-слоя.
3. **Keyset / Cursor-пагинация:**
   - Параметр `indexes` и настройка `config.articles_per_page` удаляются.
   - В `ArticlesGetQuery` добавляются `limit: int = 20` (`1 <= limit <= 50`) и `cursor: str | None = None` (`max_length=256`).
   - `cursor` — opaque base64url-строка, кодирующая JSON `{"s": sort_column, "d": sort_direction, "v": sort_value, "id": article_id}`. Некорректный формат или несовпадение `s`/`d` с параметрами текущего запроса отклоняются с `422 /errors/validation` по `/cursor`.
   - SQL-запрос применяет keyset-условие в явной дизъюнктивной форме: `order_expr < v OR (order_expr = v AND id_expr < id)` (для `descending`) и `order_expr > v OR (order_expr = v AND id_expr > id)` (для `ascending`), затем сортирует по `order_expr` и вторичному ключу `id_expr` в том же направлении и читает `LIMIT limit + 1` строк для вычисления `has_more` и `next_cursor`. Явная дизъюнкция обязательна для MySQL 8.4: кортежное сравнение в паре с `is_deleted = FALSE` не сворачивается оптимизатором в range-скан (план остаётся `type=ref`, `key_len=1` с перебором пройденного префикса), тогда как дизъюнкция переводит план в `type=range` (`key_len=13`) по составному индексу `ix_articles_is_deleted_creation_date_id`.
   - Ответ `200 OK` (`ArticlesFeedResponse`): `{"articles": [...], "next_cursor": str | None, "has_more": bool}`. Если `has_more == False`, `next_cursor` равен `None`.

## Почему
- Keyset-пагинация убирает деградацию и DoS-усиление глубоких `OFFSET`, работает за `O(1)` по индексу `ix_articles_is_deleted_creation_date_id` для хронологических лент и гарантирует отсутствие дубликатов/пропусков при скролле.
- Включение `sort_column` и `sort_direction` внутрь курсора защищает от тихой выдачи некорректных данных при смене сортировки клиентом.
- Явная `401` при `include_nonsub=false` и `422` при `lower > upper` соответствуют контракту Problem Details ([0004](0004-rest-api.md)) и исключают тихие фолбэки.

## Варианты

### Вариант A: Keyset/cursor + включительные границы + 401 для гостя (выбран)
- Плюсы: нет деградации на глубоких страницах, стабильная лента без дублей, явный `has_more`, нет тихих фолбэков.
- Минусы: ломающее изменение контракта `GET /articles` (требует адаптации клиента); нельзя прыгнуть на произвольную страницу N; при динамическом изменении рейтинга статьи между запросами позиция относительно курсора может сдвинуться (принятый компромисс для `sort_column="rating"`).

### Вариант B: `limit` + `offset` с жёстким потолком
- Плюсы: проще реализация без кодирования курсора, возможен переход на страницу N.
- Минусы: сканирование `OFFSET` в MySQL, дубликаты/пропуски при появлении новых статей.
- Почему не выбран: не решает корневые проблемы `OFFSET` и нестабильности бесконечной ленты.

### Вариант C: Сохранить `indexes`/`pages` с жёсткими лимитами и добавить `page_size`/`has_more`
- Плюсы: меньше ломает существующий клиент.
- Минусы: сохраняет нестандартный словарь `pages` со строковыми ключами и все недостатки `OFFSET`.
- Почему не выбран: усложняет контракт без преимуществ для бесконечной ленты.

## Примеры
Запрос ленты «Популярная за 24 часа»:
```http
GET /articles?sort_column=rating&sort_direction=descending&lower_date=1733673600000&limit=20
```

Ответ `200 OK`:
```json
{
  "articles": [
    { "id": 42, "title": "...", "rating": 15, "..." : "..." }
  ],
  "next_cursor": "eyJzIjogInJhdGluZyIsICJkIjogImRlc2NlbmRpbmciLCAidiI6IDE1LCAiaWQiOiA0Mn0",
  "has_more": true
}
```

## Последствия
Изменения для клиентской части (`client/`):
- Убрать передачу `indexes` в `GET /articles`; вместо этого передавать опциональный `limit` (1..50, по умолчанию 20) и `cursor` из `next_cursor` предыдущего ответа.
- Читать список статей из `response.articles` (вместо `response.pages["0"]`), проверять наличие следующей порции по `response.has_more` и `response.next_cursor`.
- При смене фильтров/сортировки сбрасывать `cursor` на `null` (передача старого курсора с другим `sort_column`/`sort_direction` вернёт `422`).
- Учитывать, что `lower_date`/`upper_date` и `lower_rating`/`upper_rating` теперь включительные (`>=`/`<=`), работают независимо от `sort_column`, а `lower > upper` вернёт `422`.
- Запрос «Своей ленты» (`include_nonsub=false`) без авторизации теперь возвращает `401 /errors/invalid-token` — клиент должен обрабатывать его (редирект на вход / переключение ленты).

## Что осталось сделать
- [x] Обновить `server/src/api/schemas/articles.py`, `server/src/api/validation.py`, `server/src/api/routes/articles.py`.
- [x] Обновить `server/src/backend.py`, `server/src/db/article.py`, `server/src/db/article_feed.py`, `server/src/config.py`.
- [x] Перегенерировать `server/openapi.json` и обновить/добавить unit- и e2e-тесты.

## Условия пересмотра
- Если потребуется переход на произвольную страницу по номеру (классическая постраничная навигация вместо бесконечной ленты).
- Если на больших объёмах потребуется денормализованный/кэшированный рейтинг для `sort_column="rating"` без коррелированного подзапроса.
