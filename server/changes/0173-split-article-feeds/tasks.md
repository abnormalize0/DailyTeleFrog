# Tasks: 0173. Разделить получение ленты статей на три отдельных метода для конкретных лент

Рабочий чеклист реализации. Обновляется по ходу выполнения; после закрытия задачи удаляется вместе с папкой `server/changes/0173-split-article-feeds/`.

## Подготовка и согласование

- [ ] Создана ветка `change-0173-split-article-feeds` от `main`.
- [x] Проведён grill, закрыты все продуктовые и контрактные развилки, подготовлены `proposal.md`, `spec.md`, `design.md`.
- [x] Пройдён read-only `Spec Reviewer` + `make check-review`.
- [ ] Пользователем утверждён `spec.md` и зафиксирован хеш `approved.sha256` (`make approve-spec CHANGE=0173-split-article-feeds`).

## Реализация и тесты

- [ ] **Red-фаза TDD**: добавить падающие unit-/e2e-тесты на новые маршруты, `period` с фиксацией окна в курсоре, кросс-ленточную защиту курсора и `405` для удалённого `GET /articles` (с привязкой к `REQ-ART-005`, `007`, `011`, `012`, `013`), зафиксировать компактную выжимку падения.
- [ ] Обновить `src/db/article_feed.py` и `src/db/article.py`: три вида ленты (`popular`/`new`/`personal`), фиксированное `DESC` (удалить мёртвую ветку `ascending`), `PopularPeriod` (`day`/`week`/`month`/`year`/`all`), новый формат `FeedCursor` с фиксацией `window_start`, проверка кросс-ленточного/кросс-периодного курсора.
- [ ] Обновить `src/backend.py`: адаптировать `feed_get` под новую сигнатуру и пакетную загрузку превью.
- [ ] Обновить `src/api/schemas/articles.py` и `src/api/schemas/__init__.py`: заменить `ArticlesGetQuery` на общую базу + `ArticlesPopularGetQuery`, `ArticlesNewGetQuery`, `ArticlesPersonalGetQuery`.
- [ ] Обновить `src/api/routes/articles.py` (удалить `GET /articles`, оставить `POST /articles` и переиспользуемый сборщик ответа ленты), добавить `src/api/routes/articles_popular.py`, `src/api/routes/articles_new.py`, `src/api/routes/articles_personal.py` и подключить их в `src/api/routes/__init__.py`.
- [ ] Добавить новые e2e-тесты `tests/routes/test_articles_popular.py`, `tests/routes/test_articles_new.py`, `tests/routes/test_articles_personal.py` (позитивные, негативные и граничные сценарии по всем AC).
- [ ] Обновить существующие unit- и e2e-тесты строго из согласованного списка `ALLOW_TEST_CHANGES_PATHS` в `design.md`.
- [ ] Обновить `server/openapi.json` (`make openapi`) и проверить `grep` по старым символам (`ArticlesGetQuery`, `articles_get`, `SortColumn`, `SortDirection`, `GET /articles`) в комментариях/доках в пределах разрешённых путей.

## Проверки и закрытие

- [ ] Прогнать форматирование `black`, `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test` (unit + e2e).
- [ ] Пройти независимое ревью (`dailytelefrog-self-review` + `make check-review`); замечания (если будут) записать в `docs/REJECT_LOG.md`.
- [ ] Подтвердить все обязательные AC (`AC-01`..`AC-06`) и проверить аналогичные места.
- [ ] Перенести дельту в `server/specs/articles.md` (плюс ссылки в `server/specs/users.md` и `server/specs/README.md`) и синхронизировать ADR (`decisions/0035-split-article-feeds.md`, `0028`, `0014`, `0004`, `0007`).
- [ ] Удалить папку `server/changes/0173-split-article-feeds/` и строку из `server/changes/ROADMAP.md`, выполнить короткий финальный `make verify`, вывести таблицу доказательств AC и проверенные аналоги в чате и предложить короткое однострочное сообщение коммита `#173 <короткая фраза>`.
