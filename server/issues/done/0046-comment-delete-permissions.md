---
id: 0046
title: Запретить удаление своего комментария и разрешить удаление автору статьи
areas: [api, db, comments, tests]
date: 2026-11-30
---

# 0046. Запретить удаление своего комментария и разрешить удаление автору статьи

## Задача
Привести права доступа в `DELETE /comments/{id}` в соответствие с `decisions/0016-comments-inline-and-author-bans.md`: запретить пользователю удалять собственный комментарий (если он не является автором статьи) и разрешить автору статьи удалять любые комментарии под своими статьями.

## Что известно
- По `decisions/0005-soft-delete.md` изначально в `src/db/comment.py::delete` и `src/api/routes/comments_item.py::api_comments_item_delete` удаление разрешалось только автору самого комментария.
- Решением `decisions/0016-comments-inline-and-author-bans.md` (и списком принятых рисков в `decisions/0019-accepted-risks-and-open-backlog.md`) удаление своего комментария намеренно запрещено. Удалять комментарии могут только автор статьи, модератор сообщества (если статья в сообществе) и админ.
- Сама механика мягкого удаления и обезличенная заглушка `deleted` из `0005-soft-delete.md` сохраняются.
- Сообщества и роли модераторов/админов будут добавлены позже (см. `issues/0003-communities.md`), поэтому на этом этапе проверяется право автора статьи.

## Готово, когда
- В `src/db/comment.py::delete` и `src/api/routes/comments_item.py::api_comments_item_delete` проверяется, что вызывающий является автором статьи, к которой относится комментарий (а не автором комментария).
- Повторный вызов `DELETE /comments/{id}` автором статьи остаётся идемпотентным (204).
- Обновлены unit- и e2e-тесты `DELETE /comments/{id}` (включая отказ `403` для автора комментария, который не является автором статьи, и успех `204` для автора статьи на чужой комментарий).
- В `decisions/0016-comments-inline-and-author-bans.md` отмечен соответствующий пункт в «Что осталось сделать».
- Описаны изменения для клиентской части (убрать кнопку удаления своего комментария, добавить удаление комментария для автора статьи).

## Итог
- **Ветка:** `issue-0046-comment-delete-permissions`
- **Что сделано:**
  - В `src/db/comment.py::delete` проверка прав переведена с `scheme.Comment.author_username` на `scheme.Article.author_username` (в том же `JOIN articles` одним запросом, с регистронезависимым сравнением); текст ошибки `403 Forbidden` обновлён на `"Only the article author can delete comments"`.
  - Обновлены докстринги в `src/db/comment.py::delete` и `src/api/routes/comments_item.py::api_comments_item_delete`.
  - Добавлены тесты `test_delete_allows_only_article_author` (`src/db/tests/test_comment.py`) и `test_comments_item_delete_only_article_author` (`tests/routes/test_comments_item.py`); обновлены существующие тесты `test_delete_errors_and_idempotency`, `test_comments_item_delete` и `test_pages_get_uses_constant_query_count_and_no_body` (`src/tests/test_query_efficiency.py`).
  - Отмечен выполненный пункт в `decisions/0016-comments-inline-and-author-bans.md`.
- **Причины и решения:**
  - По `decisions/0016-comments-inline-and-author-bans.md` самоудаление комментариев запрещено, чтобы не терять контекст обсуждений; удалять комментарии под статьёй может только автор статьи (идемпотентность `204` сохраняется за ним, остальные — включая автора комментария — получают `403` на активный и `404` на уже удалённый комментарий).
  - Сообщение `"Only the article author can delete comments"` выбрано вместо старого `"User cannot delete someone else's comment"`, чтобы не вводить в заблуждение автора комментария при попытке удалить свою реплику. При реализации сообществ (`issues/0003-communities.md`) проверку прав в `comment.delete` нужно будет расширить ролями модератора сообщества и админа.
