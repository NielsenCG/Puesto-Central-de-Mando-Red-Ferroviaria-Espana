.PHONY: install dev demo run test lint format docker-up docker-down monitoring-up monitoring-down

PY ?= python

install:
	$(PY) -m pip install -r requirements.txt

dev:
	$(PY) -m pip install -r requirements-dev.txt

demo:
	$(PY) -m app --demo

run:
	$(PY) -m app

test:
	$(PY) -m pytest

lint:
	$(PY) -m ruff check .

format:
	$(PY) -m ruff format .

docker-up:
	docker compose up --build -d

docker-down:
	docker compose down

# Solo Prometheus y Grafana, la aplicación se arranca aparte
monitoring-up:
	docker compose -f docker-compose.monitoring.yml up -d

monitoring-down:
	docker compose -f docker-compose.monitoring.yml down
