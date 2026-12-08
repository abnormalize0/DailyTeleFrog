---
id: 0083
title: Исправить фильтрацию, доступ гостя к include_nonsub и пагинацию GET /articles
areas: [api, db, articles, feeds, tests]
date: 2026-12-08
---

# 0083. Исправить фильтрацию, доступ гостя к `include_nonsub` и пагинацию `GET /articles`

## Задача
Устранить концептуальные дефекты эндпоинта `GET /articles`:
1. Расцепить фильтры диапазонов (`lower_date`/`upper_date`, `lower_rating`/`upper_rating`) и `sort_column`, чтобы можно было фильтровать статьи по периоду при сортировке по рейтингу (главная лента «Популярная за период» из `decisions/0014-feeds-rating-and-ignore-list.md`) и ни один переданный параметр не игнорировался молча.
2. Убрать тихое игнорирование `include_nonsub=false` для неавторизованных пользователей (сейчас гость молча получает всю общую ленту `200`).
3. Пересмотреть контракт и безопасность пагинации `GET /articles`: устранить хардкод скрытого `articles_per_page = 5` и вектор усиления нагрузки (до 10 произвольных разреженных больших `indexes` с огромным `OFFSET` в одном неавторизованном запросе).

## Что известно
- В `src/api/routes/articles.py` (`api_articles_get`) передача `bounds` жёстко привязана к `query.sort_column`: при `sort_column="rating"` параметры `upper_date`/`lower_date` просто не передаются в `backend.pages_get`, а при `sort_column="creation_date"` игнорируются `upper_rating`/`lower_rating`.
- В `src/db/article_feed.py::apply_sort_and_bounds` при `sort_column="rating"` подзапрос `rated_articles` вычисляет два коррелированных `COUNT(*)` для всех неудалённых статей в БД, хотя применение `lower_date`/`upper_date` до расчёта рейтинга позволяет отсечь окно дат через `ix_articles_is_deleted_creation_date_id`.
- В `src/db/article.py::pages_get` условие `if include_nonsub is False and username is not None:` пропускает фильтр подписок для гостя (`username is None`), что противоречит `decisions/0014` («Своя лента» — только для залогиненных) и запрету на тихие фолбэки.
- В `src/api/schemas/articles.py::ArticlesGetQuery` поле `indexes` принимает до 10 любых неотрицательных чисел без верхней границы; в `src/db/article.py::pages_get` разреженные индексы выполняются отдельными SQL-запросами `OFFSET/LIMIT`, а `config.articles_per_page = 5` не передаётся клиенту.
- Перед реализацией провести короткий grill по точному контракту: поведение `include_nonsub=false` без токена (`401` vs пустой результат), границы (`<`/`>` vs `<=`/`>=`) и целевой формат пагинации (лимит/курсор vs ограничение `indexes`) с фиксацией решения в `decisions/`.

## Готово, когда
- Решение по контракту фильтрации, доступу гостя к `include_nonsub=false` и пагинации зафиксировано в `decisions/` (с перечнем изменений для клиента).
- `lower_date`/`upper_date` применяются к `articles.creation_date` независимо от `sort_column` (и до вычисления рейтинга при `sort_column="rating"`), а `lower_rating`/`upper_rating` — независимо от `sort_column`.
- `GET /articles?include_nonsub=false` без токена больше не возвращает молча всю общую ленту.
- Пагинация защищена от усиления запросов через произвольные глубокие `OFFSET`, а размер страницы / признак наличия следующей страницы явно отражены в контракте.
- Обновлены схемы в `src/api/schemas/articles.py`, перегенерирован `server/openapi.json` (`make openapi`), добавлены unit- и e2e-тесты (включая негативные/граничные).
- `make verify` и полный `make test` проходят.
