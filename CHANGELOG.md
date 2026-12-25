# Changelog

All notable changes to this project are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [0.3.0] - 2026-12-25

### Added

- Apache Airflow `3.1.0` with PostgreSQL metadata in `docker-compose.yml`,
  image in `build/airflow/` and connection and password configs in
  `configs/airflow/`
- Billing DAG `energosbyt_billing` in `dags/` with the `refresh_billing_month`,
  `validate_billing`, `pick_path`, `quarantine`, `publish` and `summary` tasks
- `mart_billing` and `bad_payments` tables with `*_dist` wrappers in
  `db/schema.sql`
- Make targets `airflow-wait`, `demo-orphan` and `demo-fix`
- `AIRFLOW_PORT`, `AIRFLOW_USER` and `AIRFLOW_PASSWORD` in `.env.local`

### Changed

- `make run` starts Airflow together with the lab 2 stack
- `make schema` creates the billing mart and the quarantine tables
- `make teardown` drops the billing mart and the quarantine tables

## [0.2.0] - 2026-11-01

### Added

- ClickHouse cluster of three shards with two replicas each and a three-node
  Keeper quorum in `docker-compose.yml`, node configuration in `configs/`
- Replicated tables with `*_dist` Distributed wrappers in `db/schema.sql`,
  sharded by `(realty_id - 1) % 3` for facts and `(id - 1) % 3` for dimensions
- `fact_payments` table and the `GET /realty/{id}/payments` endpoint
- Kafka in KRaft mode with `gauges_shardN` and `payments_shardN` topics,
  Kafka tables and materialized views on the first replica of every shard
- Streamer in `streamer/` publishing readings and payments with time
  acceleration, started by `make streamer-start`
- Prometheus and Grafana with a provisioned dashboard of cluster and business
  panels
- Make targets `schema`, `kafka-schema`, `streamer-start`, `streamer-stop`
- Scenario walkthroughs in `docs/scenarios.md`

### Changed

- The HTTP service reads only through the `*_dist` wrappers; the write
  endpoints of lab 1 are gone
- `make gen` and `make load` cover only the dimensions and the invoices
- `make teardown` drops the tables, the Keeper paths, the topics and the
  consumer groups

## [0.1.0] - 2026-11-01

### Added

- ClickHouse 26.7 in `docker-compose.yml` with data stored in `volume/`
- Star schema DDL in `db/schema.sql`
- Dataset generator and loader in `scripts/`
- HTTP service in `app/` with the lab 1 endpoints
- Make targets `gen`, `load`, `setup`, `teardown`
- Postman collection in `api/`
