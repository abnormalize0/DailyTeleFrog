"""
Этот файл служит для хранения API-методов пути /articles: публикация статьи
(POST) и лента статей с превью (GET).
"""

from collections.abc import Mapping
import json

from flask import Response
from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import (
    ArticleCreateResponse,
    ArticlePreviewPayload,
    ArticlesFeedResponse,
    ArticlesGetQuery,
    ArticlesPostRequest,
)
from ..shared import (
    app,
    get_session,
    optional_auth,
    parse_body,
    parse_query,
    problem_response,
    require_auth,
)
from ..text_rules import validate_raw_json_object_bytes

register_contract(
    RouteContract(
        path="/articles",
        method="post",
        operation_id="articles_post",
        summary="Опубликовать новую статью",
        tag="articles",
        auth="required",
        body_model=ArticlesPostRequest,
        response_model=ArticleCreateResponse,
        success_status=201,
        response_headers=(("Location", "Относительный URI созданной статьи"),),
        error_types=(ErrorType.InvalidParameters,),
    )
)

register_contract(
    RouteContract(
        path="/articles",
        method="get",
        operation_id="articles_get",
        summary="Получить ленту статей",
        tag="articles",
        auth="optional",
        query_model=ArticlesGetQuery,
        response_model=ArticlesFeedResponse,
        success_status=200,
    )
)


