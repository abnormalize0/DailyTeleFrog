# AGENTS.md

Постоянные инструкции для агента при работе с кодом `server/`. Архитектурные инварианты вынесены в [ARCH_INVARIANTS.md](ARCH_INVARIANTS.md).

## Обязательный цикл разработки

Стандарт постановки, выбора следующей задачи и доказательств — [changes/README.md](changes/README.md). Для запроса «следующая задача» используй порядок [ROADMAP](changes/ROADMAP.md). Текущее поведение бэкенда фиксируется в [specs/README.md](specs/README.md) (процесс — в [decisions/0033-spec-driven-workflow.md](decisions/0033-spec-driven-workflow.md)). Сквозной цикл разбит на два slash-скилла Antigravity: планирование — [`/plan-change`](.agents/skills/plan-change/SKILL.md), исполнение и закрытие — [`/run-change`](.agents/skills/run-change/SKILL.md).

1. **Отдельная ветка на каждую задачу:**
   - Перед началом работы над задачей из `changes/` создавай от `main` ветку `change-<номер>-<короткое-имя>` (по имени папки в `changes/`), если она ещё не создана. Коммиты, PR и мержи делает пользователь.
2. **Планирование, открытые вопросы и `grill` (`/plan-change`):**
   - Единый источник правил планирования — [plan-change](.agents/skills/plan-change/SKILL.md): триаж `spec_required`, закрытие открытых вопросов до начала работы (без предположений), подача развилок (сначала рекомендуемый вариант + цена альтернатив) и `grill`.
   - Планировщик меняет только `changes/<slug>/` (и `ROADMAP.md` при создании задачи) и не трогает `app/`/`tests/`.
3. **Спецификация, `Spec Reviewer` и Human Gate (при `spec_required: true`):**
   - После `grill` подготовь дельту `spec.md` (и при необходимости `design.md` / `tasks.md`) и прогони независимого read-only `Spec Reviewer` (`TypeName: "research"`, `Model: "pro"`) с валидацией JSON-вердикта через `make check-review` (`quality/review_gate.py`; 1 прогон при `APPROVE`, максимум 1 перепроверка при `REJECT`, итого ≤ 2 прогона).
   - Только после `APPROVE` передай спеку пользователю на Human Gate: **только пользователь** запускает `make approve-spec CHANGE=<slug>` и коммитит `approved.sha256`. Если в ходе реализации найден дефект утверждённой спеки — остановись и эскалируй пользователю (возврат к `/plan-change`), не обходи `approved.sha256`. Для задач с `spec_required: false` и мелких однозначных правок документации/форматирования/точечного рефакторинга `spec.md` и Human Gate не требуются.
4. **TDD с доказательством Red-фазы (для багов и нетривиальной бизнес-логики):**
   - При исправлении багов и реализации нетривиальной бизнес-логики до изменения кода в `app/` напиши тест, убедись, что он падает на ожидаемом `assert` / статусе ответа (не `SyntaxError`/`ImportError`), сохрани компактную выжимку (имя теста + 3–10 финальных строк падения, без полного трейсбека) и только потом правь `app/`.
   - Для простых CRUD-ручек, конфигов, инфраструктуры и документации достаточно написать/обновить тесты и убедиться, что всё зелёное.
