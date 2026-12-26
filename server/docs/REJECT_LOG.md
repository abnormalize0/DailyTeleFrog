# Журнал замечаний ревьюера

Сюда попадает каждая проблема, найденная субагентом-ревьюером скилла [`dailytelefrog-self-review`](../.agents/skills/dailytelefrog-self-review/SKILL.md), при любом вердикте: `BLOCKER`, `MAJOR`, `MINOR` и ложные срабатывания. Прогоны без замечаний и пропущенные ревью не записываются.

Журнал нужен для ручного разбора раз в 10–20 тикетов: пользователь ищет часто повторяющиеся области и решает, как ловить их на ранних этапах. Агент только дописывает строки в конец таблицы, не правит и не удаляет старые, не заводит по ним тикеты.

## Области

Значение колонки «Область» — строго одно из списка:

- `security` — авторизация, доступ, секреты, инъекции.
- `data-integrity` — потеря или порча данных, транзакции, `rollback`.
- `db-concurrency` — гонки, блокировки, дедлоки.
- `db-schema` — схема, индексы, ограничения.
- `error-handling` — `500`, тихие фолбэки, неверные коды ответа и `Status`.
- `validation` — валидация входных данных, лимиты.
- `api-contract` — несовместимые изменения API, рассинхрон схем и `openapi.json`.
- `tests` — слабые или отсутствующие негативные тесты, флаки, моки.
- `scope` — scope creep, обход `guard`.
- `docs` — рассинхрон документации, ADR и скиллов.
- `architecture` — границы слоёв, дублирование логики.
- `other` — всё, что не подходит выше.

## Колонки

- **Дата** — `YYYY-MM-DD` прогона ревью.
- **Задача** — номер тикета (`0081`); для разовой задачи без тикета — имя ветки.
- **Критичность** — `BLOCKER` / `MAJOR` / `MINOR`, как поставил ревьюер.
- **Область** — из списка выше.
- **Файл** — путь относительно `server/` без номера строки.
- **Суть** — одно предложение.
- **Исправлено** — `да` / `нет — <причина>` / `ложное — <почему>`.

## Записи

