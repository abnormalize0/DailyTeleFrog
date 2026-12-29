---
id: 0192
title: Синхронизировать REQ-SYS-002 в specs/system.md с контрактом GET /openapi.json
areas: [docs, specs, api]
date: 2026-12-28
priority: P2
spec_required: false
recommended_model: flash
audit: docs/audits/2026-12-28-baseline-audit-v2.md
findings: [AUD-20261228-dffae52-007]
---

# 0192. Синхронизировать `REQ-SYS-002` в `specs/system.md` с контрактом `GET /openapi.json`

Источник: [2026-12-28-baseline-audit-v2.md](../../docs/audits/2026-12-28-baseline-audit-v2.md) (`AUD-20261228-dffae52-007`, `P2`, `E1`, `A16.3`).

## Цель

Устранить spec drift в `REQ-SYS-002` ([specs/system.md](../../specs/system.md#L33)), приведя описание числа операций и формата ответа `GET /openapi.json` в точное соответствие с кодом, `server/openapi.json` и контрактными тестами.

## Контекст и проблема

В [specs/system.md](../../specs/system.md#L33) (`REQ-SYS-002`) указано:
> *«сервер возвращает `200 OK` (`application/json`) со спецификацией OpenAPI `3.1.0`, побайтово идентичной зафиксированному файлу `server/openapi.json` (включая все 37 операций, `components/schemas` без неиспользуемых схем и `securitySchemes.BearerAuth`)»*.

Фактически на `HEAD dffae52`:
1. В `app/api/registry.py` и `server/openapi.json` зарегистрировано **39** операций (после разделения лент в `#0173` / `decisions/0035`), а не `37`.
2. HTTP-ответ `GET /openapi.json` ([app/api/routes/openapi.py](../../app/api/routes/openapi.py#L48-L53)) возвращается компактным JSON (`67 315` байт), а файл `server/openapi.json` хранится в форматированном виде (`indent=2, sort_keys=True` + `\n`, `114 189` байт): побайтово идентична генерация `render_openapi_json() == server/openapi.json` (`tests/spec/contracts/test_openapi_contract.py:39-44`), тогда как HTTP-ответ `GET /openapi.json` JSON-эквивалентен `json.loads(server/openapi.json)` (`tests/spec/routes/test_openapi.py:40`).

## Инварианты

- Код и `server/openapi.json` не меняются (Direct Patch спецификации по `specs/README.md`).
- Все 5 файлов `server/specs/*.md` согласованы с `app/api/registry.py` и `server/openapi.json`.

## Первопричина

При закрытии `#0173` была обновлена `specs/articles.md`, но не обновлено число операций в `REQ-SYS-002` (`specs/system.md`). Изначальная формулировка `REQ-SYS-002` из `#0171` смешала побайтовую детерминированность файла `server/openapi.json` (`make openapi`) с JSON-ответом маршрута `GET /openapi.json`.

## Область изменений

- Целевая спецификация: `server/specs/system.md:29-36` (`REQ-SYS-002`).
- Сверка аналогичных мест: `server/specs/{articles,auth,comments,users}.md`.

## Ограничения

- Правка чисто документационная (`specs/system.md`); код и тесты не меняются.
- Влияние на `client/`: `none`.

## Критерии приёмки

- [ ] AC-01. В `REQ-SYS-002` (`server/specs/system.md`) указано актуальное число операций (`39` / все зарегистрированные в реестре маршрутов операции) без устаревшего числа `37`.
- [ ] AC-02. В `REQ-SYS-002` явно разделены JSON-эквивалентность ответа `GET /openapi.json` файлу `server/openapi.json` (`test_openapi.py:40`) и побайтовая детерминированность самого файла `server/openapi.json` относительно генератора `make openapi` (`test_openapi_contract.py:39-44`).
- [ ] AC-03. `grep -rn "37" server/specs/` не находит устаревших ссылок на 37 операций; `make verify` проходит без ошибок.

## Проверочные сценарии

- AC-01, AC-02, AC-03. Проверить текст `REQ-SYS-002` против `app/api/routes/openapi.py`, `tests/spec/routes/test_openapi.py:40` и `tests/spec/contracts/test_openapi_contract.py:39-44`, выполнить `grep` по `specs/` и `make verify`.

## Перед закрытием

1. Выполнить `make verify`.
2. Чисто документационная правка подпадает под критерий пропуска ревью (`AGENTS.md` п. 9).
3. Удалить `server/changes/0192-sync-req-sys-002-openapi-spec/` и строку из `server/changes/ROADMAP.md`; вывести таблицу доказательств AC и предложить сообщение коммита `#192 ...`.