5. **Пять категорий тестов и запрет на тихую правку защищённых групп 1–4 и конфигов (см. [decisions/0036](decisions/0036-test-categories-and-approved-tests.md)):**
   - Тесты разделены на 5 категорий: **1) `spec`** (`tests/spec/{routes,contracts}/`), **2) `security`** (`tests/security/{e2e,db}/`), **3) `infra`** (`tests/infra/{perf,ops}/`), **4) `quality`** (`tests/quality/`, `quality/tests/`) и **5) `internal`** (`app/**/tests/`).
   - Для **защищённых групп 1–4** разрешено дописывание новых тестов (новый файл или только `+`-строки), но категорически запрещено изменять/удалять существующие строки, удалять, переименовывать или перемещать файлы без закоммиченного пользователем файла одобрения `changes/<slug>/approved_tests.json` (команда `make approve-test-change CHANGE=<slug> FILE=<path> REASON="<причина>"`). Env-флаг `ALLOW_TEST_CHANGES_PATHS` удалён.
   - Для **группы 5 (`internal`, `app/**/tests/`)** редактирование, рефакторинг и удаление разрешены свободно без одобрения. Запреты на `skip`/`xfail`, моки внутренних слоёв и директивы подавления (`# noqa`, `# type: ignore`) действуют для **всех 5 групп**.
   - Правка конфигов, правил и тестовых харнессов (`pyproject.toml`, `quality/*.py`, `Makefile`, `deployment/requirements-dev.txt`, `AGENTS.md`, `ARCH_INVARIANTS.md`, `.agents/**`, `.gitignore`, `**/conftest.py`, `tests/helpers.py`, `app/tests/db_guard.py`) запрещена без закоммиченного пользователем файла одобрения `changes/<slug>/approved_protected.json` (команда `make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="<причина>"`). Env-флаг `ALLOW_PROTECTED_PATHS` и CLI-флаг `--allow-protected-path` удалены.
   - `quality/guard.py` защищает `changes/*/approved.sha256`, `changes/*/approved_tests.json` и `changes/*/approved_protected.json` строго относительно `HEAD` (working tree + индекс): любые незакоммиченные изменения (`?`/`A`/`M`/`D`) блокируются, кроме полного удаления папки `changes/<slug>/` при закрытии задачи; правка перечисленных в `approved.sha256` файлов (`proposal.md`, `spec.md`, опционально `design.md`) также блокируется. Команды `make approve-spec`, `make approve-test-change`, `make approve-protected` и их коммиты выполняет **только пользователь**.
6. **Запрет на «театр моков», мягкие ассерты и обязательные негативные сценарии:**
   - Запрещены моки внутренних модулей (`app/db/`, `app/backend.py`, SQLAlchemy, Flask); моки допустимы только для внешних сторонних API с маркером `# external-api-mock: <причина>`.
   - В каждой кодовой задаче обязателен минимум один негативный/граничный тест.
   - **Запрет «мягких» ассертов:** проверяй точное целевое поведение (конкретный HTTP-статус, заголовки, структуру тела, `key_len`/план SQL, реальный ORM-запрос, отсутствие побочных эффектов в `os.environ`/БД), а не слабые прокси (`!= 422`, `> 1`, статус `200` без проверяемых заголовков, пустую таблицу в `EXPLAIN ANALYZE`). Перед финализацией теста убедись, что он гарантированно упадёт при целевой поломке.
7. **Защита от деградации и scope creep:**
   - Запрещены тихие фолбэки (`None`/`False` вместо `Status.error`), подавление проверок (`# type: ignore`, `# noqa`, `typing.Any` без обоснования) и дублирование логики `app/`.
   - **Без авто-генерации техдолга:** не создавай самовольно папки в `changes/` и не правь `changes/ROADMAP.md` для «замеченного по пути». Если замечен реальный критичный баг — кратко упомяни его в финальном отчёте (1–2 строки), решение о заведении задачи принимает пользователь.
8. **Синхронизация `specs/` и документации как часть Definition of Done:**
   - При изменении контракта API обновляй `app/api/schemas/`, `app/api/registry.py` и `openapi.json` (`make openapi`). При изменении поведения бэкенда переноси дельту в целевой `specs/{domain}.md` (или применяй Direct Patch при `spec_required: false`, см. [specs/README.md](specs/README.md)). Обновляй только напрямую затронутые документы/ADR (не проводи ревизию всех ADR в каждой задаче).
   - При удалении/переименовании символов, флагов или смене механизма выполни `grep` по старому имени/механизму в `decisions/`, `specs/`, `.agents/skills/`, `docs/`, `Makefile` и комментариях в `app/`/`tests/` (в пределах разрешённых путей) и отметь выполненные чекбоксы `- [ ]` в напрямую затронутых ADR.
