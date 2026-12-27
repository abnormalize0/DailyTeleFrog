"""
Этот файл служит для хранения API-методов пути /articles/{id}: полная информация
о статье (GET) и её удаление автором (DELETE).
"""

from collections.abc import Mapping
import json

from flask import Response
from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...db import article as article_db
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import (
    ArticleItemResponse,
    ArticlePreviewPayload,
    ArticlesItemGetQuery,
    CommentTreeNodeResponse,
)
from ..shared import (
    app,
    get_session,
    optional_auth,
    parse_query,
    problem_response,
    require_auth,
    require_no_params,
)
from ..text_rules import (
    validate_raw_json_array_bytes,
    validate_raw_json_object_bytes,
)

register_contract(
    RouteContract(
        path="/articles/<int:article_id>",
        method="get",
        operation_id="articles_item_get",
        summary="Получить полную информацию о статье",
        tag="articles",
        auth="optional",
        query_model=ArticlesItemGetQuery,
        response_model=ArticleItemResponse,
        success_status=200,
        error_types=(ErrorType.NotFound,),
    )
)

register_contract(
    RouteContract(
        path="/articles/<int:article_id>",
        method="delete",
        operation_id="articles_item_delete",
        summary="Удалить статью",
        tag="articles",
        auth="required",
        success_status=204,
        error_types=(ErrorType.Forbidden, ErrorType.NotFound),
    )
)


def _push_comment_level(
    stack: list[str | dict[str, object]], nodes: list[object]
) -> None:
    """Кладёт узлы одного уровня в стек в обратном порядке с разделителями `,`.

    Args:
        stack: рабочий стек итеративной JSON-сериализации.
        nodes: список узлов комментариев текущего уровня.
    """
    for idx in range(len(nodes) - 1, -1, -1):
        node = nodes[idx]
        if not isinstance(node, dict):
            raise TypeError("Comment node must be a dict")
        if idx < len(nodes) - 1:
            stack.append(",")
        stack.append(node)


def _dump_comment_tree_json(raw_roots: object) -> str:
    """Итеративно валидирует узлы через `CommentTreeNodeResponse` и собирает JSON.

    Ни `pydantic_core` (лимит ~255 уровней), ни стандартный `json.dumps`
    (рекурсивный обход ограничен `sys.getrecursionlimit()`) не выдерживают
    глубокие ветки комментариев. Поэтому каждый узел валидируется отдельно с
    `answers=[]`, а итоговый JSON-массив собирается явным стеком без рекурсии.

    Args:
        raw_roots: список корневых узлов комментариев из `backend.get_article`.

    Returns:
        JSON-строка массива комментариев.
    """
    if not isinstance(raw_roots, list):
        raise TypeError("Article comments must be a list")
    parts: list[str] = ["["]
    stack: list[str | dict[str, object]] = []
    _push_comment_level(stack, raw_roots)
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            parts.append(item)
            continue
        raw_answers = item.get("answers")
        if not isinstance(raw_answers, list):
            raise TypeError("Comment node answers must be a list")
        dumped = CommentTreeNodeResponse.model_validate(
            {**item, "answers": []}
        ).model_dump(mode="json", exclude_unset=True)
        dumped.pop("answers")
        # Убираем закрывающую `}` и дописываем `"answers":[` для детей из стека.
        node_head = json.dumps(dumped, ensure_ascii=False, allow_nan=False)[:-1]
        parts.append(f'{node_head},"answers":[')
        stack.append("]}")
        _push_comment_level(stack, raw_answers)
    parts.append("]")
    return "".join(parts)


def _build_article_item_response(article: Mapping[str, object]) -> Response:
    """Валидирует метаданные статьи через `ArticleItemResponse` и собирает JSON
    без повторной десериализации/сериализации `body` и `article_preview`.

    Сырой `body` проверяется как синтаксически валидный JSON-массив объектов, а
    `article_preview` — как JSON-объект (RFC 8259) без построения Python-дерева,
    и оба встраиваются в HTTP-ответ готовыми UTF-8 чанками.

    Args:
        article: словарь данных статьи из `backend.get_article(..., raw_json=True)`.

    Returns:
        HTTP-ответ `200 application/json`.
    """
    body_bytes = validate_raw_json_array_bytes(article.get("body"), field_name="body")
    preview_bytes = validate_raw_json_object_bytes(
        article.get("article_preview"), field_name="article_preview"
    )
    response_body = ArticleItemResponse.model_validate(
        {
            "article": {
                **article,
                "body": [],
                "article_preview": ArticlePreviewPayload(text="", image=""),
                "comments": [],
            }
        }
    ).model_dump(mode="json", exclude_unset=True)
    article_body = response_body["article"]
    article_body.pop("body")
    article_body.pop("article_preview")
    article_body.pop("comments")
    comments_bytes = _dump_comment_tree_json(article["comments"]).encode("utf-8")
    article_head = json.dumps(article_body, ensure_ascii=False, allow_nan=False)[
        :-1
    ].encode("utf-8")
    chunks = [
        b'{"article":',
        article_head,
        b',"body":',
        body_bytes,
        b',"article_preview":',
        preview_bytes,
        b',"comments":',
        comments_bytes,
        b"}}",
    ]
    response = Response(chunks, status=200, content_type="application/json")
    response.content_length = sum(len(chunk) for chunk in chunks)
    return response


