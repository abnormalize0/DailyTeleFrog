# Базовый образ сервера: multi-stage сборка на фиксированном Python 3.12.3
# (совпадает с локальным Quality Gate). Сборочные зависимости для mysqlclient
# остаются в builder-слое и не попадают в продакшн-образ.
ARG MIRROR=dockerhub.timeweb.cloud
ARG PYTHON_VERSION=3.12.3

FROM ${MIRROR}/python:${PYTHON_VERSION}-slim-bookworm AS builder

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        build-essential \
        default-libmysqlclient-dev \
        pkg-config \
    && rm -rf /var/lib/apt/lists/*

RUN python3 -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

COPY deployment/requirements-base.txt /app/requirements-base.txt
COPY deployment/requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

FROM ${MIRROR}/python:${PYTHON_VERSION}-slim-bookworm AS runtime

# Только runtime-библиотека клиента MySQL/MariaDB без компиляторов и apt-кэша.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libmariadb3 \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /opt/venv /opt/venv
# PYTHONUNBUFFERED=1: мгновенный сброс stdout/stderr в docker logs.
# PYTHONDONTWRITEBYTECODE=1: не пытаться писать .pyc в read-only /app.
ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1
