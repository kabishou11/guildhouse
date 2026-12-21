.PHONY: help install web dev test lint prove build docker serve demo clean

help:
	@echo "Guildhouse dev targets"
	@echo "  make install   Install Python (uv) + Web (npm) dependencies"
	@echo "  make web       Build the WebUI into src/guildhouse/static"
	@echo "  make test      Run the pytest suite"
	@echo "  make lint      Run ruff"
	@echo "  make prove     Run the 18-scenario invariant suite"
	@echo "  make build     Build wheel + sdist (runs web first)"
	@echo "  make docker    Build the Docker image"
	@echo "  make demo      Run the offline guided demo"
	@echo "  make serve     Start the local control plane + WebUI"

install:
	uv sync --extra dev --extra mcp
	cd web && npm ci

web:
	cd web && npm run build

test: web
	uv run pytest -q

lint:
	uv run ruff check src tests

prove:
	uv run guild prove

build: web
	uv build

docker:
	docker build -t guildhouse:0.2.0 .

demo:
	uv run guild demo

serve:
	uv run guild serve

clean:
	rm -rf dist .pytest_cache .ruff_cache web/dist
	find src/guildhouse/static -mindepth 1 ! -name '.gitkeep' -delete 2>/dev/null || true
