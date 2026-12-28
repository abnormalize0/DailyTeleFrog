"""
Этот файл служит для хранения API-методов пути /users/me: чтение (GET), частичное
обновление (PATCH) и удаление (DELETE) собственного профиля авторизованного
пользователя.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import (
    UserMeDataResponse,
    UsersMeDeleteRequest,
    UsersMeGetQuery,
    UsersMePatchRequest,
)
from ..shared import (
    app,
    get_session,
    parse_body,
    parse_query,
    problem_response,
    require_auth,
)

register_contract(
    RouteContract(
        path="/users/me",
        method="get",
        operation_id="users_me_get",
        summary="Получить выбранные поля профиля текущего пользователя",
        tag="users",
        auth="required",
        query_model=UsersMeGetQuery,
        response_model=UserMeDataResponse,
        success_status=200,
    )
)

register_contract(
    RouteContract(
        path="/users/me",
        method="patch",
        operation_id="users_me_patch",
        summary="Частично обновить профиль текущего пользователя",
        tag="users",
        auth="required",
        body_model=UsersMePatchRequest,
        success_status=204,
        error_types=(ErrorType.Conflict, ErrorType.TooManyRequests),
    )
)

register_contract(
    RouteContract(
        path="/users/me",
        method="delete",
        operation_id="users_me_delete",
        summary="Удалить аккаунт текущего пользователя",
        tag="users",
        auth="required",
        body_model=UsersMeDeleteRequest,
        success_status=204,
        error_types=(ErrorType.Forbidden,),
    )
)


@app.route("/users/me", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_me_get() -> ResponseReturnValue:
    """Возвращает выбранные поля данных собственного профиля авторизованного
    пользователя.

    Принимает:
        - requested_data (list, query-строка, обязательно, см.
          schemas.UsersMeGetQuery) — запрашиваемые поля, параметр повторяется:
          ?requested_data=nickname&requested_data=email. Допустимые значения:
          nickname, email, name_history, avatar, sub_tags, blocked_tags, sub_users,
          blocked_users, description, creation_date, rating,
          nickname_change_available_at.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чей профиль возвращается.

    Отдает:
        200 и JSON с одним ключом на каждое поле из requested_data: nickname (str),
        email (str), name_history (list[str] — прежние nickname пользователя без
        повторов и порядка; текущий nickname здесь только если пользователь к нему
        вернулся), avatar (str | None), sub_tags/blocked_tags (list[str]),
        sub_users/blocked_users (list[str] — username'ы), description (str | None),
        creation_date (int, мс с 1970 года), rating (int),
        nickname_change_available_at (int | None — мс с 1970 года, когда снова
        станет доступна смена nickname, либо null, если менять можно прямо сейчас).

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.UsersMeGetQuery.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.

    Контракт:
        Метод только читает данные, побочных эффектов не имеет. Поле возвращается в
        ответе, только если оно явно запрошено в requested_data. Всегда возвращает
        данные владельца токена — посмотреть чужой приватный профиль через этот
        метод нельзя (публичное превью автора отдаётся вместе со статьёй).
    """
    query, error = parse_query(UsersMeGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status, data = backend.get_user_data(session, username, query.requested_data)
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if data is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return UserMeDataResponse.model_validate(data).model_dump(
            mode="json", exclude_unset=True
        )


@app.route("/users/me", methods=["PATCH"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_me_patch() -> ResponseReturnValue:
    """Частично обновляет поля профиля авторизованного пользователя: только те поля,
    что переданы в запросе.

    Принимает (JSON-тело запроса, см. schemas.UsersMePatchRequest):
        - nickname (str, опционально).
        - avatar (str, опционально).
        - description (str, опционально).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чьи данные обновляются.

    Отдает:
        204 без тела.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.UsersMePatchRequest (включая запрет крайних пробельных/невидимых
          символов в nickname).
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 409 /errors/conflict — если новый nickname закреплён за другим
          пользователем (текущий или прошлый ник, в т.ч. удалённого аккаунта).
        - 429 /errors/too-many-requests — если с прошлой смены nickname на другой
          прошло меньше 7 дней (содержит заголовок Retry-After в секундах;
          приоритет выше 409).

    Контракт:
        Повторный запрос с прежним nickname и смена только регистра/диакритики
        текущего nickname не ограничиваются 7-дневным таймером и не запускают его.
        Смена на другой nickname (включая возврат к своему прошлому) разрешена не
        чаще 1 раза в 7 дней (первая смена после регистрации доступна сразу),
        навсегда закрепляет новый nickname за пользователем и добавляет прежний в
        name_history (см. decisions/0034-nickname-uniqueness-and-cooldown.md).
        Обрабатываются только переданные в запросе поля, остальные остаются без
        изменений. Весь запрос применяется атомарно: при ошибке ни одно изменение
        из этого запроса не сохраняется.
    """
    payload, error = parse_body(UsersMePatchRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    patch_data = payload.model_dump(exclude_unset=True)
    with get_session() as session:
        # Сериализуем изменение профиля с отзывом сессий и параллельными
        # сменами nickname, чтобы не потерять историю имён и не пропустить
        # запись после отзыва токена (см. decisions/0009-api-atomicity.md).
        username, auth_error = require_auth(session, lock_user=True)
        if auth_error is not None:
            session.rollback()
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = backend.update_user_info(session, username, patch_data)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204


@app.route("/users/me", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_me_delete() -> ResponseReturnValue:
    """Удаляет аккаунт авторизованного пользователя.

    Принимает (JSON-тело запроса, см. schemas.UsersMeDeleteRequest):
        - password (str, обязательно) — текущий пароль: одного токена недостаточно,
          чтобы украденная сессия не могла уничтожить аккаунт.

        Заголовок Authorization: Bearer <access_token> (обязательно) — определяет,
        чей аккаунт удаляется.

    Отдает:
        204 без тела.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.UsersMeDeleteRequest.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если password неверен.

    Контракт:
        Удаление мягкое (см. decisions/0005-soft-delete.md): войти в аккаунт больше
        нельзя, все токены отозваны, подписки и блокировки других пользователей на него
        сняты, username, email и все использованные nickname остаются занятыми.
        Статьи и комментарии аккаунта остаются доступны, в author_preview вместо
        его данных отдаётся is_deleted (True). Повторный вызов даст 401, потому
        что токен уже отозван: идемпотентность DELETE здесь недостижима.
    """
    payload, error = parse_body(UsersMeDeleteRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = require_auth(session, lock_user=True)
        if auth_error is not None:
            session.rollback()
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = backend.delete_user(session, payload.password, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
