---
id: 0035
title: Переименовать таблицу article_preview в article_previews
areas: [db, articles, tests]
date: 2026-11-23
---

# 0035. Переименовать таблицу article_preview в article_previews

## Проблема
Таблица `article_preview` в `src/db/scheme/article_preview.py` названа в единственном числе, тогда как все остальные таблицы исчисляемых сущностей в схеме БД названы во множественном числе (`articles`, `users`, `comments`, `article_likes` и т.д.).

## Как возникает и к чему приводит
- *Как возникает:* при создании `ArticlePreview` в `src/db/scheme/article_preview.py` было задано `__tablename__ = "article_preview"` вместо множественного числа.
- *Негативный эффект:*
  - нарушение единого соглашения об именовании таблиц исчисляемых сущностей (в отличие от собирательной/неисчисляемой `user_name_history`, которая естественно остаётся в единственном числе).

## Желаемое поведение
- Переименовать `__tablename__` в `src/db/scheme/article_preview.py` с `"article_preview"` на `"article_previews"` (пока в БД нет боевых данных и миграций, внешние ключи и тесты на имя `"article_preview"` не завязаны).
- Обновить упоминания имени таблицы `article_preview` в докстрингах и комментариях (`src/db/scheme/article_preview.py`, `src/api/routes/articles.py`).
- Попутно обновить устаревшие ссылки в комментариях `src/db/scheme/` (`user.py:56`, `article.py:36`, `comment.py:40`) с `api_info.TEXT_MAX_BYTES` и `api_info.ARTICLE_BODY_MAX_BYTES` на `src/api/schemas/base.py` (`TEXT_MAX_BYTES`, `ARTICLE_BODY_MAX_BYTES`), куда константы перенесены в рамках [0056](done/0056-contract-first-openapi.md).
- Собирательную/неисчисляемую таблицу `user_name_history` не переименовывать (исключение зафиксировано в `.agents/skills/dailytelefrog-db-schema/SKILL.md`).

## Готово, когда
- В `src/db/scheme/article_preview.py` указано `__tablename__ = "article_previews"`, докстринги и комментарии обновлены.
- Устаревшие ссылки на `api_info.TEXT_MAX_BYTES` и `api_info.ARTICLE_BODY_MAX_BYTES` в `src/db/scheme/{user,article,comment}.py` обновлены на `src/api/schemas/base.py`.
- Полный `make test` проходит.


## Итог: WontFix — косметическое переименование таблицы не даёт ценности на этапе MVP
