import json
import re
import traceback
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from app.ch import ClickHouse, ClickHouseError
from app.config import Config

DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def valid_date(value) -> str | None:
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        return None
    return value


def parse_pagination(value: str) -> int | None:
    if not re.match(r"^\d+$", value):
        return None
    return int(value)


class Api:
    def __init__(self, ch: ClickHouse) -> None:
        self.ch = ch

    def ping(self) -> tuple[int, dict | None]:
        return 200, None

    def user_get(self, user_id: int) -> tuple[int, dict | None]:
        rows = self.ch.query(
            "SELECT id, fio, phone, phone_prev FROM dim_users_dist FINAL WHERE id = {id:UInt64}",
            {"id": user_id},
        )
        if not rows:
            return 404, {"message": "Not found"}
        return 200, rows[0]

    def realty_get(self, realty_id: int) -> tuple[int, dict | None]:
        rows = self.ch.query(
            "SELECT id, address, square, type, number, rooms, floor, porch "
            "FROM dim_realty_dist WHERE id = {id:UInt64}",
            {"id": realty_id},
        )
        if not rows:
            return 404, {"message": "Not found"}
        return 200, rows[0]

    def realty_exists(self, realty_id: int) -> bool:
        return bool(self.ch.query(
            "SELECT id FROM dim_realty_dist WHERE id = {id:UInt64}",
            {"id": realty_id},
        ))

    def readings_list(self, realty_id: int, params: dict) -> tuple[int, dict | None]:
        if not self.realty_exists(realty_id):
            return 404, {"message": "Not found"}
        date_from = params.get("date_from", [None])[0]
        date_to = params.get("date_to", [None])[0]
        if date_from is None or valid_date(date_from) is None:
            return 400, {"message": 'invalid "date_from" parameter'}
        if date_to is None or valid_date(date_to) is None:
            return 400, {"message": 'invalid "date_to" parameter'}
        if date_from > date_to:
            return 400, {"message": 'invalid "date_from" parameter'}
        rows = self.ch.query(
            "SELECT reading_date, user_id, tariff_id, gauge_id, day_kw, night_kw "
            "FROM fact_meter_readings_dist FINAL "
            "WHERE realty_id = {r:UInt64} AND reading_date BETWEEN {df:Date} AND {dt:Date} "
            "ORDER BY reading_date ASC",
            {"r": realty_id, "df": date_from, "dt": date_to},
        )
        return 200, {"readings": rows, "count": len(rows)}

    def invoices_list(self, realty_id: int, params: dict) -> tuple[int, dict | None]:
        if not self.realty_exists(realty_id):
            return 404, {"message": "Not found"}
        limit, offset, error = pagination(params)
        if error is not None:
            return 400, error
        total = self.ch.query(
            "SELECT count() AS count FROM fact_invoice_dist WHERE realty_id = {r:UInt64}",
            {"r": realty_id},
        )[0]["count"]
        rows = self.ch.query(
            "SELECT tariff_id, gauge_id, day_kw, night_kw, price, deadline, created_at "
            "FROM fact_invoice_dist WHERE realty_id = {r:UInt64} "
            f"ORDER BY created_at DESC, deadline DESC LIMIT {limit} OFFSET {offset}",
            {"r": realty_id},
        )
        return 200, {"invoices": rows, "count": total}

    def payments_list(self, realty_id: int, params: dict) -> tuple[int, dict | None]:
        if not self.realty_exists(realty_id):
            return 404, {"message": "Not found"}
        limit, offset, error = pagination(params)
        if error is not None:
            return 400, error
        total = self.ch.query(
            "SELECT count() AS count FROM fact_payments_dist WHERE realty_id = {r:UInt64}",
            {"r": realty_id},
        )[0]["count"]
        rows = self.ch.query(
            "SELECT price, invoice_deadline, created_at "
            "FROM fact_payments_dist WHERE realty_id = {r:UInt64} "
            f"ORDER BY created_at DESC, invoice_deadline DESC LIMIT {limit} OFFSET {offset}",
            {"r": realty_id},
        )
        return 200, {"payments": rows, "count": total}

    def tariffs_get(self, params: dict) -> tuple[int, dict | None]:
        day = params.get("date", [None])[0]
        if day is None or valid_date(day) is None:
            return 400, {"message": 'invalid "date" parameter'}
        rows = self.ch.query(
            "SELECT id, name, price_day_kwph, price_night_kwph, valid_from, valid_to "
            "FROM dim_tariffs_dist FINAL "
            "WHERE toDate({d:String}) >= valid_from AND toDate({d:String}) < valid_to "
            "ORDER BY valid_from DESC LIMIT 1",
            {"d": day},
        )
        if not rows:
            return 404, {"message": "Not found"}
        return 200, rows[0]


