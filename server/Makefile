# Автоматический сборщик подсказки, который подсмотрен тут:
# https://marmelab.com/blog/2016/02/29/auto-documented-makefile.html
.PHONY: help
.DEFAULT_GOAL := help
help:
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'

# Параметры окружения запуска: по умолчанию работают с основной средой,
# но могут переопределяться из командной строки (например, для изолированных проверок).
ENV_FILE ?= .env
RUN_NETWORK ?= mvp-net
DB_CONTAINER ?= db
DB_VOLUME ?= mvp-mysql-data
DB_IMAGE ?= mysql:1.0
DB_PORT ?= 3306
OS_IMAGE ?= os_server:1.0
SERVER_CONTAINER ?= server
SERVER_IMAGE ?= code_server:1.0
SERVER_PORT ?= 5000
SERVER_DOCKERFILE ?= deployment/code_server.dockerfile

.PHONY: build-os
build-os: ## Собрать образы системы с необходимыми утилитами для всех контенеров.
	docker build -t $(OS_IMAGE) -f deployment/os_server.dockerfile .

.PHONY: build-code
build-code: ## Собрать продакшн-образ с кодом сервера (без тестовых зависимостей и .env).
	docker build --target prod -t $(SERVER_IMAGE) -f $(SERVER_DOCKERFILE) .

.PHONY: build-db
build-db: ## Собрать образ базы данных.
	docker build -t $(DB_IMAGE) -f deployment/code_mysql.dockerfile .

# Продакшн-образ code_server:1.0 сам задаёт CMD с Gunicorn (без --preload)
# и работает от непривилегированного пользователя appuser
# (см. decisions/0023-gunicorn-wsgi-server.md).
RUN_SERVER = docker run --env-file $(ENV_FILE) -dp 127.0.0.1:$(SERVER_PORT):5000 --name=$(SERVER_CONTAINER) --network=$(RUN_NETWORK) $(SERVER_IMAGE)

# Ждём готовности HTTP-эндпоинта /health (поднимаются воркеры Gunicorn и пул БД).
define WAIT_SERVER_HEALTH
@i=0; while [ $$i -lt 30 ]; do \
	if docker exec $(SERVER_CONTAINER) python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5000/health', timeout=3)" >/dev/null 2>&1; then \
		exit 0; \
	fi; \
	i=$$((i + 1)); \
	sleep 1; \
done; \
echo "Error: Server ($(SERVER_CONTAINER)) did not pass /health within 30 seconds" >&2; \
exit 1
endef

.PHONY: init-db
init-db: ## Идемпотентно создать таблицы БД с нуля (без pytest).
	docker run --rm --env-file $(ENV_FILE) --network=$(RUN_NETWORK) $(SERVER_IMAGE) python3 -m src.db.init_db

.PHONY: run
run: ## Поднять с нуля (или перезапустить) БД с volume, проинициализировать схему и запустить сервер.
	@docker image inspect $(DB_IMAGE) >/dev/null 2>&1 || $(MAKE) build-db
	@docker image inspect $(OS_IMAGE) >/dev/null 2>&1 || $(MAKE) build-os
	@docker image inspect $(SERVER_IMAGE) >/dev/null 2>&1 || $(MAKE) build-code
	@docker network inspect $(RUN_NETWORK) >/dev/null 2>&1 || docker network create $(RUN_NETWORK)
	@if [ "$$(docker inspect -f '{{.State.Running}}' $(DB_CONTAINER) 2>/dev/null)" = "true" ]; then \
		echo "Container $(DB_CONTAINER) is already running"; \
	elif docker container inspect $(DB_CONTAINER) >/dev/null 2>&1; then \
		docker start $(DB_CONTAINER); \
	else \
		docker run --env-file $(ENV_FILE) -dp 127.0.0.1:$(DB_PORT):3306 -v $(DB_VOLUME):/var/lib/mysql --name=$(DB_CONTAINER) --network=$(RUN_NETWORK) $(DB_IMAGE); \
	fi
	# Ждём реального TCP-подключения к целевой БД: временный init-сервер MySQL
	# запускается с --skip-networking, поэтому --protocol=TCP отсекает ложную готовность.
	@i=0; while [ $$i -lt 60 ]; do \
		if docker exec $(DB_CONTAINER) sh -c 'MYSQL_PWD="$$MYSQL_PASSWORD" mysql --protocol=TCP -h 127.0.0.1 --connect-timeout=2 -u "$$MYSQL_USER" -D "$$MYSQL_DATABASE" -e "SELECT 1"' >/dev/null 2>&1; then \
			exit 0; \
		fi; \
		i=$$((i + 1)); \
		sleep 1; \
	done; \
	echo "Error: MySQL ($(DB_CONTAINER)) did not become ready within 60 seconds" >&2; \
	exit 1
	$(MAKE) init-db
	@docker rm -f $(SERVER_CONTAINER) >/dev/null 2>&1 || true
	$(RUN_SERVER)
	$(WAIT_SERVER_HEALTH)

.PHONY: stop
stop: ## Остановить и удалить контейнеры сервера и БД (данные в volume mvp-mysql-data сохраняются).
	@docker rm -f $(SERVER_CONTAINER) $(DB_CONTAINER) >/dev/null 2>&1 || true

