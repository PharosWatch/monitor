.PHONY: install test lint format proto
install:
	python3 -m venv .venv && .venv/bin/pip install -e ".[dev]"
test:
	.venv/bin/python -m pytest -q
lint:
	.venv/bin/ruff check src tests
format:
	.venv/bin/ruff format src tests --exclude 'src/zlwd_monitor/*_pb2*.py'
proto:
	PATH=.venv/bin:$$PATH ./scripts/gen_proto.sh
