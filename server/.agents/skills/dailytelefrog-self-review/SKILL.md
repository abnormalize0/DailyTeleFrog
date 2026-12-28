---
name: "dailytelefrog-self-review"
description: "Use at the end of every DailyTeleFrog backend task before reporting it done, or when the user asks to review the current diff against the project's rules."
---

# Саморевью и независимый аудит diff в DailyTeleFrog

Проверяет соответствие изменений правилам [ARCH_INVARIANTS.md](../../../ARCH_INVARIANTS.md) и `decisions/*.md` с детерминированной валидацией JSON-вердикта через `quality/review_gate.py`.

## Когда запускать и критерий пропуска

- В конце кодовой или процессной задачи, **строго после** завершения всех правок в `server/` (включая `tasks.md`), форматирования `black`, `make verify` и полного `make test`, но **до** записи в [docs/REJECT_LOG.md](../../../docs/REJECT_LOG.md), синка `specs/` и удаления папки задачи из `changes/`.
- Найденные проблемы записываются в [docs/REJECT_LOG.md](../../../docs/REJECT_LOG.md) строго после прохождения `make check-review` (Шаг 4).
- **Критерий пропуска ревьюера (единый источник правды — [AGENTS.md](../../../AGENTS.md), п. 9):** пропускать субагента разрешено, если:
  1. в `git status --short` нет изменений в `*.py`, SQL/схемах, `pyproject.toml`, `Makefile`, `deployment/*`, `.gitignore`, `AGENTS.md`, `ARCH_INVARIANTS.md`, `.agents/**`, `openapi.json`, `quality/*` (строго документация/текстовые `.md` файлы); или
  2. это мелкая локальная правка (`<= 100` изменённых строк в 1–3 файлах без изменения схемы БД, Auth или API-контракта).

## Шаг 1. Подготовка diff от `main` и `target_fingerprint`

1. Убедись, что все правки в `server/` (включая отметки в `server/changes/<slug>/tasks.md`) завершены, прогнаны `black`, `make verify` и полный `make test`. **После снятия `target_fingerprint` и до прохождения `make check-review` файлы в `server/` и `decisions/` не меняй.**
2. Сними полный статус, сырой diff от базы ветки и список новых неотслеживаемых файлов (исключая `server/openapi.json`, `server/changes/ROADMAP.md` и `server/changes/*/tasks.md`; утверждённые `proposal.md`, `spec.md` и `design.md` передаются как контракт задачи) отдельными простыми вызовами `git` без присваивания переменных, `$(...)`, `;`, `||` и `2>/dev/null`:
   - сначала получи базовый коммит `<base>` командой `git merge-base main HEAD` (если команда вернула ошибку или текущая ветка `main` — используй `HEAD`);
   - используй pathspec с префиксом `:(top)` — он всегда разрешается от корня git-репозитория, поэтому команды дают одинаковый результат и из `server/`, и из корня репозитория (включая закоммиченные, staged и unstaged изменения кода и ADR в `decisions/`);
   - затем отдельными командами выполни:

```bash
git merge-base main HEAD
```

```bash
git status --short
```

```bash
git diff <base> -- ':(top)server/' ':(top)decisions/' ':(top,exclude)server/openapi.json' ':(top,exclude)server/changes/ROADMAP.md' ':(top,exclude)server/changes/*/tasks.md'
```

```bash
git ls-files --full-name --others --exclude-standard -- ':(top)server/' ':(top)decisions/' ':(top,exclude)server/openapi.json' ':(top,exclude)server/changes/ROADMAP.md' ':(top,exclude)server/changes/*/tasks.md'
```

3. **Контроль полноты перед запуском ревьюера:** если `git diff <base>` вернул пустой вывод, явно различи три состояния до запуска субагента:
   - **Есть только новые неотслеживаемые файлы (без индекса):** `git ls-files --others` не пуст — это допустимо, передай ревьюеру список новых файлов (ревьюер прочитает их напрямую).
   - **Изменены только исключённые пути (`server/openapi.json`, `server/changes/ROADMAP.md`, `server/changes/*/tasks.md`):** `git ls-files --others` пуст, а `git status --short` и `git diff --name-only <base> -- ':(top)server/' ':(top)decisions/'` содержат только исключённые пути — проверяемых изменений нет.
   - **Несоответствие (есть отслеживаемые изменения в `server/` или `decisions/` вне исключений, либо ожидались правки по задаче, но diff пуст):** **остановись** и не запускай ревьюера с неполными данными — сначала найди и устрани причину (pathspec `:(top)`, базовый коммит `<base>` или рабочий каталог).
