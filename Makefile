COMPOSE ?= docker compose
DB ?= car_service

.PHONY: up down logs install update test lint types shell psql

up:
	$(COMPOSE) up -d

down:
	$(COMPOSE) down

logs:
	$(COMPOSE) logs -f odoo

install:
	$(COMPOSE) exec -T odoo sh -c 'odoo -d $(DB) -i car_service --db_host=$$HOST --db_port=$$PORT --db_user=$$USER --db_password=$$PASSWORD --stop-after-init --no-http'

update:
	$(COMPOSE) exec -T odoo sh -c 'odoo -d $(DB) -u car_service --db_host=$$HOST --db_port=$$PORT --db_user=$$USER --db_password=$$PASSWORD --stop-after-init --no-http'

test:
	$(COMPOSE) exec -T odoo sh -c 'odoo -d $(DB) -u car_service --test-enable --test-tags /car_service --db_host=$$HOST --db_port=$$PORT --db_user=$$USER --db_password=$$PASSWORD --http-port=8079 --stop-after-init --no-http'

lint:
	uv run ruff check .

types:
	uv run mypy

shell:
	$(COMPOSE) exec odoo sh -c 'odoo shell -d $(DB) --db_host=$$HOST --db_port=$$PORT --db_user=$$USER --db_password=$$PASSWORD'

psql:
	$(COMPOSE) exec db sh -c 'psql -U $$POSTGRES_USER -d $(DB)'
