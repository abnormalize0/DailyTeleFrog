"""
Этот файл служит для хранения API-метода GET /comments/{id}/data — выбранные
поля данных о комментарии (по симметрии с GET /articles/{id}/data).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import CommentDataResponse, CommentsDataGetQuery
from ..shared import (
    app,
    get_session,
    optional_auth,
    parse_query,
    problem_response,
)

register_contract(
    RouteContract(
        path="/comments/<int:comment_id>/data",
        method="get",
        operation_id="comments_data_get",
        summary="Получить выбранные поля данных о комментарии",
        tag="comments",
        auth="optional",
        query_model=CommentsDataGetQuery,
        response_model=CommentDataResponse,
        success_status=200,
        error_types=(ErrorType.NotFound,),
    )
)


@app.route("/comments/<int:comment_id>/data", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_comments_data_get(comment_id: int) -> ResponseReturnValue:
    """Возвращает выбранные поля данных о комментарии.

    Принимает:
        - comment_id (int, в пути) — id комментария.
        - requested_data (list, query-строка, обязательно, см.
          schemas.CommentsDataGetQuery) — запрашиваемые поля, параметр повторяется:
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
          schemas.CommentsDataGetQuery.
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          токен не найден или истёк.
        - 404 /errors/not-found — если комментария не существует или удалена его
          статья.

    Контракт:
        Метод только читает данные, побочных эффектов не имеет. Поле возвращается в
        ответе, только если оно явно запрошено в requested_data.
    """
    query, error = parse_query(CommentsDataGetQuery)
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
