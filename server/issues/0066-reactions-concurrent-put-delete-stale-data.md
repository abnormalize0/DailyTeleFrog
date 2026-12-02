---
id: 0066
title: Исправить StaleDataError (500) при конкурентных PUT и DELETE реакций
areas: [db, tests]
date: 2026-12-02
---

# 0066. Исправить `StaleDataError` (500) при конкурентных `PUT` и `DELETE` реакций

## Проблема
При конкурентных `PUT` и `DELETE` реакций на статью или комментарий возникает необработанный HTTP `500` (`sqlalchemy.orm.exc.StaleDataError`):
- `src/db/article.py:423-536` (`like`, `dislike`, `remove_like`, `remove_dislike`);
- `src/db/comment.py:182-295` (`like`, `dislike`, `remove_like`, `remove_dislike`).

Функции `like`/`dislike` берут `lock_user_reactions`, но удаляют противоположную реакцию паттерном `SELECT` + `session.delete(existing_*)`. В то же время `remove_like`/`remove_dislike` не берут `lock_user_reactions` и выполняют прямой `DELETE`. Если `DELETE` удаляет строку между `SELECT` и `session.flush()` в параллельном `PUT`, SQLAlchemy получает `rowcount == 0` вместо `1` и падает с `StaleDataError`.

## Что нужно сделать
1. Заменить `SELECT` + `session.delete(existing_*)` в `article.{like,dislike}` и `comment.{like,dislike}` на массовый `.delete()`.
2. Синхронизировать `remove_like`/`remove_dislike` через `lock_user_reactions` (и при необходимости `session.flush()`), чтобы исключить гонку вставки/удаления противоположных реакций.
3. Написать детерминированные тесты гонки (`PUT like` против `DELETE dislike` для статей и комментариев), доказав Red-фазу до правки `src/`.

## Готово, когда
- При конкурентных `PUT` и `DELETE` реакций на статью и комментарий `StaleDataError` не возникает (`204 No Content`, состояние БД консистентно).
- Добавлены детерминированные тесты гонки для статей и комментариев.
- `make verify` и полный `make test` проходят без ошибок.