9. **Детерминированный Quality Gate и независимое ревью:**
   - Для задачи с критериями AC сопоставь каждый с тестом или иной воспроизводимой проверкой, включая аналогичные пути. Передай ревьюеру исходные критерии и согласованные уточнения без выводов исполнителя.
   - Заверши все правки в `server/` (включая отметки в `tasks.md`), прогони `black`, `make verify` и полный `make test` (unit + e2e).
   - После их прохождения выполни [dailytelefrog-self-review](.agents/skills/dailytelefrog-self-review/SKILL.md) (независимый read-only `pro`-субагент с чистого контекста + валидация JSON-вердикта через `make check-review` на файле вне `server/` без правок в `server/` между снятием `target_fingerprint` и `make check-review`): при `APPROVE` — строго 1 прогон, при `REJECT` — максимум 1 перепроверка исправлений (итого ≤ 2 прогона; при повторном `REJECT` — остановка и эскалация пользователю).
   - **Журнал замечаний:** строго после прохождения `make check-review` каждую найденную ревьюером проблему (при любом вердикте) дописывай в [docs/REJECT_LOG.md](docs/REJECT_LOG.md) по его формату.
   - **Пропуск ревьюера:** разрешено пропускать `dailytelefrog-self-review` для чисто документационных правок, а также для мелких локальных правок (<= 100 изменённых строк в 1–3 файлах без изменения схемы БД, Auth или API-контракта).
