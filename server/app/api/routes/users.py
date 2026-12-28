"""
Этот файл служит для хранения API-метода POST /users — регистрация пользователя.
"""

from flask.typing import ResponseReturnValue

from ..decorators import log_request, safe_api
from ... import config, log
from ...db import user as user_db
from ...request_status import ErrorType
from ..registry import RouteContract, register_contract
from ..schemas import UserCreateResponse, UsersPostRequest
from ..shared import app, get_session, parse_body, problem_response

register_contract(
    RouteContract(
        path="/users",
        method="post",
        operation_id="users_post",
        summary="Зарегистрировать нового пользователя",
        tag="users",
        auth="none",
        body_model=UsersPostRequest,
        response_model=UserCreateResponse,
        success_status=201,
        error_types=(ErrorType.Conflict,),
    )
)


@app.route("/users", methods=["POST"])
@log_request
@log.timer(config.log_server_api)
@safe_api
def api_users_post() -> ResponseReturnValue:
    """Регистрирует нового пользователя.

    Принимает (JSON-тело запроса, см. schemas.UsersPostRequest):
        - username (str, обязательно) — уникальный идентификатор пользователя,
          используемый во всех остальных методах API.
        - nickname (str, обязательно) — отображаемое имя.
        - email (str, обязательно).
        - password (str, обязательно) — хешируется перед сохранением
          (PBKDF2-HMAC-SHA256).
        - avatar (str, опционально) — ссылка на аватар.
        - description (str, опционально) — текстовое описание профиля.

    Отдает:
        201 и JSON:
        - username (str) — идентификатор созданного пользователя. Заголовка
          Location нет: у пользователя нет публичного адреса, свой профиль
          доступен только как /users/me после входа.

    Ошибки:
        - 400 /errors/bad-request — если тело не является корректным JSON-объектом
          или отсутствует подходящий Content-Type.
        - 422 /errors/validation — если параметры тела запроса нарушают схему
          schemas.UsersPostRequest (включая запрет крайних пробельных/невидимых
          символов в nickname).
        - 409 /errors/conflict — если username, email или nickname уже заняты
          (включая прошлые nickname других пользователей и мягко удалённые
          аккаунты, без учёта регистра и диакритики; возвращается точное
          конфликтующее поле, в том числе при параллельной гонке).

    Контракт:
        username уникален и является первичным ключом пользователя (используется
        во всех внешних ключах, ссылающихся на пользователя). email и nickname
        также уникальны: стартовый nickname навсегда закрепляется за аккаунтом
        (см. decisions/0034-nickname-uniqueness-and-cooldown.md). При регистрации
        автоматически проставляется creation_date (текущее время в миллисекундах
        с 1970 года), история имен (name_history) пуста, а ограничение на первую
        смену nickname отсутствует (nickname_change_available_at равен null).
        Username, email и все использованные nickname удалённого аккаунта остаются
        занятыми. Рейтинг нового пользователя равен 0 (вычисляется на лету по
        лайкам/дизлайкам его статей и комментариев, отдельно не хранится).
        Регистрация не выдаёт токены — после неё нужно отдельно авторизоваться
        через /auth/login.
    """
    payload, error = parse_body(UsersPostRequest)
    if error is not None:
        return error
    if payload is None:
        raise RuntimeError("Unreachable")
    with get_session() as session:
        status = user_db.add_user(
            session=session,
            username=payload.username,
            nickname=payload.nickname,
            password=payload.password,
            email=payload.email,
            avatar=payload.avatar,
            description=payload.description,
        )
        if status.is_error:
            session.rollback()
            return problem_response(status)

        session.commit()
        return (
            UserCreateResponse(username=payload.username).model_dump(mode="json"),
            201,
        )
