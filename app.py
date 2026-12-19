"""
Railway Reservation Management System - Flask Backend
Exposes clean REST APIs using explicit parameterized MySQL queries covering
JOINs, aggregates, subqueries, constraints, and ACID transactions.
"""

import os
import math
import re
from datetime import datetime, timedelta, timezone
from functools import wraps

from flask import Flask, g, jsonify, redirect, render_template, request, session, url_for
from mysql.connector import Error as MySQLError

import auth
from fares import price
from delivery import email_admin, setup_gmail
from er_diagram import diagram_metadata
from passenger import passenger, init_portal
from passenger_repository import (
    restore_places,
    PNR_DETAILS_SQL,
    journey_state,
    lock_schedule,
    now,
    one,
    transaction,
)
from db import DatabaseError, get_connection, serialize_rows, translate_mysql_error

app = Flask(__name__)
auth.configure(app)
app.register_blueprint(passenger)
app.register_blueprint(email_admin)
app.cli.add_command(setup_gmail)
app.cli.add_command(init_portal)

IST = timezone(timedelta(hours=5, minutes=30))
VALID_TRAIN_TYPES = {"Rajdhani", "Shatabdi", "Express", "Superfast", "Local"}
VALID_CLASSES = {"SL", "3A", "2A", "1A", "CC"}
VALID_SCHEDULE_STATUS = {"Scheduled", "Delayed", "Cancelled"}
VALID_GENDERS = {"Male", "Female", "Other"}
FIELD_LIMITS = {
    "station_code": 10,
    "station_name": 100,
    "city": 60,
    "state": 60,
    "train_number": 10,
    "train_name": 100,
    "full_name": 100,
    "email": 120,
    "phone": 15,
}

REPORT_QUERIES = {
    "route_join": {
        "title": "Upcoming departures",
        "description": "Future services by class, ordered by departure time in IST.",
        "sql": """
            SELECT
                t.train_number,
                t.train_name,
                t.train_type,
                src.station_code AS from_station,
                dst.station_code AS to_station,
                tc.class_code,
                tc.base_fare,
                ts.journey_date,
                t.departure_time,
                GREATEST(0, ts.available_seats - (SELECT COALESCE(SUM(h.quantity),0)
                  FROM seat_holds h WHERE h.schedule_id=ts.schedule_id AND h.state='active'
                  AND h.expires_at>UTC_TIMESTAMP(6))) AS seats_free,
                ts.status
            FROM train_schedules ts
            INNER JOIN trains t         ON ts.train_id = t.train_id
            INNER JOIN train_classes tc ON ts.class_id = tc.class_id
            INNER JOIN stations src     ON t.source_station_id = src.station_id
            INNER JOIN stations dst     ON t.destination_station_id = dst.station_id
            WHERE TIMESTAMP(ts.journey_date,t.departure_time) > UTC_TIMESTAMP() + INTERVAL 330 MINUTE
              AND ts.status <> 'Cancelled'
            ORDER BY ts.journey_date, t.departure_time
        """.strip(),
    },
    "revenue_aggregate": {
        "title": "Revenue by train",
        "description": "Successful simulated payments across all dates. Refunds are excluded.",
        "sql": """
            SELECT
                t.train_number,
                t.train_name,
                COUNT(b.booking_id) AS paid_bookings,
                COALESCE(SUM(b.seats_booked), 0) AS seats_sold,
                SUM(p.amount) AS total_revenue
            FROM trains t
            INNER JOIN train_schedules ts ON t.train_id = ts.train_id
            INNER JOIN bookings b         ON ts.schedule_id = b.schedule_id
            INNER JOIN payments p ON b.booking_id=p.booking_id
            WHERE p.payment_status='Success'
            GROUP BY t.train_id, t.train_number, t.train_name
            ORDER BY total_revenue DESC
        """.strip(),
    },
    "occupancy": {
        "title": "Seat occupancy",
        "description": "Confirmed seats as a share of class capacity. Excludes cancelled services and payment holds.",
        "sql": """
            SELECT
                t.train_number,
                t.train_name,
                tc.class_code,
                ts.journey_date,
                tc.total_seats,
                COALESCE(sold.seats,0) AS booked_seats,
                ROUND(COALESCE(sold.seats,0) * 100.0 / tc.total_seats, 2) AS occupancy_pct
            FROM train_schedules ts
            INNER JOIN trains t         ON ts.train_id = t.train_id
            INNER JOIN train_classes tc ON ts.class_id = tc.class_id
            LEFT JOIN (SELECT schedule_id,SUM(seats_booked) AS seats
                       FROM bookings WHERE booking_status='Confirmed' GROUP BY schedule_id) sold
                       ON sold.schedule_id=ts.schedule_id
            WHERE ts.status<>'Cancelled'
            ORDER BY occupancy_pct DESC, ts.journey_date ASC
        """.strip(),
    },
    "above_avg_subquery": {
        "title": "Above-average revenue",
        "description": "Trains above the all-time average among services with successful payments.",
        "sql": """
            SELECT
                t.train_number,
                t.train_name,
                SUM(p.amount) AS train_revenue
            FROM trains t
            INNER JOIN train_schedules ts ON t.train_id = ts.train_id
            INNER JOIN bookings b         ON ts.schedule_id = b.schedule_id
            INNER JOIN payments p ON b.booking_id=p.booking_id
            WHERE p.payment_status='Success'
            GROUP BY t.train_id, t.train_number, t.train_name
            HAVING SUM(p.amount) > (
                SELECT AVG(sub.rev)
                FROM (
                    SELECT SUM(p2.amount) AS rev
                    FROM train_schedules ts2
                    INNER JOIN bookings b2 ON ts2.schedule_id = b2.schedule_id
                    INNER JOIN payments p2 ON b2.booking_id=p2.booking_id
                    WHERE p2.payment_status='Success'
                    GROUP BY ts2.train_id
                ) AS sub
            )
        """.strip(),
    },
    "frequent_passengers": {
        "title": "Repeat passengers",
        "description": "Passengers with more than one reservation, including past and cancelled journeys.",
        "sql": """
            SELECT
                p.passenger_id,
                p.full_name,
                p.email,
                (
                    SELECT COUNT(*)
                    FROM bookings b
                    WHERE b.passenger_id = p.passenger_id
                ) AS total_bookings
            FROM passengers p
            WHERE (
                SELECT COUNT(*)
                FROM bookings b
                WHERE b.passenger_id = p.passenger_id
            ) > 1
            ORDER BY total_bookings DESC
        """.strip(),
    },
    "unused_stations": {
        "title": "Stations without departures",
        "description": "Stations that are not a starting point for any train.",
        "sql": """
            SELECT
                s.station_id,
                s.station_code,
                s.station_name,
                s.city,
                s.state
            FROM stations s
            LEFT JOIN trains t ON s.station_id = t.source_station_id
            WHERE t.train_id IS NULL
        """.strip(),
    },
    "explain_index": {
        "title": "7. Query Optimization Plan (EXPLAIN + idx_trains_route)",
        "description": "How MySQL looks up trains on a route.",
        "sql": """
            EXPLAIN
            SELECT t.train_number, t.train_name, t.departure_time
            FROM trains t
            WHERE t.source_station_id = 1
              AND t.destination_station_id = 2
        """.strip(),
    },
}


