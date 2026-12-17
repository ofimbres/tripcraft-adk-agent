.PHONY: install lint format typecheck test eval run-api run-web tf-validate docker-build scrub

install:
	uv sync --extra dev

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy app

test:
	uv run pytest

eval:
	uv run adk eval app tests/evals/tripcraft.evalset.json --config_file_path tests/evals/test_config.json

run-api:
	uv run uvicorn app.server:app --reload --port 8080

run-web:
	uv run adk web .

tf-validate:
	terraform -chdir=infra/terraform fmt -check -recursive
	terraform -chdir=infra/terraform init -backend=false
	terraform -chdir=infra/terraform validate

docker-build:
	docker build -f infra/Dockerfile -t tripcraft-adk-agent:local .

scrub:
	@echo "Checking for accidental secret material..."
	@! grep -rnE --exclude-dir=.git --exclude-dir=.venv --exclude-dir=__pycache__ --exclude='*.pyc' --exclude=ci.yml --exclude=Makefile "(AIza[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,}|BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY)" . || (echo "FOUND POTENTIAL SECRET!" && exit 1)
	@echo "Clean!"
