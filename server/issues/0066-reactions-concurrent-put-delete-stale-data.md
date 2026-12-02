---
id: 0066
title: Исправить StaleDataError (500) при удалении противоположной реакции
areas: [db, tests]
date: 2026-12-02
---

# 0066. Исправить `StaleDataError` (500) при удалении противоположной реакции

## Проблема
В функциях `like`/`dislike` (`src/db/article.py` и `src/db/comment.py`) противоположная реакция удаляется паттерном `SELECT` + `session.delete(existing_*)`. Если в параллельном `DELETE` строка уже удалена до `session.flush()`, SQLAlchemy получает `rowcount == 0` и падает с `StaleDataError` (`500`).

## Что нужно сделать
1. Заменить `SELECT` + `session.delete(existing_*)` в `article.{like,dislike}` и `comment.{like,dislike}` на массовый `.delete()`.
2. Добавить/обновить простые unit- или e2e-тесты на переключение и удаление реакций (без требования `lock_user_reactions` в `remove_*` и без детерминированных тестов гонки).

## Готово, когда
- Удаление противоположной реакции в `article.{like,dislike}` и `comment.{like,dislike}` выполняется через массовый `.delete()`.
- `make verify` и `make test` проходят без ошибок.
