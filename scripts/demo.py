import sys

from envlocal import clickhouse_from_env, load_env, wait_clickhouse

ORPHAN_REALTY_ID = 999999
ORPHAN_DEADLINE = "2023-12-10"


def main() -> None:
    action = sys.argv[1] if len(sys.argv) > 1 else ""
    env = load_env()
    ch = clickhouse_from_env(env)
    wait_clickhouse(ch)
    if action == "orphan":
        ch.execute(
            "INSERT INTO energosbyt.fact_payments_dist "
            "(realty_id, user_id, price, invoice_deadline, created_at) "
            f"VALUES ({ORPHAN_REALTY_ID}, 1, 77777, '{ORPHAN_DEADLINE}', now())",
            settings={"insert_distributed_sync": 1, "insert_quorum": 2},
        )
        print("Orphan payment inserted for the 2023-11 billing month")
    elif action == "fix":
        for table in ("fact_payments", "bad_payments"):
            ch.execute(
                f"ALTER TABLE energosbyt.{table} ON CLUSTER energosbyt DELETE "
                f"WHERE realty_id = {ORPHAN_REALTY_ID} "
                f"AND invoice_deadline = '{ORPHAN_DEADLINE}' "
                "SETTINGS mutations_sync = 1"
            )
        print("Orphan payment removed")
    else:
        raise SystemExit("usage: demo.py orphan|fix")


if __name__ == "__main__":
    main()
