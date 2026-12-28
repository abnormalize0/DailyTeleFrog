"""
Этот файл служит для хранения API-метода ленты «Новая» (`GET /articles/new`).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ..registry import RouteContract, register_contract
from ..schemas import ArticlesFeedResponse, ArticlesNewGetQuery
from ..shared import (
    app,
    get_session,
    optional_auth,
    parse_query,
    problem_response,
)
from .articles import build_feed_response, extract_feed_filters

register_contract(
    RouteContract(
        path="/articles/new",
        method="get",
        operation_id="articles_new_get",
        summary="Получить ленту «Новая»",
        tag="articles",
        auth="optional",
        query_model=ArticlesNewGetQuery,
        response_model=ArticlesFeedResponse,
        success_status=200,
    )
)


@app.route("/articles/new", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_new_get() -> ResponseReturnValue:
    """Возвращает порцию ленты «Новая» (`creation_date DESC, id DESC`).

    Принимает (query-строка, см. schemas.ArticlesNewGetQuery и decisions/0035;
    списочные фильтры передаются повторением параметра: ?include_tags=a&include_tags=b):
        - limit (int, опционально, по умолчанию 20, от 1 до 50) — максимальное
          число статей в ответе.
        - cursor (str, опционально) — opaque курсор из поля `next_cursor`
          предыдущего ответа; должен соответствовать ленте «Новая».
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

        Заголовок Authorization: Bearer <access_token> (опционально) — если
        передан и валиден, применяется глобальный чёрный список пользователя и
        возвращаются его личные `is_liked`/`is_disliked`; без заголовка лента
        формируется как для гостя.

    Отдает:
        200 и JSON:
        - articles (list) — список превью статей (`creation_date DESC, id DESC`).
        - next_cursor (str | None) — курсор для следующей порции ленты; `None`,
          если `has_more` равен `False`.
        - has_more (bool) — есть ли ещё статьи после текущей порции.

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.ArticlesNewGetQuery (включая `lower_date > upper_date`,
          `lower_rating > upper_rating`, передачу `period`, битый или чужой `cursor`).
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          пуст, имеет неверный формат или токен не найден/истёк.

    Контракт:
        Для авторизованного пользователя всегда исключаются статьи авторов и тегов
        из его чёрного списка (приоритет над `include_authors`/`include_tags`).
        В фильтрах по авторам удалённые аккаунты трактуются как несуществующие, а
        их статьи в общей ленте отображаются с обезличенным `author_preview`.
    """
    query, error = parse_query(ArticlesNewGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")

    include, exclude = extract_feed_filters(query)
    with get_session() as session:
        username, auth_error = optional_auth(session)
        if auth_error is not None:
            return auth_error
        status, feed = backend.feed_get(
            session,
            username,
            query.limit,
            query.parsed_cursor(),
            "new",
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
