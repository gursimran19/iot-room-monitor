.PHONY: help up sim down logs psql test dashboard rebuild

help:            ## Show this help
	@grep -E '^[a-z]+:.*## ' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-10s %s\n", $$1, $$2}'

up:              ## Start the stack (for a real ESP32)
	docker compose up -d --build

sim:             ## Start the stack with simulated devices
	docker compose --profile sim up -d --build

down:            ## Stop everything
	docker compose --profile sim down

logs:            ## Follow pipeline logs
	docker compose logs -f ingestor transformer

psql:            ## Open a SQL shell
	docker compose exec postgres psql -U iot -d iot

test:            ## Run tests (integration tests need TEST_DATABASE_URL)
	pytest -v

rebuild:         ## Rebuild all analytics tables from raw data
	docker compose exec transformer python -m pipeline.transform --full

dashboard:       ## Regenerate the Grafana dashboard JSON
	python scripts/build_dashboard.py