def pagination(params: dict) -> tuple[int, int, dict | None]:
    limit_raw = params.get("limit", [None])[0]
    offset_raw = params.get("offset", [None])[0]
    limit = 10 if limit_raw is None else parse_pagination(limit_raw)
    offset = 0 if offset_raw is None else parse_pagination(offset_raw)
    if limit is None:
        return 0, 0, {"message": 'invalid "limit" parameter'}
    if offset is None:
        return 0, 0, {"message": 'invalid "offset" parameter'}
    return limit, offset, None


ROUTES = [
    ("GET", re.compile(r"^/ping$"), lambda api, m, q: api.ping()),
    ("GET", re.compile(r"^/users/(\d+)$"), lambda api, m, q: api.user_get(int(m.group(1)))),
    ("GET", re.compile(r"^/realty/(\d+)$"), lambda api, m, q: api.realty_get(int(m.group(1)))),
    ("GET", re.compile(r"^/realty/(\d+)/readings$"), lambda api, m, q: api.readings_list(int(m.group(1)), q)),
    ("GET", re.compile(r"^/realty/(\d+)/invoices$"), lambda api, m, q: api.invoices_list(int(m.group(1)), q)),
    ("GET", re.compile(r"^/realty/(\d+)/payments$"), lambda api, m, q: api.payments_list(int(m.group(1)), q)),
    ("GET", re.compile(r"^/tariffs$"), lambda api, m, q: api.tariffs_get(q)),
]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    api = None

    def do_GET(self) -> None:
        self.dispatch()

    def do_POST(self) -> None:
        self.respond(405, {"message": "Method not allowed"})

    def do_PATCH(self) -> None:
        self.respond(405, {"message": "Method not allowed"})

    def do_PUT(self) -> None:
        self.respond(405, {"message": "Method not allowed"})

    def do_DELETE(self) -> None:
        self.respond(405, {"message": "Method not allowed"})

    def dispatch(self) -> None:
        try:
            parsed = urlparse(self.path)
            query = parse_qs(parsed.query)
            for method, pattern, handler in ROUTES:
                if method != "GET":
                    continue
                match = pattern.match(parsed.path)
                if match:
                    status, payload = handler(self.api, match, query)
                    self.respond(status, payload)
                    return
            self.respond(404, {"message": "Not found"})
        except ClickHouseError as err:
            self.respond(503, {"message": str(err)})
        except Exception:
            traceback.print_exc()
            self.respond(500, {"message": "internal server error"})

    def respond(self, status: int, payload: dict | None) -> None:
        body = b"" if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        if payload is not None:
            self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body:
            self.wfile.write(body)

    def log_message(self, fmt: str, *args) -> None:
        return


def run() -> None:
    cfg = Config()
    Handler.api = Api(ClickHouse(
        host=cfg.ch_host,
        http_port=cfg.ch_http_port,
        user=cfg.ch_user,
        password=cfg.ch_password,
        database=cfg.ch_database,
    ))
    server = ThreadingHTTPServer(("0.0.0.0", cfg.port), Handler)
    print(f"energosbyt service listening on port {cfg.port}", flush=True)
    server.serve_forever()
