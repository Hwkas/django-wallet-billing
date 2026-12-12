.DEFAULT_GOAL := help
COMPOSE := docker compose

.PHONY: help up down restart logs ps build test test-local migrate superuser shell bill clean

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

up: ## Build and start everything (db, app on :8000, periodic billing)
	$(COMPOSE) up --build -d --wait
	@echo "API running at http://localhost:8000/api/"

down: ## Stop all containers (keeps the database volume)
	$(COMPOSE) down

restart: down up ## Rebuild and restart

logs: ## Follow logs from all services
	$(COMPOSE) logs -f

ps: ## Show container status
	$(COMPOSE) ps

build: ## Build the app image
	$(COMPOSE) build

test: ## Run the test suite inside the app container against PostgreSQL
	$(COMPOSE) up -d --wait db
	$(COMPOSE) run --build --rm --no-deps -e RUN_MIGRATIONS=0 app pytest -p no:cacheprovider -rs

test-local: ## Run the test suite locally with SQLite (needs uv)
	uv run pytest

migrate: ## Apply database migrations
	$(COMPOSE) run --rm app python manage.py migrate

superuser: ## Create a Django admin login (interactive), then open http://localhost:8000/admin/
	$(COMPOSE) exec app python manage.py createsuperuser

shell: ## Open a Django shell in the app container
	$(COMPOSE) run --rm app python manage.py shell

bill: ## Run one billing pass now
	$(COMPOSE) exec app python manage.py bill_active_sessions

clean: ## Stop containers and delete the database volume
	$(COMPOSE) down -v --remove-orphans
