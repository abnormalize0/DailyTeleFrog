"""
Этот файл служит для хранения API-методов пути /tags/blacklist: блокировка тега
как ресурс, который создаётся через PUT и снимается через DELETE
(см. decisions/0024-subscriptions-and-blacklists-rest-api.md).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ...db import user
from ..registry import RouteContract, register_contract
from ..schemas import TagsRelationQuery
from ..shared import app, get_session, parse_query, problem_response, require_auth

register_contract(
    RouteContract(
        path="/tags/blacklist",
        method="put",
        operation_id="tags_blacklist_put",
        summary="Заблокировать тег",
        tag="tags",
        auth="required",
        query_model=TagsRelationQuery,
        success_status=204,
    )
)

register_contract(
    RouteContract(
        path="/tags/blacklist",
        method="delete",
        operation_id="tags_blacklist_delete",
        summary="Снять блокировку тега",
        tag="tags",
        auth="required",
        query_model=TagsRelationQuery,
        success_status=204,
    )
)


@app.route("/tags/blacklist", methods=["PUT"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_tags_blacklist_put() -> ResponseReturnValue:
    """Блокирует тег для авторизованного пользователя.

    Принимает (query-строка, см. schemas.TagsRelationQuery):
        - tag (str, обязательно) — имя тега (до 64 символов, хотя бы один
          видимый символ, без управляющих символов и крайних пробелов/невидимых
          символов).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, кто блокирует.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.TagsRelationQuery или передано тело запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.

    Контракт:
        Идемпотентен: повторный вызов ничего не меняет и тоже отдаёт 204.
        Существующая подписка на этот же тег (без учёта регистра по collation
        MySQL) снимается автоматически.
    """
    query, error = parse_query(TagsRelationQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = user.block_tag(session, username, query.tag)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204


@app.route("/tags/blacklist", methods=["DELETE"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_tags_blacklist_delete() -> ResponseReturnValue:
    """Снимает блокировку тега для авторизованного пользователя.

    Принимает (query-строка, см. schemas.TagsRelationQuery):
        - tag (str, обязательно) — имя тега (до 64 символов, хотя бы один
          видимый символ, без управляющих символов и крайних пробелов/невидимых
          символов).

        Заголовок Authorization: Bearer <access_token> (обязательно) —
        определяет, чья блокировка снимается.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если query-параметры нарушают схему
          schemas.TagsRelationQuery или передано тело запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.

    Контракт:
        Идемпотентен: если блокировки нет, это не ошибка, ответ тоже 204.
        Активная подписка на этот тег не затрагивается.
    """
    query, error = parse_query(TagsRelationQuery)
    if error is not None:
        return error
    if query is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        username, auth_error = require_auth(session)
        if auth_error is not None:
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        status = user.unblock_tag(session, username, query.tag)
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return "", 204