4. Вычисли актуальный `target_fingerprint` рабочего дерева простой командой из `server/` (при явном `<base>` можно добавить `BASE=<base>`):

```bash
make fingerprint
```

## Шаг 2. Независимый субагент-ревьюер (прагматичный ревьюер)

Запускай **нового** субагента с чистого контекста через `invoke_subagent`:
- `TypeName: "research"` (`STRICT READ-ONLY`);
- `Model: "pro"`;
- `Role: "Pragmatic Diff Reviewer"`.

**Изоляция входа:** передавай **только** (а) исходную постановку задачи (`proposal.md`, утверждённые `spec.md`/`design.md` при наличии, инварианты, AC/`REQ-ID`, проверочные сценарии и согласованные уточнения пользователя), (б) `target_fingerprint`, полный `git status --short`, сырой diff с исключениями и список новых неотслеживаемых файлов (из `git ls-files --full-name --others`), (в) пути к `server/ARCH_INVARIANTS.md`, `server/decisions/0019-accepted-risks-and-open-backlog.md` и `server/app/db/scheme/base.py`. Запрещено передавать рассуждения/саммари исполнителя или подсказки по ADR.

### Шаблон промпта для субагента-ревьюера

````text
Ты — независимый прагматичный ревьюер кода (Pragmatic Diff Reviewer) в режиме STRICT READ-ONLY.
Твоя цель — ловить ТОЛЬКО реальные дефекты, не придираться к косметике и не требовать оверинжиниринга.

Исходная постановка задачи (контракт, AC / REQ-ID и согласованные уточнения):
{ТОЛЬКО ИСХОДНАЯ ПОСТАНОВКА И УТВЕРЖДЁННЫЕ КОНТРАКТЫ ЗАДАЧИ}

Отпечаток проверяемого состояния (target_fingerprint):
{target_fingerprint}

Статус репозитория (git status --short):
{ВЫВОД git status --short}

Сырой git diff от базы ветки (без openapi.json, ROADMAP.md и tasks.md):
{ВЫВОД git diff <base> -- ':(top)server/' ':(top)decisions/' ':(top,exclude)server/openapi.json' ':(top,exclude)server/changes/ROADMAP.md' ':(top,exclude)server/changes/*/tasks.md'}

Новые неотслеживаемые файлы (без openapi.json, ROADMAP.md и tasks.md, если есть):
{ВЫВОД git ls-files --full-name --others --exclude-standard -- ':(top)server/' ':(top)decisions/' ':(top,exclude)server/openapi.json' ':(top,exclude)server/changes/ROADMAP.md' ':(top,exclude)server/changes/*/tasks.md'}

Базовые правила (прочитай перед вердиктом):
- server/ARCH_INVARIANTS.md
- server/decisions/0019-accepted-risks-and-open-backlog.md
- server/app/db/scheme/base.py

Проверка полноты постановки:
- Независимо сопоставь каждый обязательный AC / REQ-ID с реализацией и доказательством (тестом, командой, проверяемым фактом). Не считай общий прогон доказательством всех AC.
- Проследи аналогичные пути того же инварианта в пределах задачи. Покажи, какое нарушение пропустит проверка, если утверждение слабое. Не расширяй область задачи.
- Если доказательств недостаточно, поставь критерию статус INSUFFICIENT_EVIDENCE в JSON-блоке и назови недостающую проверку (это блокирует APPROVE в quality/review_gate.py).

Правила вынесения вердикта:
- Ставь `REJECT` (BLOCKER/MAJOR) ТОЛЬКО за реальные дефекты:
  1. Потеря или порча данных при обычных сценариях.
  2. Дыра безопасности или обход авторизации/доступа.
  3. Гарантированный `500` на действии обычного пользователя.
  4. Поломка API-контракта (несовместимое изменение схемы/кодов ответа без согласования).
  5. Обход `guard` или ослабление/удаление тестов без согласования.
  6. Доказанное невыполнение обязательного критерия или нарушение заявленного инварианта в пределах задачи. Приведи конкретный контрпример.
- ЗАПРЕЩЕНО отклонять задачу или предлагать тикеты из-за:
  - теоретических миллисекундных гонок на контентных операциях (статьи, комментарии, реакции, теги, подписки — см. `decisions/0019`);
  - косметики, стиля, докстрингов, размера файлов или преждевременных оптимизаций.
