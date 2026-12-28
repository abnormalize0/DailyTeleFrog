"""
Этот файл служит для хранения API-методов пути /comments/{id}/dislike: дизлайк
комментария как ресурс, который ставится через PUT и снимается через DELETE.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ...db import comment
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..shared import app, get_session, problem_response, require_auth, require_no_params

register_contract(
    RouteContract(
        path="/comments/<int:comment_id>/dislike",
        method="put",
        operation_id="comments_dislike_put",
        summary="Поставить дизлайк комментарию",
        tag="comments",
        auth="required",
        success_status=204,
        error_types=(ErrorType.Forbidden, ErrorType.NotFound),
    )
)

register_contract(
    RouteContract(
        path="/comments/<int:comment_id>/dislike",
        method="delete",
        operation_id="comments_dislike_delete",
        summary="Снять дизлайк с комментария",
        tag="comments",
        auth="required",
        success_status=204,
        error_types=(ErrorType.NotFound,),
    )
)


@app.route("/comments/<int:comment_id>/dislike", methods=["PUT"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_comments_dislike_put(comment_id: int) -> ResponseReturnValue:
    """Ставит дизлайк авторизованного пользователя на комментарий.

    Принимает:
        - comment_id (int, в пути) — id комментария.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, кто ставит дизлайк.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело
          запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если вызывающий является автором комментария.
        - 404 /errors/not-found — если комментария не существует.

    Контракт:
        Идемпотентен: повторный вызов ничего не меняет и тоже отдаёт 204.
        Существующий лайк этого же пользователя снимается автоматически
        (лайк и дизлайк взаимоисключающие).
    """
    error = require_no_params()
    if error:
        return error
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = comment.dislike(session, comment_id, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204


@app.route("/comments/<int:comment_id>/dislike", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_comments_dislike_delete(comment_id: int) -> ResponseReturnValue:
    """Снимает дизлайк авторизованного пользователя с комментария.

    Принимает:
        - comment_id (int, в пути) — id комментария.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чей дизлайк снимается.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело
          запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 404 /errors/not-found — если комментария не существует.

    Контракт:
        Идемпотентен: если дизлайка нет, это не ошибка, ответ тоже 204.
    """
    error = require_no_params()
    if error:
        return error
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = comment.remove_dislike(session, comment_id, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
