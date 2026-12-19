"""
Database connection and MySQL error translation utilities.
Keeps connection setup and friendly error messages in one place.
"""

import os
from datetime import date, datetime, time, timedelta
from decimal import Decimal

import mysql.connector
from dotenv import load_dotenv
from mysql.connector import Error as MySQLError

load_dotenv()


class DatabaseError(Exception):
    """Application-level database exception with an HTTP status code."""

    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def get_db_config(include_db: bool = True) -> dict:
    """Read MySQL connection settings from environment variables."""
    config = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "charset": "utf8mb4",
    }
    if include_db:
        config["database"] = os.getenv("DB_NAME", "railway_reservation_db")
    return config


def get_connection(include_db: bool = True):
    """Create and return a MySQL connection."""
    try:
        return mysql.connector.connect(**get_db_config(include_db=include_db))
    except MySQLError as exc:
        raise DatabaseError(translate_mysql_error(exc), status_code=503) from exc


def translate_mysql_error(exc: Exception) -> str:
    """Convert raw MySQL errors into clear, user-friendly messages."""
    errno = getattr(exc, "errno", None)
    msg = str(exc)

    if errno == 1062:
        if "station_code" in msg:
            return "A station with this station code already exists."
        if "train_number" in msg:
            return "A train with this train number already exists."
        if "email" in msg:
            return "A passenger with this email is already registered."
        if "phone" in msg:
            return "A passenger with this phone number is already registered."
        if "uq_train_class_date" in msg:
            return "A schedule for this train, class, and date already exists."
        if "uq_train_class" in msg:
            return "This class is already configured for the selected train."
        return "Duplicate record: an entry with these unique details already exists."

    if errno == 1451:
        return (
            "Cannot delete this record because it is referenced by existing "
            "trains, schedules, or bookings."
        )
    if errno == 1452:
        return "Referenced station, train, class, schedule, or passenger does not exist."
    if errno == 3819:
        return "Data violates a database CHECK constraint (invalid range or same source/destination)."
    if errno in (1045, 2003, 2005):
        return (
            "Cannot connect to MySQL server. Verify MySQL is running and check "
            "DB_HOST, DB_USER, and DB_PASSWORD in .env."
        )
    if errno == 1049:
        return "Database 'railway_reservation_db' not found. Run 'python init_db.py' first."

    return f"Database error: {msg}"


def serialize_value(val):
    """Convert MySQL types (Decimal, date, time, timedelta) into JSON-safe values."""
    if isinstance(val, Decimal):
        return float(val)
    if isinstance(val, (datetime, date)):
        return val.isoformat()
    if isinstance(val, timedelta):
        total_seconds = int(val.total_seconds())
        hours, rem = divmod(total_seconds, 3600)
        minutes, seconds = divmod(rem, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}"
    if isinstance(val, time):
        return val.strftime("%H:%M:%S")
    return val


def serialize_rows(rows: list[dict]) -> list[dict]:
    """Serialize a list of dictionary rows for JSON responses."""
    return [{k: serialize_value(v) for k, v in row.items()} for row in rows]
