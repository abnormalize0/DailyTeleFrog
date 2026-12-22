"""
Этот файл служит для хранения схемы таблицы comments — комментариев и ответов
на них.
"""

from sqlalchemy import BigInteger, ForeignKey, Index, String, false
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class Comment(Base):
    __tablename__ = "comments"

    # Суррогатный автоинкрементный id — у комментария нет естественного
    # уникального ключа (текст не уникален), плюс на него ссылается parent_id
    # у ответов на этот же комментарий.
    id: Mapped[int] = mapped_column(primary_key=True)

    # FK на articles.id — не часть составного PK (в отличие от таблиц-связок
    # вроде ArticleReaction), так как у Comment уже есть свой суррогатный id;
    # обязательное поле — комментарий без статьи не имеет смысла.
    # ondelete="CASCADE" — комментарий бессмысленен без своей статьи, поэтому
    # при удалении статьи удаляем и все её комментарии вместе (в отличие от
    # авторства, тут нет продуктового вопроса «а вдруг захотим оставить»).
    # API удаляет статьи мягко, это правило работает при удалении строки вручную.
    # Отдельный index=True не нужен: article_id — лидирующая колонка составного
    # индекса ix_comments_article_id_creation_date_id, которым InnoDB покрывает
    # и внешний ключ, и выборку комментариев статьи.
    article_id: Mapped[int] = mapped_column(
        ForeignKey("articles.id", ondelete="CASCADE")
    )

    # FK на users.username — у комментария всегда есть автор, обязательное
    # поле. ondelete не задан (по умолчанию RESTRICT) — та же причина, что и у
    # Article.author_username: аккаунт удаляется мягко, строка users остаётся.
    # Отдельный index=True не нужен: author_username — лидирующая колонка
    # составного индекса ix_comments_author_username_is_deleted_article_id,
    # которым InnoDB покрывает и внешний ключ, и расчёт рейтинга комментариев.
    author_username: Mapped[str] = mapped_column(ForeignKey("users.username"))

    # Текст комментария ограничен 2048 символами (кодовыми точками Unicode)
    # на уровне колонки и API-схемы (см.
    # src/api/schemas/base.py::COMMENT_TEXT_MAX_LENGTH и
    # decisions/0032-content-limits-blocks-and-server-preview.md).
    text: Mapped[str] = mapped_column(String(2048))

    # Мс с 1970 года — единый формат времени по проекту.
    creation_date: Mapped[int] = mapped_column(BigInteger)

    # Прямой родитель: комментарий, на который отвечают. Это может быть и сам
    # ответ, так что вложенность не ограничена и комментарии образуют дерево.
    # NULL — комментарий верхнего уровня (не ответ), настоящий внешний ключ на
    # comments.id (self-referential) — не магическое значение вроде -1, чтобы
    # база сама не давала сослаться на несуществующий комментарий. В API верхний
    # уровень обозначается -1: конвертация в NULL и обратно делается в
    # src/db/comment.py. То, что родитель лежит в той же статье, база не проверяет,
    # это делает comment.py::add.
    # ondelete="SET NULL", а не CASCADE: каскад по этой связи MySQL разрешает не
    # глубже 15 уровней, и статья с длинной веткой ответов не удалилась бы (ошибка
    # 3008). SET NULL не рекурсивен, поэтому строка статьи удаляется при любой
    # глубине, а её комментарии убирает каскад по article_id. API удаляет
    # комментарии мягко, так что ветки это правило не разрывает.
    parent_id: Mapped[int | None] = mapped_column(
        ForeignKey("comments.id", ondelete="SET NULL"), index=True
    )

    # Мягкое удаление (см. decisions/0005-soft-delete.md): строка остаётся, чтобы не
    # разрывать ветку ответов. В дереве такой комментарий отдаётся заглушкой, без
    # автора и текста.
    # server_default=false() дублирует default=False на уровне MySQL, чтобы
    # прямые SQL-вставки в строгом sql_mode без явного is_deleted тоже
    # получали FALSE вместо ошибки 1364.
    is_deleted: Mapped[bool] = mapped_column(default=False, server_default=false())

    __table_args__ = (
        # Покрывает `comment.from_article` (`WHERE article_id = ? ORDER BY
        # creation_date ASC, id ASC`) без `Using filesort`, а за счёт
        # лидирующего `article_id` также обслуживает FK на articles.id и
        # подсчёт комментариев статьи (см.
        # decisions/0002-db-write-pattern-and-indexes.md).
        Index(
            "ix_comments_article_id_creation_date_id",
            "article_id",
            "creation_date",
            "id",
        ),
        # Покрывает подзапрос комментариев в `user.get_rating`
        # (`WHERE author_username = ? AND is_deleted = FALSE` + JOIN по
        # `article_id` и `id`) планом `Using index` с `ref=const,const` без
        # обращений к clustered index (InnoDB автоматически дописывает PK `id`
        # в хвост вторичного индекса), а ведущей колонкой `author_username`
        # обслуживает FK на users.username (см.
        # decisions/0002-db-write-pattern-and-indexes.md).
        Index(
            "ix_comments_author_username_is_deleted_article_id",
            "author_username",
            "is_deleted",
            "article_id",
        ),
    )
