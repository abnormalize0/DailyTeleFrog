"""
Этот файл служит для хранения API-методов пути /comments/{id}: выбранные поля
данных о комментарии (GET) и его удаление автором статьи (DELETE).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...db import comment as comment_db
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import CommentDataResponse, CommentsItemGetQuery
from ..shared import (
    app,
    get_session,
    optional_auth,
    parse_query,
    problem_response,
    require_auth,
    require_no_params,
)

register_contract(
    RouteContract(
        path="/comments/<int:comment_id>",
        method="get",
        operation_id="comments_item_get",
        summary="Получить выбранные поля данных о комментарии",
        tag="comments",
        auth="optional",
        query_model=CommentsItemGetQuery,
        response_model=CommentDataResponse,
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
    """Возвращает выбранные поля данных о комментарии.

    Принимает:
        - comment_id (int, в пути) — id комментария.
        - requested_data (list, query-строка, обязательно, см.
          schemas.CommentsItemGetQuery) — запрашиваемые поля, параметр повторяется:
          ?requested_data=likes&requested_data=rating. Допустимые значения: likes,
          dislikes, rating, creation_date, is_liked, is_disliked.

        Заголовок Authorization: Bearer <access_token> (опционально) — если
        передан и валиден, используется для is_liked/is_disliked; если не
        передан, эти поля всегда False.

    Отдает:
        200 и JSON с одним ключом на каждое поле из requested_data: likes (int),
        dislikes (int), rating (int = likes - dislikes), creation_date (int, мс с
        1970 года), is_liked (bool), is_disliked (bool). Если комментарий удалён,
        вместо этих полей только is_deleted (True).

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.CommentsItemGetQuery.
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          токен не найден или истёк.
        - 404 /errors/not-found — если комментария не существует или удалена его
          статья.

    Контракт:
        Метод только читает данные, побочных эффектов не имеет. Поле возвращается в
        ответе, только если оно явно запрошено в requested_data.
    """
    query, error = parse_query(CommentsItemGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = optional_auth(session)
        if auth_error:
            return auth_error
        status, data = backend.get_comment_data(
            session,
            comment_id,
            username,
            query.requested_data,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if data is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return CommentDataResponse.model_validate(data).model_dump(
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
