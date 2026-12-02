---
id: 0073
title: Хранить access_tokens и refresh_tokens в БД в виде SHA-256 хеша
areas: [auth, db, tests]
date: 2026-12-02
---

# 0073. Хранить `access_tokens` и `refresh_tokens` в БД в виде SHA-256 хеша

## Проблема
В `src/db/auth.py:33-77, 145-150`, `src/db/scheme/access_token.py:19` и `src/db/scheme/refresh_token.py:17` 256-битные токены генерируются криптостойко (`secrets.token_hex(32)`), но записываются и ищутся в БД в открытом виде. При компрометации бэкапа или read-only доступа к БД злоумышленник сразу получает действующие сессии всех пользователей.

## Что нужно сделать
1. Хранить в колонках `access_tokens.token` и `refresh_tokens.token` значение `hashlib.sha256(token.encode()).hexdigest()` (длина ровно 64 hex-символа — совпадает с текущим `String(64)`).
2. При проверке и отзыве токенов (`auth.py`) хешировать входной токен перед SQL-запросом, не меняя внешний API-контракт (клиент по-прежнему получает и отправляет исходный токен).
3. Обновить `decisions/0003-token-based-auth.md` и `decisions/0012-account-security.md`, добавить unit-тест, проверяющий, что в БД не хранится сырой токен.

## Готово, когда
- Сырые `access` и `refresh` токены не сохраняются в таблицах `access_tokens` / `refresh_tokens`.
- Все существующие сценарии авторизации, обновления и отзыва токенов работают без изменений внешнего контракта.
- `make verify` и полный `make test` проходят без ошибок.

## Итог
- **Ветка:** `issue-0073-hash-auth-tokens-in-db`
- **Что сделано:**
  - В `src/db/auth.py` добавлена функция `hash_token(token: str) -> str` (`hashlib.sha256(token.encode()).hexdigest()`, 64 hex-символа). Все операции записи (`create_access_token`, `create_refresh_token`), проверки (`_resolve_token`, `get_refresh_token_owner`) и точечного отзыва (`revoke_access_token`, `revoke_refresh_token`) теперь работают с SHA-256 хешем; внешний API-контракт не изменился.
  - Обновлены комментарии в `src/db/scheme/access_token.py` и `src/db/scheme/refresh_token.py`, а также ADR `decisions/0003-token-based-auth.md` и `decisions/0012-account-security.md`.
  - В `src/db/tests/test_auth.py` добавлены unit-тесты `test_tokens_are_stored_as_sha256_hash` и `test_stored_token_hash_cannot_authenticate_or_revoke`; по согласованию с пользователем обновлены 6 существующих тестовых файлов под хранение хешей в БД.
- **Причины и решения:**
  - SHA-256 без соли и медленного KDF достаточен, потому что исходные токены генерируются криптостойко (`secrets.token_hex(32)`, 256 бит энтропии), а `hexdigest()` ровно укладывается в существующий `String(64)` без разрушающих изменений схемы.
  - Обратить внимание при возврате позже: ранее выпущенные сырые токены в уже существующей БД (если таковая есть) перестанут валидироваться после обновления — пользователям потребуется повторный вход.
