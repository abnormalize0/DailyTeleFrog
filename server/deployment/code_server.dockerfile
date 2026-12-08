# Продакшн-образ: только код сервера поверх базового os_server:1.0 без тестовых
# зависимостей и файла .env (секреты передаются через --env-file при docker run).
# Процессы Gunicorn работают от непривилегированного пользователя appuser;
# без --preload, чтобы каждый воркер создавал собственный пул SQLAlchemy после fork
# (см. decisions/0023-gunicorn-wsgi-server.md).
FROM os_server:1.0 AS prod

RUN groupadd --system appuser && useradd --system --gid appuser --home-dir /app appuser

WORKDIR /app
COPY --chown=appuser:appuser src /app/src
COPY --chown=appuser:appuser openapi.json /app/openapi.json
COPY --chown=appuser:appuser start.py /app/start.py

ENV PYTHONPATH=/app
USER appuser

CMD ["gunicorn", "--workers", "4", "--bind", "0.0.0.0:5000", "--access-logfile", "-", "--error-logfile", "-", "--timeout", "30", "src.api.wsgi:create_app()"]

# Тестовый образ: доустанавливает pytest/requests/python-dotenv до копирования
# кода, чтобы кэш pip не сбрасывался при правках в src/.
FROM os_server:1.0 AS test

WORKDIR /app
COPY deployment/requirements-test.txt /app/requirements-test.txt
RUN ["pip", "install", "--no-cache-dir", "-r", "/app/requirements-test.txt"]

COPY src /app/src
COPY openapi.json /app/openapi.json
COPY start.py /app/start.py

ENV PYTHONPATH=/app
CMD ["sleep", "infinity"]
