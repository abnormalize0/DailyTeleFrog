---
id: 0092
title: Синхронизировать устаревшие ADR, правила агента и документацию с кодом
areas: [docs, skills, process]
date: 2026-12-08
---

# 0092. Синхронизировать устаревшие ADR, правила агента и документацию с кодом

## Задача
Устранить выявленные аудитом противоречия и рассинхрон между `AGENTS.md`, скиллами `.agents/skills/`, принятыми решениями `decisions/*.md` и документацией (`README.md`, `issues/ROADMAP.md`).

## Что известно
- **Прямой конфликт инструкций агенту:**
  - `AGENTS.md` (п. 7) запрещает самовольно создавать тикеты в `issues/` и править `ROADMAP.md` для «замеченного по пути», а `.agents/skills/dailytelefrog-backend/SKILL.md` (строки 29–32) прямо требует сразу заносить крупные находки в `issues/` и `ROADMAP.md`.
  - Критерий пропуска ревьюера расходится в трёх местах: `AGENTS.md` (п. 9) — `<= 100` строк в 1–3 файлах; `.agents/skills/dailytelefrog-self-review/SKILL.md` (строка 16) — `<= 40` строк в 1–2 файлах; `.agents/skills/dailytelefrog-backend/SKILL.md` (раздел «Перед тем как сказать „готово“», п. 3) вообще не упоминает возможность пропуска.
- **Устаревшие принятые ADR (`status: accepted`):**
  - `decisions/0009-api-atomicity.md` описывает удалённую функцию `rows.lock_user_reactions` как действующую защиту реакций (до закрытия `0082` нужно явно отразить расхождение или пересмотреть вместе с `0082`).
  - `decisions/0021-unified-subscription-blacklist-tables.md` описывает удалённые `rows.lock_user_and_targets`, `FOR SHARE` в `_set_user_relation` и старые поля подписок в `PATCH /users/me` (перенесены в `0024`).
  - `decisions/0004-rest-api.md`, `decisions/0007-input-rules.md` и `decisions/0011-validation-422-and-pointer-detail.md` в примерах и секциях «Правило для агента» ссылаются на удалённые функции `read_body`, `check_structure` и ручные словари `api_info.py`.
- **Устаревшие ссылки в документации:**
  - `README.md` (строка 74) ссылается на удалённые `quality/quality_baseline.json` и `QUALITY_DEBT.md`.
  - `issues/ROADMAP.md` (строки 11–12) ссылается на `0040-logging-decorators-and-stdout-stream.md` без префикса `done/`.
- Правка `AGENTS.md` и `.agents/**` требует согласования `ALLOW_PROTECTED_PATHS` при прогоне `make verify`.

## Готово, когда
- Противоречия между `AGENTS.md`, `dailytelefrog-backend/SKILL.md` и `dailytelefrog-self-review/SKILL.md` полностью устранены (единый источник правды — `AGENTS.md`, скиллы ему не противоречат).
- Все активные (`accepted`) записи в `decisions/*.md` сверены с текущим кодом и друг с другом (по новому правилу аудита ADR): устаревшие ссылки на удалённые функции/механизмы исправлены или помечены актуальными примечаниями/ссылками на заменяющие решения.
- Из `README.md` удалены ссылки на несуществующие `quality_baseline.json` и `QUALITY_DEBT.md`; битые ссылки в `issues/ROADMAP.md` исправлены.
- `make verify` проходит (с явным `ALLOW_PROTECTED_PATHS` для затронутых файлов правил/скиллов).
