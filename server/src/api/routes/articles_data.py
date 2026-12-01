"""
Этот файл служит для хранения API-метода GET /articles/{id}/data — выбранные поля
данных о статье.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import ArticleDataResponse, ArticlesDataGetQuery
from ..shared import (
    app,
    get_session,
    optional_auth,
    parse_query,
    problem_response,
)

register_contract(
    RouteContract(
        path="/articles/<int:article_id>/data",
        method="get",
        operation_id="articles_data_get",
        summary="Получить выбранные поля данных о статье",
        tag="articles",
        auth="optional",
        query_model=ArticlesDataGetQuery,
        response_model=ArticleDataResponse,
        success_status=200,
        error_types=(ErrorType.NotFound,),
    )
)


@app.route("/articles/<int:article_id>/data", methods=["GET"])
@safe_api
@log_request
@log.timer(config.log_server_api)
def api_articles_data_get(article_id: int) -> ResponseReturnValue:
    """Возвращает выбранные поля данных о статье.

    Принимает:
        - article_id (int, в пути) — id статьи.
        - requested_data (list, query-строка, обязательно, см.
          schemas.ArticlesDataGetQuery) — запрашиваемые поля, параметр повторяется:
          ?requested_data=likes&requested_data=rating. Допустимые значения: likes,
          dislikes, rating, comments_count, creation_date, tags, is_liked,
          is_disliked.

        Заголовок Authorization: Bearer <access_token> (опционально) — если
        передан и валиден, используется для is_liked/is_disliked; если не
        передан, эти поля всегда False.

    Отдает:
        200 и JSON с одним ключом на каждое поле из requested_data: likes (int),
        dislikes (int), rating (int = likes - dislikes), comments_count (int),
        creation_date (int, мс с 1970 года), tags (list[str]), is_liked (bool),
        is_disliked (bool).

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.ArticlesDataGetQuery.
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          токен не найден или истёк.
        - 404 /errors/not-found — если статьи не существует.

    Контракт:
        Метод только читает данные, побочных эффектов не имеет. Поле возвращается в
        ответе, только если оно явно запрошено в requested_data.
    """
    query, error = parse_query(ArticlesDataGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = optional_auth(session)
        if auth_error:
            return auth_error
        status, data = backend.get_article_data(
            session,
            article_id,
            username,
            query.requested_data,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if data is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return ArticleDataResponse.model_validate(data).model_dump(
            mode="json", exclude_unset=True
        )