def api_handler(fn):
    """Wrap API routes with unified JSON validation and MySQL error handling."""

    @wraps(fn)
    def wrapper(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except DatabaseError as exc:
            return jsonify({"error": exc.message}), exc.status_code
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400
        except MySQLError as exc:
            msg = translate_mysql_error(exc)
            errno = getattr(exc, "errno", None)
            status = 409 if errno in (1062, 1451) else 400
            return jsonify({"error": msg}), status
        except Exception:
            app.logger.exception("Error handling %s", request.endpoint)
            return jsonify(error="Unable to complete this request. Please try again."), 500

    return wrapper


def require_fields(data: dict | None, fields: list[str]) -> dict:
    """Ensure JSON payload exists and all required fields are non-empty."""
    if not isinstance(data, dict):
        raise ValueError("Invalid JSON request body.")
    missing = [f for f in fields if data.get(f) is None or str(data.get(f)).strip() == ""]
    if missing:
        raise ValueError(f"Missing required field(s): {', '.join(missing)}.")
    for field in fields:
        if field not in {
            "age",
            "source_station_id",
            "destination_station_id",
            "train_id",
            "class_id",
            "total_seats",
            "base_fare",
            "available_seats",
        } and not isinstance(data[field], str):
            raise ValueError(f"Invalid {field.replace('_', ' ')}.")
        if field in FIELD_LIMITS and len(data[field].strip()) > FIELD_LIMITS[field]:
            raise ValueError(
                f"Use up to {FIELD_LIMITS[field]} characters for {field.replace('_', ' ')}."
            )
    return data


def parse_positive_int(value, label: str, minimum: int = 1, maximum: int | None = None) -> int:
    """Parse and range-check an integer field."""
    if isinstance(value, (bool, float)):
        raise ValueError(f"{label} must be a whole number.")
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a whole number.") from exc
    if num < minimum or (maximum is not None and num > maximum):
        bound = f"between {minimum} and {maximum}" if maximum is not None else f">= {minimum}"
        raise ValueError(f"{label} must be {bound}.")
    return num


def parse_positive_float(value, label: str) -> float:
    """Parse a strictly positive decimal value."""
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a valid number.")
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a valid number.") from exc
    if not math.isfinite(num) or not 0.01 <= num <= 99999999.99:
        raise ValueError(f"{label} must be between 0.01 and 99999999.99.")
    return round(num, 2)


def validate_email(email: str) -> str:
    cleaned = email.strip()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", cleaned):
        raise ValueError("Please enter a valid email address.")
    return cleaned


def validate_phone(phone: str) -> str:
    cleaned = phone.strip()
    if (
        not re.fullmatch(r"\+?[0-9][0-9 -]*", cleaned)
        or not 7 <= sum(c.isdigit() for c in cleaned) <= 15
    ):
        raise ValueError("Phone number must be 7 to 15 digits.")
    return cleaned


def run_query(sql: str, params: tuple = (), fetch: str = "all"):
    """Execute a read query safely and close the connection."""
    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(sql, params)
        if fetch == "one":
            row = cursor.fetchone()
            return serialize_rows([row])[0] if row else None
        rows = cursor.fetchall()
        return serialize_rows(rows)
    finally:
        conn.close()


def run_write(sql: str, params: tuple = ()) -> tuple[int, int]:
    """Execute a single INSERT/UPDATE/DELETE statement and commit."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        conn.commit()
        return cursor.rowcount, cursor.lastrowid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


# ----------------------------------------------------------------------------
# Page Routes
# ----------------------------------------------------------------------------
@app.route("/")
def index():
    return render_template(
        "landing.html",
        contact=os.getenv("CONTACT_URL", "https://github.com/sarthakk-10/railreserve/issues"),
    )


@app.route("/login")
def login():
    if session.get("account_id") and "counter" not in request.args:
        return redirect(url_for("portal"))
    return render_template("login.html")


@app.route("/portal")
def portal():
    if g.account["role"] == "passenger":
        return render_template("passenger.html")
    return render_template("index.html", admin=True)


@app.route("/api/health")
@api_handler
def health():
    row = run_query("SELECT 1 AS ok", fetch="one")
    return jsonify({"status": "connected", "db": row})


@app.route("/api/stats")
@api_handler
def get_stats():
    stats = run_query(
        """
        SELECT
            (SELECT COUNT(*) FROM stations) AS total_stations,
            (SELECT COUNT(*) FROM trains) AS total_trains,
            (SELECT COUNT(DISTINCT s.train_id,s.journey_date) FROM train_schedules s JOIN trains t USING(train_id)
             WHERE s.status<>'Cancelled' AND TIMESTAMP(s.journey_date,t.departure_time)>UTC_TIMESTAMP()+INTERVAL 330 MINUTE) AS upcoming_schedules,
            (SELECT COUNT(*) FROM passengers) AS total_passengers,
            (SELECT COUNT(*) FROM bookings b JOIN train_schedules s USING(schedule_id) JOIN trains t USING(train_id)
              WHERE b.booking_status='Confirmed' AND s.status<>'Cancelled'
              AND TIMESTAMP(s.journey_date,t.departure_time)>UTC_TIMESTAMP()+INTERVAL 330 MINUTE) AS confirmed_bookings,
            (SELECT COALESCE(SUM(amount),0) FROM payments WHERE payment_status='Success') AS total_revenue,
            (SELECT COUNT(DISTINCT s.train_id,s.journey_date) FROM train_schedules s JOIN trains t USING(train_id)
              WHERE s.status='Delayed' AND TIMESTAMP(s.journey_date,t.departure_time)>UTC_TIMESTAMP()+INTERVAL 330 MINUTE) AS delayed_runs,
            (SELECT COUNT(*) FROM seat_holds WHERE state='active' AND expires_at>UTC_TIMESTAMP()) AS active_holds
        """,
        fetch="one",
    )
    return jsonify(stats)


# ----------------------------------------------------------------------------
# 1. STATIONS CRUD
# ----------------------------------------------------------------------------
@app.route("/api/stations", methods=["GET"])
@api_handler
def list_stations():
    rows = run_query(
        "SELECT station_id, station_code, station_name, city, state "
        "FROM stations ORDER BY station_code"
    )
    return jsonify(rows)


@app.route("/api/stations", methods=["POST"])
@api_handler
def create_station():
    data = require_fields(
        request.get_json(silent=True),
        ["station_code", "station_name", "city", "state"],
    )
    code = data["station_code"].strip().upper()
    _, new_id = run_write(
        "INSERT INTO stations (station_code, station_name, city, state) VALUES (%s, %s, %s, %s)",
        (code, data["station_name"].strip(), data["city"].strip(), data["state"].strip()),
    )
    created = run_query(
        "SELECT station_id, station_code, station_name, city, state FROM stations WHERE station_id = %s",
        (new_id,),
        fetch="one",
    )
    return jsonify(created), 201


@app.route("/api/stations/<int:station_id>", methods=["PUT"])
@api_handler
def update_station(station_id: int):
    data = require_fields(
        request.get_json(silent=True),
        ["station_code", "station_name", "city", "state"],
    )
    code = data["station_code"].strip().upper()
    rowcount, _ = run_write(
        """
        UPDATE stations
        SET station_code = %s, station_name = %s, city = %s, state = %s
        WHERE station_id = %s
        """,
        (code, data["station_name"].strip(), data["city"].strip(), data["state"].strip(), station_id),
    )
    if rowcount == 0:
        exists = run_query(
            "SELECT station_id FROM stations WHERE station_id = %s", (station_id,), fetch="one"
        )
        if not exists:
            return jsonify({"error": "Station not found."}), 404
    updated = run_query(
        "SELECT station_id, station_code, station_name, city, state FROM stations WHERE station_id = %s",
        (station_id,),
        fetch="one",
    )
    return jsonify(updated)


@app.route("/api/stations/<int:station_id>", methods=["DELETE"])
@api_handler
def delete_station(station_id: int):
    rowcount, _ = run_write("DELETE FROM stations WHERE station_id = %s", (station_id,))
    if rowcount == 0:
        return jsonify({"error": "Station not found."}), 404
    return jsonify({"message": "Station deleted successfully."})


# ----------------------------------------------------------------------------
# 2. TRAINS & TRAIN CLASSES CRUD
# ----------------------------------------------------------------------------
@app.route("/api/trains", methods=["GET"])
@api_handler
def list_trains():
    rows = run_query(
        """
        SELECT
            t.train_id,
            t.train_number,
            t.train_name,
            t.train_type,
            t.source_station_id,
            src.station_code AS source_code,
            src.station_name AS source_name,
            t.destination_station_id,
            dst.station_code AS destination_code,
            dst.station_name AS destination_name,
            t.departure_time,
            t.arrival_time
        FROM trains t
        INNER JOIN stations src ON t.source_station_id = src.station_id
        INNER JOIN stations dst ON t.destination_station_id = dst.station_id
        ORDER BY t.train_number
        """
    )
    classes = run_query(
        "SELECT class_id, train_id, class_code, total_seats, base_fare "
        "FROM train_classes ORDER BY train_id, class_code"
    )
    class_map: dict[int, list[dict]] = {}
    for cls in classes:
        class_map.setdefault(cls["train_id"], []).append(cls)
    for train in rows:
        train["classes"] = class_map.get(train["train_id"], [])
    return jsonify(rows)


def train_times(data):
    def clock(value):
        if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?", value):
            raise ValueError("Enter a valid 24-hour time.")
        return value + ":00" if len(value) == 5 else value

    return clock(data["departure_time"]), clock(data["arrival_time"])


@app.route("/api/trains", methods=["POST"])
@api_handler
def create_train():
    data = require_fields(
        request.get_json(silent=True),
        [
            "train_number",
            "train_name",
            "train_type",
            "source_station_id",
            "destination_station_id",
            "departure_time",
            "arrival_time",
        ],
    )
    train_type = data["train_type"].strip()
    if train_type not in VALID_TRAIN_TYPES:
        raise ValueError(f"train_type must be one of: {', '.join(sorted(VALID_TRAIN_TYPES))}.")

    src_id = parse_positive_int(data["source_station_id"], "Source station")
    dst_id = parse_positive_int(data["destination_station_id"], "Destination station")
    if src_id == dst_id:
        raise ValueError("Source station and destination station cannot be the same.")

    conn = get_connection()
    try:
        conn.start_transaction()
        cursor = conn.cursor(dictionary=True)
        cursor.execute(
            """
            INSERT INTO trains (
                train_number, train_name, train_type,
                source_station_id, destination_station_id,
                departure_time, arrival_time
            ) VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                data["train_number"].strip().upper(),
                data["train_name"].strip(),
                train_type,
                src_id,
                dst_id,
                *train_times(data),
            ),
        )
        train_id = cursor.lastrowid

        # Optional initial class setup when creating a train from the UI
        classes = data.get("classes") or []
        if not isinstance(classes, list) or not all(isinstance(item, dict) for item in classes):
            raise ValueError("Enter a list of travel classes.")
        for item in classes:
            code = str(item.get("class_code", "")).strip().upper()
            if code not in VALID_CLASSES:
                raise ValueError(f"Invalid class_code '{code}'.")
            total_seats = parse_positive_int(item.get("total_seats"), f"{code} total_seats")
            base_fare = parse_positive_float(item.get("base_fare"), f"{code} base_fare")
            cursor.execute(
                """
                INSERT INTO train_classes (train_id, class_code, total_seats, base_fare)
                VALUES (%s, %s, %s, %s)
                """,
                (train_id, code, total_seats, base_fare),
            )

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return jsonify({"message": "Train created successfully.", "train_id": train_id}), 201


