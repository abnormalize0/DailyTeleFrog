# CLAUDE.md

В этом проекте нет `.claude/`: вместо него используются `AGENTS.md` и папка `.agents/`. Перед началом работы с кодом `server/`:

1. Прочитай [AGENTS.md](AGENTS.md): обязательный цикл разработки, Quality Gate, формат финального отчёта. Это источник истины, следуй ему без исключений.
2. Прочитай [ARCH_INVARIANTS.md](ARCH_INVARIANTS.md), на который ссылается `AGENTS.md`.
3. Изучи папку [.agents/](.agents/): скиллы лежат в `.agents/skills/*/SKILL.md`. Открывай подходящий скилл до начала задачи, а не после:
   - `dailytelefrog-backend`: общий подход, предпочтения, git и коммуникация;
   - `dailytelefrog-db-schema`: изменения схемы БД и запросов;
   - `dailytelefrog-new-api-method`: новые и изменяемые API-методы;
   - `dailytelefrog-decisions`: журнал решений (`decisions/`);
   - `dailytelefrog-self-review`: независимое ревью в конце задачи.

Правки `AGENTS.md`, `ARCH_INVARIANTS.md` и `.agents/**` защищены `quality/guard.py`: меняй их только по прямому согласованию с пользователем.
