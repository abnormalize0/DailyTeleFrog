"""
Декларативный реестр контрактов REST API.
Связывает каждый HTTP-метод и путь с Pydantic-моделями запроса и ответа,
режимом авторизации и набором возможных ошибок (источник правды для OpenAPI).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

from ..request_status import ErrorType

AuthMode = Literal["required", "optional", "none"]


@dataclass(frozen=True)
class RouteContract:
    """Описание контракта одной операции REST API."""

    path: str
    method: str
    operation_id: str
    summary: str
    tag: str
    auth: AuthMode = "none"
    body_model: type[BaseModel] | None = None
    query_model: type[BaseModel] | None = None
    response_model: type[BaseModel] | None = None
    success_status: int = 200
    response_headers: tuple[tuple[str, str], ...] = ()
    error_types: tuple[ErrorType, ...] = ()


_CONTRACTS: list[RouteContract] = []
_CONTRACT_KEYS: set[tuple[str, str]] = set()
_OPERATION_IDS: set[str] = set()


def register_contract(contract: RouteContract) -> RouteContract:
    """Регистрирует контракт API-метода, защищая от дублирования (path, method)
    и `operation_id`.
    """
    key = (contract.path, contract.method.lower())
    if key in _CONTRACT_KEYS:
        raise ValueError(f"Duplicate contract for {key[1].upper()} {key[0]}")
    if contract.operation_id in _OPERATION_IDS:
        raise ValueError(f"Duplicate operation_id: {contract.operation_id}")
    _CONTRACT_KEYS.add(key)
    _OPERATION_IDS.add(contract.operation_id)
    _CONTRACTS.append(contract)
    return contract


def get_contracts() -> tuple[RouteContract, ...]:
    """Возвращает все зарегистрированные контракты в порядке регистрации."""
    return tuple(_CONTRACTS)
