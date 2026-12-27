"""
Этот файл хранит логику выполнения запросов, не связанную с изменениями в БД.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
import json

from sqlalchemy.orm import Session

from . import request_status
from .db import article, article_feed, auth, comment, rows, user

_Accessor = Callable[[], tuple[request_status.Status, object]]
_StatusDict = tuple[request_status.Status, dict[str, object] | None]
_FilterMap = Mapping[str, Sequence[str]]


def _collect_fields(
    accessors: Mapping[str, _Accessor],
    keys: Iterable[str],
    data: dict[str, object],
) -> _StatusDict:
    """Вызывает аксессоры для уникальных выбранных ключей (с сохранением порядка)
    и возвращает (Status, data).
    """
    # Дедуплицируем ключи через dict.fromkeys, чтобы повторяющиеся значения
    # в requested_data не умножали одинаковые SQL-запросы в одной транзакции.
    for key in dict.fromkeys(keys):
        if key not in accessors:
            continue
        status, data[key] = accessors[key]()
        if status.is_error:
            return status, None
    return request_status.Status.ok(), data


def _reaction_accessors(
    unique_keys: Sequence[str],
    fetch_likes: Callable[[], tuple[request_status.Status, int | None]],
    fetch_dislikes: Callable[[], tuple[request_status.Status, int | None]],
    fetch_both: Callable[[], tuple[request_status.Status, tuple[int, int] | None]],
) -> tuple[request_status.Status, dict[str, _Accessor] | None]:
    """Готовит аксессоры для likes/dislikes/rating с согласованным чтением.

    Если запрошен `rating` или одновременно несколько счётчиков реакций, читает
    `(likes, dislikes)` за один SQL-запрос (единый MVCC-снимок под
    READ COMMITTED) и вычисляет `rating = likes - dislikes` без повторных
    COUNT(*). Если запрошен только `likes` или только `dislikes`, лишний
    подзапрос не выполняется.
    """
    requested = {"likes", "dislikes", "rating"}.intersection(unique_keys)
    if "rating" in requested or len(requested) > 1:
        status, counts = fetch_both()
        if status.is_error or counts is None:
            return status, None
        likes_val, dislikes_val = counts
        return request_status.Status.ok(), {
            "likes": lambda: (request_status.Status.ok(), likes_val),
            "dislikes": lambda: (request_status.Status.ok(), dislikes_val),
            "rating": lambda: (request_status.Status.ok(), likes_val - dislikes_val),
        }
    return request_status.Status.ok(), {
        "likes": fetch_likes,
        "dislikes": fetch_dislikes,
    }


def _pair_accessors(
    unique_keys: Sequence[str],
    first_key: str,
    second_key: str,
    fetch_first: _Accessor,
    fetch_second: _Accessor,
    fetch_both: Callable[
        [], tuple[request_status.Status, tuple[object, object] | None]
    ],
) -> tuple[request_status.Status, dict[str, _Accessor] | None]:
    """Готовит аксессоры для пары взаимоисключающих полей с единым чтением.

    Если запрошены оба поля пары (`is_liked`/`is_disliked`, `sub_users`/`blocked_users`,
    `sub_tags`/`blocked_tags`), читает их за один SQL-запрос (единый MVCC-снимок
    под READ COMMITTED), чтобы параллельное переключение состояния не могло дать
    противоречивую пару. При запросе одного поля сохраняется его одиночный запрос.
    """
    if first_key in unique_keys and second_key in unique_keys:
        status, pair = fetch_both()
        if status.is_error or pair is None:
            return status, None
        first_val, second_val = pair
        return request_status.Status.ok(), {
            first_key: lambda: (request_status.Status.ok(), first_val),
            second_key: lambda: (request_status.Status.ok(), second_val),
        }
    return request_status.Status.ok(), {
        first_key: fetch_first,
        second_key: fetch_second,
    }


def get_article(
    session: Session,
    article_id: int,
    username: str | None,
    *,
    raw_json: bool = False,
    comments_sort: comment.CommentSort = comment.DEFAULT_COMMENT_SORT,
) -> _StatusDict:
    """Собирает полную информацию о статье для страницы статьи.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: пользователь, от чьего имени просматривается статья
            (используется для is_liked/is_disliked).
        raw_json: если `True`, возвращает поля `body` и `article_preview` как
            сырые строки `SerializedJson` без `json.loads` (для прямой вставки
            в HTTP-ответ без повторной пересериализации).
        comments_sort: режим сортировки дерева комментариев (`"rating"` или
            `"newest"`).

    Returns:
        Кортеж (`Status`, dict): OK и данные статьи, либо ERROR и `None`.
    """
    status, article_info = article.get(session, article_id)
    if status.is_error or article_info is None:
        return status, None

    status, counts = article.reaction_counts(session, article_id, check_exists=False)
    if status.is_error or counts is None:
        return status, None
    likes_val, dislikes_val = counts

    status, (is_liked_val, is_disliked_val) = article.user_reaction(
        session, article_id, username, check_exists=False
    )
    if status.is_error:
        return status, None

    status, comments_tree = comment.from_article(
        session,
        article_id,
        username,
        check_exists=False,
        comments_sort=comments_sort,
    )
    if status.is_error or comments_tree is None:
        return status, None

    # Считаем comments_count итеративно по уже загруженному дереву вместо
    # отдельного SELECT COUNT(*): это убирает лишний SQL-запрос, гарантирует
    # согласованность счётчика с деревом комментариев под READ COMMITTED и
    # безопасно работает при любой глубине вложенности.
    active_comments_count = 0
    stack: list[dict[str, object]] = list(comments_tree)
    while stack:
        node = stack.pop()
        if not node.get("is_deleted"):
            active_comments_count += 1
        answers_list = node.get("answers")
        if isinstance(answers_list, list):
            stack.extend(answers_list)

    body_value: object = (
        article.SerializedJson(article_info.body)
        if raw_json
        else json.loads(article_info.body)
    )
    preview_value: object = (
        article.SerializedJson(article_info.article_preview)
        if raw_json
        else json.loads(article_info.article_preview)
    )
    data: dict[str, object] = {
        "creation_date": article_info.creation_date,
        "title": article_info.title,
        "body": body_value,
        "article_preview": preview_value,
    }
    accessors: dict[str, _Accessor] = {
        "author_preview": lambda: user.preview(session, article_info.author_username),
        "likes": lambda: (request_status.Status.ok(), likes_val),
        "dislikes": lambda: (request_status.Status.ok(), dislikes_val),
        "rating": lambda: (request_status.Status.ok(), likes_val - dislikes_val),
        "comments_count": lambda: (request_status.Status.ok(), active_comments_count),
        "comments": lambda: (request_status.Status.ok(), comments_tree),
        "is_liked": lambda: (request_status.Status.ok(), is_liked_val),
        "is_disliked": lambda: (request_status.Status.ok(), is_disliked_val),
        "tags": lambda: article.tags(session, article_id, check_exists=False),
    }
    return _collect_fields(accessors, accessors, data)


def post_article(
    session: Session,
    author: str,
    title: str,
    body: Sequence[Mapping[str, object]] | article.SerializedJson,
    article_preview: Mapping[str, object] | article.SerializedJson,
    tags: list[str],
) -> tuple[request_status.Status, int | None]:
    """Публикует новую статью с предсобранным сервером превью и создает её теги.

    Args:
        session: сессия SQLAlchemy.
        author: username автора.
        title: заголовок статьи.
        body: структурированное тело статьи (список блоков или уже
            сериализованный `SerializedJson`).
        article_preview: собранное сервером превью (`{"text", "image"}` или
            `SerializedJson`).
        tags: список тегов статьи.

    Returns:
        Кортеж (`Status`, int): OK и id статьи, либо InvalidParameters и `None`.
    """
    article_id = article.post(
        session=session,
        title=title,
        body=body,
        author=author,
        article_preview=article_preview,
    )
    status = article.add_tags(session=session, tags=tags, article_id=article_id)
    if status.is_error:
        return status, None
    return status, article_id


def update_user_info(
    session: Session, username: str, data: Mapping[str, str]
) -> request_status.Status:
    """Обновляет только те поля профиля пользователя, что переданы в data.

    Args:
        session: сессия SQLAlchemy.
        username: кого обновляем.
        data: словарь изменяемых полей профиля (`avatar`, `nickname`, `description`).

    Returns:
        `Status`: OK (все поля применены) или ошибка первого проблемного поля.
    """
    single_value_updaters = {
        "avatar": user.update_avatar,
        "nickname": user.update_nickname,
        "description": user.update_description,
    }
    for key, raw_value in data.items():
        if key in single_value_updaters:
            status = single_value_updaters[key](session, username, raw_value)
            if status.is_error:
                return status
    return request_status.Status.ok()


def _incorrect_password() -> request_status.Status:
    """Строит ошибку для неверного пароля при действии с собственным аккаунтом.

    Args:
        None

    Returns:
        `Status` с типом Forbidden: 403, а не 401, потому что токен валиден и клиент
        не должен пытаться его обновлять.
    """
    return request_status.Status.error(
        request_status.ErrorType.Forbidden,
        "Incorrect password",
    )


def delete_user(
    session: Session, password: str, username: str
) -> request_status.Status:
    """Удаляет аккаунт, если password верен, и отзывает все его токены, чтобы удалённым
    аккаунтом нельзя было пользоваться в уже открытых сессиях.

    Args:
        session: сессия SQLAlchemy.
        password: текущий пароль пользователя.
        username: имя пользователя.

    Returns:
        `Status`:
            - OK — аккаунт удалён.
            - Forbidden — password неверен.
            - NotFound — пользователь не найден.
    """
    status, is_same = user.check_password(session, password, username=username)
    if status.is_error:
        return status
    if not is_same:
        return _incorrect_password()
    status = user.delete(session, username)
    if status.is_error:
        return status
    auth.revoke_all_tokens(session, username)
    return status


def login(
    session: Session, parameters: Mapping[str, str]
) -> tuple[request_status.Status, dict[str, str] | None]:
    """Проверяет пароль пользователя и выпускает пару токенов авторизации.

    Args:
        session: сессия SQLAlchemy.
        parameters: словарь с полями password и username и/или email.

    Returns:
        Кортеж (`Status`, dict):
            - OK и {"access_token": str, "refresh_token": str} — при успехе.
            - InvalidCredentials и `None` — если пароль не совпадает или пользователь
              с таким username/email не найден (одно и то же сообщение для
              обоих случаев, чтобы не раскрывать существование аккаунта).
    """
    password = parameters["password"]
    # Приводим username к нижнему регистру сразу на входе: логин регистронезависим,
    # а в токены должен записываться канонический username в нижнем регистре.
    username = parameters["username"].lower()
    email = parameters["email"]
    status, authenticated_username = user.authenticate(
        session=session, password=password, username=username, email=email
    )
    if status.is_error:
        return status, None
    if authenticated_username is None:
        return (
            request_status.Status.error(
                request_status.ErrorType.InvalidCredentials,
                "Incorrect login or password",
            ),
            None,
        )
    auth.delete_expired_tokens(session, authenticated_username)
    return request_status.Status.ok(), {
        "access_token": auth.create_access_token(session, authenticated_username),
        "refresh_token": auth.create_refresh_token(session, authenticated_username),
    }


def refresh_session(
    session: Session, refresh_token: str
) -> tuple[request_status.Status, dict[str, str] | None]:
    """Выпускает новую пару токенов взамен действующего refresh token (ротация).

    Args:
        session: сессия SQLAlchemy.
        refresh_token: текущий refresh token.

    Returns:
        Кортеж (`Status`, dict):
            - OK и {"access_token": str, "refresh_token": str} — при успехе;
              переданный refresh_token отзывается и больше не действителен.
            - InvalidToken и `None` — если refresh_token не найден или истёк.
    """
    status, username = auth.resolve_refresh_token(session, refresh_token)
    if status.is_error or username is None:
        return status, None
    # Блокируем строку пользователя и перепроверяем токен уже под блокировкой:
    # при READ COMMITTED повторное чтение видит коммиты параллельных refresh,
    # logout-all, смены пароля и удаления аккаунта, которые завершились до нас.
    rows.lock_user(session, username)
    status, username = auth.resolve_refresh_token(session, refresh_token)
    if status.is_error or username is None:
        return status, None
    auth.delete_expired_tokens(session, username)
    auth.revoke_refresh_token(session, refresh_token)
    return request_status.Status.ok(), {
        "access_token": auth.create_access_token(session, username),
        "refresh_token": auth.create_refresh_token(session, username),
    }


def logout(
    session: Session, username: str, access_token: str, refresh_token: str
) -> request_status.Status:
    """Завершает сессию: проверяет владельца refresh token и отзывает оба токена.

    Args:
        session: сессия SQLAlchemy.
        username: имя пользователя, определённое по access token.
        access_token: access token текущей сессии.
        refresh_token: refresh token текущей сессии.

    Returns:
        `Status`:
            - OK — токены отозваны (access_token отзывается и без refresh_token).
            - Forbidden — refresh_token чужой; ни один токен не отзывается.
    """
    # Блокируем пользователя (FOR UPDATE) для сериализации с /auth/refresh.
    rows.lock_user(session, username)
    # Проверяем владельца до любых удалений, чтобы при чужом токене не затронуть
    # даже собственный access_token (см. decisions/0012-account-security.md).
    owner = auth.get_refresh_token_owner(session, refresh_token)
    if owner is not None and owner != username.lower():
        return request_status.Status.error(
            request_status.ErrorType.Forbidden,
            "Cannot revoke another user's refresh token",
        )
    auth.revoke_access_token(session, access_token)
    auth.revoke_refresh_token(session, refresh_token)
    return request_status.Status.ok()


def change_email(
    session: Session, password: str, new_email: str, username: str
) -> request_status.Status:
    """Меняет email пользователя, если password верен.

    В отличие от change_password, открытые сессии не отзываются: угроза смены
    email по одному украденному токену закрыта проверкой пароля, а разлогинивать
    пользователя при обычной смене почты не нужно (см. decisions/0012).

    Args:
        session: сессия SQLAlchemy.
        password: текущий пароль пользователя.
        new_email: новый email.
        username: имя пользователя.

    Returns:
        `Status`:
            - OK — email успешно изменён.
            - Forbidden — password неверен (или пользователь не найден).
            - Conflict — new_email занят другим пользователем.
    """
    status, is_same = user.check_password(session, password, username=username)
    if status.is_error:
        return status
    if not is_same:
        return _incorrect_password()
    return user.update_email(session, username, new_email)


def change_password(
    session: Session, previous_password: str, new_password: str, username: str
) -> request_status.Status:
    """Меняет пароль пользователя, если previous_password верен, и отзывает
    все его токены (чтобы остальные сессии/устройства разлогинились).

    Args:
        session: сессия SQLAlchemy.
        previous_password: текущий пароль пользователя.
        new_password: новый пароль.
        username: имя пользователя.

    Returns:
        `Status`:
            - OK — пароль успешно изменен.
            - Forbidden — previous_password неверен.
            - NotFound — пользователь не найден.
    """
    status, is_same = user.check_password(session, previous_password, username=username)
    if status.is_error:
        return status
    if not is_same:
        return _incorrect_password()
    status = user.change_password(session, new_password, username)
    if status.is_error:
        return status
    auth.revoke_all_tokens(session, username)
    return status


def add_comment(
    session: Session, article_id: int, parent: int, comment_text: str, username: str
) -> tuple[request_status.Status, int | None]:
    """Добавляет комментарий (или ответ на комментарий) к статье.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        parent: id родительского комментария или -1 для комментария верхнего уровня.
        comment_text: текст комментария.
        username: автор комментария.

    Returns:
        Кортеж (`Status`, int):
            - OK и id созданного комментария — при успехе.
            - NotFound и `None` — если статьи нет: она указана в URL, поэтому
              это 404, а не падение на внешнем ключе с кодом 500.
            - InvalidParameters и `None` — если parent не найден или удалён.
    """
    if article.is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None
    return comment.add(session, article_id, parent, comment_text, username)


def get_comment_data(
    session: Session,
    comment_id: int,
    username: str | None,
    requested_data: Sequence[str],
) -> _StatusDict:
    """Собирает выбранные поля данных о комментарии.

    Args:
        session: сессия SQLAlchemy.
        comment_id: id комментария.
        username: пользователь, от чьего имени запрашиваются данные (для
            is_liked/is_disliked).
        requested_data: список запрашиваемых полей (likes, dislikes, rating,
            creation_date, is_liked, is_disliked).

    Returns:
        Кортеж (`Status`, dict):
            - OK и словарь с запрошенными полями.
            - OK и {"is_deleted": True} — если комментарий удалён: вместо данных
              отдаётся только статус, как заглушка в дереве комментариев.
            - NotFound и `None` — если комментария нет или удалена его статья.
    """
    # Один SELECT к comments JOIN articles проверяет существование комментария и
    # его статьи, отличает мягко удалённую заглушку и сразу приносит creation_date.
    status, header = comment.get_status_and_creation_date(session, comment_id)
    if status.is_error or header is None:
        return status, None
    is_deleted, cached_creation_date = header
    if is_deleted:
        return request_status.Status.ok(), {"is_deleted": True}

    unique_keys = list(dict.fromkeys(requested_data))
    status, reaction_map = _reaction_accessors(
        unique_keys,
        lambda: comment.likes_count(session, comment_id, check_exists=False),
        lambda: comment.dislikes_count(session, comment_id, check_exists=False),
        lambda: comment.reaction_counts(session, comment_id, check_exists=False),
    )
    if status.is_error or reaction_map is None:
        return status, None
    status, user_reaction_map = _pair_accessors(
        unique_keys,
        "is_liked",
        "is_disliked",
        lambda: comment.is_liked(session, comment_id, username, check_exists=False),
        lambda: comment.is_disliked(session, comment_id, username, check_exists=False),
        lambda: comment.user_reaction(
            session, comment_id, username, check_exists=False
        ),
    )
    if status.is_error or user_reaction_map is None:
        return status, None
    accessors: dict[str, _Accessor] = {
        **reaction_map,
        **user_reaction_map,
        "creation_date": lambda: (request_status.Status.ok(), cached_creation_date),
    }
    data: dict[str, object] = {}
    return _collect_fields(accessors, unique_keys, data)


def get_article_data(
    session: Session,
    article_id: int,
    username: str | None,
    requested_data: Sequence[str],
) -> _StatusDict:
    """Собирает выбранные поля данных о статье.

    Args:
        session: сессия SQLAlchemy.
        article_id: id статьи.
        username: пользователь, от чьего имени запрашиваются данные (для
            is_liked/is_disliked).
        requested_data: список запрашиваемых полей (likes, dislikes, rating,
            comments_count, creation_date, tags, is_liked, is_disliked).

    Returns:
        Кортеж (`Status`, dict):
            - OK и словарь с запрошенными полями.
            - NotFound и `None` — если статьи нет.
    """
    # Проверка существования выполняется один раз: если запрошена creation_date,
    # читаем её тем же запросом (без Article.body), иначе проверяем только id.
    unique_keys = list(dict.fromkeys(requested_data))
    cached_creation_date: int | None = None
    if "creation_date" in unique_keys:
        status, cached_creation_date = article.creation_date(session, article_id)
        if status.is_error:
            return status, None
    elif article.is_article_not_exist(session, article_id):
        return request_status.not_found("article with id", article_id), None

    status, reaction_map = _reaction_accessors(
        unique_keys,
        lambda: article.likes_count(session, article_id, check_exists=False),
        lambda: article.dislikes_count(session, article_id, check_exists=False),
        lambda: article.reaction_counts(session, article_id, check_exists=False),
    )
    if status.is_error or reaction_map is None:
        return status, None
    status, user_reaction_map = _pair_accessors(
        unique_keys,
        "is_liked",
        "is_disliked",
        lambda: article.is_liked(session, article_id, username, check_exists=False),
        lambda: article.is_disliked(session, article_id, username, check_exists=False),
        lambda: article.user_reaction(
            session, article_id, username, check_exists=False
        ),
    )
    if status.is_error or user_reaction_map is None:
        return status, None

    accessors: dict[str, _Accessor] = {
        **reaction_map,
        **user_reaction_map,
        "comments_count": lambda: article.comments_count(
            session, article_id, check_exists=False
        ),
        "creation_date": lambda: (request_status.Status.ok(), cached_creation_date),
        "tags": lambda: article.tags(session, article_id, check_exists=False),
    }
    data: dict[str, object] = {}
    return _collect_fields(accessors, unique_keys, data)


def get_user_data(
    session: Session, username: str, requested_data: Sequence[str]
) -> _StatusDict:
    """Собирает выбранные поля данных о пользователе.

    Args:
        session: сессия SQLAlchemy.
        username: чей профиль запрашивается.
        requested_data: список запрашиваемых полей (avatar, name_history,
            sub_tags, blocked_tags, sub_users, blocked_users, nickname, email,
            description, creation_date, rating, nickname_change_available_at).

    Returns:
        Кортеж (`Status`, dict):
            - OK и словарь с запрошенными полями.
            - NotFound и `None` — если пользователь не найден или удалён.
    """
    # Одним SELECT проверяем существование пользователя (в т.ч. при
    # requested_data=[]) и вычитываем все запрошенные скалярные поля User.
    unique_keys = list(dict.fromkeys(requested_data))
    status, scalar_values = user.get_scalar_fields(session, username, unique_keys)
    if status.is_error or scalar_values is None:
        return status, None
    status, tag_relation_map = _pair_accessors(
        unique_keys,
        "sub_tags",
        "blocked_tags",
        lambda: user.get_sub_tag(session, username, check_exists=False),
        lambda: user.get_blacklist_tag(session, username, check_exists=False),
        lambda: user.get_tag_relations(session, username, check_exists=False),
    )
    if status.is_error or tag_relation_map is None:
        return status, None
    status, user_relation_map = _pair_accessors(
        unique_keys,
        "sub_users",
        "blocked_users",
        lambda: user.get_sub_user(session, username, check_exists=False),
        lambda: user.get_blacklist_user(session, username, check_exists=False),
        lambda: user.get_user_relations(session, username, check_exists=False),
    )
    if status.is_error or user_relation_map is None:
        return status, None
    accessors: dict[str, _Accessor] = {
        **tag_relation_map,
        **user_relation_map,
        "avatar": lambda: (request_status.Status.ok(), scalar_values["avatar"]),
        "name_history": lambda: user.get_name_history(
            session, username, check_exists=False
        ),
        "nickname": lambda: (request_status.Status.ok(), scalar_values["nickname"]),
        "email": lambda: (request_status.Status.ok(), scalar_values["email"]),
        "description": lambda: (
            request_status.Status.ok(),
            scalar_values["description"],
        ),
        "creation_date": lambda: (
            request_status.Status.ok(),
            scalar_values["creation_date"],
        ),
        "nickname_change_available_at": lambda: (
            request_status.Status.ok(),
            scalar_values["nickname_change_available_at"],
        ),
        "rating": lambda: user.get_rating(session, username, check_exists=False),
    }
    data: dict[str, object] = {}
    return _collect_fields(accessors, unique_keys, data)


def feed_get(
    session: Session,
    username: str | None,
    limit: int,
    cursor: article_feed.FeedCursor | None,
    feed: article_feed.FeedKind,
    include: _FilterMap,
    exclude: _FilterMap,
    *,
    period: article_feed.PopularPeriod = article_feed.POPULAR_DEFAULT_PERIOD,
    lower_date: int | None = None,
    upper_date: int | None = None,
    lower_rating: int | None = None,
    upper_rating: int | None = None,
    raw_json: bool = False,
) -> _StatusDict:
    """Собирает порцию одной из трёх лент статей с keyset/cursor-пагинацией и
    пакетной загрузкой превью.

    Args:
        session: сессия SQLAlchemy.
        username: пользователь, для которого формируется лента (`None` для гостя).
        limit: максимальное число статей в ответе.
        cursor: позиция keyset-пагинации или `None` для начала ленты.
        feed: вид ленты — `"popular"`, `"new"` или `"personal"`.
        include: словарь с ключами "tags"/"authors" для включающего фильтра.
        exclude: словарь с ключами "tags"/"authors" для исключающего фильтра.
        period: период скользящего окна для `feed == "popular"` (по умолчанию `"week"`).
        lower_date: нижняя включительная граница `creation_date` (мс) или `None`.
        upper_date: верхняя включительная граница `creation_date` (мс) или `None`.
        lower_rating: нижняя включительная граница `rating` или `None`.
        upper_rating: верхняя включительная граница `rating` или `None`.
        raw_json: если `True`, оставляет `article_preview` в элементах ленты в
            виде `SerializedJson` без `json.loads` для прямой вставки в HTTP-ответ.

    Returns:
        Кортеж (`Status`, dict) — OK и словарь
        `{"articles", "next_cursor", "has_more"}`.
    """
    article_ids, next_cursor, has_more = article.feed_get(
        session,
        username,
        limit,
        cursor,
        feed,
        include,
        exclude,
        period=period,
        lower_date=lower_date,
        upper_date=upper_date,
        lower_rating=lower_rating,
        upper_rating=upper_rating,
    )

    previews_by_id = article.previews_by_ids(
        session, article_ids, username, raw_json=raw_json
    )
    # Статьи, мягко удалённые под READ COMMITTED между выборкой ID и пакетной
    # загрузкой превью, отсутствуют в previews_by_id и пропускаются без 404.
    articles = [
        previews_by_id[article_id]
        for article_id in article_ids
        if article_id in previews_by_id
    ]
    return request_status.Status.ok(), {
        "articles": articles,
        "next_cursor": next_cursor,
        "has_more": has_more,
    }
