# Energosbyt

[![labs](https://github.com/pstpn/abds/actions/workflows/energosbyt.lab.yml/badge.svg)](https://github.com/pstpn/abds/actions/workflows/energosbyt.lab.yml)

Backend service of a fictional utility company, Lab 3 of the
[Architecture of Big Data Systems](https://github.com/sitnikovik/abds) course.
The lab 2 stack stays: three shards with two replicas each, a three-node
ClickHouse Keeper, Kafka streams, the HTTP service and Grafana. Apache Airflow
adds the orchestration layer: the `energosbyt_billing` DAG rebuilds the monthly
collectability mart `mart_billing` partition by partition, validates it and
moves orphan payments to the `bad_payments` quarantine.

## Stack

- ClickHouse `26.7`: six nodes, three shards of two replicas, replicated tables
  with Distributed wrappers on top
- ClickHouse Keeper `26.7`: three nodes, Raft quorum
- Kafka `7.6.1` in KRaft mode, one topic per shard per stream
- Prometheus and Grafana, provisioned from the repository
- HTTP service in Python 3 standard library only
- Streamer in Python, publishes readings and payments to Kafka
- Apache Airflow `3.1.0`: API server, scheduler and dag-processor in one
  container, PostgreSQL `16` for the metadata database
- Billing DAG `energosbyt_billing` in `dags/`, schedules on the 11th at 03:00
  Moscow time

## Run

```bash
make run              # starts the cluster, the app, Kafka, Prometheus, Grafana and Airflow
make airflow-wait     # waits for the Airflow API server and UI
make setup            # creates the schema, the Kafka integration and loads the datasets
make streamer-start   # starts the streamer in the background
# Grafana: http://localhost:3000, admin/admin
# Airflow: http://localhost:8081, admin/admin
make streamer-stop
make teardown
make stop
```

After `make run` the cluster is reachable from the host:

```bash
curl http://localhost:8123/ping
# Ok.

docker compose exec energosbyt_ch1 clickhouse-client \
  --query "SELECT shard_num, hostName() FROM system.clusters WHERE cluster = 'energosbyt' ORDER BY shard_num, hostName()"
# three shards, two replicas each
```

All configuration lives in `.env.local`: the app port, the ClickHouse, Kafka,
Grafana and Airflow connection settings. Containers reach each other by service
names.

## Make targets

| Target | Description |
| --- | --- |
| `make run` | Starts the cluster, the app, Kafka, Prometheus and Grafana |
| `make stop` | Stops the containers |
| `make clean` | Stops the containers and removes volumes |
| `make gen` | Generates CSV datasets of the dimensions and invoices into `data/` |
| `make load` | Loads `data/` into ClickHouse through the `*_dist` wrappers |
| `make schema` | Creates the local and Distributed tables on the cluster |
| `make kafka-schema` | Creates the Kafka tables and materialized views on the first replicas |
| `make setup` | `schema` + `kafka-schema` + `gen` + `load` |
| `make teardown` | Drops the tables, the Keeper paths, the topics and the consumer groups |
| `make streamer-start` | Starts the streamer in the background |
| `make streamer-stop` | Stops the streamer |
| `make airflow-wait` | Waits for the Airflow API server and web UI |
| `make demo-orphan` | Inserts an orphan payment for the 2023-11 billing month |
| `make demo-fix` | Removes the orphan payment from the facts and the quarantine |

`make setup` recreates the tables from scratch, so a repeated run never produces
duplicates. `make teardown` drops the tables first, waits for the DDL queue and
the replicas to release their Keeper paths, and only then removes the topics and
the consumer groups, so a repeated `make schema` never hits
`REPLICA_ALREADY_EXISTS`.

## Cluster

| Service | Role |
| --- | --- |
| `energosbyt_ch1`, `energosbyt_ch2` | shard 1, replicas 1 and 2 |
| `energosbyt_ch3`, `energosbyt_ch4` | shard 2, replicas 1 and 2 |
| `energosbyt_ch5`, `energosbyt_ch6` | shard 3, replicas 1 and 2 |
| `energosbyt_keeper1` … `3` | Keeper quorum |
| `energosbyt_kafka` | Kafka broker, KRaft |
| `energosbyt_kafka_ui` | Kafka UI on `:8080` |
| `energosbyt_kafka_exporter` | Kafka metrics for Prometheus |
| `prometheus` | Metrics on `:9090` |
| `grafana` | Dashboards on `:3000` |
| `app` | HTTP service on `APP_PORT` |
| `streamer` | Producer, started only by `make streamer-start` |
| `energosbyt_airflow_db` | PostgreSQL metadata database of Airflow |
| `energosbyt_airflow` | Airflow API server and UI on `AIRFLOW_PORT` (`:8081`), scheduler, dag-processor |

Every ClickHouse node gets its own macros `{shard}` and `{replica}` and the
shared topology in `configs/clickhouse/remote-servers.xml`. Kafka listens on
`29092` inside the docker network and on `9092` for the host.

## Data volumes

| Table | Rows | Source |
| --- | --- | --- |
| `dim_realty` | 1 000 | `make load` |
| `dim_gauges` | 1 100 | `make load` |
| `dim_tariffs` | 2 | `make load` |
| `dim_users` | 1 000 | `make load` |
| `fact_gauge_bindings` | 1 200 | `make load` |
| `fact_invoice` | 36 000 | `make load` |
| `fact_meter_readings` | ~1 096 000 | streamer |
| `fact_payments` | ~40 000 | streamer |
| `mart_billing` | 1 000 per built month | DAG `energosbyt_billing` |
| `bad_payments` | orphan payments only | DAG `quarantine` branch |

## Schema

Every local table is created with `ON CLUSTER energosbyt` on a `Replicated*`
engine and has a `*_dist` wrapper on top.

| Table | Engine | Sort key | Partitioning |
| --- | --- | --- | --- |
| `dim_realty` | `ReplicatedMergeTree` | `id` | — |
| `dim_gauges` | `ReplicatedMergeTree` | `id` | — |
| `dim_tariffs` | `ReplicatedReplacingMergeTree(updated_at)` | `(id, valid_from)` | — |
| `dim_users` | `ReplicatedReplacingMergeTree(updated_at)` | `id` | — |
| `fact_gauge_bindings` | `ReplicatedVersionedCollapsingMergeTree(sign, version)` | `(realty_id, gauge_id)` | — |
| `fact_meter_readings` | `ReplicatedReplacingMergeTree(created_at)` | `(realty_id, reading_date)` | `toYYYYMM(reading_date)` |
| `fact_invoice` | `ReplicatedMergeTree` | `(realty_id, created_at)` | `toYYYYMM(created_at)` |
| `fact_payments` | `ReplicatedMergeTree` | `(realty_id, created_at)` | `toYYYYMM(created_at)` |
| `mart_billing` | `ReplicatedMergeTree` | `(billing_month, realty_id)` | `toYYYYMM(billing_month)` |
| `bad_payments` | `ReplicatedMergeTree` | `(realty_id, created_at)` | `toYYYYMM(invoice_deadline)` |

The sort keys and the partitioning repeat the reasoning of lab 1: the versions
of a row share the key so the replacing engines collapse them, and the monthly
partitions let range queries read only the months they need.

`mart_billing` is partitioned by the billing month so the DAG can drop and
rebuild exactly one partition. Its sort key starts with `billing_month` and then
orders the objects of the month by `realty_id`, which matches both the month
filter and the per-object lookups. `bad_payments` is partitioned by the invoice
deadline month: every billing month has one deadline month, so the quarantine
branch can drop the partition before refilling it and keep repeated runs
idempotent.

Sharding keys:

- every fact table — `(realty_id - 1) % 3`: an object and all its versions and
  corrections live on one shard, so `ReplacingMergeTree` and
  `VersionedCollapsingMergeTree` collapse them, and the producer routes the
  object to the same shard through the topic number
- every dimension — `(id - 1) % 3`: the dimensions are small, and the uniform
  rule keeps an owner and its realty (`dim_users.id == dim_realty.id`) on the
  same shard

## API

All bodies are JSON, fields are `snake_case`, dates are `YYYY-MM-DD`,
timestamps are `YYYY-MM-DD HH:MM:SS`, errors are `{"message": "..."}`.
Reads go through the `*_dist` wrappers with `FINAL` where the replacing engines
need it. The service is read-only: readings and payments arrive from Kafka.
A Postman collection lives in `api/`.

| Method | Path | Description |
| --- | --- | --- |
| `GET` | `/ping` | Liveness probe, `200` with an empty body |
| `GET` | `/users/{id}` | Owner: `id`, `fio`, `phone`, `phone_prev` |
| `GET` | `/realty/{id}` | Realty object |
| `GET` | `/realty/{id}/readings?date_from&date_to` | Actual readings per date, inclusive range |
| `GET` | `/realty/{id}/invoices?limit&offset` | Invoices sorted by `created_at` descending, defaults `limit=10`, `offset=0` |
| `GET` | `/realty/{id}/payments?limit&offset` | Payments sorted by `created_at` descending, defaults `limit=10`, `offset=0` |
| `GET` | `/tariffs?date=` | Tariff version valid on the date |

## Kafka

| Stream | Topics | Readers |
| --- | --- | --- |
| Readings | `gauges_shard1` … `gauges_shard3` | `ch1`, `ch3`, `ch5` |
| Payments | `payments_shard1` … `payments_shard3` | `ch1`, `ch3`, `ch5` |

The producer picks the topic by `(realty_id - 1) % 3 + 1`. Each reader node
owns one Kafka table and one materialized view per stream; the second replica
of a shard receives the rows by replication. Consumer groups are unique per
table: `clickhouse_gauges_shardN` and `clickhouse_payments_shardN`.

## Grafana

The datasources and the dashboard are provisioned from `configs/grafana/`.
The dashboard has the cluster health and consumer lag panels from Prometheus
and the consumption, shard distribution, collectability and top realties
panels from ClickHouse.

## Airflow and billing mart

Airflow runs in `energosbyt_airflow`, built from `build/airflow/` on
`apache/airflow:3.1.0` with `clickhouse-connect==0.8.8`. On start the entrypoint
migrates the PostgreSQL metadata database, imports the `energosbyt_ch`
ClickHouse connection from `configs/airflow/connections.json` and starts the
dag-processor, scheduler and API server. The login is `admin/admin` from
`configs/airflow/passwords.json`; the DAG reads the connection through
`BaseHook` and stores no credentials.

The DAG `energosbyt_billing` (`dags/energosbyt_billing.py`) is scheduled
`0 3 11 * *` in Europe/Moscow and works on the window of its run:

- `refresh_billing_month` derives `billing_month` from `data_interval_start`,
  drops the `toYYYYMM(billing_month)` partition of `mart_billing` and inserts
  the month again from `fact_invoice_dist`, `fact_payments_dist` and
  `dim_realty_dist`; `insert_distributed_sync = 1` and `insert_quorum = 2` make
  the rows visible on both replicas at once;
- `validate_billing` raises `AirflowException` when the mart rows or the charged
  and paid sums disagree with the facts, and counts orphan payments of the month
  for the next task;
- `pick_path` is a `@task.branch` task: it returns `quarantine` when orphan
  payments exist and `publish` otherwise;
- `quarantine` drops the deadline-month partition of `bad_payments` and stores
  the month's orphan payments with `quarantined_at = now()`;
- `publish` logs the published month, and `summary` waits for either branch with
  `trigger_rule="none_failed_min_one_success"` and prints the run summary.

`mart_billing` holds one row per object and billing month with `charged`,
`paid` and `debt = toInt64(charged) - toInt64(paid)`. A payment belongs to the
billing month of its `invoice_deadline`. Payments without a matching invoice
(`realty_id`, `invoice_deadline`) never reach the mart and are stored in
`bad_payments` for manual review.

## Repository layout

```text
api/                    Postman collection
app/                    HTTP service
build/airflow/          Airflow image and entrypoint
configs/                ClickHouse, Keeper, Prometheus, Grafana and Airflow configuration
dags/                   Airflow DAGs
db/schema.sql           ClickHouse DDL of the cluster
docs/                   scenario walkthroughs
scripts/                generator, loader, schema, Kafka, demo and teardown scripts
streamer/               Kafka producer
data/                   generated CSV files, not committed
volume/                 ClickHouse, Kafka, Grafana and Airflow data, not committed
```

## Scenarios

Worked examples of the shard placement, replication, stream correction,
replica failure, collectability and the SCD patterns live in
[docs/scenarios.md](docs/scenarios.md) and [docs/scd.md](docs/scd.md).

## Lab 3 scenarios

Run after `make run`, `make airflow-wait` and `make setup`; the Airflow UI is
at `http://localhost:8081` (`admin/admin`). Unpause `energosbyt_billing`.

| Scenario | What was run | What was seen |
| --- | --- | --- |
| First run of the month | Trigger with logical date `2023-12-15 00:00` (window `2023-11-11 03:00` … `2023-12-11 03:00`) | Green run: `publish` success, `quarantine` skipped, `summary` success; partition `202311` of `mart_billing` has 1 000 rows, charged `243 985 500`, paid `45 907 218`, debt `198 078 282` |
| Backfill | Triggers with logical dates `2024-01-15` and `2024-02-15` | Three partitions `202311`, `202312`, `202401`, 1 000 rows each; charged `252 118 350` for both new months; the months do not mix |
| Idempotency | Clear the November run in the Grid and wait for the rerun | Green run; rows (`1 000`) and charged (`243 985 500`) are unchanged, no duplicates; the neighbouring months still match their invoices |
| Orphan in quarantine | `make demo-orphan`, then clear the November run | Green run: `quarantine` success, `publish` skipped, `summary` success; payment `realty_id = 999999`, price `77777`, deadline `2023-12-10` lands in `bad_payments`; `mart_billing` is unchanged; `make demo-fix` removes it |
| Pipeline bug | Break `refresh_billing_month` (for example, skip one object), clear the run | `validate_billing` fails after the two retries and prints the row and sum counters; downstream tasks are `upstream_failed`; after restoring the code and clearing the run, it is green again |
