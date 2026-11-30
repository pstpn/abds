# Energosbyt

[![labs](https://github.com/pstpn/abds/actions/workflows/energosbyt.energosbyt.lab.yml/badge.svg)](https://github.com/pstpn/abds/actions/workflows/energosbyt.energosbyt.lab.yml)

Backend service of a fictional utility company, Lab 2 of the
[Architecture of Big Data Systems](https://github.com/sitnikovik/abds) course.
The single ClickHouse instance of lab 1 grew into a cluster of three shards with
two replicas each, backed by a three-node ClickHouse Keeper. Meter readings and
payments arrive as a stream through Kafka, one topic per shard, and the whole
picture — replica health, consumer lag, consumption and collectability — is
visible on a provisioned Grafana dashboard.

## Stack

- ClickHouse `26.7`: six nodes, three shards of two replicas, replicated tables
  with Distributed wrappers on top
- ClickHouse Keeper `26.7`: three nodes, Raft quorum
- Kafka `7.6.1` in KRaft mode, one topic per shard per stream
- Prometheus and Grafana, provisioned from the repository
- HTTP service in Python 3 standard library only
- Streamer in Python, publishes readings and payments to Kafka

## Run

```bash
make run              # starts the cluster, the app, Kafka, Prometheus and Grafana
make setup            # creates the schema, the Kafka integration and loads the datasets
make streamer-start   # starts the streamer in the background
# the dashboard is at http://localhost:3000, admin/admin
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

All configuration lives in `.env.local`: the app port, the ClickHouse, Kafka and
Grafana connection settings. Containers reach each other by service names.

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

The sort keys and the partitioning repeat the reasoning of lab 1: the versions
of a row share the key so the replacing engines collapse them, and the monthly
partitions let range queries read only the months they need.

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

## Repository layout

```text
api/                    Postman collection
app/                    HTTP service
configs/                ClickHouse, Keeper, Prometheus and Grafana configuration
db/schema.sql           ClickHouse DDL of the cluster
docs/                   scenario walkthroughs
scripts/                generator, loader, schema, Kafka and teardown scripts
streamer/               Kafka producer
data/                   generated CSV files, not committed
volume/                 ClickHouse, Kafka and Grafana data, not committed
```

## Scenarios

Worked examples of the shard placement, replication, stream correction,
replica failure, collectability and the SCD patterns live in
[docs/scenarios.md](docs/scenarios.md) and [docs/scd.md](docs/scd.md).
