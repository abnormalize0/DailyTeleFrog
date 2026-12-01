"""
Этот файл служит для хранения служебного API-метода GET /openapi.json — отдача
сгенерированной спецификации OpenAPI 3.1.0.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ..openapi import build_openapi_spec
from ..registry import RouteContract, register_contract
from ..schemas import OpenApiSpecResponse
from ..shared import app, require_no_params

register_contract(
    RouteContract(
        path="/openapi.json",
        method="get",
        operation_id="openapi_get",
        summary="Получить спецификацию OpenAPI 3.1",
        tag="meta",
        auth="none",
        response_model=OpenApiSpecResponse,
        success_status=200,
    )
)


@app.route("/openapi.json", methods=["GET"])
@safe_api
@log_request
@log.timer(config.log_server_api)
def api_openapi_get() -> ResponseReturnValue:
    """Возвращает спецификацию OpenAPI 3.1.0 текущего REST API.

    Принимает:
        Параметры отсутствуют (любые query-параметры и тело отклоняются с 422).

    Отдает:
        200 и JSON `OpenApiSpecResponse` со спецификацией OpenAPI 3.1.0.

    Ошибки:
        - 422 /errors/validation — если переданы лишние query-параметры или тело.

    Контракт:
        Метод только читает сгенерированную в памяти спецификацию.
    """
    error = require_no_params()
    if error:
        return error
    return OpenApiSpecResponse.model_validate(build_openapi_spec()).model_dump(
        mode="json"
    )
