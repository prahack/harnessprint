.PHONY: check bench hooks

check:
	uv run ruff check src tests bench
	uv run ruff format --check src tests bench
	uv run mypy
	uv run pytest -q
	claude plugin validate .

bench:
	uv run python bench/report_power.py

hooks:
	git config core.hooksPath githooks
