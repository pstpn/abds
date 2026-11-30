import os
import subprocess
import time

from envlocal import clickhouse_from_env, load_env, wait_clickhouse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

READERS = {
    1: "energosbyt_ch1",
    2: "energosbyt_ch3",
    3: "energosbyt_ch5",
}

KAFKA_TABLE = """
CREATE TABLE IF NOT EXISTS {database}.{table} (
    {columns}
) ENGINE = Kafka
SETTINGS
    kafka_broker_list = 'energosbyt_kafka:29092',
    kafka_topic_list = '{topic}',
    kafka_group_name = '{group}',
    kafka_format = 'JSONEachRow',
    kafka_num_consumers = 1
"""

VIEW = """
CREATE MATERIALIZED VIEW IF NOT EXISTS {database}.{view}
TO {database}.{target}
AS SELECT {columns} FROM {database}.{source}
"""

GAUGE_COLUMNS = (
    "realty_id UInt64, user_id UInt64, tariff_id UInt64, gauge_id UInt64, "
    "reading_date Date, day_kw UInt32, night_kw UInt32, created_at DateTime"
)
PAYMENT_COLUMNS = (
    "realty_id UInt64, user_id UInt64, price UInt64, "
    "invoice_deadline Date, created_at DateTime"
)


def compose_exec(service: str, *args: str) -> None:
    subprocess.run(
        ["docker", "compose", "--env-file", ".env.local", "exec", "-T", service, *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )


def clickhouse_query(node: str, sql: str) -> None:
    compose_exec(node, "clickhouse-client", "--query", sql)


def create_topic(topic: str, timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            compose_exec(
                "energosbyt_kafka",
                "kafka-topics",
                "--bootstrap-server", "localhost:9092",
                "--create", "--if-not-exists",
                "--topic", topic,
                "--partitions", "1",
                "--replication-factor", "1",
            )
            return
        except subprocess.CalledProcessError:
            time.sleep(3)
    raise RuntimeError(f"Kafka did not accept the topic {topic}")


def main() -> None:
    env = load_env()
    database = env.get("CLICKHOUSE_DATABASE", "energosbyt")
    wait_clickhouse(clickhouse_from_env(env))

    for shard in (1, 2, 3):
        for topic_prefix in ("gauges", "payments"):
            create_topic(f"{topic_prefix}_shard{shard}")

    for shard, node in READERS.items():
        clickhouse_query(node, KAFKA_TABLE.format(
            database=database,
            table=f"kafka_gauge_readings_shard{shard}",
            columns=GAUGE_COLUMNS,
            topic=f"gauges_shard{shard}",
            group=f"clickhouse_gauges_shard{shard}",
        ))
        clickhouse_query(node, VIEW.format(
            database=database,
            view=f"mv_kafka_to_meter_readings_shard{shard}",
            target="fact_meter_readings",
            columns="realty_id, user_id, tariff_id, gauge_id, reading_date, day_kw, night_kw, created_at",
            source=f"kafka_gauge_readings_shard{shard}",
        ))
        clickhouse_query(node, KAFKA_TABLE.format(
            database=database,
            table=f"kafka_payments_shard{shard}",
            columns=PAYMENT_COLUMNS,
            topic=f"payments_shard{shard}",
            group=f"clickhouse_payments_shard{shard}",
        ))
        clickhouse_query(node, VIEW.format(
            database=database,
            view=f"mv_kafka_to_payments_shard{shard}",
            target="fact_payments",
            columns="realty_id, user_id, price, invoice_deadline, created_at",
            source=f"kafka_payments_shard{shard}",
        ))

    print("Kafka topics, tables and materialized views created")


if __name__ == "__main__":
    main()
