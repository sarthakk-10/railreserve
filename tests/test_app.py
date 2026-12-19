"""
Automated test suite for Railway Reservation Management System.
Covers SQL schema/seed static checks, MySQL error translation, and Flask API
routes, input validations, and transaction commit/rollback behavior.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from mysql.connector import Error as MySQLError

import app as flask_app
from db import serialize_rows, translate_mysql_error

ROOT_DIR = Path(__file__).resolve().parent.parent


class FakeCursor:
    """Lightweight fake MySQL cursor for testing Flask SQL routes without live mysqld."""

    def __init__(self, handler):
        self.handler = handler
        self.rowcount = 0
        self.lastrowid = 0
        self.column_names = ()
        self._rows = []

    def execute(self, sql, params=()):
        result = self.handler(sql, params, self)
        if isinstance(result, list):
            self._rows = result
            self.column_names = tuple(result[0].keys()) if result else ()
        else:
            self._rows = []
            self.column_names = ()

    def fetchone(self):
        return self._rows.pop(0) if self._rows else None

    def fetchall(self):
        rows = list(self._rows)
        self._rows = []
        return rows


class FakeConnection:
    """Tracks transaction lifecycle (start_transaction / commit / rollback / close)."""

    def __init__(self, handler):
        self.handler = handler
        self.started_tx = False
        self.committed = False
        self.rolled_back = False
        self.closed = False

    def start_transaction(self):
        self.started_tx = True

    def cursor(self, dictionary=False):
        return FakeCursor(self.handler)

    def commit(self):
        self.committed = True

    def rollback(self):
        self.rolled_back = True

    def close(self):
        self.closed = True


@pytest.fixture
def client(monkeypatch):
    flask_app.app.config["TESTING"] = True
    browser = flask_app.app.test_client()
    account = dict(account_id=1, role="admin", passenger_id=None, auth_version=1)
    monkeypatch.setattr(flask_app.auth, "read_account", lambda account_id: account)
    with browser.session_transaction() as session:
        session.update(account_id=1, version=1)
    return browser


# ----------------------------------------------------------------------------
# 1. SQL Files & Schema Static Integrity Tests
# ----------------------------------------------------------------------------
def test_schema_defines_all_seven_3nf_tables_and_constraints():
    schema_sql = (ROOT_DIR / "sql" / "01_schema.sql").read_text(encoding="utf-8")
    expected_tables = [
        "stations",
        "trains",
        "train_classes",
        "train_schedules",
        "passengers",
        "bookings",
        "payments",
    ]
    for table in expected_tables:
        assert f"CREATE TABLE {table}" in schema_sql

    assert "PRIMARY KEY" in schema_sql
    assert "FOREIGN KEY" in schema_sql
    assert "ON DELETE RESTRICT" in schema_sql
    assert "CHECK (source_station_id <> destination_station_id)" in schema_sql
    assert "CHECK (seats_booked BETWEEN 1 AND 6)" in schema_sql
    assert "CREATE INDEX idx_trains_route" in schema_sql
    assert "CREATE INDEX idx_schedule_date_train" in schema_sql


def test_seed_and_queries_files_integrity():
    seed_sql = (ROOT_DIR / "sql" / "02_seed_data.sql").read_text(encoding="utf-8")
    for table in [
        "stations",
        "trains",
        "train_classes",
        "train_schedules",
        "passengers",
        "bookings",
        "payments",
    ]:
        assert f"INSERT INTO {table}" in seed_sql

    queries_sql = (ROOT_DIR / "sql" / "03_queries.sql").read_text(encoding="utf-8")
    for keyword in [
        "INNER JOIN",
        "LEFT JOIN",
        "GROUP BY",
        "HAVING",
        "EXPLAIN",
        "START TRANSACTION",
        "FOR UPDATE",
    ]:
        assert keyword in queries_sql


# ----------------------------------------------------------------------------
# 2. DB Utilities & Error Translation Tests
# ----------------------------------------------------------------------------
def test_translate_mysql_errors():
    dup_email = MySQLError(msg="Duplicate entry 'a@b.com' for key 'passengers.email'", errno=1062)
    fk_del = MySQLError(msg="Cannot delete or update a parent row", errno=1451)
    chk = MySQLError(msg="Check constraint violated", errno=3819)
    missing_db = MySQLError(msg="Unknown database", errno=1049)

    assert "email" in translate_mysql_error(dup_email).lower()
    assert "referenced" in translate_mysql_error(fk_del).lower()
    assert "check constraint" in translate_mysql_error(chk).lower()
    assert "init_db.py" in translate_mysql_error(missing_db)
    duplicate_schedule = MySQLError(msg="Duplicate entry for key uq_train_class_date", errno=1062)
    assert "schedule" in translate_mysql_error(duplicate_schedule).lower()


def test_serialize_rows():
    rows = [{"fare": Decimal("2150.50"), "d": date(2026, 12, 15), "t": timedelta(hours=16, minutes=55)}]
    out = serialize_rows(rows)
    assert out == [{"fare": 2150.5, "d": "2026-12-15", "t": "16:55:00"}]


# ----------------------------------------------------------------------------
# 3. Flask Page & API Tests
# ----------------------------------------------------------------------------
def test_landing(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert b"Book a ticket" in resp.data and b"How it works" in resp.data


def test_portal_renders_all_sections(client):
    resp = client.get("/portal")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    for section_id in ["view-pnr", "view-manage", "view-schema", "view-sqllab", "view-diagram"]:
        assert section_id in html
    assert "view-book" not in html and "booking-dialog" not in html
    assert "Book a ticket" not in html and "view-notices" in html
    assert 'data-view="diagram"' in html and "ER Diagram" in html


def test_admin_diagram_groups_all_declared_tables_and_links(client, monkeypatch):
    import re
    from er_diagram import DIAGRAMS, TABLES
    from init_db import SQL_FILES

    sql = "\n".join(file.read_text(encoding="utf-8") for file in SQL_FILES)
    definitions = re.findall(r"CREATE TABLE (?:IF NOT EXISTS )?(\w+)\s*\((.*?)\) ENGINE", sql, re.S)
    assert {name for name, _ in definitions} == set(TABLES)
    views = [set(name for row in grid for name in row) for grid in DIAGRAMS.values()]
    for name, definition in definitions:
        for parent in re.findall(r"REFERENCES (\w+)", definition):
            assert any({parent, name} <= view for view in views), (parent, name)
    monkeypatch.setattr(flask_app, "diagram_metadata", lambda: {"groups": [], "tables": {}, "links": []})
    assert client.get("/api/admin/er-diagram").json == {"groups": [], "tables": {}, "links": []}


def test_diagram_composite_keys_and_cardinality():
    from er_diagram import build_diagram

    def column(name, key, pos, parent=None):
        return dict(
            entity="booking_identity",
            field_name=name,
            field_type="int",
            key_name=key,
            key_position=pos,
            parent_table=parent,
            parent_field=name if parent else None,
        )

    data = build_diagram(
        [
            column("booking_id", "PRIMARY", 1),
            column("booking_id", "fk_person", 1, "booking_passengers"),
            column("person_no", "PRIMARY", 2),
            column("person_no", "fk_person", 2, "booking_passengers"),
        ]
    )
    assert len(data["tables"]["booking_identity"]["columns"]) == 2
    assert data["links"] == [
        dict(
            parent="booking_passengers",
            child="booking_identity",
            fields=["booking_id", "person_no"],
            references=["booking_id", "person_no"],
            many=False,
        )
    ]
    data = build_diagram(
        [
            column("booking_id", "PRIMARY", 1),
            column("booking_id", "fk_booking", 1, "bookings"),
            column("person_no", "PRIMARY", 2),
        ]
    )
    assert data["links"][0]["many"] is True


def test_stations_crud_and_fk_delete_error(client, monkeypatch):
    def handler(sql, params, cur):
        if sql.startswith("SELECT station_id, station_code"):
            return [
                {
                    "station_id": 1,
                    "station_code": "NDLS",
                    "station_name": "New Delhi",
                    "city": "Delhi",
                    "state": "Delhi",
                }
            ]
        if sql.startswith("INSERT INTO stations"):
            cur.lastrowid = 9
            cur.rowcount = 1
            return []
        if sql.startswith("DELETE FROM stations"):
            raise MySQLError(msg="Cannot delete parent row", errno=1451)
        return []

    monkeypatch.setattr(flask_app, "get_connection", lambda: FakeConnection(handler))

    res_get = client.get("/api/stations")
    assert res_get.status_code == 200
    assert res_get.get_json()[0]["station_code"] == "NDLS"

    res_bad = client.post("/api/stations", json={"station_code": "LKO"})
    assert res_bad.status_code == 400
    assert "Missing required field" in res_bad.get_json()["error"]

    res_post = client.post(
        "/api/stations",
        json={"station_code": "lko", "station_name": "Lucknow", "city": "Lucknow", "state": "UP"},
    )
    assert res_post.status_code == 201

    res_del = client.delete("/api/stations/1")
    assert res_del.status_code == 409
    assert "referenced" in res_del.get_json()["error"].lower()


def test_train_and_schedule_input_validations(client):
    res_same_station = client.post(
        "/api/trains",
        json={
            "train_number": "12001",
            "train_name": "Test Express",
            "train_type": "Express",
            "source_station_id": 1,
            "destination_station_id": 1,
            "departure_time": "08:00",
            "arrival_time": "14:00",
        },
    )
    assert res_same_station.status_code == 400
    assert "cannot be the same" in res_same_station.get_json()["error"]

    yesterday = (date.today() - timedelta(days=1)).isoformat()
    res_past_date = client.post(
        "/api/schedules",
        json={"train_id": 1, "class_id": 1, "journey_date": yesterday},
    )
    assert res_past_date.status_code == 400
    assert "past date" in res_past_date.get_json()["error"]


def test_passenger_validation(client):
    res = client.post(
        "/api/passengers",
        json={
            "full_name": "Test",
            "email": "not-an-email",
            "phone": "9999999999",
            "age": 25,
            "gender": "Male",
        },
    )
    assert res.status_code == 400
    assert "valid email" in res.get_json()["error"]

    res_age = client.post(
        "/api/passengers",
        json={
            "full_name": "Test",
            "email": "test@example.com",
            "phone": "9999999999",
            "age": 150,
            "gender": "Male",
        },
    )
    assert res_age.status_code == 400


def test_staff_cannot_book_even_with_valid_details(client):
    payload = dict(schedule_id=1, passenger_id=1, seats_booked=1, payment_mode="UPI")
    for route in ("bookings", "passenger/hold", "passenger/payment"):
        assert client.post("/api/" + route, json=payload).status_code == 403


@pytest.mark.parametrize(
    "minutes, label, can_cancel",
    [
        (-1, "Confirmed", True),
        (0, "Departed", False),
        (129, "Departed", False),
        (130, "Completed", False),
        (1440, "Completed", False),
    ],
)
def test_ticket_lifecycle_crosses_midnight(minutes, label, can_cancel):
    row = dict(
        journey_date="2026-12-18",
        departure_time="23:00:00",
        arrival_time="01:10:00",
        arrival_day=1,
        booking_status="Confirmed",
        schedule_status="Scheduled",
    )
    instant = datetime(2026, 12, 18, 23) + timedelta(minutes=minutes)
    ticket = flask_app.journey_state(row, instant)
    assert ticket["booking_status"] == "Confirmed"
    assert ticket["ticket_status"] == label and ticket["can_cancel"] is can_cancel
    ticket["booking_status"] = "Cancelled"
    assert flask_app.journey_state(ticket, instant)["ticket_status"] == "Cancelled"
    assert not ticket["can_cancel"]


@pytest.mark.parametrize("role", ["admin", "passenger"])
def test_no_cancellation_after_departure(client, monkeypatch, role):
    monkeypatch.setattr(
        flask_app.auth,
        "read_account",
        lambda _: dict(account_id=1, passenger_id=2, auth_version=1, role=role),
    )

    def handler(sql, params, cur):
        assert "FOR UPDATE" in sql
        if "FROM bookings" in sql:
            return [dict(booking_id=1, schedule_id=2, seats_booked=1, booking_status="Confirmed")]
        return [dict(departure_at=flask_app.now() - timedelta(seconds=1), status="Scheduled")]

    connection = FakeConnection(handler)
    monkeypatch.setattr(flask_app, "get_connection", lambda: connection)
    res = client.post("/api/bookings/cancel/PNR123", json={})
    assert res.status_code == 409 and "closed" in res.json["error"]
    assert connection.rolled_back and not connection.committed


def test_cancel_booking_double_cancel_guard_and_refund(client, monkeypatch):
    def handler_already_cancelled(sql, params, cur):
        if "FOR UPDATE" in sql:
            return [
                {"booking_id": 6, "schedule_id": 3, "seats_booked": 1, "booking_status": "Cancelled"}
            ]
        return []

    monkeypatch.setattr(flask_app, "get_connection", lambda: FakeConnection(handler_already_cancelled))
    res_dup = client.post("/api/bookings/cancel/PNR1002006", json={})
    assert res_dup.status_code == 409
    assert "already been cancelled" in res_dup.get_json()["error"]

    executed_sqls = []

    def handler_cancel_ok(sql, params, cur):
        executed_sqls.append(sql)
        if "departure_at" in sql:
            return [{"departure_at": flask_app.now() + timedelta(days=1), "status": "Scheduled"}]
        if "FOR UPDATE" in sql:
            return [
                {"booking_id": 1, "schedule_id": 1, "seats_booked": 3, "booking_status": "Confirmed"}
            ]
        if "FROM bookings b" in sql:
            return [
                {
                    "booking_id": 1,
                    "pnr_number": "PNR1002001",
                    "booking_status": "Cancelled",
                    "payment_status": "Refunded",
                    "journey_date": "2026-01-01",
                    "departure_time": "03:00:00",
                    "arrival_time": "05:00:00",
                    "arrival_day": 0,
                    "schedule_status": "Scheduled",
                }
            ]
        return []

    conn = FakeConnection(handler_cancel_ok)
    monkeypatch.setattr(flask_app, "get_connection", lambda: conn)
    res_ok = client.post("/api/bookings/cancel/PNR1002001", json={})
    assert res_ok.status_code == 200
    assert res_ok.get_json()["payment_status"] == "Refunded"
    assert any("available_seats = available_seats + %s" in s for s in executed_sqls)
    assert conn.committed is True


def test_sql_reports_endpoints(client, monkeypatch):
    res_list = client.get("/api/reports/queries")
    assert res_list.status_code == 200
    keys = [q["key"] for q in res_list.get_json()]
    assert "route_join" in keys and "explain_index" in keys

    res_404 = client.get("/api/reports/queries/unknown_key")
    assert res_404.status_code == 404

    monkeypatch.setattr(
        flask_app,
        "get_connection",
        lambda: FakeConnection(lambda sql, params, cur: [{"station_code": "PNBE", "city": "Patna"}]),
    )
    res_run = client.get("/api/reports/queries/unused_stations")
    assert res_run.status_code == 200
    data = res_run.get_json()
    assert data["columns"] == ["station_code", "city"]
    assert data["rows"] == [{"station_code": "PNBE", "city": "Patna"}]
