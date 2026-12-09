# SCD patterns

The slowly changing dimension patterns of the project, now on the replicated
tables of the cluster. Run the statements on `energosbyt_ch1`:

```bash
docker compose exec energosbyt_ch1 clickhouse-client
```

Writes go through the `*_dist` wrappers, so the row lands on the shard of its
object and replicates inside the shard.

## Owner changed the name — SCD 1

A new row version with a later `updated_at` replaces the old name:

```sql
INSERT INTO energosbyt.dim_users_dist
SELECT id, 'Петрова Анна Сергеевна', phone, phone_prev, created_at, now()
FROM energosbyt.dim_users_dist FINAL WHERE id = 1;

SELECT fio FROM energosbyt.dim_users_dist FINAL WHERE id = 1;
-- Петрова Анна Сергеевна, the previous name is gone
```

## Owner changed the phone — SCD 3

The current phone moves to `phone_prev`:

```sql
INSERT INTO energosbyt.dim_users_dist
SELECT id, fio, '+79222222222', phone, created_at, now()
FROM energosbyt.dim_users_dist FINAL WHERE id = 1;

SELECT phone, phone_prev FROM energosbyt.dim_users_dist FINAL WHERE id = 1;
```

## Tariff changed on November 1st — SCD 2

Two versions of one tariff live in the same table, the query picks the version
valid on the date:

```sql
SELECT id, name, price_day_kwph, valid_from, valid_to
FROM energosbyt.dim_tariffs_dist FINAL ORDER BY valid_from;
```

```text
2023-11-01 00:00:00 │ 2026-11-01 00:00:00 │ 620
2026-11-01 00:00:00 │ 2099-01-01 00:00:00 │ 680
```

An invoice keeps the price computed with the version valid on its issue date,
the old invoice does not change.

## Gauge replacement — VersionedCollapsingMergeTree

The active binding is annulled with `sign = -1` and the same version, the new
installation gets `version + 1`:

```sql
INSERT INTO energosbyt.fact_gauge_bindings_dist VALUES
    (1, 1, now(), -1, 1),
    (2, 1, now(), 1, 2);

SELECT gauge_id, sign, version FROM energosbyt.fact_gauge_bindings_dist FINAL
WHERE realty_id = 1;
-- 2, 1, 2
```

Without `FINAL` the raw rows stay until the background merge:

```sql
SELECT gauge_id, sign, version FROM energosbyt.fact_gauge_bindings_dist
WHERE realty_id = 1 ORDER BY version;
```

## Reading correction — ReplacingMergeTree

A correction is a new row with the same key and a later `created_at`, the
stream delivers it through Kafka:

```bash
docker compose exec energosbyt_kafka kafka-console-producer \
  --bootstrap-server localhost:9092 --topic gauges_shard1
{"realty_id": 1, "user_id": 1, "tariff_id": 1, "gauge_id": 1, "reading_date": "2026-10-01", "day_kw": 1250, "night_kw": 300, "created_at": "2026-10-01 20:00:00"}
{"realty_id": 1, "user_id": 1, "tariff_id": 1, "gauge_id": 1, "reading_date": "2026-10-01", "day_kw": 1300, "night_kw": 310, "created_at": "2026-10-02 08:00:00"}
```

```sql
SELECT count() FROM energosbyt.fact_meter_readings_dist
WHERE realty_id = 1 AND reading_date = '2026-10-01';
-- 2 raw rows

SELECT day_kw, night_kw FROM energosbyt.fact_meter_readings_dist FINAL
WHERE realty_id = 1 AND reading_date = '2026-10-01';
-- one row: 1300, 310
```

## Erroneous row — DELETE

A row with a mistyped value is removed with a mutation on the cluster:

```sql
ALTER TABLE energosbyt.fact_meter_readings ON CLUSTER energosbyt DELETE
WHERE realty_id = 1 AND reading_date = '2026-10-01' AND day_kw = 999999;
```
