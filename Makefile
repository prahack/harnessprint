.PHONY: check hooks

check:
	uv run ruff check src tests
	uv run ruff format --check src tests
	uv run mypy
	uv run pytest -q
	claude plugin validate .

hooks:
	git config core.hooksPath githooks