@app.route("/api/trains/<int:train_id>", methods=["PUT"])
@api_handler
def update_train(train_id: int):
    data = require_fields(
        request.get_json(silent=True),
        [
            "train_number",
            "train_name",
            "train_type",
            "source_station_id",
            "destination_station_id",
            "departure_time",
            "arrival_time",
        ],
    )
    train_type = data["train_type"].strip()
    if train_type not in VALID_TRAIN_TYPES:
        raise ValueError(f"train_type must be one of: {', '.join(sorted(VALID_TRAIN_TYPES))}.")
    src_id = parse_positive_int(data["source_station_id"], "Source station")
    dst_id = parse_positive_int(data["destination_station_id"], "Destination station")
    if src_id == dst_id:
        raise ValueError("Source station and destination station cannot be the same.")

    departure, arrival = train_times(data)
    with transaction() as cur:
        current = one(
            cur,
            """SELECT train_id,source_station_id,destination_station_id,
                     CAST(departure_time AS CHAR) dep, CAST(arrival_time AS CHAR) arr
                     FROM trains WHERE train_id=%s FOR UPDATE""",
            (train_id,),
        )
        if not current:
            return jsonify(error="Train not found."), 404
        routing = (src_id, dst_id, departure, arrival)
        if routing != (
            current["source_station_id"],
            current["destination_station_id"],
            current["dep"],
            current["arr"],
        ):
            if one(
                cur, "SELECT schedule_id FROM train_schedules WHERE train_id=%s LIMIT 1", (train_id,)
            ):
                raise DatabaseError(
                    "The route and times are locked for trains with existing departures.", 409
                )
        cur.execute(
            """UPDATE trains SET train_number=%s,train_name=%s,train_type=%s,
                   source_station_id=%s,destination_station_id=%s,departure_time=%s,arrival_time=%s
                   WHERE train_id=%s""",
            (
                data["train_number"].strip().upper(),
                data["train_name"].strip(),
                train_type,
                *routing,
                train_id,
            ),
        )
    return jsonify({"message": "Train updated successfully."})


