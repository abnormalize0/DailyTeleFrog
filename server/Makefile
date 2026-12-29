# Автоматический сборщик подсказки, который подсмотрен тут:
# https://marmelab.com/blog/2016/02/29/auto-documented-makefile.html
.PHONY: help
.DEFAULT_GOAL := help
help:
	@grep -E '^[a-zA-Z0-9_-]+:.*?## .*$$' $(MAKEFILE_LIST) | sort | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-30s\033[0m %s\n", $$1, $$2}'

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
TEST_NETWORK ?= test-net
TEST_DB_CONTAINER ?= db-test
TEST_SERVER_CONTAINER ?= server-test
TEST_SERVER_IMAGE ?= code_server:test
TEST_LOGS_DIR ?= test_logs
SCOPED_DOCKER_RUN = python3 deployment/scoped_env.py --env-file "$(ENV_FILE)"

.PHONY: build-os
build-os: ## Собрать образы системы с необходимыми утилитами для всех контенеров.
	docker build -t $(OS_IMAGE) -f deployment/os_server.dockerfile .

.PHONY: build-code
build-code: ## Собрать продакшн-образ с кодом сервера (без тестовых зависимостей и .env).
	docker build --target prod --build-arg OS_IMAGE=$(OS_IMAGE) -t $(SERVER_IMAGE) -f $(SERVER_DOCKERFILE) .

.PHONY: build-db
build-db: ## Собрать образ базы данных.
	docker build -t $(DB_IMAGE) -f deployment/code_mysql.dockerfile .

# Продакшн-образ code_server:1.0 сам задаёт CMD с Gunicorn (без --preload)
# и работает от непривилегированного пользователя appuser
# (см. decisions/0023-gunicorn-wsgi-server.md).
# Контейнер получает только переменные своей роли (MVP_DB_URL_PRODUCTION, CORS_ORIGINS).
RUN_SERVER = $(SCOPED_DOCKER_RUN) --role server -- -dp 127.0.0.1:$(SERVER_PORT):5000 --name=$(SERVER_CONTAINER) --network=$(RUN_NETWORK) $(SERVER_IMAGE)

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
	$(SCOPED_DOCKER_RUN) --role init-db -- --rm --network=$(RUN_NETWORK) $(SERVER_IMAGE) python3 -m app.db.init_db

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
		$(SCOPED_DOCKER_RUN) --role db -- -dp 127.0.0.1:$(DB_PORT):3306 -v $(DB_VOLUME):/var/lib/mysql --name=$(DB_CONTAINER) --network=$(RUN_NETWORK) $(DB_IMAGE); \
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
	@docker rm -f $(TEST_DB_CONTAINER) $(TEST_SERVER_CONTAINER) >/dev/null 2>&1 || true
	@docker network rm $(TEST_NETWORK) >/dev/null 2>&1 || true
	docker network create $(TEST_NETWORK)
	docker build -t $(DB_IMAGE) -f deployment/code_mysql.dockerfile .
	docker build --target test --build-arg OS_IMAGE=$(OS_IMAGE) -t $(TEST_SERVER_IMAGE) -f $(SERVER_DOCKERFILE) .
	# Флаг разрешает пользователю без SUPER создавать триггеры: ими тесты атомарности
	# вызывают настоящий сбой записи (см. decisions/0009-api-atomicity.md).
	# Порты на хост не публикуются: тесты запускаются внутри test-net через docker exec,
	# поэтому make test не конфликтует с make run по 3306/5000.
	# Роли db-test и server-test получают только тестовые реквизиты (без рабочего
	# MYSQL_ROOT_PASSWORD и MVP_DB_URL_PRODUCTION); схема db-test берётся из
	# MYSQL_TEST_DATABASE (при отсутствии — из MYSQL_DATABASE).
	$(SCOPED_DOCKER_RUN) --role db-test -- -d --name=$(TEST_DB_CONTAINER) --network=$(TEST_NETWORK) $(DB_IMAGE) --log-bin-trust-function-creators=1
	$(SCOPED_DOCKER_RUN) --role server-test -- -d --name=$(TEST_SERVER_CONTAINER) --network=$(TEST_NETWORK) $(TEST_SERVER_IMAGE)
	# Копируем ./tests при создании окружения, а не в образе, чтобы правки e2e-тестов
	# не сбрасывали кэш сборки, и при этом server-test сразу был готов к выборочному
	# запуску pytest tests после make test-env и make test-unit.
	docker cp ./tests $(TEST_SERVER_CONTAINER):/app/tests
	# Ждём реального TCP-подключения к целевой БД: временный init-сервер MySQL
	# запускается с --skip-networking, поэтому --protocol=TCP отсекает ложную готовность.
	@i=0; while [ $$i -lt 60 ]; do \
		if docker exec $(TEST_DB_CONTAINER) sh -c 'MYSQL_PWD="$$MYSQL_PASSWORD" mysql --protocol=TCP -h 127.0.0.1 --connect-timeout=2 -u "$$MYSQL_USER" -D "$$MYSQL_DATABASE" -e "SELECT 1"' >/dev/null 2>&1; then \
			exit 0; \
		fi; \
		i=$$((i + 1)); \
		sleep 1; \
	done; \
	echo "Error: MySQL ($(TEST_DB_CONTAINER)) did not become ready within 60 seconds" >&2; \
	exit 1

.PHONY: test-unit
test-unit: test-env ## Запуск внутренних тестов группы 5 (app/, без сервера, но с MySQL).
	docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -m pytest app -v

.PHONY: test-category
test-category: ## Запуск тестов одной категории в запущенном server-test (make test-category CATEGORY=spec|security|infra|perf|quality|internal).
	@if [ -z "$(CATEGORY)" ]; then echo "Error: укажите CATEGORY=spec|security|infra|perf|quality|internal" >&2; exit 1; fi
	@if [ "$(CATEGORY)" = "internal" ]; then \
		docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -m pytest app -m internal -v; \
	else \
		docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -m pytest tests -m "$(CATEGORY)" -v; \
	fi

.PHONY: test-cov
test-cov: test-env ## Запуск всех тестов в Docker с замером покрытия (coverage.py) и проверкой уровневых порогов.
	docker cp ./pyproject.toml $(TEST_SERVER_CONTAINER):/app/pyproject.toml
	docker cp ./quality $(TEST_SERVER_CONTAINER):/app/quality
	docker exec -w /app $(TEST_SERVER_CONTAINER) sh -c 'rm -f /app/.coverage /app/.coverage.* /app/coverage.json'
	docker exec -w /app -e COVERAGE_FILE=/app/.coverage $(TEST_SERVER_CONTAINER) python3 -m coverage run -m pytest app -v; unit_code=$$?; \
	docker exec -w /app -e COVERAGE_FILE=/app/.coverage $(TEST_SERVER_CONTAINER) python3 -m coverage run -m pytest tests -v; e2e_code=$$?; \
	docker exec -w /app -e COVERAGE_FILE=/app/.coverage $(TEST_SERVER_CONTAINER) python3 -m coverage combine; combine_code=$$?; \
	docker exec -w /app -e COVERAGE_FILE=/app/.coverage $(TEST_SERVER_CONTAINER) python3 -m coverage json -o /app/coverage.json; json_code=$$?; \
	docker exec -w /app $(TEST_SERVER_CONTAINER) python3 quality/check_coverage.py /app/coverage.json; cov_code=$$?; \
	exit $$(( unit_code || e2e_code || combine_code || json_code || cov_code ))

.PHONY: mutate
mutate: ## Мутационное тестирование ядра на unit-тестах app/ в server-test (make mutate [TARGET="app.request_status.*"]).
	@if [ "$$(docker inspect -f '{{.State.Running}}' $(TEST_SERVER_CONTAINER) 2>/dev/null)" != "true" ]; then \
		echo "Error: контейнер $(TEST_SERVER_CONTAINER) не запущен — выполните сначала make test-env" >&2; \
		exit 1; \
	fi
	docker cp ./pyproject.toml $(TEST_SERVER_CONTAINER):/app/pyproject.toml
	docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -m mutmut run $(if $(TARGET),"$(TARGET)",)
	docker exec -w /app $(TEST_SERVER_CONTAINER) sh -c 'python3 -m mutmut results | grep -v ": not checked" || true'

# Скрипт запуска Прогона 2 (`mutate-e2e`): без TARGET (или при SKIP_KILLED=1)
# отбирает из кэша Прогона 1 (`mutants/**/*.meta`) только неубитых мутантов
# (`survived`, `no tests` и др.), чтобы не перепроверять на e2e уже убитых
# unit-тестами `app/`.
define MUTATE_E2E_RUNNER
import fnmatch
import json
import os
import pathlib
import subprocess
import sys
from mutmut.__main__ import status_by_exit_code

CLOSED_STATUSES = {"killed", "timeout", "segfault", "caught by type check"}
target = os.environ.get("MUTMUT_TARGET", "").strip()
skip_flag = os.environ.get("MUTMUT_SKIP_KILLED", "").strip()
if skip_flag not in ("", "0", "1"):
    print(f"Error: SKIP_KILLED должен быть 0 или 1, получено: {skip_flag!r}", file=sys.stderr)
    sys.exit(1)

use_filter = (skip_flag == "1") or (not target and skip_flag != "0")
meta_files = sorted(pathlib.Path("mutants").rglob("*.meta")) if use_filter else []

if skip_flag == "1" and not meta_files:
    print("Error: кэш Прогона 1 mutants/ не найден — выполните сначала make mutate", file=sys.stderr)
    sys.exit(1)

cmd = [sys.executable, "-m", "mutmut", "run", "--max-children", "1"]
if meta_files:
    matched_total = 0
    selected: list[str] = []
    for meta_file in meta_files:
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Error: повреждён кэш Прогона 1 ({meta_file}): {exc} — перезапустите make mutate", file=sys.stderr)
            sys.exit(1)
        for name, exit_code in data.get("exit_code_by_key", {}).items():
            if target and not fnmatch.fnmatchcase(name, target):
                continue
            matched_total += 1
            if status_by_exit_code[exit_code] in CLOSED_STATUSES:
                continue
            selected.append(name)
    selected.sort()
    if target and matched_total == 0:
        print(f"Error: в кэше Прогона 1 (mutants/) нет мутантов по шаблону {target!r}", file=sys.stderr)
        sys.exit(1)
    if not selected:
        suffix = f" ({target})" if target else ""
        print(f"mutate-e2e: все {matched_total} мутантов{suffix} уже закрыты в Прогоне 1 (mutants/)")
        sys.exit(0)
    print(f"mutate-e2e: отобрано {len(selected)} из {matched_total} неубитых мутантов Прогона 1 (mutants/)")
    cmd.extend(selected)
else:
    if use_filter:
        print("Warning: кэш Прогона 1 mutants/ не найден — запускается полный mutate-e2e (выполните сначала make mutate для отбора неубитых)", file=sys.stderr)
    if target:
        cmd.append(target)

sys.exit(subprocess.run(cmd, check=False).returncode)
endef
export MUTATE_E2E_RUNNER

.PHONY: mutate-e2e
mutate-e2e: ## Мутационное тестирование на tests/{spec,infra,quality} без тестов гонок (make mutate-e2e [TARGET="app.api.routes.articles.*"] [SKIP_KILLED=1]).
	@if [ "$$(docker inspect -f '{{.State.Running}}' $(TEST_SERVER_CONTAINER) 2>/dev/null)" != "true" ]; then \
		echo "Error: контейнер $(TEST_SERVER_CONTAINER) не запущен — выполните сначала make test-env" >&2; \
		exit 1; \
	fi
	docker cp ./pyproject.toml $(TEST_SERVER_CONTAINER):/app/pyproject.toml
	# Внутри контейнера переключаем mutmut на отдельный каталог mutants_e2e и
	# тесты spec/infra/quality без специфических тестов гонок; --max-children 1
	# исключает гонку за порт 127.0.0.1:5000 и TRUNCATE в общей тестовой БД.
	docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -c 'old = "pytest_add_cli_args_test_selection = [\"app/\"]"; p = open("pyproject.toml", encoding="utf-8").read(); assert old in p, "expected mutmut selection line in pyproject.toml"; p = p.replace(old, "mutants_dir = \"mutants_e2e\"\npytest_add_cli_args_test_selection = [\"tests/spec\", \"tests/infra\", \"tests/quality\", \"-k\", \"not concurrency and not race\"]", 1); open("pyproject.toml", "w", encoding="utf-8").write(p)'
	docker exec -w /app -e MUTMUT_TARGET="$(TARGET)" -e MUTMUT_SKIP_KILLED="$(SKIP_KILLED)" $(TEST_SERVER_CONTAINER) python3 -c "$$MUTATE_E2E_RUNNER"
	docker exec -w /app $(TEST_SERVER_CONTAINER) sh -c 'python3 -m mutmut results | grep -v ": not checked" || true'

.PHONY: test
test: test-env ## Запуск всех 5 категорий тестов (app + tests) в Docker.
	# Логи копируются и после падения тестов: тогда они нужнее всего. Обычная
	# команда в рецепте остановила бы make на первой ошибке, поэтому коды
	# завершения запоминаются и возвращаются последним шагом.
	# Копирование идёт через временный staging-каталог рядом с $(TEST_LOGS_DIR),
	# чтобы при сбое docker exec/cp предыдущий комплект логов оставался целым,
	# а сам сбой отражался в итоговом коде завершения.
	docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -m pytest app -v; unit_code=$$?; \
	docker exec -w /app $(TEST_SERVER_CONTAINER) python3 -m pytest tests -v; e2e_code=$$?; \
	copy_code=0; \
	logs_dir="$$(printf %s "$(TEST_LOGS_DIR)" | sed 's:/*$$::')"; \
	if [ -z "$$logs_dir" ]; then \
		echo "Error: TEST_LOGS_DIR must not be empty or root" >&2; \
		copy_code=1; \
	else \
		test_tmp_dir=$$(docker exec $(TEST_SERVER_CONTAINER) sh -c 'printf %s "$${MVP_PATH:-/app}/test_tmp"') || copy_code=$$?; \
		if [ $$copy_code -eq 0 ] && [ -n "$$test_tmp_dir" ]; then \
			mkdir -p "$$(dirname "$$logs_dir")" || copy_code=$$?; \
		elif [ $$copy_code -eq 0 ]; then \
			copy_code=1; \
		fi; \
		if [ $$copy_code -eq 0 ]; then \
			staging_dir=$$(mktemp -d "$${logs_dir}.tmp.XXXXXX") || copy_code=$$?; \
			if [ $$copy_code -eq 0 ]; then \
				if docker cp "$(TEST_SERVER_CONTAINER):$$test_tmp_dir" "$$staging_dir/logs"; then \
					if [ -e "$$logs_dir" ] || [ -L "$$logs_dir" ]; then \
						if mv "$$logs_dir" "$$staging_dir/old"; then \
							if ! mv "$$staging_dir/logs" "$$logs_dir"; then \
								mv "$$staging_dir/old" "$$logs_dir" || true; \
								copy_code=1; \
							fi; \
						else \
							copy_code=1; \
						fi; \
					else \
						mv "$$staging_dir/logs" "$$logs_dir" || copy_code=$$?; \
					fi; \
				else \
					copy_code=$$?; \
				fi; \
				rm -rf "$$staging_dir"; \
			fi; \
		fi; \
	fi; \
	if [ $$copy_code -ne 0 ]; then \
		echo "Error: failed to copy test logs into $$logs_dir; previous logs preserved" >&2; \
	fi; \
	exit $$(( unit_code || e2e_code || copy_code ))

.PHONY: setup-dev
setup-dev: ## Создать локальное .venv и установить dev-инструменты Quality Gate.
	python3 -m venv .venv
	.venv/bin/pip install -r deployment/requirements-dev.txt

.PHONY: verify
verify: ## Запустить детерминированный Quality Gate (guard, black, ruff, mypy, import-linter, vulture, циклы, тесты маршрутов).
	./quality/verify.sh

.PHONY: openapi
openapi: ## Сгенерировать server/openapi.json из актуальных Pydantic-схем и реестра контрактов.
	@if [ -x .venv/bin/python ]; then PYTHONPATH=. .venv/bin/python -m app.api.openapi --write openapi.json; else PYTHONPATH=. python3 -m app.api.openapi --write openapi.json; fi

.PHONY: audit-prep
audit-prep: ## Собрать компактную сводку quality/.cache/audit_snapshot.md для архитектурного аудита.
	@if [ -x .venv/bin/python ]; then PYTHONPATH=.:quality .venv/bin/python quality/audit_prep.py; else PYTHONPATH=.:quality python3 quality/audit_prep.py; fi

.PHONY: approve-spec
approve-spec: ## Зафиксировать approved.sha256 для задачи (только пользователь: make approve-spec CHANGE=<slug>).
	@if [ -z "$(CHANGE)" ]; then echo "Error: укажите CHANGE=<slug> (например, make approve-spec CHANGE=0172-unique-nickname)" >&2; exit 1; fi
	@if [ -x .venv/bin/python ]; then PYTHONPATH=.:quality .venv/bin/python quality/spec_guard.py approve --change "$(CHANGE)"; else PYTHONPATH=.:quality python3 quality/spec_guard.py approve --change "$(CHANGE)"; fi

.PHONY: approve-test-change
approve-test-change: ## Одобрить правку защищённых тестов групп 1–4 (только пользователь: make approve-test-change CHANGE=<slug> FILE=<path[,path2]> REASON="...").
	@if [ -z "$(CHANGE)" ] || [ -z "$(FILE)" ] || [ -z "$(REASON)" ]; then echo "Error: укажите CHANGE=<slug>, FILE=<path[,path2]> и REASON=\"<причина>\"" >&2; exit 1; fi
	@if [ -x .venv/bin/python ]; then PYTHONPATH=.:quality .venv/bin/python quality/test_approval.py --change "$(CHANGE)" --file "$(FILE)" --reason "$(REASON)"; else PYTHONPATH=.:quality python3 quality/test_approval.py --change "$(CHANGE)" --file "$(FILE)" --reason "$(REASON)"; fi

.PHONY: approve-protected
approve-protected: ## Одобрить правку защищённых конфигов, правил и скриптов quality/ (только пользователь: make approve-protected CHANGE=<slug> FILE=<path[,path2]> REASON="...").
	@if [ -z "$(CHANGE)" ] || [ -z "$(FILE)" ] || [ -z "$(REASON)" ]; then echo "Error: укажите CHANGE=<slug>, FILE=<path[,path2]> и REASON=\"<причина>\"" >&2; exit 1; fi
	@if [ -x .venv/bin/python ]; then .venv/bin/python quality/protected_approval.py --change "$(CHANGE)" --file "$(FILE)" --reason "$(REASON)" $(if $(BASE),--base "$(BASE)",); else python3 quality/protected_approval.py --change "$(CHANGE)" --file "$(FILE)" --reason "$(REASON)" $(if $(BASE),--base "$(BASE)",); fi

.PHONY: fingerprint
fingerprint: ## Вычислить target_fingerprint для ревью (make fingerprint [MODE=diff_review|spec_review] [CHANGE=<slug>] [BASE=<ref>]).
	@mode="$(if $(MODE),$(MODE),diff_review)"; \
	if [ "$$mode" = "spec_review" ] && [ -z "$(CHANGE)" ]; then echo "Error: для MODE=spec_review укажите CHANGE=<slug>" >&2; exit 1; fi; \
	if [ -x .venv/bin/python ]; then py=".venv/bin/python"; else py="python3"; fi; \
	"$$py" quality/spec_guard.py fingerprint --mode "$$mode" $(if $(CHANGE),--change "$(CHANGE)",) $(if $(BASE),--base "$(BASE)",)

.PHONY: check-review
check-review: ## Проверить JSON-вердикт ревьюера fail-closed (make check-review FILE=<path> [CHANGE=<slug>]).
	@if [ -z "$(FILE)" ]; then echo "Error: укажите FILE=<path> (например, make check-review FILE=/tmp/verdict.json)" >&2; exit 1; fi
	@if [ -x .venv/bin/python ]; then PYTHONPATH=.:quality .venv/bin/python quality/review_gate.py --file "$(FILE)" $(if $(CHANGE),--change "$(CHANGE)",); else PYTHONPATH=.:quality python3 quality/review_gate.py --file "$(FILE)" $(if $(CHANGE),--change "$(CHANGE)",); fi
