---
id: 0007
title: Минимальные правила ввода для аккаунта и контента
status: accepted
implementation: done
scope: [backend, frontend]
areas: [api, users, articles, comments]
files: [server/src/api/schemas/base.py, server/src/api/schemas/, server/src/api/text_rules.py, server/src/api/validation.py, server/tests/helpers.py]
date: 2026-11-01
updated: 2026-12-27
superseded_by:
supersedes:
---

# 0007. Минимальные правила ввода для аккаунта и контента

## Правило для агента
Описывай ограничения поля в Pydantic-схеме `src/api/schemas/` (см. [0025](0025-native-pydantic-and-drop-options-schema.md)), а не в коде метода. Для данных аккаунта, статей, комментариев и тегов используй общие константы из `src/api/schemas/base.py` (`USERNAME_MAX_LENGTH`, `USERNAME_PATTERN`, `NICKNAME_MAX_LENGTH`, `EMAIL_MAX_LENGTH`, `EMAIL_PATTERN`, `AVATAR_MAX_LENGTH`, `AVATAR_PATTERN`, `URL_PATTERN`, `OPTIONAL_URL_PATTERN`, `DESCRIPTION_MAX_LENGTH`, `PASSWORD_MIN_LENGTH`, `PASSWORD_MAX_LENGTH`, `AUTH_FIELD_MAX_LENGTH`, `NO_CONTROL_CHARS_PATTERN`, `ARTICLE_TITLE_MAX_LENGTH`, `ARTICLE_BODY_MAX_BLOCKS`, `ARTICLE_BLOCK_CONTENT_MAX_LENGTH`, `ARTICLE_PREVIEW_TEXT_MAX_LENGTH`, `ARTICLE_PREVIEW_IMAGE_MAX_LENGTH`, `COMMENT_TEXT_MAX_LENGTH`, `TAG_MAX_LENGTH`). Актуальные лимиты контента, блочный `body`, проверка URL и серверная сборка `article_preview` закреплены в [0032](0032-content-limits-blocks-and-server-preview.md). При входе, рефреше/логауте и проверке текущего пароля форматные правила и `min_length` не применяй, но задавай единый защитный потолок `max_length=AUTH_FIELD_MAX_LENGTH`.

## Контекст
Проверка всех методов некорректными запросами показала, что регистрация принимала пустые строки, NUL-символы и невалидный email, а API принимал статью с пустым заголовком и пустой комментарий. Пользователь попросил добавить минимальные проверки по принятым в индустрии нормам.

## Решение
Во всех входных данных API (любых строках, элементах списков и вложенных словарях — ключах и значениях, в body и query) запрещён NUL-байт (`\x00`).

| Поле | Правило |
|---|---|
| `username` | 3–32 символа, строчные латинские буквы, цифры, `_` и `-` |
| `nickname` | до 32 символов, хотя бы один видимый символ, без управляющих символов, без ведущих и хвостовых пробельных/невидимых символов (`x-no-edge-whitespace`, см. [0034](0034-nickname-uniqueness-and-cooldown.md); внутренние пробелы разрешены) |
| `email` | до 255 символов, вид `имя@домен.зона`, без пробелов и управляющих символов |
| `avatar` | до 4096 символов, без управляющих символов (пустая строка `""` допустима для сброса) |
| `description` | до 256 символов (многострочный: `\n`, `\r`, `\t` разрешены; пустая строка `""` допустима) |
| `password`, `new_password` | 8–128 символов, без требований к составу (кроме глобального запрета `\x00`) |
| поля входа, рефреша/логаута и проверки текущего пароля (`username`/`email`/`password` в `/auth/login`, `refresh_token` в `/auth/refresh` и `/auth/logout`, `password` в `DELETE /users/me` и `PUT /users/me/email`, `previous_password` в `PUT /users/me/password`) | защитный потолок `AUTH_FIELD_MAX_LENGTH` (1024 символа), без форматных правил и `min_length` |
| `title` статьи | до 512 символов, хотя бы один видимый символ, без управляющих символов |
| `text` комментария | до 512 символов, хотя бы один видимый символ (многострочный: `\n`, `\r`, `\t` разрешены) |
| теги в `POST /articles` и `/tags/subscription`, `/tags/blacklist` | до 64 символов, хотя бы один видимый символ, без управляющих символов, без ведущих и хвостовых пробельных/невидимых символов (`TagItem`, `TagScalar`; внутренние пробелы разрешены) |
| фильтры `include_tags`, `exclude_tags` в лентах статей (`GET /articles/popular`, `/articles/new`, `/articles/personal`) | без ведущих и хвостовых пробельных/невидимых символов (`TagFilterItem`; остальные ограничения тегов к фильтрам не применяются) |
| `body` статьи | не пустой объект (многострочный текст внутри разрешён) |

