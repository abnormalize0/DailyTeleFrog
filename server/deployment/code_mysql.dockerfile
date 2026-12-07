ARG MIRROR=dockerhub.timeweb.cloud
ARG MYSQL_VERSION=8.3.0

# Параметры БД и пароли передаются при запуске контейнера через --env-file .env,
# а не зашиваются в слои образа.
FROM ${MIRROR}/mysql:${MYSQL_VERSION}
