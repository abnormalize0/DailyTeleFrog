---
id: 0164
title: Усилить мягкие ассерты в e2e-тестах чтения профиля, статей и фильтров ленты
areas: [api, tests]
date: 2026-12-21
priority: P2
audit: "2026-12-21-full-audit-v1"
findings: [AUD-20261221-0456784-013]
---

# 0164. Усилить мягкие ассерты в e2e-тестах чтения профиля, статей и фильтров ленты

## Цель

Заменить мягкие проверки (наличие части ключей, голый HTTP `200`, `any(err["pointer"] == ...)`) на точные проверки состава ключей, значений и полного списка `errors` в четырёх e2e-файлах в соответствии с `AGENTS.md` п. 6.

## Проблема

[Полный аудит 2026-12-21](../audits/2026-12-21-full-audit-v1.md) · P2 · `AUD-20261221-0456784-013`.

1. `tests/routes/test_users_me.py:33-53` (`test_users_me_get`): запрашивается 7 полей, но `blocked_tags` вообще не проверяется, а для остальных проверяется только `in answer.json()` без значений и без `set(data) == set(requested_data)` — утечка лишнего/приватного поля или пропажа `blocked_tags` пройдёт тест.
2. `tests/routes/test_articles_item.py:62` (`test_articles_item_get`): для гостя выполняется только `assert_ok(...)` (HTTP `200`) без проверки тела и `is_liked is False`/`is_disliked is False`.
3. `tests/routes/test_articles_data.py:75-82` (`test_articles_data_get`): для гостя проверяется только `field in data` без `set(data) == set(request_data)` и без `is_liked is False`/`is_disliked is False` (в отличие от `test_comments_data.py:66-71`).
4. `tests/routes/test_articles_feed.py:110-116, 203-224`: проверяется `any(err["pointer"] == ...)` без проверки точного списка `errors` (`pointer` + `detail`).

## Инварианты

E2e-тесты чтения ресурсов и валидации фильтров сверяют точное множество ключей ответа (исключая лишние/утекшие поля), ожидаемые значения (включая `is_liked is False`/`is_disliked is False` для гостя) и точный список `errors` (`pointer` + `detail`).

## Первопричина

Ранние e2e-тесты создавались как smoke-проверки на наличие ключей и не были подтянуты к стандарту `test_comments_data.py`/`test_comments_item.py`.

## Область изменений

- `tests/routes/test_users_me.py`.
- `tests/routes/test_articles_item.py`.
- `tests/routes/test_articles_data.py`.
- `tests/routes/test_articles_feed.py`.

## Ограничения

- Правка существующих e2e-тестов требует явного согласования `ALLOW_TEST_CHANGES_PATHS`.
- Код приложения не менять (если все ассерты подтверждают действующий контракт).

## Критерии приёмки

- [x] AC-01 (AUD-20261221-0456784-013). `test_users_me_get` проверяет `set(data) == set(requested_data)` (включая `blocked_tags`) и значения всех запрошенных полей; гостевые проверки в `test_articles_item_get` и `test_articles_data_get` проверяют точный набор ключей, ключевые поля статьи и `is_liked is False`, `is_disliked is False`.
- [x] AC-02 (AUD-20261221-0456784-013). В `test_articles_feed.py:110-116, 203-224` проверки `any(err["pointer"] == ...)` заменены на точное сравнение `errors` (`pointer` и `detail`, через `assert_error(..., errors=...)`).

## Проверочные сценарии

- AC-01. Проверить, что добавление лишнего ключа в ответ `GET /users/me` или возврат `is_liked=True` для гостя в `GET /articles/{id}`/`/data` роняет соответствующие тесты.
- AC-02. Проверить, что изменение `detail` или добавление лишней ошибки валидации в `GET /articles` роняет `test_articles_feed.py`; полный `make test` зелёный.

## Перед закрытием

Выполнить `make verify` (с согласованным `ALLOW_TEST_CHANGES_PATHS`) и полный `make test`.

## Итог