@app.route("/articles/<int:article_id>", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_item_get(article_id: int) -> ResponseReturnValue:
    """Возвращает полную информацию о статье для отображения страницы статьи.

    Принимает:
        - article_id (int, в пути) — id запрашиваемой статьи.
        - comments_sort (str, опционально в query, по умолчанию `"rating"`) —
          режим сортировки дерева комментариев:
          `"rating"` (на каждом уровне `(rating DESC, creation_date DESC, id DESC)`,
          мягко удалённая заглушка участвует с эффективным рейтингом `0` без
          раскрытия прежних реакций) или `"newest"` (на каждом уровне
          `(creation_date DESC, id DESC)` без поднятия старой ветки свежими
          ответами).

        Заголовок Authorization: Bearer <access_token> (опционально) — если
        передан и валиден, используется для полей is_liked/is_disliked; если
        не передан, статья отдаётся как для неавторизованного пользователя
        (is_liked/is_disliked всегда False).

    Отдает:
        200 и JSON:
        - article (dict) со следующими ключами:
            - creation_date (int) — дата публикации, мс с 1970 года.
            - author_preview (dict) — предпоказ автора: avatar, nickname, description,
              username, is_deleted (False). Если аккаунт автора удалён, только
              is_deleted (True).
            - title (str), body (list[dict]) — заголовок и структурированный
              массив блоков статьи `{"type", "content"}`.
            - article_preview (dict) — собранное сервером превью статьи
              `{"text", "image"}`.
            - likes (int), dislikes (int), rating (int = likes - dislikes).
            - comments_count (int) — без удалённых комментариев.
            - comments (list) — дерево комментариев статьи, отсортированное на
              каждом уровне согласно `comments_sort` (по умолчанию `"rating"`).
              Каждый узел: id, parent_id (-1 у верхнего уровня), is_deleted,
              answers (вложенные ответы) и, только у неудалённого комментария,
              author_preview (формат как у статьи: avatar, nickname, description,
              username, is_deleted=False, либо {"is_deleted": True} для удалённого
              аккаунта), text, creation_date (мс с 1970 года), likes,
              dislikes, rating (likes - dislikes), is_liked и is_disliked
              (для неавторизованного запроса оба False).
            - is_liked (bool), is_disliked (bool) — лайкнул/дизлайкнул ли статью
              вызывающий.
            - tags (list[str]).

    Ошибки:
        - 422 /errors/validation — если передано невалидное или повторённое
          значение `comments_sort`, неизвестные query-параметры или тело запроса.
        - 401 /errors/invalid-token — если заголовок Authorization передан, но
          токен не найден или истёк.
        - 404 /errors/not-found — если статьи с таким id не существует или она удалена.

    Контракт:
        Метод только читает данные, побочных эффектов не имеет.
    """
    query, error = parse_query(ArticlesItemGetQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = optional_auth(session)
        if auth_error:
            return auth_error
        status, article = backend.get_article(
            session,
            article_id,
            username,
            raw_json=True,
            comments_sort=query.comments_sort,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if article is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return _build_article_item_response(article)


@app.route("/articles/<int:article_id>", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_articles_item_delete(article_id: int) -> ResponseReturnValue:
    """Удаляет статью авторизованного пользователя.

    Принимает:
        - article_id (int, в пути) — id статьи.

        Заголовок Authorization: Bearer <access_token> (обязательно) — вызывающий
        должен быть автором статьи.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело
          запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.
        - 403 /errors/forbidden — если вызывающий не автор статьи.
        - 404 /errors/not-found — если статьи нет, либо она удалена и вызывающий не
          её автор.

    Контракт:
        Удаление мягкое (см. decisions/0005-soft-delete.md): статья и всё, что внутри
        неё (комментарии, лайки, теги, предпоказ), перестают быть доступны в API.
        Повторный вызов автором не считается ошибкой.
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
        status = article_db.delete(session, article_id, username)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
