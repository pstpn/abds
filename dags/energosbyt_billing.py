from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from airflow.exceptions import AirflowException
from airflow.sdk import dag, get_current_context, task
from airflow.sdk.bases.hook import BaseHook

CONN_ID = "energosbyt_ch"
TIMEZONE = ZoneInfo("Europe/Moscow")
DATABASE = "energosbyt"


def ch_client():
    import clickhouse_connect

    conn = BaseHook.get_connection(CONN_ID)
    if conn.host is None or conn.port is None:
        raise AirflowException(
            f"connection {CONN_ID} is incomplete: host={conn.host}, port={conn.port}"
        )
    return clickhouse_connect.get_client(
        host=conn.host,
        port=conn.port,
        username=conn.login or "default",
        password=conn.password or "",
        database=conn.schema or DATABASE,
    )


def drop_partition_if_exists(client, table: str, partition: str) -> None:
    parts = client.query(
        "SELECT count() FROM clusterAllReplicas('energosbyt', system.parts) "
        f"WHERE database = '{DATABASE}' AND table = '{table}' "
        f"AND partition = '{partition}' AND active"
    ).result_rows[0][0]
    if parts:
        client.command(
            f"ALTER TABLE {DATABASE}.{table} ON CLUSTER energosbyt DROP PARTITION {partition}"
        )


