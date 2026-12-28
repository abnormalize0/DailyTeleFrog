"""
Этот файл служит для хранения API-метода POST /auth/logout-all — отзыв всех
сессий пользователя на всех устройствах.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ...db import auth
from ..registry import RouteContract, register_contract
from ..shared import app, get_session, require_auth, require_no_params

register_contract(
    RouteContract(
        path="/auth/logout-all",
        method="post",
        operation_id="auth_logout_all_post",
        summary="Завершить все сессии пользователя",
        tag="auth",
        auth="required",
        success_status=204,
    )
)


@app.route("/auth/logout-all", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_auth_logout_all_post() -> ResponseReturnValue:
    """Завершает все сессии пользователя: отзывает все его access и refresh токены.

    Принимает:
        Заголовок Authorization: Bearer <access_token> (обязательно) — определяет,
        чьи сессии завершаются.

    Отдает:
        204 без тела.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело
          запроса.
        - 401 /errors/invalid-token — если заголовок Authorization отсутствует,
          токен не найден или истёк.

    Контракт:
        Отзывается и токен текущей сессии, поэтому клиенту нужно войти заново.
        Повторный вызов с тем же токеном даст 401. Если нужно завершить только текущую
        сессию, используется /auth/logout.
    """
    error = require_no_params()
    if error:
        return error
    with get_session() as session:
        username, auth_error = require_auth(session, lock_user=True)
        if auth_error is not None:
            session.rollback()
            return auth_error
        if username is None:
            raise RuntimeError("Unreachable")
        auth.revoke_all_tokens(session, username)
        session.commit()
        return "", 204
