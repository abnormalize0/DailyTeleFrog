ARG MIRROR=dockerhub.timeweb.cloud
ARG MYSQL_VERSION=8.4.13

# Параметры БД и пароли передаются при запуске контейнера только для его роли
# через deployment/scoped_env.py, а не зашиваются в слои образа.
FROM ${MIRROR}/mysql:${MYSQL_VERSION}

# Тот же TCP-чек, что и в Makefile: отсекает ложную готовность временного
# init-сервера MySQL, который запускается с --skip-networking.
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=6 \
    CMD ["sh", "-c", "MYSQL_PWD=\"$MYSQL_PASSWORD\" mysql --protocol=TCP -h 127.0.0.1 --connect-timeout=2 -u \"$MYSQL_USER\" -D \"$MYSQL_DATABASE\" -e 'SELECT 1' >/dev/null"]