.PHONY: restart-server
restart-server: ## Обновляет код сервера и перезапускает контейнер.
	# Собираем новый образ до остановки текущего контейнера, чтобы при ошибке
	# сборки работающий экземпляр оставался доступен.
	$(MAKE) build-code
	@docker rm -f $(SERVER_CONTAINER) >/dev/null 2>&1 || true
	$(RUN_SERVER)
	$(WAIT_SERVER_HEALTH)

.PHONY: test-env
test-env: ## Поднять чистые контейнеры с MySQL и кодом сервера для тестов.
	@docker rm -f db-test server-test >/dev/null 2>&1 || true
	@docker network rm test-net >/dev/null 2>&1 || true
	docker network create test-net
	docker build -t mysql\:1.0 -f deployment/code_mysql.dockerfile .
	docker build --target test -t code_server\:test -f deployment/code_server.dockerfile .
	# Флаг разрешает пользователю без SUPER создавать триггеры: ими тесты атомарности
	# вызывают настоящий сбой записи (см. decisions/0009-api-atomicity.md).
	# Порты на хост не публикуются: тесты запускаются внутри test-net через docker exec,
	# поэтому make test не конфликтует с make run по 3306/5000.
	# Если задана MYSQL_TEST_DATABASE (в окружении или .env), переопределяем
	# MYSQL_DATABASE внутри db-test, чтобы тестовая схема совпадала с
	# MVP_DB_URL_TEST и не смешивалась с рабочей MYSQL_DATABASE.
	@test_db="$${MYSQL_TEST_DATABASE:-}"; \
	if [ -z "$$test_db" ] && [ -f .env ]; then \
		test_db=$$(sed -n 's/^[[:space:]]*MYSQL_TEST_DATABASE[[:space:]]*=[[:space:]]*//p' .env | tail -n 1 | tr -d '\r' | sed 's/[[:space:]]*$$//'); \
		test_db="$${test_db%\"}"; test_db="$${test_db#\"}"; \
		test_db="$${test_db%\'}"; test_db="$${test_db#\'}"; \
	fi; \
	if [ -n "$$test_db" ]; then \
		docker run --env-file .env -e "MYSQL_DATABASE=$$test_db" -d --name=db-test --network=test-net mysql\:1.0 --log-bin-trust-function-creators=1; \
	else \
		docker run --env-file .env -d --name=db-test --network=test-net mysql\:1.0 --log-bin-trust-function-creators=1; \
	fi
	docker run \
	--env-file .env \
	-d \
	--name=server-test \
	--network=test-net \
	code_server\:test
	# Ждём реального TCP-подключения к целевой БД: временный init-сервер MySQL
	# запускается с --skip-networking, поэтому --protocol=TCP отсекает ложную готовность.
	@i=0; while [ $$i -lt 60 ]; do \
		if docker exec db-test sh -c 'MYSQL_PWD="$$MYSQL_PASSWORD" mysql --protocol=TCP -h 127.0.0.1 --connect-timeout=2 -u "$$MYSQL_USER" -D "$$MYSQL_DATABASE" -e "SELECT 1"' >/dev/null 2>&1; then \
			exit 0; \
		fi; \
		i=$$((i + 1)); \
		sleep 1; \
	done; \
	echo "Error: MySQL (db-test) did not become ready within 60 seconds" >&2; \
	exit 1

.PHONY: test-unit
test-unit: test-env ## Запуск только unit-тестов (без сервера, но с MySQL).
	docker exec -w /app server-test python3 -m pytest src -v

.PHONY: test
test: test-env ## Запуск unit- и end-to-end тестов.
	docker cp ./tests server-test:/app/tests
	# Логи копируются и после падения тестов: тогда они нужнее всего. Обычная
	# команда в рецепте остановила бы make на первой ошибке, поэтому коды
	# завершения запоминаются и возвращаются последним шагом.
	docker exec -w /app server-test python3 -m pytest src -v; unit_code=$$?; \
	docker exec -w /app server-test python3 -m pytest tests -v; e2e_code=$$?; \
	rm -rf test_logs; \
	test_tmp_dir=$$(docker exec server-test sh -c 'printf %s "$${MVP_PATH:-/app}/test_tmp"'); \
	docker cp "server-test:$$test_tmp_dir" test_logs; \
	exit $$(( unit_code || e2e_code ))

.PHONY: setup-dev
setup-dev: ## Создать локальное .venv и установить dev-инструменты Quality Gate.
	python3 -m venv .venv
	.venv/bin/pip install -r deployment/requirements-dev.txt

.PHONY: verify
verify: ## Запустить детерминированный Quality Gate (guard, black, ruff, mypy, import-linter, vulture, циклы, тесты маршрутов).
	./quality/verify.sh

.PHONY: openapi
openapi: ## Сгенерировать server/openapi.json из актуальных Pydantic-схем и реестра контрактов.
	@if [ -x .venv/bin/python ]; then PYTHONPATH=. .venv/bin/python -m src.api.openapi --write openapi.json; else PYTHONPATH=. python3 -m src.api.openapi --write openapi.json; fi

.PHONY: audit-prep
audit-prep: ## Собрать компактную сводку quality/.cache/audit_snapshot.md для архитектурного аудита.
	@if [ -x .venv/bin/python ]; then PYTHONPATH=.:quality .venv/bin/python quality/audit_prep.py; else PYTHONPATH=.:quality python3 quality/audit_prep.py; fi
