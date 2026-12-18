# Muse Deploy — short commands
# `make help` se saari list

.DEFAULT_GOAL := help
SHELL := /bin/bash
PORT ?= 8000
NAME ?= muse-deploy

.PHONY: help install run docker-build docker-up docker-down docker-logs zip push clean

help:  ## ye list dikhao
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-14s\033[0m %s\n", $$1, $$2}'

install:  ## local python deps + chromium (venv me)
	python3 -m venv .venv
	. .venv/bin/activate && pip install -U pip && pip install -r requirements.txt
	. .venv/bin/activate && python -m playwright install chromium

run:  ## local run (panel :8000)
	APP_DATA_DIR="$$PWD/data" HEADLESS=$${HEADLESS:-0} python -m app.main

docker-build:  ## image build
	docker build -t $(NAME) .

docker-up:  ## compose se start (background)
	mkdir -p data logs screens accounts
	docker compose up -d --build
	docker compose logs -f --tail=60

docker-down:  ## stop + remove
	docker compose down

docker-logs:  ## container logs
	docker logs -f --tail=80 $(NAME)

zip:  ## clean zip banao (data/secrets ke bina)
	rm -f muse-deploy.zip
	git archive --format=zip -o muse-deploy.zip HEAD 2>/dev/null || \
	  zip -r muse-deploy.zip . -x 'data/*' 'logs/*' 'screens/*' 'accounts/*' '*.zip' '.git/*' '__pycache__/*' '.env' '.venv/*'
	@echo "→ muse-deploy.zip"

push:  ## GitHub pe push (repo URL do: make push URL=...)
	bash push-to-github.sh $(URL)

clean:  ## caches saaf karo (data safe rehta hai)
	find . -name __pycache__ -type d -prune -exec rm -rf {} + 2>/dev/null || true
	rm -rf .pytest_cache .ruff_cache
	@echo "clean done (data/ untouched)"
