# Lab 2 scenarios

Worked examples of the cluster behaviour. Run them after `make run`,
`make setup` and a full `make streamer-start` run over the period.

## Reading lands on its shard

`realty_id = 1` routes to `(1 - 1) % 3 + 1 = 1`, so the message goes to
`gauges_shard1`:

```bash
docker compose exec energosbyt_kafka kafka-console-producer \
  --bootstrap-server localhost:9092 --topic gauges_shard1
{"realty_id": 1, "user_id": 1, "tariff_id": 1, "gauge_id": 1, "reading_date": "2026-10-01", "day_kw": 1250, "night_kw": 300, "created_at": "2026-10-01 20:00:00"}
```

The row appears on both replicas of shard 1 and nowhere else:

```bash
for node in ch1 ch2 ch3 ch4 ch5 ch6; do
  docker compose exec energosbyt_$node clickhouse-client --query \
    "SELECT '$node', count() FROM energosbyt.fact_meter_readings WHERE realty_id = 1 AND reading_date = '2026-10-01'"
done
# ch1: 1, ch2: 1, ch3..ch6: 0
```

## Replication within the shard

Counters of the replicas of one shard match:

```bash
docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT hostName() AS host, count() AS rows
    FROM clusterAllReplicas('energosbyt', energosbyt.fact_meter_readings)
    GROUP BY host ORDER BY host
"
# ch1 == ch2, ch3 == ch4, ch5 == ch6
```

## Correction from the stream

Send the same reading with a later `created_at`:

```bash
docker compose exec energosbyt_kafka kafka-console-producer \
  --bootstrap-server localhost:9092 --topic gauges_shard1
{"realty_id": 1, "user_id": 1, "tariff_id": 1, "gauge_id": 1, "reading_date": "2026-10-01", "day_kw": 999, "night_kw": 111, "created_at": "2026-10-02 08:00:00"}
```

The raw rows are two, the collapsed row is one:

```bash
docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT count() FROM energosbyt.fact_meter_readings
    WHERE realty_id = 1 AND reading_date = '2026-10-01'
"
# 2

docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT day_kw, night_kw FROM energosbyt.fact_meter_readings FINAL
    WHERE realty_id = 1 AND reading_date = '2026-10-01'
"
# 999, 111
```

## Lab 1 service works on the cluster

```bash
curl "localhost:8090/realty/1/readings?date_from=2023-11-01&date_to=2026-10-31"
# one actual reading per date, corrections from the stream applied
```

## Second replica failure

Stop the second replica of shard 1, the stream keeps writing to the first:

```bash
docker compose stop energosbyt_ch2
docker compose exec energosbyt_kafka kafka-console-producer \
  --bootstrap-server localhost:9092 --topic gauges_shard1
{"realty_id": 1, "user_id": 1, "tariff_id": 1, "gauge_id": 1, "reading_date": "2026-10-03", "day_kw": 1500, "night_kw": 400, "created_at": "2026-10-03 20:00:00"}

docker compose exec energosbyt_ch1 clickhouse-client --query \
  "SELECT count() FROM energosbyt.fact_meter_readings WHERE realty_id = 1 AND reading_date = '2026-10-03'"
# 1
```

Start it again, the replica catches up from the replication log:

```bash
docker compose start energosbyt_ch2
docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT hostName() AS host, count() AS rows
    FROM clusterAllReplicas('energosbyt', energosbyt.fact_meter_readings)
    WHERE realty_id = 1 AND reading_date = '2026-10-03'
    GROUP BY host ORDER BY host
"
# ch1: 1, ch2: 1
```

## Payments and collectability

Payments are below the charged amount and above zero:

```bash
docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT
        (SELECT sum(price) FROM energosbyt.fact_payments_dist) AS paid,
        (SELECT sum(price) FROM energosbyt.fact_invoice_dist) AS charged
"
# paid < charged, paid > 0
```

Invoices with partial payments exist:

```bash
docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT realty_id, invoice_deadline, count() AS payments, sum(price) AS paid
    FROM energosbyt.fact_payments_dist
    GROUP BY realty_id, invoice_deadline
    ORDER BY payments DESC
    LIMIT 5
"
```

The collectability panel of the dashboard shows paid below charged for every
month.

## Consumption from all shards

After a full streamer run the consumption panel shows all 36 months, and the
shard panel shows rows on all three shards:

```bash
docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT toStartOfMonth(reading_date) AS month, count() AS rows
    FROM energosbyt.fact_meter_readings_dist
    GROUP BY month ORDER BY month
"
# 36 months

docker compose exec energosbyt_ch1 clickhouse-client --query "
    SELECT _shard_num, count() FROM energosbyt.fact_meter_readings_dist
    GROUP BY _shard_num ORDER BY _shard_num
"
# three shards with rows of the same order
```

## Consumer lag after the stream

```bash
docker compose exec energosbyt_kafka kafka-consumer-groups \
  --bootstrap-server localhost:9092 --describe --group clickhouse_gauges_shard1
# after make streamer-stop: CURRENT-OFFSET == LOG-END-OFFSET, LAG == 0
```
