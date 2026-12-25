import os
import subprocess
import time

from envlocal import clickhouse_from_env, load_env, wait_clickhouse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

TABLES = [
    "mv_kafka_to_meter_readings_shard1",
    "mv_kafka_to_meter_readings_shard2",
    "mv_kafka_to_meter_readings_shard3",
    "mv_kafka_to_payments_shard1",
    "mv_kafka_to_payments_shard2",
    "mv_kafka_to_payments_shard3",
    "kafka_gauge_readings_shard1",
    "kafka_gauge_readings_shard2",
    "kafka_gauge_readings_shard3",
    "kafka_payments_shard1",
    "kafka_payments_shard2",
    "kafka_payments_shard3",
    "mart_billing_dist",
    "bad_payments_dist",
    "fact_payments_dist",
    "fact_invoice_dist",
    "fact_meter_readings_dist",
    "fact_gauge_bindings_dist",
    "dim_users_dist",
    "dim_tariffs_dist",
    "dim_gauges_dist",
    "dim_realty_dist",
    "mart_billing",
    "bad_payments",
    "fact_payments",
    "fact_invoice",
    "fact_meter_readings",
    "fact_gauge_bindings",
    "dim_users",
    "dim_tariffs",
    "dim_gauges",
    "dim_realty",
]

TOPICS = [f"gauges_shard{n}" for n in (1, 2, 3)] + [f"payments_shard{n}" for n in (1, 2, 3)]
GROUPS = [f"clickhouse_gauges_shard{n}" for n in (1, 2, 3)] + [
    f"clickhouse_payments_shard{n}" for n in (1, 2, 3)
]

DDL_QUEUE_QUERY = (
    "SELECT count() AS busy FROM clusterAllReplicas('energosbyt', system.distributed_ddl_queue) "
    "WHERE status != 'Finished' AND query_create_time > now() - INTERVAL 15 MINUTE"
)

KEEPER_PATHS_QUERY = (
    "SELECT (SELECT count() FROM system.zookeeper WHERE path = '/clickhouse/tables/1') "
    "+ (SELECT count() FROM system.zookeeper WHERE path = '/clickhouse/tables/2') "
    "+ (SELECT count() FROM system.zookeeper WHERE path = '/clickhouse/tables/3') AS busy"
)


def compose_exec(service: str, *args: str, stdin: str | None = None, check: bool = True) -> None:
    subprocess.run(
        ["docker", "compose", "--env-file", ".env.local", "exec", "-T", service, *args],
        cwd=ROOT,
        check=check,
        input=stdin,
        capture_output=True,
        text=True,
    )


def wait_until(check, timeout: int, what: str) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if check():
            return
        time.sleep(2)
    raise RuntimeError(f"timeout waiting for {what}")


def main() -> None:
    env = load_env()
    database = env.get("CLICKHOUSE_DATABASE", "energosbyt")
    ch = clickhouse_from_env(env)
    wait_clickhouse(ch)

    for table in TABLES:
        ch.execute(f"DROP TABLE IF EXISTS {database}.{table} ON CLUSTER energosbyt SYNC")

    wait_until(
        lambda: ch.query(DDL_QUEUE_QUERY)[0]["busy"] == 0,
        120,
        "the DDL queue",
    )

    wait_until(
        lambda: ch.query(KEEPER_PATHS_QUERY)[0]["busy"] == 0,
        60,
        "the replicas to release the Keeper paths",
    )
    compose_exec(
        "energosbyt_keeper1",
        "clickhouse-keeper-client",
        "--host", "localhost",
        "--port", "9181",
        stdin="rmr /clickhouse/tables 100000\ny\n",
    )

    for topic in TOPICS:
        compose_exec(
            "energosbyt_kafka",
            "kafka-topics",
            "--bootstrap-server", "localhost:9092",
            "--delete", "--topic", topic,
            check=False,
        )
    for group in GROUPS:
        compose_exec(
            "energosbyt_kafka",
            "kafka-consumer-groups",
            "--bootstrap-server", "localhost:9092",
            "--delete", "--group", group,
            check=False,
        )

    print(f"Tables, Keeper paths, topics and groups removed for database {database}")


if __name__ == "__main__":
    main()
