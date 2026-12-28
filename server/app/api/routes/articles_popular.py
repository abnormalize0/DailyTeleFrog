"""
Этот файл служит для хранения API-метода ленты «Популярная» (`GET /articles/popular`).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ..registry import RouteContract, register_contract
from ..schemas import ArticlesFeedResponse, ArticlesPopularGetQuery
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
        path="/articles/popular",
        method="get",
        operation_id="articles_popular_get",
        summary="Получить ленту «Популярная»",
        tag="articles",
        auth="optional",
        query_model=ArticlesPopularGetQuery,
        response_model=ArticlesFeedResponse,
        success_status=200,
    )
)


@app.route("/articles/popular", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_popular_get() -> ResponseReturnValue:
    """Возвращает порцию ленты «Популярная» (`rating DESC, id DESC`) за период.

    Принимает (query-строка, см. schemas.ArticlesPopularGetQuery и decisions/0035;
    списочные фильтры передаются повторением параметра: ?include_tags=a&include_tags=b):
        - limit (int, опционально, по умолчанию 20, от 1 до 50) — максимальное
          число статей в ответе.
        - cursor (str, опционально) — opaque курсор из поля `next_cursor`
          предыдущего ответа; должен соответствовать ленте «Популярная» и
          текущему значению `period`.
        - period (str, опционально, по умолчанию "week") — период скользящего окна:
          "day" (24ч), "week" (7д), "month" (30д), "year" (365д) или "all"
          (без ограничения по дате публикации).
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
        - articles (list) — список превью статей в порядке `rating DESC, id DESC`
          без нижнего порога рейтинга (статьи с отрицательным рейтингом видны внизу).
        - next_cursor (str | None) — курсор для следующей порции ленты с
          зафиксированной границей окна `period`; `None`, если `has_more` равен `False`.
        - has_more (bool) — есть ли ещё статьи после текущей порции.

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.ArticlesPopularGetQuery (включая невалидный `period`, передачу
          `lower_date`/`upper_date`, `lower_rating > upper_rating`, битый или
          чужой `cursor`).
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          пуст, имеет неверный формат или токен не найден/истёк.

    Контракт:
        Для авторизованного пользователя всегда исключаются статьи авторов и тегов
        из его чёрного списка (приоритет над `include_authors`/`include_tags`).
        При первом запросе (без `cursor`) нижняя граница скользящего окна
        вычисляется сервером и фиксируется внутри `next_cursor`, чтобы посты на
        краю периода не выпадали при листании. В фильтрах по авторам удалённые
        аккаунты трактуются как несуществующие, а их статьи в общей ленте
        отображаются с обезличенным `author_preview`.
    """
    query, error = parse_query(ArticlesPopularGetQuery)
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
            "popular",
            include,
            exclude,
            period=query.period,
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