@app.route("/api/trains/<int:train_id>", methods=["DELETE"])
@api_handler
def delete_train(train_id: int):
    # train_schedules has ON DELETE CASCADE. Preserve the timetable even when
    # a departure has no ticket or hold to prevent deletion through another FK.
    with transaction() as cur:
        if not one(cur, "SELECT train_id FROM trains WHERE train_id=%s FOR UPDATE", (train_id,)):
            return jsonify(error="Train not found."), 404
        if one(cur, "SELECT schedule_id FROM train_schedules WHERE train_id=%s LIMIT 1", (train_id,)):
            raise DatabaseError("A train with scheduled or past departures cannot be deleted.", 409)
        cur.execute("DELETE FROM trains WHERE train_id=%s", (train_id,))
    return jsonify({"message": "Train deleted successfully."})


@app.route("/api/train-classes", methods=["POST"])
@api_handler
def create_train_class():
    data = require_fields(
        request.get_json(silent=True),
        ["train_id", "class_code", "total_seats", "base_fare"],
    )
    train_id = parse_positive_int(data["train_id"], "Train")
    code = data["class_code"].strip().upper()
    if code not in VALID_CLASSES:
        raise ValueError(f"class_code must be one of: {', '.join(sorted(VALID_CLASSES))}.")
    total_seats = parse_positive_int(data["total_seats"], "Total seats")
    base_fare = parse_positive_float(data["base_fare"], "Base fare")

    _, class_id = run_write(
        """
        INSERT INTO train_classes (train_id, class_code, total_seats, base_fare)
        VALUES (%s, %s, %s, %s)
        """,
        (train_id, code, total_seats, base_fare),
    )
    return jsonify({"message": "Train class added.", "class_id": class_id}), 201


