"""
Этот файл служит для хранения API-метода POST /auth/refresh — выпуск новой пары
токенов по refresh token (ротация).
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import AuthRefreshPostRequest, AuthTokensResponse
from ..shared import app, get_session, parse_body, problem_response

register_contract(
    RouteContract(
        path="/auth/refresh",
        method="post",
        operation_id="auth_refresh_post",
        summary="Обновить пару токенов по refresh token",
        tag="auth",
        auth="none",
        body_model=AuthRefreshPostRequest,
        response_model=AuthTokensResponse,
        success_status=200,
        error_types=(ErrorType.InvalidToken,),
    )
)


@app.route("/auth/refresh", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_auth_refresh_post() -> ResponseReturnValue:
    """Выпускает новую пару токенов взамен истёкшего access token, по refresh token.

    Принимает (JSON-тело запроса, см. schemas.AuthRefreshPostRequest):
        - refresh_token (str, обязательно) — refresh token, выданный /auth/login
          или предыдущим вызовом этого же метода.

    Отдает:
        200 и JSON:
        - access_token (str) — новый access token.
        - refresh_token (str) — новый refresh token; переданный в запросе
          refresh_token отзывается сразу же и повторно использовать его нельзя
          (ротация).

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.AuthRefreshPostRequest.
        - 401 /errors/invalid-token — если refresh_token не найден или истёк
          (в этом случае нужно залогиниться заново через /auth/login).

    Контракт:
        Метод не требует access token — именно для этого случая (его истечения)
        он и существует.
    """
    payload, error = parse_body(AuthRefreshPostRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        status, tokens = backend.refresh_session(session, payload.refresh_token)
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if tokens is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return AuthTokensResponse.model_validate(tokens).model_dump(mode="json")
