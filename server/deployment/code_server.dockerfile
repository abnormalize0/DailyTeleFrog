# Продакшн-образ: только код сервера поверх базового os_server:1.0 без тестовых
# зависимостей и файла .env (секреты передаются через --env-file при docker run).
FROM os_server:1.0 AS prod

COPY src /app/src
COPY openapi.json /app/openapi.json
COPY start.py /app/start.py

ENV PYTHONPATH=/app
# Контейнер держит окружение для `docker exec`; продакшн-команда Gunicorn
# задаётся при запуске в Makefile.
CMD ["sleep", "infinity"]

# Тестовый образ: доустанавливает pytest/requests/python-dotenv до копирования
# кода, чтобы кэш pip не сбрасывался при правках в src/.
FROM os_server:1.0 AS test

COPY deployment/requirements-test.txt /app/requirements-test.txt
RUN ["pip3", "install", "--no-cache-dir", "-r", "/app/requirements-test.txt"]

COPY src /app/src
COPY openapi.json /app/openapi.json
COPY start.py /app/start.py

ENV PYTHONPATH=/app
CMD ["sleep", "infinity"]