Видимым не считается всё, что выглядит как пустота: пробелы любой ширины, табы, переносы строк, управляющие и форматирующие символы (например U+200B) и символы-заполнители (например U+3164). Символ определяется по категории Unicode из `unicodedata`, заполнители перечислены в `src/api/text_rules.py` (`_INVISIBLE_CHARS`).

В Pydantic-схемах (`Field` и валидаторы в `src/api/schemas/base.py`) задаются ограничения длины (`min_length`, `max_length`), `pattern` и кастомные доменные проверки (`x-not-blank`, `x-no-edge-whitespace`, `x-max-bytes`). Клиент получает их через `openapi.json` ([0025](0025-native-pydantic-and-drop-options-schema.md)).

## Почему
Схема уже хранит пределы длины и отдаёт их клиенту, поэтому новые правила ложатся туда же и действуют на всех методах. Длина пароля и отказ от требований к составу следуют NIST SP 800-63B: обязательные классы символов приводят к предсказуемым паролям. Email проверяется грубо, потому что существование адреса подтверждает только письмо.

## Варианты

### Правила в схеме параметров (выбран; изначально `api_info.py`, перенесены в `src/api/schemas/` по [0025](0025-native-pydantic-and-drop-options-schema.md))
- Плюсы: один источник правил для сервера и клиента, проверка работает автоматически в `check_endpoint_structure`.
- Минусы: `pattern` должен быть совместим с регулярными выражениями JavaScript.

### Проверки в коде методов
- Минусы: правила пришлось бы дублировать в `POST /users` и `PATCH /users/me`, а клиент бы их не видел.
- Почему не выбран: дублирование и риск обойти правило через другой метод.

## Последствия
- Клиенту нужно показывать новые причины отказа из `errors` и не отправлять пустые статьи и комментарии.
- `POST /users` отклоняет `username` с заглавными буквами с кодом `422` (`pattern: "^[a-z0-9_-]+$"` в `openapi.json`).
- Вход и проверка текущего пароля не проверяют формат и `min_length`: иначе аккаунты, созданные до появления правил, не смогли бы войти, а ответ раскрывал бы политику паролей вместо единой ошибки; переданный при входе `username` приводится к нижнему регистру. При этом единый защитный потолок `AUTH_FIELD_MAX_LENGTH = 1024` (при глобальном `MAX_CONTENT_LENGTH = 2 МиБ`, см. [0032](0032-content-limits-blocks-and-server-preview.md)) отсекает крупные строки с кодом `422` до `hashlib`/PBKDF2 и MySQL, не затрагивая легитимных пользователей и не раскрывая лимиты отдельных полей.
- Лимиты `avatar` (2048 + `OPTIONAL_URL_PATTERN`), `description` (1024), `title` (256), `Comment.text` (2048), блочный `body` (`1..64 × 2048`), `preview_text`/`preview_image` (`article_preview`) и `MAX_CONTENT_LENGTH = 2 МиБ` обновлены в [0032](0032-content-limits-blocks-and-server-preview.md).
- Теги с ведущими или хвостовыми пробельными/невидимыми символами (`" RPG"`, `"RPG "`, `"RPG\u200b"` и т.п.) явно отклоняются с `422` (`x-no-edge-whitespace: true` в `openapi.json`) без молчаливого тримминга, чтобы в MySQL (`utf8mb4_0900_ai_ci`, `NO PAD`) не плодились визуальные дубликаты и не обходились подписки/чёрный список; клиент должен сам обрезать крайние пробелы перед отправкой.
- Фильтры `include_tags` и `exclude_tags` в лентах статей (`GET /articles/popular`, `/articles/new`, `/articles/personal`) также отклоняют крайние пробельные/невидимые символы (`422`), но не проверяют `max_length` и `not_blank`.
- Символы, которых нет в базе Unicode этой версии Python, считаются видимыми: иначе новые эмодзи отвергались бы как пустота.

## Условия пересмотра
Когда появится подтверждение email или понадобятся кириллические username.