@app.route("/articles", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_post() -> ResponseReturnValue:
    """Публикует новую статью от имени авторизованного пользователя.

    Принимает (JSON-тело запроса, см. schemas.ArticlesPostRequest):
        - title (str, обязательно) — заголовок статьи (до 256 символов,
          без управляющих символов).
        - body (list[dict], обязательно) — структурированный массив из 1–64
          блоков `{"type", "content"}` (до 2048 символов в `content`; допустимые
          типы: `text`, `heading`, `rating`, `video`, `image`; для `video` и
          `image` — валидный HTTP(S) URL).
        - preview_text (str, опционально, по умолчанию "") — текст превью статьи
          в ленте (до 2048 символов; не может состоять только из пробельных или
          невидимых символов).
        - preview_image (str, опционально, по умолчанию "") — HTTP(S) URL
          картинки-превью статьи (до 2048 символов; пустая строка допустима).
          Хотя бы одно из `preview_text` или `preview_image` должно быть непустым.
        - tags (list, опционально, по умолчанию []) — список тегов статьи
          (до 30 тегов × 64 символа, без ведущих и хвостовых пробельных/невидимых
          символов).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет автора статьи.

    Отдает:
        201, заголовок Location с путём статьи и JSON:
        - article_id (int) — id созданной статьи.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.ArticlesPostRequest (включая отсутствие обоих `preview_text` и
          `preview_image`), либо в tags есть одинаковые теги (одинаковость
          определяет БД: сейчас теги, которые отличаются только регистром, тоже
          считаются одинаковыми).
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.

    Контракт:
        Статья создается в таблице articles с author_username = владелец токена,
        creation_date, выставленным сервером (текущее время в мс с 1970 года), и
        предсобранным сервером превью `article_preview = {"text", "image"}` в
        колонке `articles.article_preview`. Для каждого тега из tags создается
        отдельная строка в article_tags; порядок тегов не сохраняется.
        Если теги повторяются, статья не создаётся.
        Метод ничего не проверяет насчет уникальности title и не ограничивает
        количество статей на пользователя.
    """
    payload, error = parse_body(ArticlesPostRequest)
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
        serialized_body = payload.get_serialized_json("body")
        serialized_preview = payload.get_serialized_json("article_preview")
        status, article_id = backend.post_article(
            session,
            username,
            payload.title,
            (
                serialized_body
                if serialized_body is not None
                else [block.model_dump(mode="python") for block in payload.body]
            ),
            (
                serialized_preview
                if serialized_preview is not None
                else {"text": payload.preview_text, "image": payload.preview_image}
            ),
            payload.tags,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if article_id is None:
            raise RuntimeError("Unreachable")

        session.commit()
        response_body = ArticleCreateResponse(article_id=article_id).model_dump(
            mode="json"
        )
        return response_body, 201, {"Location": f"/articles/{article_id}"}


def _build_feed_response(feed: Mapping[str, object]) -> Response:
    """Валидирует метаданные ленты через `ArticlesFeedResponse` и собирает JSON
    без повторной десериализации/сериализации `article_preview`.

    Каждый `article_preview` проверяется как синтаксически валидный JSON-объект
    (RFC 8259) без построения Python-дерева и встраивается в итоговый ответ
    готовыми UTF-8 байтами, тогда как все остальные поля элементов и пагинации
    проходят строгую Pydantic-валидацию (`extra="forbid"`).

    Args:
        feed: словарь ленты из `backend.feed_get(..., raw_json=True)`.

    Returns:
        HTTP-ответ `200 application/json`.
    """
    raw_articles = feed.get("articles")
    if not isinstance(raw_articles, list):
        raise TypeError("Feed articles must be a list")

    preview_chunks: list[bytes] = []
    meta_articles: list[dict[str, object]] = []
    for item in raw_articles:
        if not isinstance(item, dict):
            raise TypeError("Feed article item must be a dict")
        preview_chunks.append(
            validate_raw_json_object_bytes(
                item.get("article_preview"), field_name="article_preview"
            )
        )
        meta_articles.append(
            {**item, "article_preview": ArticlePreviewPayload(text="", image="")}
        )

    validated = ArticlesFeedResponse.model_validate(
        {**feed, "articles": meta_articles}
    ).model_dump(mode="json")

    chunks: list[bytes] = [b'{"articles":[']
    for idx, (article_meta, preview_bytes) in enumerate(
        zip(validated["articles"], preview_chunks, strict=True)
    ):
        if idx > 0:
            chunks.append(b",")
        article_meta.pop("article_preview")
        item_head = json.dumps(article_meta, ensure_ascii=False, allow_nan=False)[
            :-1
        ].encode("utf-8")
        chunks.append(item_head)
        chunks.append(b',"article_preview":')
        chunks.append(preview_bytes)
        chunks.append(b"}")

    tail = json.dumps(
        {
            "next_cursor": validated["next_cursor"],
            "has_more": validated["has_more"],
        },
        ensure_ascii=False,
        allow_nan=False,
    )[1:].encode("utf-8")
    chunks.append(b"],")
    chunks.append(tail)

    response = Response(chunks, status=200, content_type="application/json")
    response.content_length = sum(len(chunk) for chunk in chunks)
    return response


@app.route("/articles", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_get() -> ResponseReturnValue:
    """Возвращает порцию ленты статей с превью и keyset/cursor-пагинацией.

    Принимает (query-строка, см. schemas.ArticlesGetQuery и decisions/0028;
    списочные фильтры передаются повторением параметра: ?include_tags=a&include_tags=b):
        - limit (int, опционально, по умолчанию 20, от 1 до 50) — максимальное
          число статей в ответе.
        - cursor (str, опционально) — opaque курсор из поля `next_cursor`
          предыдущего ответа; должен соответствовать текущим `sort_column` и
          `sort_direction`.
        - include_nonsub (bool: true/false, опционально, по умолчанию true) — если
          явно передано false, в выборку попадают только статьи от авторов/с тегами,
          на которые вызывающий подписан; требует валидный access-токен (иначе 401).
        - sort_column (str, опционально) — "creation_date" или "rating"; по умолчанию
          "creation_date".
        - sort_direction (str, опционально) — "descending" или "ascending"; по умолчанию
          "descending".
        - upper_date, lower_date (int, опционально) — включительные верхняя/нижняя
          границы `creation_date` (мс с 1970 года), применяются независимо от
          `sort_column` (и до вычисления рейтинга при `sort_column == "rating"`).
        - upper_rating, lower_rating (int, опционально) — включительные верхняя/нижняя
          границы `rating`, применяются независимо от `sort_column`.
        - include_tags, include_authors (list, опционально) — ограничивают выборку:
          include_tags — статья должна содержать ВСЕ перечисленные теги (без
          ведущих и хвостовых пробельных/невидимых символов);
          include_authors — автор статьи должен быть одним из перечисленных.
        - exclude_tags, exclude_authors (list, опционально) — исключают из выборки
          статьи с любым из перечисленных тегов (без ведущих и хвостовых
          пробельных/невидимых символов) или любым из перечисленных авторов.

        Заголовок Authorization: Bearer <access_token> (опционально при
        include_nonsub=true; обязательно при include_nonsub=false) — если передан
        и валиден, влияет на автоматическое исключение заблокированных тегов/авторов,
        на фильтр include_nonsub и на поля is_liked/is_disliked; если не передан
        при include_nonsub=true, лента формируется как для гостя.

    Отдает:
        200 и JSON:
        - articles (list) — список превью статей в порядке сортировки. Превью
          статьи содержит: id, title, creation_date, author_preview (avatar,
          nickname, description, username, is_deleted; у удалённого аккаунта только
          is_deleted), article_preview ({"text", "image"}), likes, dislikes,
          rating, comments_count, tags, is_liked, is_disliked.
        - next_cursor (str | None) — курсор для следующей порции ленты; `None`,
          если `has_more` равен `False`.
        - has_more (bool) — есть ли ещё статьи после текущей порции.

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.ArticlesGetQuery (включая `lower_date > upper_date`,
          `lower_rating > upper_rating`, невалидный `cursor` или несовпадение
          курсора с `sort_column`/`sort_direction`).
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          токен не найден/истёк, либо передано `include_nonsub=false` без токена.

    Контракт:
        Для авторизованного вызывающего из выборки всегда убираются статьи от
        заблокированных им авторов и статьи с заблокированными им тегами (это
        происходит независимо от exclude_tags/exclude_authors и не отключается).
        Если include_nonsub == False, дополнительно остаются только статьи, автор
        которых или хотя бы один тег которых входит в подписки вызывающего; если у
        него вообще нет подписок, возвращается пустой список `articles` с
        `has_more=False` и `next_cursor=None`.
        В фильтрах include_authors и exclude_authors удалённые аккаунты трактуются
        как несуществующие (не находят и не исключают статьи), тогда как в обычной
        ленте без этих фильтров их статьи отображаются с обезличенным author_preview.
    """
    query, error = parse_query(ArticlesGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")

    include = {
        k: v
        for k, v in (
            ("tags", query.include_tags),
            ("authors", query.include_authors),
        )
        if v
    }
    exclude = {
        k: v
        for k, v in (
            ("tags", query.exclude_tags),
            ("authors", query.exclude_authors),
        )
        if v
    }

    with get_session() as session:
        # «Своя лента» (include_nonsub=false) доступна только авторизованным
        # пользователям (см. decisions/0014 и decisions/0028).
        if query.include_nonsub is False:
            username, auth_error = require_auth(session)
        else:
            username, auth_error = optional_auth(session)
        if auth_error:
            return auth_error
        status, feed = backend.feed_get(
            session,
            username,
            query.limit,
            query.parsed_cursor(),
            query.include_nonsub,
            query.sort_column,
            query.sort_direction,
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
        return _build_feed_response(feed)
