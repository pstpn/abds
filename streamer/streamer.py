import os
import random
import signal
import sys
import time
from datetime import date, datetime, timedelta

from kafka import KafkaProducer

from app.ch import ClickHouse

PERIOD_START = date(2023, 11, 1)
PERIOD_END = date(2026, 10, 31)
SHARDS = 3
FLUSH_EVERY = 50000

running = True


def stop(signum, frame) -> None:
    global running
    running = False


def topic(prefix: str, realty_id: int) -> str:
    return f"{prefix}_shard{(realty_id - 1) % SHARDS + 1}"


def days(start: date, end: date):
    day = start
    while day <= end:
        yield day
        day += timedelta(days=1)


def connect() -> ClickHouse:
    return ClickHouse(
        host=os.environ.get("CLICKHOUSE_HOST", "energosbyt_ch1"),
        http_port=os.environ.get("CLICKHOUSE_HTTP_PORT", "8123"),
        user=os.environ.get("CLICKHOUSE_USER", "default"),
        password=os.environ.get("CLICKHOUSE_PASSWORD", ""),
        database=os.environ.get("CLICKHOUSE_DATABASE", "energosbyt"),
    )


def fetch(ch: ClickHouse, attempts: int = 20) -> tuple[list[int], dict, list[dict], list[dict]]:
    for attempt in range(attempts):
        try:
            realties = [int(r["id"]) for r in ch.query(
                "SELECT id FROM dim_realty_dist ORDER BY id",
            )]
            if realties:
                gauges = ch.query(
                    "SELECT realty_id, gauge_id, toString(created_at) AS created_at "
                    "FROM fact_gauge_bindings_dist FINAL WHERE sign = 1 "
                    "ORDER BY realty_id, version",
                )
                invoices = ch.query(
                    "SELECT realty_id, deadline, price FROM fact_invoice_dist "
                    "ORDER BY realty_id, deadline",
                )
                tariffs = ch.query(
                    "SELECT id, toString(valid_from) AS valid_from, "
                    "toString(valid_to) AS valid_to FROM dim_tariffs_dist FINAL "
                    "ORDER BY valid_from",
                )
                return realties, gauges, invoices, tariffs
        except Exception as err:
            print(f"waiting for the cluster: {err}", flush=True)
        time.sleep(3)
    raise RuntimeError("the cluster is not ready")


def gauge_timeline(gauges: list[dict]) -> dict[int, list[tuple[str, int]]]:
    timeline = {}
    for row in gauges:
        timeline.setdefault(int(row["realty_id"]), []).append(
            (row["created_at"][:10], int(row["gauge_id"])),
        )
    return timeline


def gauge_at(timeline: dict[int, list[tuple[str, int]]], realty_id: int, day: date) -> int:
    changes = timeline.get(realty_id, [])
    gauge_id = realty_id
    for effective, candidate in changes:
        if effective <= day.isoformat():
            gauge_id = candidate
    return gauge_id


def tariff_at(tariffs: list[dict], day: date) -> int:
    moment = f"{day.isoformat()} 00:00:00"
    chosen = int(tariffs[0]["id"])
    for row in tariffs:
        if row["valid_from"] <= moment < row["valid_to"]:
            chosen = int(row["id"])
    return chosen


def payments_of(invoices: list[dict], rng: random.Random) -> list[str]:
    messages = []
    for row in invoices:
        price = int(row["price"])
        deadline = date.fromisoformat(row["deadline"][:10])
        roll = rng.random()
        if roll < 0.75:
            amounts = [price]
        elif roll < 0.90:
            first = price * rng.randint(35, 55) // 100
            amounts = [first, price * rng.randint(20, 30) // 100]
        else:
            amounts = []
        for amount in amounts:
            paid_at = deadline + timedelta(days=rng.randint(-10, 20))
            stamp = f"{paid_at.isoformat()} {rng.randint(9, 20):02d}:{rng.randint(0, 59):02d}:00"
            messages.append(
                f'{{"realty_id":{int(row["realty_id"])},"user_id":{int(row["realty_id"])},'
                f'"price":{amount},"invoice_deadline":"{deadline.isoformat()}",'
                f'"created_at":"{stamp}"}}'
            )
    return messages


def main() -> None:
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    ch = connect()
    realties, gauges, invoices, tariffs = fetch(ch)
    timeline = gauge_timeline(gauges)
    invoices_by_realty: dict[int, list[dict]] = {}
    for row in invoices:
        invoices_by_realty.setdefault(int(row["realty_id"]), []).append(row)

    producer = KafkaProducer(
        bootstrap_servers=f"{os.environ.get('KAFKA_HOST', 'energosbyt_kafka')}:"
                          f"{os.environ.get('KAFKA_PORT', '29092')}",
        linger_ms=50,
        batch_size=1 << 16,
        acks=1,
        retries=5,
    )

    reading_rng = random.Random(11)
    payment_rng = random.Random(7)
    sent = 0
    started = time.time()

    for realty_id in realties:
        if not running:
            break
        user_id = realty_id
        day_kw = reading_rng.randint(5000, 50000)
        night_kw = reading_rng.randint(2000, 20000)
        payments = payments_of(invoices_by_realty.get(realty_id, []), payment_rng)
        payment_index = 0
        for index, day in enumerate(days(PERIOD_START, PERIOD_END)):
            day_kw += reading_rng.randint(2, 18)
            night_kw += reading_rng.randint(1, 12)
            producer.send(
                topic("gauges", realty_id),
                (
                    f'{{"realty_id":{realty_id},"user_id":{user_id},'
                    f'"tariff_id":{tariff_at(tariffs, day)},'
                    f'"gauge_id":{gauge_at(timeline, realty_id, day)},'
                    f'"reading_date":"{day.isoformat()}",'
                    f'"day_kw":{day_kw},"night_kw":{night_kw},'
                    f'"created_at":"{day.isoformat()} 20:00:00"}}'
                ).encode(),
            )
            sent += 1
            if index % 15 == 0 and payment_index < len(payments):
                producer.send(
                    topic("payments", realty_id),
                    payments[payment_index].encode(),
                )
                payment_index += 1
                sent += 1
            if sent % FLUSH_EVERY == 0:
                producer.flush()
                print(f"sent {sent} messages in {time.time() - started:.0f}s", flush=True)
        while payment_index < len(payments):
            producer.send(topic("payments", realty_id), payments[payment_index].encode())
            payment_index += 1
            sent += 1

    producer.flush()
    producer.close(timeout=30)
    print(f"streamer finished: {sent} messages in {time.time() - started:.0f}s", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as err:
        print(f"streamer failed: {err}", file=sys.stderr, flush=True)
        raise