- Если затронуты продуктовые/контрактные зоны, проверь релевантные ADR со `status: accepted` в `server/decisions/*.md`.

Верни краткое текстовое резюме (проверенные ADR, чек-лист, аналогичные места) и ОБЯЗАТЕЛЬНЫЙ JSON-блок строго следующего формата для `quality/review_gate.py`:

```json
{
  "mode": "diff_review",
  "target_fingerprint": "{target_fingerprint}",
  "verdict": "APPROVE",
  "acceptance": [
    {
      "id": "AC-01",
      "status": "PASS",
      "evidence": "Конкретный тест, файл или воспроизводимая проверка"
    }
  ],
  "findings": [
    {
      "severity": "MINOR",
      "location": "app/example.py:42",
      "summary": "Короткая суть проблемы в одном предложении"
    }
  ]
}
```

Правила JSON-блока:
- mode: строго "diff_review".
- target_fingerprint: строго переданный 64-символьный SHA-256.
- verdict: "APPROVE" или "REJECT".
- acceptance: непустой список по каждому обязательному AC-* / REQ-ID; status — строго "PASS", "FAIL" или "INSUFFICIENT_EVIDENCE"; evidence — непустое описание доказательства или пробела.
- findings: список объектов {"severity": "BLOCKER"|"MAJOR"|"MINOR", "location": "файл:строка", "summary": "суть"} (пустой список [], если проблем нет).
````

## Шаг 3. Проверка через `make check-review` и разбор вердикта (≤ 2 прогона)

1. Сохрани JSON-блок из ответа ревьюера во временный файл **вне `server/`** (например, `/tmp/diff_review_<slug>.json` или scratch-каталог — файл внутри `server/` изменит `diff_review` fingerprint) и прогони детерминированный гейт **до** любых правок в `server/docs/REJECT_LOG.md`, `server/specs/` и `server/changes/`:

```bash
make check-review FILE=/tmp/diff_review_<slug>.json CHANGE=<slug>
```

*(Для разовой задачи без папки в `changes/` опусти `CHANGE=<slug>`; если в задаче нет AC/REQ-ID, используй `PYTHONPATH=.:quality python3 quality/review_gate.py --file <path> --allow-empty-acceptance`.)*

2. **Лимит прогонов ревьюера:**
   - **При `APPROVE` (и `exit 0` у `make check-review`):** **строго 1 прогон** — повторный запуск субагента-ревьюера запрещён. Мелкие `MINOR` в уже затронутых файлах исправь при желании (затем перепрогони `black`, `make verify`, `make test`; повторный запуск ревьюера и отдельный Red-цикл TDD не нужны). Не создавай автоматически папки в `changes/` и не правь `changes/ROADMAP.md` на `MINOR`.
   - **При `REJECT` (`BLOCKER`/`MAJOR` либо `FAIL`/`INSUFFICIENT_EVIDENCE` в `acceptance`):**
     - исправь подтверждённые проблемы (для дефектов бизнес-логики — через тест Red-фазы TDD, затем правка `app/`), заверши все правки в `server/` (включая `tasks.md`), заново прогони `black`, `make verify` и полный `make test`;
     - сними новый `target_fingerprint` и выполни **максимум 1 перепроверку исправлений** новым read-only `Pragmatic Diff Reviewer` + `make check-review` (итого **≤ 2 прогона** за задачу);
     - если на 2-м прогоне снова получен `REJECT` (или отказ `make check-review`), либо какой-то `BLOCKER` требует решения пользователя / пересмотра утверждённой спеки — **остановись и эскалируй пользователю**.

## Шаг 4. Запись в журнал замечаний

Строго **после** прохождения `make check-review` (и разбора вердикта) допиши в конец таблицы [docs/REJECT_LOG.md](../../../docs/REJECT_LOG.md) по одной строке на **каждую** проблему из `findings` ревьюера за все выполненные прогоны — при любом вердикте, включая `MINOR` и ложные срабатывания — с префиксом `[нашёл: ревьюер]` в начале колонки «Суть» (для замечаний, выявленных пользователем в ходе работы, используется `[нашёл: пользователь]`). Формат колонок и закрытый список областей — в начале журнала. Существующие строки не правь и не удаляй, тикеты по записям не заводи. Если `findings` пуст на всех прогонах или ревью пропущено — ничего не пиши.
