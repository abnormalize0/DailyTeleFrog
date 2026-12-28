"""
Этот файл служит для хранения общего declarative base, от которого наследуются
все модели схемы БД — без него SQLAlchemy не сможет собрать их в одну общую
Base.metadata (используется в тестах для create_all/drop_all).
"""

from enum import Enum

from sqlalchemy.orm import DeclarativeBase

# Границы знаковых целочисленных типов MySQL (`INT` и `BIGINT`).
# Используются как единый источник правды на границе API (Pydantic-схемы,
# URL-конвертер `<int:*>`, OpenAPI) и при декодировании keyset-курсора, чтобы
# числа >= 10**309 не доходили до MySQL 8 с ошибкой `ER_ILLEGAL_VALUE_FOR_TYPE (1367)`
# и не приводили к потере точности через неявное приведение к `DOUBLE`.
INT32_MAX = 2**31 - 1
INT64_MIN = -(2**63)
INT64_MAX = 2**63 - 1

# Общие пределы длины для парных строковых колонок без внешнего ключа между
# таблицами:
# - `ArticleTag.tag_name` и `TagRelation.tag_name` хранят теги в разных
#   таблицах без FK;
# - `User.nickname` и `UserNameHistory.old_name` хранят текущий и прежние ники.
# Единые константы исключают рассинхронизацию схемы и `DataError 500` при
# записи значения из одной таблицы в другую.
TAG_NAME_MAX_LENGTH = 64
NICKNAME_MAX_LENGTH = 32


class RelationType(str, Enum):
    """Тип связи пользователя с другим пользователем или тегом.

    Подписка и блокировка хранятся в общих таблицах (`user_relations`,
    `tag_relations`), чтобы составной первичный ключ гарантировал их
    взаимоисключение на уровне БД (см.
    decisions/0021-unified-subscription-blacklist-tables.md).
    Используется `(str, Enum)`, чтобы значения напрямую сериализовались как
    строки (`str`) при передаче в SQLAlchemy и JSON.
    """

    SUBSCRIPTION = "subscription"
    BLACKLIST = "blacklist"


class ReactionType(str, Enum):
    """Тип реакции пользователя на статью или комментарий.

    Лайк и дизлайк хранятся в общих таблицах (`article_reactions`,
    `comment_reactions`), чтобы составной первичный ключ гарантировал их
    взаимоисключение на уровне БД (см.
    decisions/0026-unified-reaction-tables.md).
    Используется `(str, Enum)`, чтобы значения напрямую сериализовались как
    строки (`str`) при передаче в SQLAlchemy и JSON.
    """

    LIKE = "like"
    DISLIKE = "dislike"


# Правило сравнения строк во всех таблицах — utf8mb4_0900_ai_ci, значение MySQL 8
# по умолчанию: ни схема, ни настройки базы его не задают. Оно не учитывает
# регистр и диакритику, поэтому для базы `Bob` и `bob`, `Игра` и `игра`, `е` и `ё`
# — одно и то же значение. Отсюда два следствия: такие значения не могут
# сосуществовать в первичных и unique-ключах (username, email, tag_name), а WHERE
# находит оба варианта. Python-сравнение (==, set) их различает, поэтому проверять
# равенство таких значений надо в базе, как в article.py::add_tags.
class Base(DeclarativeBase):
    pass
