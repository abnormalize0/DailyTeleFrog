"""
Этот файл служит для хранения API-метода POST /auth/login — проверка пароля и
выпуск пары токенов авторизации.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import backend, config, log, request_status
from ..registry import RouteContract, register_contract
from ..schemas import AuthLoginPostRequest, AuthTokensResponse
from ..shared import (
    app,
    error_response,
    get_session,
    parse_body,
    problem_response,
)

register_contract(
    RouteContract(
        path="/auth/login",
        method="post",
        operation_id="auth_login_post",
        summary="Войти в систему и получить пару токенов",
        tag="auth",
        auth="none",
        body_model=AuthLoginPostRequest,
        response_model=AuthTokensResponse,
        success_status=200,
        error_types=(
            request_status.ErrorType.InvalidParameters,
            request_status.ErrorType.InvalidCredentials,
        ),
    )
)


@app.route("/auth/login", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_auth_login_post() -> ResponseReturnValue:
    """Проверяет пароль пользователя и выпускает пару токенов авторизации
    (используется при входе в систему).

    Принимает (JSON-тело запроса, см. schemas.AuthLoginPostRequest):
        - username (str, опционально) — по кому искать пользователя.
        - email (str, опционально) — по кому искать пользователя (альтернатива
          username).
        - password (str, обязательно) — пароль для проверки.

        Должно быть указано ровно одно из username/email.

    Отдает:
        200 и JSON:
        - access_token (str) — короткоживущий токен (см.
          config.access_token_lifetime_ms), передаётся в заголовке
          Authorization: Bearer <access_token> на все защищённые методы.
        - refresh_token (str) — долгоживущий токен (см.
          config.refresh_token_lifetime_ms) для получения новой пары токенов через
          /auth/refresh, когда access_token истечёт.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.AuthLoginPostRequest, либо переданы оба ключа username и email (даже с
          пустым значением одного из них), либо не передан ни один непустой
          идентификатор.
        - 401 /errors/invalid-credentials — если пароль не совпадает с паролем
          найденного пользователя, либо пользователь с таким username/email не
          найден (одно и то же сообщение для обоих случаев, чтобы не раскрывать
          существование аккаунта).

    Контракт:
        При успехе выпускается новая пара токенов; предыдущие сессии (если были)
        не отзываются — можно быть залогиненным на нескольких устройствах сразу.
    """
    payload, error = parse_body(AuthLoginPostRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    if "username" in payload.model_fields_set and "email" in payload.model_fields_set:
        return error_response(
            request_status.ErrorType.InvalidParameters,
            "User cannot log in with both username and email",
            errors=[
                {
                    "pointer": "/username",
                    "detail": "cannot be used together with email",
                },
                {
                    "pointer": "/email",
                    "detail": "cannot be used together with username",
                },
            ],
        )
    if not payload.username and not payload.email:
        return error_response(
            request_status.ErrorType.InvalidParameters,
            "User must log in with username or email",
            errors=[
                {"pointer": "/username", "detail": "username or email is required"},
                {"pointer": "/email", "detail": "username or email is required"},
            ],
        )
    with get_session() as session:
        status, tokens = backend.login(session, payload.model_dump())
        if status.is_error:
            session.rollback()
            return problem_response(status)
        if tokens is None:
            raise RuntimeError("Unreachable")

        session.commit()
        return AuthTokensResponse.model_validate(tokens).model_dump(mode="json")