- **Ветка** — `issue-0164-strengthen-e2e-read-and-feed-assertions`.
- **Что сделано** — по явному согласованию `ALLOW_TEST_CHANGES_PATHS="tests/helpers.py,tests/routes/test_users_me.py,tests/routes/test_articles_item.py,tests/routes/test_articles_data.py,tests/routes/test_articles_feed.py"` усилены мягкие ассерты и расширен хелпер `assert_error`:
  - `tests/helpers.py` (`assert_error`): добавлен опциональный параметр `errors: Sequence[Mapping[str, str]] | None = None`, который при `error == "validation"` сверяет точный список `problem["errors"]` (`pointer` и `detail`, порядок и отсутствие лишних/пропущенных элементов), а для не-`validation` ошибок сразу бросает `ValueError`.
  - `tests/test_helpers_contract.py`: добавлены unit-тесты `test_assert_error_checks_exact_validation_errors` и `test_assert_error_rejects_errors_arg_for_non_validation_error`.
  - `tests/routes/test_users_me.py` (`test_users_me_get`): проверяется `set(data) == set(requested_data)` и точные значения всех 7 запрошенных полей, включая `blocked_tags == []`, `name_history == []`, `avatar == ""`, `nickname`, `email`, `type(creation_date) is int and > 0`, `type(rating) is int and == 0`.
  - `tests/routes/test_articles_item.py` (`test_articles_item_get`): добавлен лайк статьи от читателя (`like_article`), для авторизованного и гостевого запросов проверяются `Content-Type == "application/json"`, точный набор ключей верхнего уровня (`{"article"}`) и 13 ключей `article`, точный `author_preview`, все значения полей статьи и флаги реакций (`is_liked is True` у читателя и `is_liked is False`, `is_disliked is False` у гостя).
  - `tests/routes/test_articles_data.py` (`test_articles_data_get`): добавлен лайк статьи от второго пользователя (`viewer_token`), для авторизованного читателя и гостя проверяются `set(data) == set(request_data)` и значения всех 8 запрошенных полей (`likes == 1`, `dislikes == 0`, `rating == 1`, `comments_count == 0`, `creation_date`, `tags`, `is_liked is True/False`, `is_disliked is False`).
  - `tests/routes/test_articles_feed.py`: все 6 проверок `any(err["pointer"] == ...)` заменены на `assert_error(..., errors=[...])` с точными `pointer` и `detail` (`lower_date`/`lower_rating`, невалидный и чужой `cursor`, `limit` `0`/`-1`/`51`), а в первом цикле пагинации усилена проверка ключей ответа (`set(body) == {"articles", "next_cursor", "has_more"}`).
- **Причины и решения** — ранние e2e-тесты проверяли только статус `200`, частичное наличие ключей или вхождение `pointer` без `detail`, из-за чего не ловили утечку лишних полей, некорректный `is_liked` для гостя или порчу текста ошибок валидации. Добавление опционального `errors` в `assert_error` буквально реализует AC-02 без ломки существующих вызовов, а постановка лайка от другого пользователя в `test_articles_item_get` и `test_articles_data_get` делает проверку `is_liked=False` у гостя содержательной (исключает случай всегда-`False` для всех). Код приложения (`src/`) не менялся: действующий контракт полностью прошёл усиленные ассерты.

| Критерий | Доказательство (тест или команда и наблюдаемый результат) | Статус |
|---|---|---|
| AC-01 (`AUD-20261221-0456784-013`) | `tests/routes/test_users_me.py::test_users_me_get`, `tests/routes/test_articles_item.py::test_articles_item_get`, `tests/routes/test_articles_data.py::test_articles_data_get`. Мутационная проверка в одноразовом `server-test` (лишний ключ `'leaked'` в `GET /users/me`, `is_liked=True` для гостя в `GET /articles/{id}` и `GET /articles/{id}/data`): `FAILED` строго на `assert set(data) == set(requested_data)` и `assert guest_article["is_liked"] is False` / `assert guest_data["is_liked"] is False`. `ALLOW_TEST_CHANGES_PATHS="..." make verify` (`GUARD PASSED`, `87 passed`, `QUALITY GATE PASSED`), полный `make test` (`900 passed` unit + `159 passed` e2e = `1059 passed`), ревьюер — `APPROVE`. | PASS |
| AC-02 (`AUD-20261221-0456784-013`) | `tests/helpers.py::assert_error`, `tests/test_helpers_contract.py` (`test_assert_error_checks_exact_validation_errors`, `test_assert_error_rejects_errors_arg_for_non_validation_error`), `tests/routes/test_articles_feed.py`. Мутационная проверка в одноразовом `server-test` (подмена `detail` для `lower_date` и `cursor`): оба теста `test_articles_get_filters_decoupled_and_inclusive_bounds` и `test_articles_get_cursor_pagination_and_validation` упали на `tests/helpers.py:176: assert actual_errors == expected_errors`; лишняя ошибка валидации дополнительно проверена в `test_assert_error_checks_exact_validation_errors`. Полный `make test` зелёный (`900 + 159 = 1059 passed`), ревьюер — `APPROVE`. | PASS |

**Проверенные аналогичные места**
- `tests/routes/test_comments_data.py:66-71` и `tests/routes/test_comments_item.py:66-109` — эталонные тесты чтения ресурса и `/data`, уже сверяют точный состав ключей и `is_liked is False`/`is_disliked is False` для гостя.
- `tests/routes/test_articles_feed.py:202` — во втором цикле пагинации (`sort_column="rating"`, гость) нет `assert set(body) == {"articles", "next_cursor", "has_more"}` (зафиксировано в `issues/REJECT_LOG.md` как `MINOR` при `APPROVE`; оба цикла используют единый сериализатор `ArticlesFeedResponse`).
- Вне области `0164` и `ALLOW_TEST_CHANGES_PATHS` (не менялись): `tests/routes/test_articles.py:151` (`any(err["pointer"] == expected_pointer ...)` в `POST /articles`), `tests/routes/test_users_me.py:127, 136` (`assert_error(..., "validation", ...)` без `errors=`), а также проверки наличия отдельных ключей в `test_auth_login.py:37-38, 47-48`, `test_articles_comments.py:55`, `test_users.py:70`.
