.PHONY: run stop clean gen load schema kafka-schema setup teardown streamer-start streamer-stop
.DEFAULT_GOAL = run

# Starts the cluster, the application, Kafka, Prometheus and Grafana in detached mode.
run:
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
