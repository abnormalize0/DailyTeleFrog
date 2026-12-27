"""
Этот файл служит для хранения API-метода «Своей ленты» (`GET /articles/personal`).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ..registry import RouteContract, register_contract
from ..schemas import ArticlesFeedResponse, ArticlesPersonalGetQuery
from ..shared import (
    app,
    get_session,
    parse_query,
    problem_response,
    require_auth,
)
from .articles import build_feed_response, extract_feed_filters

register_contract(
    RouteContract(
        path="/articles/personal",
        method="get",
        operation_id="articles_personal_get",
        summary="Получить «Свою ленту» по подпискам",
        tag="articles",
        auth="required",
        query_model=ArticlesPersonalGetQuery,
        response_model=ArticlesFeedResponse,
        success_status=200,
    )
)


@app.route("/articles/personal", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_personal_get() -> ResponseReturnValue:
    """Возвращает порцию «Своей ленты» (`creation_date DESC, id DESC`) по подпискам.

    Принимает (query-строка, см. schemas.ArticlesPersonalGetQuery и decisions/0035;
    списочные фильтры передаются повторением параметра: ?include_tags=a&include_tags=b):
        - limit (int, опционально, по умолчанию 20, от 1 до 50) — максимальное
          число статей в ответе.
        - cursor (str, опционально) — opaque курсор из поля `next_cursor`
          предыдущего ответа; должен соответствовать «Своей ленте».
        - upper_date, lower_date (int, опционально) — включительные верхняя и
          нижняя границы `creation_date` (мс с 1970 года).
        - upper_rating, lower_rating (int, опционально) — включительные верхняя
          и нижняя границы `rating`.
        - include_tags, include_authors (list, опционально) — ограничивают выборку:
          include_tags — статья должна содержать ВСЕ перечисленные теги (без
          ведущих и хвостовых пробельных/невидимых символов);
          include_authors — автор статьи должен быть одним из перечисленных.
        - exclude_tags, exclude_authors (list, опционально) — исключают статьи с
          любым из перечисленных тегов или авторов.

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет пользователя, по чьим подпискам и чёрным спискам строится лента.

    Отдает:
        200 и JSON:
        - articles (list) — список превью статей в порядке `creation_date DESC, id DESC`
          от авторов или с тегами, на которые подписан пользователь; при отсутствии
          подписок возвращается пустой список `[]`.
        - next_cursor (str | None) — курсор для следующей порции ленты; `None`,
          если `has_more` равен `False`.
        - has_more (bool) — есть ли ещё статьи после текущей порции.

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.ArticlesPersonalGetQuery (включая `lower_date > upper_date`,
          `lower_rating > upper_rating`, передачу `period`, битый или чужой `cursor`).
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.

    Контракт:
        В выборку попадают только активные статьи, автор которых или хотя бы один
        тег которых входит в подписки пользователя (объединение `OR` без дубликатов).
        Глобальный чёрный список пользователя (авторы и теги) имеет строгий
        приоритет над подписками и фильтрами включения; подписки и ЧС читаются
        согласованно в едином MVCC-снимке. В фильтрах по авторам удалённые
        аккаунты трактуются как несуществующие.
    """
    query, error = parse_query(ArticlesPersonalGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")

    include, exclude = extract_feed_filters(query)
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status, feed = backend.feed_get(
            session,
            username,
            query.limit,
            query.parsed_cursor(),
            "personal",
            include,
            exclude,
            lower_date=query.lower_date,
            upper_date=query.upper_date,
            lower_rating=query.lower_rating,
            upper_rating=query.upper_rating,
            raw_json=True,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if feed is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return build_feed_response(feed)
