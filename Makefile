.PHONY: install dev demo run test lint format docker-up docker-down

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
