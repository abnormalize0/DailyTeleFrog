"""
Этот файл служит для хранения API-метода публикации статьи (`POST /articles`)
и общих хелперов сборки HTTP-ответа и фильтров для маршрутов лент статей
(`/articles/popular`, `/articles/new`, `/articles/personal`).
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
    ArticlesPostRequest,
)
from ..schemas.articles import _ArticlesFeedBaseQuery
from ..shared import (
    app,
    get_session,
    parse_body,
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


def extract_feed_filters(
    query: _ArticlesFeedBaseQuery,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Собирает словари `include` и `exclude` из провалидированной query-схемы ленты.

    Args:
        query: провалидированная query-модель одной из трёх лент статей.

    Returns:
        Пара `(include, exclude)` со списками тегов и авторов.
    """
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
    return include, exclude


def build_feed_response(feed: Mapping[str, object]) -> Response:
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