10. **Закрытие задачи, синк `specs/` и удаление папки (строго ПОСЛЕ `APPROVE` + `make check-review` или разрешённого пропуска ревью):**
    - Закрывай задачу только при подтверждении каждого обязательного AC. Не ослабляй постановку без согласования.
    - Запиши замечания ревьюера (если были) в [docs/REJECT_LOG.md](docs/REJECT_LOG.md), перенеси изменения поведения в целевой `specs/{domain}.md` (и при необходимости в напрямую затронутый ADR в `decisions/`).
    - Удали папку задачи `changes/NNNN-slug/` в рабочем дереве (без создания коммита — коммиты и мержи делает пользователь; при наличии задачи в `changes/ROADMAP.md` удали её строку из таблицы, а если в категории не осталось задач — замени таблицу на `*Открытых задач нет.*`) и выполни короткий финальный `make verify` (без повторного ревьюера и `make test`).
    - Таблица доказательств AC и проверенные аналогичные места (по [образцу](changes/README.md#подтверждение-и-закрытие)) выводятся **только в финальном отчёте в чате** (для приёмки пользователем), а не в сообщении коммита.

## Матрица выбора моделей

Выбор модели по этапам цикла задаётся модель-независимым классом (в `proposal.md` фиксируется `recommended_model` для фазы реализации):

| Этап цикла | Класс модели | Примечание |
|---|---|---|
| 1. Планирование (`/plan-change`: `grill`, `spec.md`, `design.md`) | `strong_reasoning` | Архитектурные развилки, контракты, инварианты |
| 2. Spec Review (`Spec Reviewer`, read-only) | `strong_reasoning` | Субагент `TypeName: "research"`, `Model: "pro"` |
| 3. Лёгкая реализация (`spec_required: false`, доки/мелкие фиксы) | `fast` | Или `coding_standard` для нетривиального рефакторинга |
| 4. Реализация со спекой (`/run-change`, `spec_required: true`) | `coding_standard` | Для сложной БД/конкурентности/Auth — `strong_reasoning` (по `recommended_model`) |
| 5. Diff Review (`Pragmatic Diff Reviewer`, read-only) | `strong_reasoning` | Субагент `TypeName: "research"`, `Model: "pro"` |
| 6. Синк `specs/` и документации | `fast` | Перенос утверждённой дельты, `ROADMAP.md`, `docs/` |
| 7. Baseline Audit (`baseline` / `recheck`) | `strong_reasoning` + `fast` | По [docs/audit-methodology.md](docs/audit-methodology.md): `pro` — координатор и 5 технических групп (`API`, `Безопасность`, `БД`, `Архитектура`, `Тестирование`); `flash` — группа `Инфраструктура и документация` (`A14`, `A16`) |

**Текущий маппинг на модели Antigravity** (и `recommended_model` в `proposal.md`):
- `strong_reasoning` → старшая reasoning-модель (`pro`: Gemini Pro / Claude Opus; `recommended_model: pro`).
- `coding_standard` → стандартная coding-модель (`sonnet`: Claude Sonnet / Gemini Pro; `recommended_model: sonnet`).
- `fast` → быстрая модель (`flash`: Gemini Flash; `recommended_model: flash`).

**Общие решения (`decisions/`):** журнал решений вынесен в `../decisions` (симлинк `server/decisions`). Учитывай `scope` (`backend` / `product`) и сверяйся с `decisions/0019-accepted-risks-and-open-backlog.md`.

## Компактный формат финального отчёта

Включай только актуальные для задачи пункты (пустые пункты и «не применимо» опускай):
1. **Изменения (`git diff --stat`):** вывод `git diff --stat` по задаче.
2. **Доказательство Red-фазы TDD** *(если применимо)*: имя теста + 3–10 финальных строк падения, без полного трейсбека.
3. **Изменения в контрактах** *(если есть)*: схемы БД, публичные типы/интерфейсы, эндпоинты.
4. **Тесты** *(если добавлялись/менялись)*: список названий тестов.
5. **Quality Gate и вердикт ревьюера:** результаты `make verify`, `make test` (или `make test-unit`) и вердикт ревьюера (или пометка о пропуске).
6. **Доказательства AC и проверенные аналоги** *(если в задаче есть AC)*: таблица доказательств по каждому AC и список проверенных аналогичных мест (только в ответе в чате, по [образцу](changes/README.md#подтверждение-и-закрытие)).
7. **Документация** *(если обновлялась)*: список обновлённых файлов.
8. **Замечено по пути** *(только при реальном критичном баге)*: 1–2 строки с описанием проблемы.
9. **Сообщение для коммита:** короткий однострочник `#<номер задачи без ведущих нулей> <одна короткая фраза на русском, что сделано>` (для разовых задач без папки в `changes/` — без префикса `#<номер>`); опционально 1–3 строки тела только для неочевидных решений, не отражённых в ADR/`specs/`, без таблиц и пересказа diff.

## Базовые команды и стиль

Стек: Flask, SQLAlchemy + MySQL, pytest, `black`, `ruff`, `mypy --strict`, `import-linter`, `vulture`. Подробная шпаргалка по `venv`, `start.py` и Docker — в [docs/dev-commands.md](docs/dev-commands.md).

```bash
make verify                           # guard, быстрые тесты quality/contracts/ops, black, ruff, mypy, import-linter, vulture, циклы и тесты маршрутов
make test                             # полный прогон всех 5 категорий тестов (app + tests) в Docker (логи сохраняются в test_logs/)
make test-unit                        # только внутренние тесты группы 5 (app/) в Docker
make test-category CATEGORY=<name>    # запуск одной категории (spec|security|infra|perf|quality|internal) в запущенном server-test
make approve-spec CHANGE=<slug>       # фиксация approved.sha256 (только пользователь)
make approve-test-change CHANGE=<slug> FILE=<path> REASON="..."  # фиксация approved_tests.json для групп 1–4 (только пользователь)
make approve-protected CHANGE=<slug> FILE=<path> REASON="..."    # фиксация approved_protected.json для конфигов/правил/quality (только пользователь)
make fingerprint [MODE=diff_review|spec_review] [CHANGE=<slug>] [BASE=<ref>]  # вычисление target_fingerprint для ревью
make check-review FILE=<path>         # fail-closed проверка JSON-вердикта ревьюера (+ CHANGE=<slug>)
```

- **Форматирование:** после каждой задачи прогонять `python -m black app tests start.py quality deployment/scoped_env.py`.
- **Комментарии в коде:** объясняют «почему», а не «как», и описывают текущее состояние кода, а не историю правок.
- **Git-команды:** не оборачивай `git`-команды в присваивания переменных, `$(...)`, `;`, `||` и `2>/dev/null` — запускай простыми отдельными вызовами.

## Аудит сервера

По запросу пользователя используй единый [промпт Baseline Audit `v2`](.agents/prompts/architectural-audit.md) в режиме `baseline` (полный аудит по 48 пунктам) или `recheck` (diff-проверка блока исправлений). [Методика `v2`](docs/audit-methodology.md) (порог `P2` / Admissibility Gate, Anti-Drift, норма `0`, fail-closed `INSUFFICIENT_EVIDENCE`) и [программа проверок `v2`](docs/audit-checklist.md) обязательны для обоих режимов в пределах их охвата. Отчёт включает обязательный план `P0`–`P2`. `P3` не оформляй задачами. Создание тикетов и правки `ROADMAP.md` требуют отдельного поручения.
