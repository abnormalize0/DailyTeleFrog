"""
Этот файл служит для хранения общего declarative base, от которого наследуются
все модели схемы БД — без него SQLAlchemy не сможет собрать их в одну общую
Base.metadata (используется в тестах для create_all/drop_all).
"""

from enum import Enum

from sqlalchemy.orm import DeclarativeBase


class RelationType(str, Enum):
    """Тип связи пользователя с другим пользователем или тегом.

    Подписка и блокировка хранятся в общих таблицах (`user_relations`,
    `tag_relations`), чтобы составной первичный ключ гарантировал их
    взаимоисключение на уровне БД (см.
    decisions/0021-unified-subscription-blacklist-tables.md).
    Используется `(str, Enum)`, а не `StrEnum`, для совместимости с Python 3.10
    в тестовом и продакшн-контейнере.
    """

    SUBSCRIPTION = "subscription"
    BLACKLIST = "blacklist"


class ReactionType(str, Enum):
    """Тип реакции пользователя на статью или комментарий.

    Лайк и дизлайк хранятся в общих таблицах (`article_reactions`,
    `comment_reactions`), чтобы составной первичный ключ гарантировал их
    взаимоисключение на уровне БД (см.
    decisions/0026-unified-reaction-tables.md).
    Используется `(str, Enum)`, а не `StrEnum`, для совместимости с Python 3.10
    в тестовом и продакшн-контейнере.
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