# ----------------------------------------------------------------------------
# 3. TRAIN SCHEDULES (SEARCH + CRUD)
# ----------------------------------------------------------------------------
@app.route("/api/schedules", methods=["GET"])
@api_handler
def list_schedules():
    return jsonify(schedule_rows(request.args))


@app.get("/api/timetable")
def timetable():
    """Public trip planning uses railway data only. Bookings stay behind authentication."""
    now = datetime.now(IST)
    try:
        stations = run_query(
            "SELECT station_id, station_code, station_name, city FROM stations ORDER BY city"
        )
        routes = run_query(
            """
            SELECT t.train_id, t.train_number, t.train_name, t.source_station_id,
                   t.destination_station_id, t.departure_time, t.arrival_time,
                   MIN(tc.base_fare) AS starting_fare
            FROM trains t JOIN train_classes tc ON tc.train_id = t.train_id
            GROUP BY t.train_id, t.train_number, t.train_name, t.source_station_id,
                     t.destination_station_id, t.departure_time, t.arrival_time
            ORDER BY t.train_number
        """
        )
        departures = schedule_rows({}, upcoming=now)
    except (DatabaseError, MySQLError):
        return jsonify(error="Timetable unavailable. Try again shortly."), 503
    return jsonify(
        stations=stations,
        routes=routes,
        departures=departures,
        today=now.date().isoformat(),
        updated=now.isoformat(),
    )


def schedule_rows(filters, upcoming=None):
    source_id = filters.get("source_id")
    destination_id = filters.get("destination_id")
    journey_date = filters.get("journey_date")
    class_code = filters.get("class_code")
    only_available = filters.get("only_available") == "true"

    conditions = ["1=1"]
    params = []

    if upcoming:
        conditions.append("(ts.journey_date > %s OR (ts.journey_date = %s AND t.departure_time > %s))")
        params.extend([upcoming.date(), upcoming.date(), upcoming.strftime("%H:%M:%S")])
    if source_id:
        conditions.append("t.source_station_id = %s")
        params.append(parse_positive_int(source_id, "Source station"))
    if destination_id:
        conditions.append("t.destination_station_id = %s")
        params.append(parse_positive_int(destination_id, "Destination station"))
    if journey_date:
        conditions.append("ts.journey_date = %s")
        params.append(journey_date.strip())
    if class_code:
        conditions.append("tc.class_code = %s")
        params.append(class_code.strip().upper())
    if only_available:
        conditions.append("ts.available_seats > 0 AND ts.status <> 'Cancelled'")

    admin_fields = (
        ""
        if upcoming
        else """
            EXISTS(SELECT 1 FROM bookings b WHERE b.schedule_id=ts.schedule_id)
              OR EXISTS(SELECT 1 FROM seat_holds h WHERE h.schedule_id=ts.schedule_id)
              OR EXISTS(SELECT 1 FROM fare_components fc WHERE fc.schedule_id=ts.schedule_id)
              OR EXISTS(SELECT 1 FROM schedule_coaches sc WHERE sc.schedule_id=ts.schedule_id)
              OR EXISTS(SELECT 1 FROM quota_inventory q WHERE q.schedule_id=ts.schedule_id) AS linked,
            EXISTS(SELECT 1 FROM bookings b WHERE b.schedule_id=ts.schedule_id
                    AND b.booking_status<>'Cancelled') AS has_tickets,
            EXISTS(SELECT 1 FROM schedule_coaches sc WHERE sc.schedule_id=ts.schedule_id)
              OR EXISTS(SELECT 1 FROM quota_inventory q WHERE q.schedule_id=ts.schedule_id) AS managed,
            (SELECT COALESCE(SUM(b.seats_booked),0) FROM bookings b WHERE b.schedule_id=ts.schedule_id
              AND b.booking_status='Confirmed') AS booked,
    """
    )
    sql = f"""
        SELECT
            {admin_fields}
            ts.schedule_id,
            ts.train_id,
            ts.class_id,
            t.train_number,
            t.train_name,
            t.train_type,
            src.station_id   AS source_station_id,
            src.station_code AS source_code,
            src.city         AS source_city,
            dst.station_id   AS destination_station_id,
            dst.station_code AS destination_code,
            dst.city         AS destination_city,
            t.departure_time,
            t.arrival_time,
            tc.class_code,
            tc.total_seats,
            tc.base_fare,
            ts.journey_date,
            COALESCE((SELECT MAX(st.day_offset) FROM train_stops st WHERE st.train_id=t.train_id
                    AND st.station_id=t.destination_station_id),t.arrival_time<=t.departure_time) AS arrival_day,
            ts.available_seats AS unreserved,
            f.reservation, f.superfast, f.convenience, f.gst,
            GREATEST(0,ts.available_seats - (SELECT COALESCE(SUM(h.quantity),0) FROM seat_holds h
              WHERE h.schedule_id=ts.schedule_id AND h.state='active'
              AND h.expires_at>UTC_TIMESTAMP(6))) AS available_seats,
            ts.status
        FROM train_schedules ts
        INNER JOIN trains t         ON ts.train_id = t.train_id
        INNER JOIN train_classes tc ON ts.class_id = tc.class_id
        INNER JOIN stations src     ON t.source_station_id = src.station_id
        INNER JOIN stations dst     ON t.destination_station_id = dst.station_id
        LEFT JOIN fare_components f ON f.schedule_id=ts.schedule_id AND f.quota=''
        WHERE {' AND '.join(conditions)}
        ORDER BY ts.journey_date ASC, t.departure_time ASC
    """
    results = run_query(sql, tuple(params))
    if upcoming:
        for row in results:
            row["prices"] = {
                mode: [price(row, n, mode)["total"] for n in range(1, 7)] for mode in ("UPI", "regular")
            }
    else:
        instant = now()
        for row in results:
            journey_state(row, instant)
    return results


