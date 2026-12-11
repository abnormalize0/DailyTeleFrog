"""
Этот файл служит для хранения API-методов пути /comments/{id}: полная информация
о комментарии (GET) и его удаление автором статьи (DELETE).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ...db import comment as comment_db
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import CommentItemResponse
from ..shared import (
    app,
    get_session,
    optional_auth,
    problem_response,
    require_auth,
    require_no_params,
)

register_contract(
    RouteContract(
        path="/comments/<int:comment_id>",
        method="get",
        operation_id="comments_item_get",
        summary="Получить полную информацию о комментарии",
        tag="comments",
        auth="optional",
        response_model=CommentItemResponse,
        success_status=200,
        error_types=(ErrorType.NotFound,),
    )
)

register_contract(
    RouteContract(
        path="/comments/<int:comment_id>",
        method="delete",
        operation_id="comments_item_delete",
        summary="Удалить комментарий",
        tag="comments",
        auth="required",
        success_status=204,
        error_types=(ErrorType.Forbidden, ErrorType.NotFound),
    )
)


@app.route("/comments/<int:comment_id>", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_comments_item_get(comment_id: int) -> ResponseReturnValue:
    """Возвращает полную информацию о комментарии (ресурс по Location).

    Принимает:
        - comment_id (int, в пути) — id комментария.

        Заголовок Authorization: Bearer <access_token> (опционально) — если
        передан и валиден, используется для is_liked/is_disliked; если не
        передан, эти поля всегда False.

    Отдает:
        200 и плоский JSON-объект комментария (без поддерева answers; см.
        decisions/0029-comment-resource-get-contract.md):
        - id (int), article_id (int), parent_id (int, -1 для верхнего уровня),
          is_deleted (bool).
        - Для неудалённого комментария также: author_preview (avatar, nickname,
          description, username, is_deleted=False, либо {"is_deleted": True} для
          удалённого аккаунта), text (str), creation_date (int, мс с 1970 года),
          likes (int), dislikes (int), rating (int = likes - dislikes),
          is_liked (bool), is_disliked (bool).
        - Для мягко удалённого комментария (при неудалённой статье) — только
          структурная заглушка {id, article_id, parent_id, is_deleted: True}.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело
          запроса.
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          токен не найден или истёк.
        - 404 /errors/not-found — если комментария не существует или удалена его
          статья.

    Контракт:
        Метод только читает данные, побочных эффектов не имеет. Для точечного
        запроса счётчиков используется GET /comments/{id}/data.
    """
    error = require_no_params()
    if error:
        return error
    with get_session() as session:
        username, auth_error = optional_auth(session)
        if auth_error:
            return auth_error
        status, data = comment_db.get(session, comment_id, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if data is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return CommentItemResponse.model_validate(data).model_dump(
            mode="json", exclude_unset=True
        )


@app.route("/comments/<int:comment_id>", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_comments_item_delete(comment_id: int) -> ResponseReturnValue:
    """Удаляет комментарий под статьёй авторизованного автора.

    Принимает:
        - comment_id (int, в пути) — id комментария.

        Заголовок Authorization: Bearer <access_token> (обязательно) — вызывающий
        должен быть автором статьи, к которой относится комментарий.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело
          запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если вызывающий не автор статьи (в том числе
          если это автор самого комментария).
        - 404 /errors/not-found — если комментария нет, удалена его статья, либо
          комментарий уже удалён и вызывающий не автор статьи.

    Контракт:
        Удаление мягкое (см. decisions/0005-soft-delete.md и
        decisions/0016-comments-inline-and-author-bans.md): в дереве комментариев
        остаётся заглушка без автора и текста, ответы на комментарий сохраняются.
        Отвечать на удалённый комментарий и ставить на него реакции нельзя. Повторный
        вызов автором статьи не считается ошибкой.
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
        status = comment_db.delete(session, comment_id, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
