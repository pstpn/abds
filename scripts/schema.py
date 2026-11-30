import os
import time

from envlocal import clickhouse_from_env, load_env, wait_clickhouse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCHEMA_PATH = os.path.join(ROOT, "db", "schema.sql")

DDL_QUEUE_QUERY = (
    "SELECT count() AS busy FROM clusterAllReplicas('energosbyt', system.distributed_ddl_queue) "
    "WHERE status != 'Finished' AND query_create_time > now() - INTERVAL 15 MINUTE"
)


def wait_ddl_queue(ch, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = ch.query(DDL_QUEUE_QUERY)
        if rows and rows[0]["busy"] == 0:
            return
        time.sleep(2)
    raise RuntimeError("the DDL queue did not drain")


def main() -> None:
    env = load_env()
    database = env.get("CLICKHOUSE_DATABASE", "energosbyt")
    ch = clickhouse_from_env(env)
    wait_clickhouse(ch)
    with open(SCHEMA_PATH, encoding="utf-8") as fh:
        schema = fh.read()
    for statement in schema.split(";"):
        statement = statement.strip()
        if not statement:
            continue
        ch.execute(statement.replace("__DATABASE__", database))
    wait_ddl_queue(ch)
    print(f"Schema created in database {database}")


if __name__ == "__main__":
    main()
