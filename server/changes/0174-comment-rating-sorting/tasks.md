# Tasks: 0174. Сортировка комментариев по рейтингу и новизне в `GET /articles/{id}`

Рабочий чеклист реализации. Обновляется по ходу выполнения; после закрытия задачи удаляется вместе с папкой `server/changes/0174-comment-rating-sorting/`.

## Подготовка и согласование

- [ ] Создана ветка `change-0174-comment-rating-sorting` от `main`.
- [x] Проведён `grill`, закрыты открытые вопросы, подготовлены `proposal.md`, `spec.md`, `design.md`.
- [x] Пройдён независимый `Spec Reviewer` + `make check-review` (`APPROVE`).
- [ ] Утверждён `spec.md` пользователем и закоммичен `approved.sha256` (`make approve-spec CHANGE=0174-comment-rating-sorting`).

## Реализация и тесты

- [ ] **Red-фаза TDD:** добавить падающие тесты (с привязкой к `REQ-CMT-004`, `REQ-ART-003`, `AC-01..AC-04`) на сортировку по рейтингу/новизне, удалённую заглушку с эффективным рейтингом `0`, статью только с заглушками в `newest` и валидацию `comments_sort`; зафиксировать компактную выжимку падения.
- [ ] Слой `db` (`src/db/comment.py`):
  - поддержать режимы сортировки `"rating"` (по умолчанию) и `"newest"` в `answers` и `from_article`;
  - сортировать уровни итеративно без рекурсии, опираясь на метаданные исходных строк (`creation_date`, `id`, эффективный рейтинг `0` для удалённой заглушки, не читая `creation_date` из словаря заглушки);
  - учесть режим сортировки в раннем возврате при отсутствии активных комментариев (`not active_author_usernames`), не добавляя SQL-запросы к `users`/`comment_reactions`.
- [ ] Слой `backend` (`src/backend.py`): пробросить `comments_sort` (по умолчанию `"rating"`) из `get_article` в `comment.from_article`.
- [ ] Слой `api` (`src/api/schemas/articles.py`, `src/api/schemas/__init__.py`, `src/api/routes/articles_item.py`):
  - добавить `CommentSort` / `ArticlesItemGetQuery` (`comments_sort: CommentSort = "rating"`), зарегистрировать `query_model` в `RouteContract` для `articles_item_get`;
  - перевести `api_articles_item_get` с `require_no_params()` на `parse_query(ArticlesItemGetQuery)` и обновить докстринг маршрута.
- [ ] Обновить `server/openapi.json` (`make openapi`).
- [ ] Дополнить unit- и e2e-тесты в `src/db/tests/test_comment.py` и `tests/routes/test_articles_item.py` (включая согласованное обновление существующих тестов порядка из `design.md` §7 через `ALLOW_TEST_CHANGES_PATHS`):
  - сортировка `rating` (дефолт и явный параметр) и `newest` на корнях и многоуровневых `answers`;
  - отрицательный рейтинг, ничьи по рейтингу и дате (`creation_date DESC, id DESC`);
  - удалённая заглушка со старыми реакциями и дочерними ответами (рейтинг `0` в `rating`, позиция по `creation_date DESC, id DESC` в `newest`);
  - статья только из удалённых заглушек в `newest` без запросов к `users`/`comment_reactions`;
  - глубокая ветка без `RecursionError` в обоих режимах и константное число SQL-запросов без `filesort`;
  - негативные сценарии валидации `comments_sort` (`422` до `401`/`404`), `401` при невалидном токене, гость vs авторизованный.

## Проверки и закрытие

- [ ] Форматирование `black`, `make verify` (с `ALLOW_TEST_CHANGES_PATHS="src/db/tests/test_comment.py tests/routes/test_articles_item.py"`) и полный `make test` зелёные.
- [ ] Пройдено независимое ревью (`dailytelefrog-self-review` + `make check-review`); замечания (если есть) записаны в `docs/REJECT_LOG.md`.
- [ ] Подтверждены все обязательные AC и проверены аналогичные места.
- [ ] Изменения поведения перенесены в `server/specs/comments.md` (`REQ-CMT-004`, а также убрать фразу «и сортировка дерева комментариев по рейтингу/новизне корня (`0016`)» из раздела «Роли доступа» в `server/specs/comments.md:21`) и `server/specs/articles.md` (`REQ-ART-003`), обновлены `decisions/0016-comments-inline-and-author-bans.md` и `decisions/0019-accepted-risks-and-open-backlog.md`.
- [ ] Папка `server/changes/0174-comment-rating-sorting/` удалена, строка убрана из `server/changes/ROADMAP.md`, выполнен короткий финальный `make verify`, таблица доказательств AC выведена в чате, предложено сообщение коммита.
