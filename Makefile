SHELL := /usr/bin/env bash
UV ?= uv
APP_FOLDER := ./url_shortener/

.PHONY: ruff_formatter
ruff_formatter:
	$(UV) run --group linters ruff format

.PHONY: mypy
mypy:
	$(UV) run --group linters mypy --exclude /alembic/ $(APP_FOLDER)

.PHONY: ruff
ruff:
	$(UV) run --group linters ruff check --exit-non-zero-on-fix
	$(UV) run --group linters ruff format --check --diff

.PHONY: linters
linters: ruff mypy

.PHONY: unit
unit:
	$(UV) run --group tests pytest

.PHONY: unit_cov
unit_cov:
	$(UV) run --group tests pytest --cov --cov-branch