@app.route("/api/schedules", methods=["POST"])
@api_handler
def create_schedule():
    data = require_fields(
        request.get_json(silent=True),
        ["train_id", "class_id", "journey_date"],
    )
    train_id = parse_positive_int(data["train_id"], "Train")
    class_id = parse_positive_int(data["class_id"], "Class")
    journey_date_str = data["journey_date"].strip()
    try:
        j_date = datetime.strptime(journey_date_str, "%Y-%m-%d").date()
    except ValueError as exc:
        raise ValueError("journey_date must be in YYYY-MM-DD format.") from exc
    if j_date < datetime.now(IST).date():
        raise ValueError("Cannot create a schedule for a past date.")

    with transaction() as cur:
        cls = one(
            cur,
            """SELECT c.total_seats, t.departure_time FROM train_classes c
                     JOIN trains t USING(train_id) WHERE c.class_id=%s AND c.train_id=%s FOR UPDATE""",
            (class_id, train_id),
        )
        if not cls:
            raise ValueError("Selected class does not belong to the chosen train.")
        if datetime.combine(j_date, datetime.min.time()) + cls["departure_time"] <= now():
            raise ValueError("That departure time has passed. Choose a future departure in IST.")
        avail = data.get("available_seats")
        seats = (
            cls["total_seats"]
            if avail in (None, "")
            else parse_positive_int(avail, "Available seats", minimum=0, maximum=cls["total_seats"])
        )
        status = data.get("status", "Scheduled")
        if not isinstance(status, str) or status not in VALID_SCHEDULE_STATUS:
            raise ValueError("Choose a valid service status.")
        cur.execute(
            """INSERT INTO train_schedules (train_id, class_id, journey_date, available_seats, status)
               VALUES (%s,%s,%s,%s,%s)""",
            (train_id, class_id, j_date, seats, status),
        )
        schedule_id = cur.lastrowid
    return jsonify(message="Departure created.", schedule_id=schedule_id), 201


def editable_schedule(cur, schedule_id):
    schedule = lock_schedule(cur, schedule_id)
    if schedule["departure_at"] <= now():
        raise DatabaseError("Past departures are read-only.", 409)
    return schedule


@app.put("/api/schedules/<int:schedule_id>")
@api_handler
def update_schedule(schedule_id: int):
    data = require_fields(request.get_json(silent=True), ["available_seats", "status"])
    status = data["status"].strip()
    if status not in VALID_SCHEDULE_STATUS:
        raise ValueError("Choose a valid service status.")
    with transaction() as cur:
        current = editable_schedule(cur, schedule_id)
        if ("previous_seats" in data and data["previous_seats"] != current["available_seats"]) or (
            "previous_status" in data and data["previous_status"] != current["status"]
        ):
            raise DatabaseError("The departure changed. Refresh and check the latest figures.", 409)
        counts = one(
            cur,
            """
            SELECT c.total_seats,
              (SELECT COALESCE(SUM(b.seats_booked),0) FROM bookings b WHERE b.schedule_id=s.schedule_id
                  AND b.booking_status='Confirmed') AS booked,
              EXISTS(SELECT 1 FROM bookings b WHERE b.schedule_id=s.schedule_id
                  AND b.booking_status<>'Cancelled') AS has_tickets,
              (SELECT COALESCE(SUM(h.quantity),0) FROM seat_holds h WHERE h.schedule_id=s.schedule_id
                  AND h.state='active' AND h.expires_at>UTC_TIMESTAMP(6)) AS held,
              EXISTS(SELECT 1 FROM schedule_coaches sc WHERE sc.schedule_id=s.schedule_id)
              OR EXISTS(SELECT 1 FROM quota_inventory q WHERE q.schedule_id=s.schedule_id) AS managed
            FROM train_schedules s JOIN train_classes c USING(class_id) WHERE s.schedule_id=%s""",
            (schedule_id,),
        )
        if status == "Cancelled" and (counts["has_tickets"] or counts["held"]):
            raise DatabaseError(
                "Resolve active reservations and payment holds before cancelling this service.", 409
            )
        seats = parse_positive_int(data["available_seats"], "Available seats", minimum=0)
        if seats != current["available_seats"]:
            if counts["managed"]:
                raise DatabaseError(
                    "This service uses a coach or quota chart. Adjust the chart instead.", 409
                )
            if not counts["held"] <= seats <= counts["total_seats"] - counts["booked"]:
                raise DatabaseError(
                    "Seat count must respect capacity, paid tickets and active payment holds.", 409
                )
        cur.execute(
            "UPDATE train_schedules SET available_seats=%s, status=%s WHERE schedule_id=%s",
            (seats, status, schedule_id),
        )
    return jsonify(message="Departure updated.")


@app.delete("/api/schedules/<int:schedule_id>")
@api_handler
def delete_schedule(schedule_id: int):
    with transaction() as cur:
        editable_schedule(cur, schedule_id)
        cur.execute("DELETE FROM train_schedules WHERE schedule_id=%s", (schedule_id,))
    return jsonify(message="Departure deleted.")


