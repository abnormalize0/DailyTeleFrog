"""
Этот файл служит для хранения схемы таблицы articles — основной сущности
статьи.
"""

from sqlalchemy import BigInteger, ForeignKey, Index, String, false
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Article(Base):
    __tablename__ = "articles"

    # Суррогатный автоинкрементный id — в отличие от User, у статьи нет
    # естественного уникального человекочитаемого ключа (title не уникален и
    # не задумывался как идентификатор).
    id: Mapped[int] = mapped_column(primary_key=True)

    # Заголовок статьи. String(512) — с запасом, но конечный предел, так как
    # заголовок по смыслу короткий текст, а не произвольный контент.
    title: Mapped[str] = mapped_column(String(512))

    # Мс с 1970 года — единый формат времени по проекту; используется для
    # сортировки и границ дат ленты (article.py::pages_get). Отдельный
    # одиночный индекс на колонку не нужен: все запросы ленты фильтруют по
    # is_deleted = FALSE и обслуживаются составным индексом
    # ix_articles_is_deleted_creation_date_id (см. __table_args__ и
    # decisions/0002-db-write-pattern-and-indexes.md).
    creation_date: Mapped[int] = mapped_column(BigInteger)

    # Тело статьи — JSON произвольной, определяемой frontend'ом структуры
    # (блочный редактор), сервер её не разбирает, поэтому текстовый тип, а не
    # String(n). MEDIUMTEXT, а не Text: в 65 535 байт Text блочная разметка
    # оставляет примерно 34 000 русских символов, а лонгрид бывает длиннее. Предел
    # MEDIUMTEXT — 16 777 215 байт, API проверяет его до записи (см.
    # src/api/schemas/base.py::ARTICLE_BODY_MAX_BYTES).
    body: Mapped[str] = mapped_column(MEDIUMTEXT)

    # FK на users.username — у статьи всегда есть автор, поле обязательное
    # (без Optional): статья без автора не имеет смысла в модели проекта.
    # ondelete не задан (по умолчанию RESTRICT/запрет): аккаунт удаляется мягко,
    # строка users остаётся, а статьи автора продолжают отображаться (см.
    # decisions/0005-soft-delete.md). Отдельный index=True не нужен:
    # author_username — лидирующая колонка составного индекса
    # ix_articles_author_username_is_deleted, которым InnoDB покрывает и FK, и
    # выборки статей автора.
    author_username: Mapped[str] = mapped_column(ForeignKey("users.username"))

    # Мягкое удаление (см. decisions/0005-soft-delete.md): удалённая статья не видна
    # ни в одном методе, вместе с ней скрыто всё, что находится внутри неё.
    # server_default=false() дублирует default=False на уровне MySQL, чтобы
    # прямые SQL-вставки в строгом sql_mode без явного is_deleted тоже
    # получали FALSE вместо ошибки 1364.
    is_deleted: Mapped[bool] = mapped_column(default=False, server_default=false())

    __table_args__ = (
        # Покрывает ленту по умолчанию (`WHERE is_deleted = FALSE ORDER BY
        # creation_date DESC, id DESC` и диапазон дат в `article.pages_get`)
        # без filesort (см. decisions/0002-db-write-pattern-and-indexes.md).
        Index(
            "ix_articles_is_deleted_creation_date_id",
            "is_deleted",
            "creation_date",
            "id",
        ),
        # Покрывает подсчёт рейтинга автора (`user.get_rating`: `WHERE
        # author_username = ? AND is_deleted = FALSE`), фильтры по автору и FK
        # на users.username (см. decisions/0002-db-write-pattern-and-indexes.md).
        Index(
            "ix_articles_author_username_is_deleted",
            "author_username",
            "is_deleted",
        ),
    )