@dag(
    dag_id="energosbyt_billing",
    description="Monthly billing mart rebuild and orphan payment quarantine",
    schedule="0 3 11 * *",
    start_date=datetime(2023, 11, 1, tzinfo=TIMEZONE),
    catchup=False,
    max_active_runs=1,
    default_args={
        "retries": 2,
        "retry_delay": timedelta(seconds=15),
    },
)
def energosbyt_billing():

    @task
    def refresh_billing_month() -> str:
        context = get_current_context()
        month = context["data_interval_start"].date().replace(day=1)
        billing_month = month.isoformat()
        partition = month.strftime("%Y%m")
        client = ch_client()
        drop_partition_if_exists(client, "mart_billing", partition)
        client.command(
            f"INSERT INTO {DATABASE}.mart_billing_dist "
            "SETTINGS insert_distributed_sync = 1, insert_quorum = 2 "
            "SELECT "
            "i.billing_month, "
            "i.realty_id, "
            "any(r.address) AS address, "
            "i.charged, "
            "toUInt64(ifNull(p.paid, 0)) AS paid, "
            "toInt64(i.charged) - toInt64(ifNull(p.paid, 0)) AS debt "
            "FROM ("
            "SELECT "
            "toStartOfMonth(dateSub(deadline, INTERVAL 1 MONTH)) AS billing_month, "
            "realty_id, "
            "deadline, "
            "toUInt64(sum(price)) AS charged "
            f"FROM {DATABASE}.fact_invoice_dist "
            "WHERE toStartOfMonth(dateSub(deadline, INTERVAL 1 MONTH)) = "
            f"'{billing_month}' "
            "GROUP BY billing_month, realty_id, deadline"
            ") AS i "
            f"GLOBAL LEFT JOIN {DATABASE}.dim_realty_dist AS r ON r.id = i.realty_id "
            "GLOBAL LEFT JOIN ("
            "SELECT realty_id, invoice_deadline, toUInt64(sum(price)) AS paid "
            f"FROM {DATABASE}.fact_payments_dist "
            "WHERE toStartOfMonth(dateSub(invoice_deadline, INTERVAL 1 MONTH)) = "
            f"'{billing_month}' "
            "GROUP BY realty_id, invoice_deadline"
            ") AS p ON p.realty_id = i.realty_id AND p.invoice_deadline = i.deadline "
            "GROUP BY i.billing_month, i.realty_id, i.charged, p.paid"
        )
        rows = client.query(
            f"SELECT count() FROM {DATABASE}.mart_billing_dist "
            f"WHERE billing_month = '{billing_month}'"
        ).result_rows[0][0]
        client.close()
        print(f"mart_billing rebuilt for {billing_month}: {rows} rows")
        return billing_month

    @task
    def validate_billing(billing_month: str) -> dict:
        client = ch_client()
        mart = client.query(
            f"SELECT count(), sum(charged), sum(paid) "
            f"FROM {DATABASE}.mart_billing_dist "
            f"WHERE billing_month = '{billing_month}'"
        ).result_rows[0]
        fact = client.query(
            f"SELECT count(), sum(price) "
            f"FROM {DATABASE}.fact_invoice_dist "
            "WHERE toStartOfMonth(dateSub(deadline, INTERVAL 1 MONTH)) = "
            f"'{billing_month}'"
        ).result_rows[0]
        matched = client.query(
            f"SELECT sum(p.price) "
            f"FROM {DATABASE}.fact_payments_dist AS p "
            f"GLOBAL INNER JOIN {DATABASE}.fact_invoice_dist AS i "
            "ON i.realty_id = p.realty_id AND i.deadline = p.invoice_deadline "
            "WHERE toStartOfMonth(dateSub(p.invoice_deadline, INTERVAL 1 MONTH)) = "
            f"'{billing_month}'"
        ).result_rows[0][0]
        orphans = client.query(
            f"SELECT count() "
            f"FROM {DATABASE}.fact_payments_dist AS p "
            f"GLOBAL LEFT ANTI JOIN {DATABASE}.fact_invoice_dist AS i "
            "ON i.realty_id = p.realty_id AND i.deadline = p.invoice_deadline "
            "WHERE toStartOfMonth(dateSub(p.invoice_deadline, INTERVAL 1 MONTH)) = "
            f"'{billing_month}'"
        ).result_rows[0][0]
        client.close()
        mart_rows, mart_charged, mart_paid = mart
        fact_rows, fact_charged = fact
        matched_paid = matched or 0
        stats = {
            "billing_month": billing_month,
            "rows": mart_rows,
            "charged": mart_charged,
            "paid": mart_paid,
            "orphans": orphans,
        }
        print(
            f"billing {billing_month}: mart_rows={mart_rows}, "
            f"fact_rows={fact_rows}, mart_charged={mart_charged}, "
            f"fact_charged={fact_charged}, mart_paid={mart_paid}, "
            f"matched_paid={matched_paid}, orphans={orphans}"
        )
        if (
            mart_rows != fact_rows
            or mart_charged != fact_charged
            or mart_paid != matched_paid
        ):
            raise AirflowException(
                f"billing mart mismatch for {billing_month}: "
                f"rows {mart_rows}/{fact_rows}, "
                f"charged {mart_charged}/{fact_charged}, "
                f"paid {mart_paid}/{matched_paid}"
            )
        return stats

    @task.branch
    def pick_path(stats: dict) -> str:
        return "quarantine" if stats["orphans"] > 0 else "publish"

    @task
    def quarantine(stats: dict) -> dict:
        month = date.fromisoformat(stats["billing_month"])
        next_month = (month + timedelta(days=32)).replace(day=1)
        partition = next_month.strftime("%Y%m")
        client = ch_client()
        drop_partition_if_exists(client, "bad_payments", partition)
        client.command(
            f"INSERT INTO {DATABASE}.bad_payments_dist "
            "SETTINGS insert_distributed_sync = 1, insert_quorum = 2 "
            "SELECT "
            "p.realty_id, p.user_id, p.price, p.invoice_deadline, p.created_at, "
            "now() AS quarantined_at "
            f"FROM {DATABASE}.fact_payments_dist AS p "
            f"GLOBAL LEFT ANTI JOIN {DATABASE}.fact_invoice_dist AS i "
            "ON i.realty_id = p.realty_id AND i.deadline = p.invoice_deadline "
            "WHERE toStartOfMonth(dateSub(p.invoice_deadline, INTERVAL 1 MONTH)) = "
            f"'{stats['billing_month']}'"
        )
        count = client.query(
            f"SELECT count() FROM {DATABASE}.bad_payments_dist "
            "WHERE toStartOfMonth(dateSub(invoice_deadline, INTERVAL 1 MONTH)) = "
            f"'{stats['billing_month']}'"
        ).result_rows[0][0]
        client.close()
        print(f"quarantined {count} orphan payments for {stats['billing_month']}")
        return {**stats, "quarantined": count, "branch": "quarantine"}

    @task
    def publish(stats: dict) -> dict:
        print(
            f"mart_billing for {stats['billing_month']} published: "
            f"rows={stats['rows']}, charged={stats['charged']}, paid={stats['paid']}"
        )
        return {**stats, "branch": "publish"}

    @task(trigger_rule="none_failed_min_one_success")
    def summary(stats: dict) -> None:
        context = get_current_context()
        ti = context["ti"]
        quarantine_result = ti.xcom_pull(task_ids="quarantine", default=None)
        publish_result = ti.xcom_pull(task_ids="publish", default=None)
        print("=" * 48)
        print(f"billing summary for {stats['billing_month']}")
        print(f"  charged: {stats['charged']}")
        print(f"  paid: {stats['paid']}")
        print(f"  orphans: {stats['orphans']}")
        if quarantine_result:
            print(f"  quarantined: {quarantine_result.get('quarantined', 0)}")
        if publish_result:
            print("  branch: publish")
        print("=" * 48)

    refreshed = refresh_billing_month()
    stats = validate_billing(refreshed)
    branch = pick_path(stats)
    quarantine_task = quarantine(stats)
    publish_task = publish(stats)
    branch >> [quarantine_task, publish_task]
    summary_task = summary(stats)
    quarantine_task >> summary_task
    publish_task >> summary_task


energosbyt_billing()