# ----------------------------------------------------------------------------
# 4. PASSENGERS CRUD
# ----------------------------------------------------------------------------
@app.route("/api/passengers", methods=["GET"])
@api_handler
def list_passengers():
    rows = run_query(
        """
        SELECT p.passenger_id, p.full_name, p.email, p.phone, p.age, p.gender, p.created_at,
               EXISTS(SELECT 1 FROM accounts a WHERE a.passenger_id=p.passenger_id) AS registered,
               (SELECT COUNT(*) FROM bookings b WHERE b.passenger_id=p.passenger_id) AS booking_count
        FROM passengers p ORDER BY p.passenger_id DESC
        """
    )
    return jsonify(rows)


@app.route("/api/passengers", methods=["POST"])
@api_handler
def create_passenger():
    data = require_fields(
        request.get_json(silent=True),
        ["full_name", "email", "phone", "age", "gender"],
    )
    email = validate_email(data["email"])
    phone = validate_phone(data["phone"])
    age = parse_positive_int(data["age"], "Age", minimum=1, maximum=120)
    gender = data["gender"].strip()
    if gender not in VALID_GENDERS:
        raise ValueError("Gender must be Male, Female, or Other.")

    _, passenger_id = run_write(
        "INSERT INTO passengers (full_name, email, phone, age, gender) VALUES (%s, %s, %s, %s, %s)",
        (data["full_name"].strip(), email, phone, age, gender),
    )
    created = run_query(
        "SELECT passenger_id, full_name, email, phone, age, gender, created_at "
        "FROM passengers WHERE passenger_id = %s",
        (passenger_id,),
        fetch="one",
    )
    return jsonify(created), 201


@app.route("/api/passengers/<int:passenger_id>", methods=["PUT"])
@api_handler
def update_passenger(passenger_id: int):
    data = require_fields(
        request.get_json(silent=True),
        ["full_name", "email", "phone", "age", "gender"],
    )
    email = validate_email(data["email"])
    phone = validate_phone(data["phone"])
    age = parse_positive_int(data["age"], "Age", minimum=1, maximum=120)
    gender = data["gender"].strip()
    if gender not in VALID_GENDERS:
        raise ValueError("Gender must be Male, Female, or Other.")

    if run_query(
        """SELECT a.account_id FROM accounts a JOIN passengers p USING(passenger_id)
                     WHERE a.passenger_id=%s AND BINARY p.email<>BINARY %s""",
        (passenger_id, email),
        fetch="one",
    ):
        raise DatabaseError("A verified sign-in address cannot be changed here.", 409)

    rowcount, _ = run_write(
        """
        UPDATE passengers
        SET full_name = %s, email = %s, phone = %s, age = %s, gender = %s
        WHERE passenger_id = %s
        """,
        (data["full_name"].strip(), email, phone, age, gender, passenger_id),
    )
    if rowcount == 0:
        exists = run_query(
            "SELECT passenger_id FROM passengers WHERE passenger_id = %s", (passenger_id,), fetch="one"
        )
        if not exists:
            return jsonify({"error": "Passenger not found."}), 404
    updated = run_query(
        "SELECT passenger_id, full_name, email, phone, age, gender, created_at "
        "FROM passengers WHERE passenger_id = %s",
        (passenger_id,),
        fetch="one",
    )
    return jsonify(updated)


@app.route("/api/passengers/<int:passenger_id>", methods=["DELETE"])
@api_handler
def delete_passenger(passenger_id: int):
    rowcount, _ = run_write("DELETE FROM passengers WHERE passenger_id = %s", (passenger_id,))
    if rowcount == 0:
        return jsonify({"error": "Passenger not found."}), 404
    return jsonify({"message": "Passenger deleted successfully."})


# ----------------------------------------------------------------------------
# 5. BOOKINGS & PAYMENTS (ATOMIC TRANSACTIONS + EDGE-CASE GUARDS)
# ----------------------------------------------------------------------------
def booking_scope(pnr):
    """Apply the same ownership test to lookup and locked cancellation reads."""
    if g.account["role"] == "passenger":
        return "b.pnr_number = %s AND b.passenger_id = %s", (pnr, g.account["passenger_id"])
    return "b.pnr_number = %s", (pnr,)


@app.route("/api/bookings", methods=["GET"])
@api_handler
def list_bookings():
    clauses, params = [], []
    if g.account["role"] == "passenger":
        clauses.append("b.passenger_id = %s")
        params.append(g.account["passenger_id"])
    if status := request.args.get("status"):
        clauses.append("b.booking_status = %s")
        params.append(status.strip())
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = run_query(PNR_DETAILS_SQL + where + " ORDER BY b.booking_id DESC", tuple(params))
    instant = now()
    return jsonify([journey_state(row, instant) for row in rows])


@app.route("/api/bookings/pnr/<string:pnr>", methods=["GET"])
@api_handler
def lookup_pnr(pnr: str):
    condition, params = booking_scope(pnr.strip().upper())
    row = run_query(PNR_DETAILS_SQL + " WHERE " + condition, params, fetch="one")
    if not row:
        return jsonify({"error": f"No ticket found with PNR '{pnr.strip().upper()}'."}), 404
    if g.account["role"] == "admin":
        row["travellers"] = run_query(
            """SELECT p.full_name,c.coach_code,i.berth_no FROM booking_passengers p
               LEFT JOIN booking_berths bb USING(booking_id,person_no)
               LEFT JOIN berth_inventory i USING(inventory_id)
               LEFT JOIN schedule_coaches c USING(coach_id)
               WHERE p.booking_id=%s ORDER BY p.person_no""",
            (row["booking_id"],),
        )
    return jsonify(journey_state(row))


