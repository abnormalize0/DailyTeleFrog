"""
Этот файл служит для хранения служебного API-метода GET /health — проверка
готовности приложения и подключения к MySQL.
"""

from flask.typing import ResponseReturnValue

from ... import config, log
from ...db import health as db_health
from ...request_status import ErrorType
from ..decorators import log_request, safe_api
from ..registry import RouteContract, register_contract
from ..schemas import HealthResponse
from ..shared import app, get_session, problem_response, require_no_params

register_contract(
    RouteContract(
        path="/health",
        method="get",
        operation_id="health_get",
        summary="Проверить готовность приложения и подключения к БД",
        tag="meta",
        auth="none",
        response_model=HealthResponse,
        success_status=200,
        error_types=(ErrorType.ServiceUnavailable,),
    )
)


@app.route("/health", methods=["GET"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_health_get() -> ResponseReturnValue:
    """Проверяет готовность HTTP-сервера и подключения к базе данных.

    Принимает:
        Параметры отсутствуют (любые query-параметры и тело отклоняются с 422).

    Отдает:
        200 и JSON `HealthResponse` (`{"status": "ok"}`).

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело.
        - 503 /errors/service-unavailable — если база данных недоступна.

    Контракт:
        Метод только выполняет лёгкий запрос `SELECT 1` в MySQL и не изменяет данные.
    """
    error = require_no_params()
    if error:
        return error

    with get_session() as session:
        status = db_health.check_connection(session)
        if status.is_error:
            return problem_response(status)

    return HealthResponse().model_dump(mode="json")