| Дата | Задача | Критичность | Область | Файл | Суть | Исправлено |
|---|---|---|---|---|---|---|
| 2026-12-06 | 0007 | MINOR | error-handling | src/api/decorators.py | При не-JSON Content-Type и Content-Length > MAX_CONTENT_LENGTH `_summarize_body()` не читает поток, из-за чего ручки с `parse_body` отдают 400 вместо 413, а на ручках без тела 413 из `func()` не логирует строку `Result: 413`. | да (закрыто в 0132) |
| 2026-12-07 | 0036 | MINOR | docs | decisions/0023-gunicorn-wsgi-server.md | В описании локальной отладки упоминалось `api.run_server()`, хотя функция удалена из `src/api/api.py`, а `start.py` напрямую вызывает `wsgi.create_app()` и `app.run(host="127.0.0.1", port=5000)`. | да |
| 2026-12-07 | 0024 | MAJOR | error-handling | src/db/article.py | При передаче большого значения в `indexes` (`offset = start_page * page_size > 2**64 - 1`, например `?indexes=99999999999999999999`) MySQL 8 отклонял `LIMIT offset, count` ошибкой 1064 (`ProgrammingError` -> 500) вместо возврата пустой страницы `[]`. | да |
| 2026-12-07 | 0074 | MAJOR | db-schema | src/db/tests/test_scheme.py | `test_explain_uses_composite_indexes` проверял `EXPLAIN` на рукописном SQL `WHERE is_deleted = FALSE`, тогда как реальные ORM-запросы `article.pages_get` и `user.get_rating` использовали `.is_(False)` (`IS false`), из-за чего MySQL 8 не фиксировал `is_deleted` в составном индексе и уходил в `Using filesort`. | да |
| 2026-12-08 | 0092 | MINOR | docs | decisions/0004-rest-api.md | В разделе «Правило для агента» (п. 1) осталась фраза «а `api.py` только собирает их и запускает сервер», хотя после перехода на Gunicorn (`0023`) `run_server()` удалена из `src/api/api.py`, а запуск вынесен в `src/api/wsgi.py` (`create_app`) и `start.py`. | да |
| 2026-12-08 | 0090 | MINOR | validation | src/api/schemas/base.py | Принудительное приведение `list[Enum]` выполняется в field-level `BeforeValidator`, из-за чего при невалидном элементе `loc` не содержит индекс и `_allowed_values_for_loc` возвращает `None`, отдавая `"invalid enum value"` вместо `"must be one of [...]"`. | да (закрыто в 0146) |
| 2026-12-08 | 0090 | MINOR | validation | src/api/schemas/base.py | Проверка NUL/суррогатов в `list` проверяет только элементы верхнего уровня (`isinstance(item, str)`), поэтому в потенциальных будущих полях `list[dict[str, JsonValue]]` или `list[list[str]]` без `StrictBodyModel` вложенные `\x00`/`\ud800` не отсекутся. | да (закрыто в 0146) |
| 2026-12-08 | 0090 | MINOR | validation | src/api/schemas/base.py | В `ConfigDict` у `_StrictInputModel` не задан `allow_inf_nan=False`, поэтому в потенциальном скалярном поле `float` значения `NaN`/`Infinity` пройдут валидацию. | да (закрыто в 0146) |
| 2026-12-08 | 0091 | MINOR | other | deployment/code_server.dockerfile | Каталог `/app` в stage `prod` создаётся от `root:root`, поэтому при старте Gunicorn 27 без `--no-control-socket` попытка создать `/app/.gunicorn/gunicorn.ctl` даёт нефатальное предупреждение `PermissionError` в stderr. | да (закрыто в 0097) |
| 2026-12-10 | 0088 | MINOR | docs | decisions/0029-comment-resource-get-contract.md | В секции «Что осталось сделать» пункты по реализации бэкенда, `openapi.json` и тестов остались с неотмеченными чекбоксами `- [ ]`, хотя уже выполнены в этом diff. | да |
| 2026-12-14 | 0098 | MINOR | docs | decisions/0002-db-write-pattern-and-indexes.md | Указано `article_feed.feed_get` вместо `article.feed_get` (также в `decisions/0008`, `src/db/article.py`, `src/db/scheme/article.py`, `src/db/scheme/article_tag.py` и `issues/0005-article-drafts.md`), хотя `feed_get` определена в `src/db/article.py`. | да |
| 2026-12-14 | 0098 | MINOR | docs | .agents/skills/dailytelefrog-new-api-method/SKILL.md | Среди примеров валидаторов из `src/api/schemas/base.py` указан несуществующий символ `NonBlankStr` вместо `make_not_blank_validator`. | да |
| 2026-12-14 | 0105 | MINOR | other | quality/audit_prep.py | При разборе `deployment/requirements*.txt` в `make audit-prep` не пропускаются директивы `-r ...` и не сканируется `requirements-base.txt`, из-за чего в `audit_snapshot.md` попадёт ложное срабатывание на `-r requirements-base.txt` / `-r requirements-test.txt`. | да (закрыто в 0134) |
| 2026-12-16 | 0126 | MINOR | tests | src/tests/test_consistent_reads.py | При проверке одиночного флага (`is_liked`, `is_disliked`) не проверялось наличие `reaction_type` в SQL, а также отсутствовали проверки однократного чтения персональных реакций при переключении для `comment.get`, `comment.from_article` и `article.previews_by_ids`. | да |
| 2026-12-16 | 0128 | MINOR | tests | src/db/tests/test_article_feed.py | Проверка `int(key_len) > 1` на уникальных `creation_date` (и в `test_scheme.py`) не ловит регрессию с потерей вторичного ключа `id` (`key_len=9` вместо `13`), поскольку на уникальных датах чтение всё равно укладывается в `<= 21` строку. | да (закрыто в 0146) |
| 2026-12-16 | 0128 | MINOR | tests | src/db/tests/test_article_feed.py | В `EXPLAIN ANALYZE` с `lower_rating=0` таблица `article_reactions` пуста и не проверяется `loops` подзапроса; в плане не проверяется `sort_direction="ascending"`, а одиночный `upper_rating` не вызывается в тесте. | да (закрыто в 0146) |
| 2026-12-21 | 0138 | MINOR | tests | src/api/tests/test_engine_init.py | Отсутствует отдельный тест-кейс падения `shared.init_db(url)` внутри `isolated_shared_engine(url)` (например, на невалидном URL) при уже существующем `initial_engine`, хотя `try` охватывает `init_db` и восстанавливает `saved_engine`. | нет — MINOR при APPROVE, `init_db(url)` уже внутри `try`/`finally` и кейс невалидного URL покрыт `test_init_db_rejects_invalid_url` |
| 2026-12-21 | 0138 | MINOR | tests | src/api/tests/test_engine_init.py | `test_health_and_serialization_preserve_shared_engine_in_both_orders` не отслеживает `engine_disposed` у временных Engine, создаваемых внутри `test_api_health` и `test_article_serialization`, хотя оба файла напрямую делегируют проверенному `isolated_shared_engine`. | нет — MINOR при APPROVE, оба файла используют `isolated_shared_engine`, чей `dispose()` проверен в `test_isolated_shared_engine_*` |
| 2026-12-21 | 0139 | MINOR | tests | src/api/tests/test_wsgi.py | В тесте с разрешённым CORS `client.options("/users")` не передавал `Origin` и `Access-Control-Request-Method` и проверял только статус `200`, а в тесте с пустым CORS не передавался `Access-Control-Request-Method`, что ослабляло проверку preflight CORS после повторного `create_app`. | да |
| 2026-12-21 | 0139 | MINOR | tests | src/api/tests/test_wsgi.py | `_isolated_wsgi_state()` восстанавливал CORS через `shared.configure_cors(os.getenv("CORS_ORIGINS"))` вместо прямого сохранения `shared._cors_after_request` и `shared.cors`, что могло не восстановить исходный хук при расхождении с env. | да |
| 2026-12-21 | 0141 | MINOR | tests | tests/helpers.py | `_assert_field_accepted` молча возвращался при любом статусе `!= 422` (включая `500`/`400`) и читал `errors` без проверки формата `422`-ответа. | да |
| 2026-12-21 | 0141 | MINOR | tests | tests/test_helpers_contract.py | Отсутствовала прямая проверка перечня сценариев (оба края, индекс `/1`, внутренний пробел и пустой список для обычных полей), которые формирует хелпер `tests/helpers.py`. | да |
| 2026-12-21 | 0143 | MINOR | tests | deployment/scoped_env.py | Отсутствуют автоматизированные unit-тесты для `scoped_env.py` в репозитории, и каталог `deployment/` не входит в пути `quality/quality_gate.py`. | да (закрыто в 0146) |
| 2026-12-23 | 0170 | MINOR | docs | decisions/0033-spec-driven-workflow.md | Ссылка `[server/changes/ROADMAP.md](../server/changes/ROADMAP.md)` формально противоречила буквальной формулировке запрета файловых ссылок на `changes/` в строках 21 и 57, где постоянный индекс `ROADMAP.md` не был выведен исключением. | да |
| 2026-12-21 | 0143 | MINOR | tests | src/tests/test_db_guard.py | `test_create_guarded_test_engine_loads_prod_url_from_dotenv` не проверяет явно, что `MVP_DB_URL_PRODUCTION` из `.env` не утекает в `os.environ`. | да (закрыто в 0146) |
| 2026-12-21 | 0143 | MINOR | docs | Makefile | При обновлении с версии до 0143 существующий контейнер `db` не пересоздаётся командой `make run` и сохраняет старое окружение до `make stop && make run`, что стоит отметить в документации. | да (закрыто в 0146) |
| 2026-12-21 | 0143 | MINOR | docs | tests/helpers.py | Остался устаревший комментарий про `--env-file .env` (аналогично `.dockerignore` и `override=False` в `src/tests/test_db_guard.py`). | да (закрыто в 0146) |
| 2026-12-21 | 0144 | MINOR | data-integrity | Makefile | При одновременном сбое второго `mv "$$staging_dir/logs" "$$logs_dir"` и откатного `mv "$$staging_dir/old" "$$logs_dir"` безусловный `rm -rf "$$staging_dir"` удалит `old`, а сообщение в stderr всё равно укажет `previous logs preserved`. | нет — MINOR при APPROVE, сценарий требует двойного сбоя `rename` на одной ФС между двумя `mv` |
| 2026-12-21 | 0146 | MINOR | tests | src/db/tests/test_article_feed.py | Проверка `_extract_reactions_subquery_loops(analyze_text) <= 21` задаёт только верхнюю границу `loops` без явной нижней (`1 <= loops <= 21` или `== 21`), хотя `(never executed)` уже отсекается регулярным выражением по `actual time=...loops=(\d+)`. | нет — MINOR при APPROVE, regex уже гарантирует выполнение (`actual time` отсутствует при `never executed`) и `loops >= 1` |
| 2026-12-22 | 0149 | MINOR | validation | src/api/text_rules.py | `validate_raw_json_object_bytes` пропускает переполняющие float-литералы вроде `{"a": 1e500}` / `{"a": -1e309}`, которые синтаксически валидны по RFC 8259 (отсекаются на `POST /articles` через `contains_non_finite_float`), но в JS/Python вычисляются в `Infinity`. | нет — MINOR при APPROVE, `1e500` валиден по RFC 8259 (`JSON.parse` не падает), а запись через `POST /articles` уже блокирует non-finite float |
| 2026-12-22 | 0149 | MINOR | tests | src/api/tests/test_article_read_serialization.py | В `test_get_articles_feed_avoids_reserialization_and_meets_50x60kb_budget` перед замером не сбрасывается кэш UTF-8 у строк `preview_content` после прогрева, а полное равенство `preview_content` проверяется для 3 из 50 статей. | нет — MINOR при APPROVE, независимый замер на свежих строках без кэша UTF-8 дал 17.3 мс ≤ 100 мс |
| 2026-12-22 | 0149 | MINOR | tests | src/api/tests/test_article_read_serialization.py | `_profile_json_calls` проверяет отсутствие `json.loads`/`json.dumps`, но не трассирует напрямую вызовы `JsonValue`; регрессия через `model_validate_json` ловится бюджетами времени и памяти. | нет — MINOR при APPROVE, регрессия через `model_validate_json` надёжно ловится бюджетами `150 мс`/`3× RAM`/`100 мс` |
| 2026-12-22 | 0169 | MAJOR | validation | src/api/schemas/articles.py | `ArticleBlock._validate_content_by_type` использовал Python `re.Pattern.match` с якорем `$`, который пропускал завершающий `\n` в блоках `heading`, `image` и `video` (в отличие от Rust `regex` в `Field(pattern=...)`). | да |
| 2026-12-22 | 0169 | MINOR | docs | decisions/0007-input-rules.md | В `decisions/0007-input-rules.md`, `decisions/0030-redact-error-response-logs.md` и комментариях `tests/routes/test_logging.py` остались устаревшие упоминания `20 МиБ`/`20 MB` вместо `2 МиБ` (а в защищённом `.agents/skills/dailytelefrog-new-api-method/SKILL.md` — `TEXT_MAX_BYTES`/`ARTICLE_BODY_MAX_BYTES`). | да (кроме защищённого `.agents/skills/dailytelefrog-new-api-method/SKILL.md`, который не правится без отдельного согласования) |
| 2026-12-22 | 0150 | MINOR | tests | src/db/tests/test_article_feed.py | `_extract_index_actual_rows` извлекает только `rows=(\d+)` без проверки `loops=1` (или умножения `rows * loops`), что могло бы пропустить кратное чтение при гипотетической смене плана на повторный index lookup. | нет — MINOR при APPROVE, для одиночного `include_authors=["author_0"]` по PK `users.username` гарантирован `loops=1` |
| 2026-12-23 | 0164 | MINOR | tests | tests/routes/test_articles_feed.py | Во втором цикле пагинации (`sort_column="rating"`, гость) не добавлена проверка `assert set(body) == {"articles", "next_cursor", "has_more"}`, аналогичная первому циклу. | нет — MINOR при APPROVE, вне обязательных AC-01/AC-02 и оба цикла используют единый сериализатор `ArticlesFeedResponse` |
| 2026-12-26 | 0178 | MINOR | error-handling | quality/spec_guard.py | В `_is_full_change_dir_removal` при `staged_deleted=False` сбой `git diff --name-status --cached HEAD` (`returncode != 0`) не поднимал `RuntimeError`, а молча возвращал `True`. | да |
| 2026-12-26 | 0178 | MINOR | scope | quality/spec_guard.py | При явно заданном `ALLOW_PROTECTED_PATHS` для `approved.sha256` функция `verify_approved_dir` проверяла только working-tree файл и не валидировала staged-версию `:changes/<slug>/approved.sha256` в индексе. | да |
| 2026-12-26 | 0178 | MINOR | validation | quality/spec_guard.py | `FRONTMATTER_KEY_RE` требовал минимум один непробельный символ после `:`, из-за чего пустое `spec_required:` в `proposal.md` молча трактовалось как `False` вместо `ValueError`. | да |
| 2026-12-26 | 0178 | MINOR | error-handling | quality/review_gate.py | `_change_has_ac_or_req` проглатывал `(OSError, UnicodeDecodeError)` и возвращал `False`, из-за чего при `--allow-empty-acceptance` нечитаемый `proposal.md`/`spec.md` не блокировал пустой `acceptance`. | да |
| 2026-12-26 | 0178 | MINOR | other | quality/spec_guard.py | При `ref is None` (репозиторий без первого коммита `HEAD`) `compute_diff_fingerprint` хешировал только `git diff --cached` и пропускал working-tree правки staged-файлов. | да |
| 2026-12-26 | 0178 | MINOR | tests | quality/tests/test_quality_scripts.py | В `test_review_gate_diff_review_five_scenarios_and_staged_non_ascii` комментарий к сценарию `(e)` заявлял проверку отсутствующих полей, но проверялись только `"{broken"` и `acceptance: []`. | да |
| 2026-12-26 | 0179 | MINOR | docs | .agents/skills/dailytelefrog-self-review/SKILL.md | Вложенный фенс-блок `json` (три бэктика) внутри внешнего `text` (три бэктика) ломал Markdown-разметку шаблона промпта и поглощал «Шаг 3» (нужен внешний забор из четырёх бэктиков). | да |
| 2026-12-26 | 0179 | MINOR | docs | .agents/skills/plan-change/SKILL.md | Вложенный фенс-блок `json` (три бэктика) внутри внешнего `text` (три бэктика) ломал Markdown-разметку шаблона промпта `Spec Reviewer` и поглощал п. 4 (нужен внешний забор из четырёх бэктиков). | да |
| 2026-12-26 | 0179 | MINOR | docs | .agents/skills/run-change/SKILL.md | Команда `git checkout -b change-<slug>` не указывала явную базу `main`, из-за чего при запуске с другой ветки ветка создавалась бы от текущего `HEAD`. | да |