@app.post("/api/bookings")
def create_booking():
    """Keep the legacy URL closed. Passenger reservations require a paid hold."""
    if g.account["role"] != "passenger":
        return jsonify(error="Only passengers can create reservations."), 403
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return jsonify(error="Invalid request."), 400
    if data.get("new_passenger") or str(data.get("passenger_id", g.account["passenger_id"])) != str(
        g.account["passenger_id"]
    ):
        return jsonify(error="You can only book for your own account."), 403
    return jsonify(error="Complete passenger checkout from the review screen."), 409


@app.route("/api/bookings/cancel/<string:pnr>", methods=["POST"])
@api_handler
def cancel_booking(pnr: str):
    """Cancel a booking atomically: guard double-cancel, restore seats, mark payment Refunded."""
    clean_pnr = pnr.strip().upper()
    conn = get_connection()
    try:
        conn.start_transaction()
        cursor = conn.cursor(dictionary=True)

        condition, params = booking_scope(clean_pnr)
        cursor.execute(
            "SELECT booking_id, schedule_id, seats_booked, booking_status "
            "FROM bookings b WHERE " + condition + " FOR UPDATE",
            params,
        )
        booking = cursor.fetchone()
        if not booking:
            raise DatabaseError(f"Booking with PNR '{clean_pnr}' not found.", 404)
        if booking["booking_status"] == "Cancelled":
            raise DatabaseError("This ticket has already been cancelled.", 409)
        schedule = lock_schedule(cursor, booking["schedule_id"])
        if schedule["departure_at"] <= now():
            raise DatabaseError("The scheduled departure time has passed. Cancellation is closed.", 409)

        cursor.execute(
            "UPDATE bookings SET booking_status = 'Cancelled' WHERE booking_id = %s",
            (booking["booking_id"],),
        )
        if booking["booking_status"] == "Confirmed":
            cursor.execute(
                "UPDATE train_schedules SET available_seats = available_seats + %s WHERE schedule_id = %s",
                (booking["seats_booked"], booking["schedule_id"]),
            )
            restore_places(cursor, booking)
        else:
            cursor.execute("DELETE FROM waitlist WHERE booking_id=%s", (booking["booking_id"],))
        cursor.execute(
            "UPDATE payments SET payment_status = 'Refunded' WHERE booking_id = %s AND payment_status='Success'",
            (booking["booking_id"],),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    updated = run_query(PNR_DETAILS_SQL + " WHERE " + condition, params, fetch="one")
    return jsonify(journey_state(updated))


# ----------------------------------------------------------------------------
# 6. PASSENGER NOTICES
# ----------------------------------------------------------------------------
@app.get("/api/admin/notices")
@api_handler
def notices():
    instant = now()
    return jsonify(
        run_query(
            """SELECT announcement_id, message, published_at, expires_at,
        CASE WHEN expires_at IS NOT NULL AND expires_at<=%s THEN 'Expired'
             WHEN published_at>%s THEN 'Scheduled' ELSE 'Live' END AS status
        FROM announcements ORDER BY published_at DESC, announcement_id DESC""",
            (instant, instant),
        )
    )


@app.post("/api/admin/notices")
@api_handler
def publish_notice():
    data = require_fields(request.get_json(silent=True), ["message"])
    message = data["message"].strip()
    if len(message) > 500:
        raise ValueError("Use up to 500 characters.")
    # announcements uses second precision. Floor rather than rounding into the future.
    instant = now().replace(microsecond=0)
    expiry = data.get("expires_at")
    if expiry:
        try:
            expiry = datetime.strptime(str(expiry), "%Y-%m-%dT%H:%M")
        except ValueError:
            raise ValueError("Enter a valid expiry date and time.") from None
        if expiry <= instant:
            raise ValueError("Choose an expiry time in the future (IST).")
    _, notice_id = run_write(
        "INSERT INTO announcements (message,published_at,expires_at) VALUES (%s,%s,%s)",
        (message, instant, expiry or None),
    )
    return jsonify(announcement_id=notice_id), 201


@app.post("/api/admin/notices/<int:notice_id>/withdraw")
@api_handler
def withdraw_notice(notice_id):
    instant = now().replace(microsecond=0)
    changed, _ = run_write(
        """UPDATE announcements SET expires_at=%s
                      WHERE announcement_id=%s AND (expires_at IS NULL OR expires_at>%s)""",
        (instant, notice_id, instant),
    )
    if not changed:
        raise DatabaseError("Notice already expired or removed.", 409)
    return jsonify(message="Notice withdrawn.")


@app.get("/api/admin/er-diagram")
def er_diagram():
    return jsonify(diagram_metadata())


@app.route("/api/reports/queries", methods=["GET"])
@api_handler
def list_report_queries():
    return jsonify(
        [
            {"key": key, "title": item["title"], "description": item["description"], "sql": item["sql"]}
            for key, item in REPORT_QUERIES.items()
        ]
    )


@app.route("/api/reports/queries/<string:key>", methods=["GET"])
@api_handler
def run_report_query(key: str):
    item = REPORT_QUERIES.get(key)
    if not item:
        return jsonify({"error": "Unknown report query key."}), 404

    conn = get_connection()
    try:
        cursor = conn.cursor(dictionary=True)
        cursor.execute(item["sql"])
        rows = serialize_rows(cursor.fetchall())
        columns = (
            list(cursor.column_names) if cursor.column_names else (list(rows[0].keys()) if rows else [])
        )
    finally:
        conn.close()

    return jsonify(
        {
            "key": key,
            "title": item["title"],
            "description": item["description"],
            "sql": item["sql"],
            "columns": columns,
            "rows": rows,
        }
    )


if __name__ == "__main__":
    port = int(os.getenv("PORT", "5000"))
    debug = os.getenv("FLASK_DEBUG", "false").lower() == "true"
    app.run(host="127.0.0.1", port=port, debug=debug)
