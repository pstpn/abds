.PHONY: run stop clean gen load schema kafka-schema setup teardown streamer-start streamer-stop airflow-wait demo-orphan demo-fix
.DEFAULT_GOAL = run

# Starts the cluster, the application, Kafka, Prometheus, Grafana and Airflow in detached mode.
run:
	@mkdir -p volume/airflow volume/airflow-db
	@chmod 777 volume/airflow volume/airflow-db
	docker compose --env-file .env.local --profile streamer build
	docker compose --env-file .env.local up -d

# Stops all running services.
stop:
	docker compose --env-file .env.local down

# Stops all services and removes volumes.
clean:
	docker compose --env-file .env.local down -v

# Generates CSV datasets of the dimensions and invoices into data/.
gen:
	python3 scripts/generate.py

# Loads datasets from data/ into ClickHouse through the *_dist wrappers.
load:
	python3 scripts/load.py

# Creates the local and Distributed tables on the cluster.
schema:
	python3 scripts/schema.py

# Creates the Kafka tables and materialized views on the first replica of every shard.
kafka-schema:
	python3 scripts/kafka_schema.py

# Creates the schema, the Kafka integration, then generates and loads the data.
setup: schema kafka-schema gen load

# Drops the tables, the Keeper paths, the topics and the consumer groups.
teardown:
	python3 scripts/teardown.py

# Starts the streamer in the background.
streamer-start:
	docker compose --env-file .env.local up -d streamer

# Stops the streamer.
streamer-stop:
	docker compose --env-file .env.local rm -sf streamer

# Waits for the Airflow API server and web UI.
airflow-wait:
	@echo "Waiting for Airflow..."
	@set -a; . ./.env.local; set +a; \
	until curl -sf "http://localhost:$${AIRFLOW_PORT:-8081}/healthz" >/dev/null 2>&1; do \
		echo "Airflow is not ready yet, waiting..."; \
		sleep 5; \
	done
	@echo "Airflow is ready: http://localhost:8081 (admin/admin)"

# Inserts an orphan payment for the 2023-11 billing month.
demo-orphan:
	python3 scripts/demo.py orphan

# Removes the orphan payment from the facts and the quarantine table.
demo-fix:
	python3 scripts/demo.py fix
