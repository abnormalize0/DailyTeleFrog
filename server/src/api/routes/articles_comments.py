"""
Этот файл служит для хранения API-метода POST /articles/{id}/comments —
добавление комментария или ответа на комментарий.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import ArticlesCommentsPostRequest, CommentCreateResponse
from ..shared import (
    app,
    get_session,
    parse_body,
    problem_response,
    require_auth,
)

register_contract(
    RouteContract(
        path="/articles/<int:article_id>/comments",
        method="post",
        operation_id="articles_comments_post",
        summary="Добавить комментарий к статье",
        tag="comments",
        auth="required",
        body_model=ArticlesCommentsPostRequest,
        response_model=CommentCreateResponse,
        success_status=201,
        response_headers=(("Location", "Относительный URI созданного комментария"),),
        error_types=(ErrorType.InvalidParameters, ErrorType.NotFound),
    )
)


@app.route("/articles/<int:article_id>/comments", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_comments_post(article_id: int) -> ResponseReturnValue:
    """Добавляет комментарий (или ответ на комментарий) к статье от имени
    авторизованного пользователя.

    Принимает:
        - article_id (int, в пути) — id статьи, к которой оставляют комментарий.
        JSON-тело запроса, см. schemas.ArticlesCommentsPostRequest:
        - text (str, обязательно) — текст комментария.
        - parent (int, обязательно) — id комментария этой же статьи, на который
          отвечают, либо -1, если это комментарий верхнего уровня (не ответ).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет автора комментария.

    Отдает:
        201, заголовок Location с путём комментария и JSON:
        - id (int) — id созданного комментария.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.ArticlesCommentsPostRequest, либо parent не равен -1 и не ссылается
          на существующий неудалённый комментарий именно этой статьи.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 404 /errors/not-found — если статьи не существует или она удалена.

    Контракт:
        Комментарий создается с creation_date, выставленным сервером (текущее время
        в миллисекундах с 1970 года).
    """
    payload, error = parse_body(ArticlesCommentsPostRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status, comment_id = backend.add_comment(
            session=session,
            article_id=article_id,
            username=username,
            comment_text=payload.text,
            parent=payload.parent,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if comment_id is None:
            raise RuntimeError("Unreachable")

        session.commit()
        response_body = CommentCreateResponse(id=comment_id).model_dump(mode="json")
        return response_body, 201, {"Location": f"/comments/{comment_id}"}
