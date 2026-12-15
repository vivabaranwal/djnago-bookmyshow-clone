# Developer commands (Linux/macOS). On Windows use scripts/dev.ps1.
PY ?= python

.PHONY: services install migrate seed run test coverage worker beat lint

services:   ## start PostgreSQL and Redis
	docker compose up -d --wait

install:
	$(PY) -m pip install -r requirements-dev.txt

migrate:
	$(PY) manage.py migrate

seed:
	$(PY) manage.py seed_demo

run:
	$(PY) manage.py runserver

test:
	$(PY) manage.py test --noinput

coverage:
	coverage run manage.py test --noinput && coverage report

worker:
	celery -A bookmyseat worker -l info

beat:
	celery -A bookmyseat beat -l info

lint:
	ruff check .
