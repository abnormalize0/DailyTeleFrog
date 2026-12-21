"""
Общий контекстный менеджер изоляции глобального `shared._engine` в unit-тестах
`src/api/tests/`.

Вынесен в `src/api/tests/`, а не в `src/tests/helpers.py`, чтобы DB-тесты
(`src/db/tests/`) не импортировали транзитивно `src.api.shared` и не нарушали
контракты `import-linter` (см. decisions/0010-unit-tests.md).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import ModuleType

from sqlalchemy import Engine

from src.api import shared


@contextmanager
def isolated_shared_engine(url: str | None = None) -> Iterator[ModuleType]:
    """Изолирует глобальный `shared._engine` на время блока и освобождает временный пул.

    Перед выполнением блока сохраняет текущий `shared._engine` и сбрасывает ссылку
    в `None`, чтобы `shared.init_db(...)` внутри блока не уничтожал пул прежнего
    Engine. При выходе (включая исключения) восстанавливает исходное значение и
    вызывает `dispose()` для временного Engine, созданного внутри блока.

    Args:
        url: необязательный SQLAlchemy URL; если задан, сразу инициализирует
            временный Engine через `shared.init_db(url)` внутри изолированного
            контекста.

    Yields:
        Модуль `src.api.shared` с изолированным состоянием `_engine`.
    """
    saved_engine: Engine | None = shared._engine
    # Сбрасываем ссылку до любых вызовов init_db(), чтобы init_db() не вызвал
    # saved_engine.dispose() и оставил прежний пул нетронутым.
    shared._engine = None
    try:
        if url is not None:
            shared.init_db(url)
        yield shared
    finally:
        created_engine: Engine | None = shared._engine
        shared._engine = saved_engine
        if created_engine is not None and created_engine is not saved_engine:
            created_engine.dispose()
