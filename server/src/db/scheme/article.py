"""
Этот файл служит для хранения схемы таблицы articles — основной сущности
статьи.
"""

from sqlalchemy import BigInteger, ForeignKey, Index, String, Text, false
from sqlalchemy.dialects.mysql import MEDIUMTEXT
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Article(Base):
    __tablename__ = "articles"

    # Суррогатный автоинкрементный id — в отличие от User, у статьи нет
    # естественного уникального человекочитаемого ключа (title не уникален и
    # не задумывался как идентификатор).
    id: Mapped[int] = mapped_column(primary_key=True)

    # Заголовок статьи. String(256) — согласованный предел заголовка (степень
    # двойки), см. decisions/0032-content-limits-blocks-and-server-preview.md.
    title: Mapped[str] = mapped_column(String(256))

    # Мс с 1970 года — единый формат времени по проекту; используется для
    # сортировки и границ дат ленты (article.py::feed_get). Отдельный
    # одиночный индекс на колонку не нужен: все запросы ленты фильтруют по
    # is_deleted = FALSE и обслуживаются составным индексом
    # ix_articles_is_deleted_creation_date_id (см. __table_args__ и
    # decisions/0002-db-write-pattern-and-indexes.md).
    creation_date: Mapped[int] = mapped_column(BigInteger)

    # Тело статьи — JSON-массив структурированных блоков (до 64 блоков × до
    # 2048 символов каждый, см.
    # decisions/0032-content-limits-blocks-and-server-preview.md). В UTF-8 с
    # 4-байтовыми эмодзи и JSON-экранированием объём достигает ~530–800 КБ, что
    # превышает предел TEXT (65 535 байт), поэтому используется MEDIUMTEXT.
    body: Mapped[str] = mapped_column(MEDIUMTEXT)

    # Предсобранный сервером JSON-объект превью статьи `{"text": ...,
    # "image": ...}` (до 2048 символов текста + до 2048 символов URL картинки,
    # в сумме ≤ ~25 КБ — гарантированно помещается в TEXT). Хранится отдельной
    # колонкой в articles вместо 1-к-1 таблицы, чтобы лента GET /articles не
    # читала MEDIUMTEXT body и обходилась без лишнего JOIN/SELECT/INSERT.
    article_preview: Mapped[str] = mapped_column(Text)

    # FK на users.username — у статьи всегда есть автор, поле обязательное
    # (без Optional): статья без автора не имеет смысла в модели проекта.
    # ondelete не задан (по умолчанию RESTRICT/запрет): аккаунт удаляется мягко,
    # строка users остаётся, а статьи автора продолжают отображаться (см.
    # decisions/0005-soft-delete.md). Отдельный index=True не нужен:
    # author_username — лидирующая колонка составного индекса
    # ix_articles_author_username_is_deleted_creation_date_id, которым InnoDB
    # покрывает и FK, и выборки ленты автора, и расчёт рейтинга.
    author_username: Mapped[str] = mapped_column(ForeignKey("users.username"))

    # Мягкое удаление (см. decisions/0005-soft-delete.md): удалённая статья не видна
    # ни в одном методе, вместе с ней скрыто всё, что находится внутри неё.
    # server_default=false() дублирует default=False на уровне MySQL, чтобы
    # прямые SQL-вставки в строгом sql_mode без явного is_deleted тоже
    # получали FALSE вместо ошибки 1364.
    is_deleted: Mapped[bool] = mapped_column(default=False, server_default=false())

    __table_args__ = (
        # Покрывает ленту по умолчанию (`WHERE is_deleted = FALSE ORDER BY
        # creation_date DESC, id DESC` и диапазон дат в `article.feed_get`)
        # без filesort (см. decisions/0002-db-write-pattern-and-indexes.md).
        Index(
            "ix_articles_is_deleted_creation_date_id",
            "is_deleted",
            "creation_date",
            "id",
        ),
        # Покрывает ленту одного автора (`article.feed_get` с
        # `include_authors=[single]`: `WHERE author_username = ? AND
        # is_deleted = FALSE ORDER BY creation_date, id` и курсорный range-скан)
        # без `Using filesort`, а ведущим префиксом `(author_username,
        # is_deleted)` — покрывающий план `Using index` в `user.get_rating` и
        # FK на users.username (см. decisions/0002-db-write-pattern-and-indexes.md).
        Index(
            "ix_articles_author_username_is_deleted_creation_date_id",
            "author_username",
            "is_deleted",
            "creation_date",
            "id",
        ),
    )
