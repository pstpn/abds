import os
import time

from envlocal import clickhouse_from_env, load_env, wait_clickhouse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_PATH = os.path.join(ROOT, "db", "schema.sql")

DDL_QUEUE_QUERY = (
    "SELECT count() AS busy FROM clusterAllReplicas('energosbyt', system.distributed_ddl_queue) "
    "WHERE status != 'Finished' AND query_create_time > now() - INTERVAL 15 MINUTE"
)

KEEPER_QUERY = "SELECT count() FROM system.zookeeper WHERE path = '/'"


def wait_keeper(ch, timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if int(ch.execute(KEEPER_QUERY).strip()) > 0:
                return
        except Exception:
            pass
        time.sleep(2)
    raise RuntimeError("ClickHouse Keeper did not become ready")


def wait_ddl_queue(ch, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = ch.query(DDL_QUEUE_QUERY)
        if rows and rows[0]["busy"] == 0:
            return
        time.sleep(2)
    raise RuntimeError("the DDL queue did not drain")


def apply_schema(ch, statements: list[str], timeout: int = 300) -> None:
    deadline = time.time() + timeout
    while True:
        try:
            for statement in statements:
                ch.execute(statement)
            return
        except Exception as err:
            if time.time() > deadline:
                raise
            print(f"retrying the schema: {err}", flush=True)
            time.sleep(5)


def main() -> None:
    env = load_env()
    database = env.get("CLICKHOUSE_DATABASE", "energosbyt")
    ch = clickhouse_from_env(env)
    wait_clickhouse(ch)
    wait_keeper(ch)
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        schema = fh.read()
    statements = [
        statement.strip().replace("__DATABASE__", database)
        for statement in schema.split(";")
        if statement.strip()
    ]
    apply_schema(ch, statements)
    wait_ddl_queue(ch)
    print(f"Schema created in database {database}")


if __name__ == "__main__":
    main()
