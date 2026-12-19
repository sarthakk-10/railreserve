"""Read-only diagram of RailReserve tables and their declared MySQL constraints."""

from db import get_connection

# Three columns per diagram. The same table can connect several parts of the schema.
DIAGRAMS = {
    "Core railway": [
        ["stations", "trains", "train_classes"],
        [None, "train_schedules", None],
        ["passengers", "bookings", "payments"],
    ],
    "Timetable & search": [
        ["train_running_days", "trains", "train_stops"],
        ["passengers", "recent_searches", "stations"],
    ],
    "Fares & quotas": [
        ["fare_components", "train_schedules", "quota_inventory"],
        [None, "bookings", "waitlist"],
    ],
    "Coaches & berths": [
        ["train_schedules", "schedule_coaches", "coach_layouts"],
        ["seat_holds", "berth_inventory", "berths"],
    ],
    "Ticket details": [
        ["bookings", "booking_passengers", "booking_identity"],
        ["berth_inventory", "booking_berths", None],
    ],
    "Payment & holds": [
        ["train_schedules", "bookings", "payments"],
        ["payment_attempts", "seat_holds", "passengers"],
    ],
    "Accounts & services": [
        ["passengers", "accounts", "smtp_sender"],
        ["signup_codes", "signup_limits", "announcements"],
        [None, "booking_rules", None],
    ],
}
TABLES = sorted({name for grid in DIAGRAMS.values() for row in grid for name in row if name})


def diagram_metadata():
    # Only inspect metadata in the configured schema. No values or column defaults.
    placeholders = ", ".join(["%s"] * len(TABLES))
    with get_connection() as conn, conn.cursor(dictionary=True) as cur:
        cur.execute(
            f"""SELECT c.TABLE_NAME AS entity, c.COLUMN_NAME AS field_name, c.DATA_TYPE AS field_type,
                       k.CONSTRAINT_NAME AS key_name, k.ORDINAL_POSITION AS key_position,
                       k.REFERENCED_TABLE_NAME AS parent_table, k.REFERENCED_COLUMN_NAME AS parent_field
                  FROM information_schema.COLUMNS c
             LEFT JOIN information_schema.KEY_COLUMN_USAGE k
                    ON k.TABLE_SCHEMA = c.TABLE_SCHEMA AND k.TABLE_NAME = c.TABLE_NAME
                   AND k.COLUMN_NAME = c.COLUMN_NAME
                   AND (k.REFERENCED_TABLE_SCHEMA IS NULL OR k.REFERENCED_TABLE_SCHEMA = DATABASE())
                 WHERE c.TABLE_SCHEMA = DATABASE() AND c.TABLE_NAME IN ({placeholders})
              ORDER BY c.TABLE_NAME, c.ORDINAL_POSITION, k.CONSTRAINT_NAME""",
            tuple(TABLES),
        )
        return build_diagram(cur.fetchall())


def build_diagram(rows):
    tables, constraints = {}, {}
    for row in rows:
        name, column = row["entity"], row["field_name"]
        table = tables.setdefault(name, {"columns": [], "unique": []})
        if not table["columns"] or table["columns"][-1]["name"] != column:
            table["columns"].append({"name": column, "type": row["field_type"], "keys": []})
        key, parent = row["key_name"], row["parent_table"]
        if not key or (parent and parent not in TABLES):
            continue
        tag = "FK" if parent else "PK" if key == "PRIMARY" else "UK"
        tags = table["columns"][-1]["keys"]
        if tag not in tags:
            tags.append(tag)
        constraints.setdefault((name, key, parent), []).append(
            (row["key_position"], column, row["parent_field"])
        )

    links = []
    for (name, key, parent), parts in constraints.items():
        parts.sort()
        fields = [part[1] for part in parts]
        if parent:
            links.append(
                dict(parent=parent, child=name, fields=fields, references=[p[2] for p in parts])
            )
        else:
            tables[name]["unique"].append(dict(kind="PK" if key == "PRIMARY" else "UK", fields=fields))
    for link in links:
        # A unique foreign key permits at most one child for each parent.
        link["many"] = not any(
            set(key["fields"]).issubset(link["fields"]) for key in tables[link["child"]]["unique"]
        )
    groups = [{"name": name, "grid": grid} for name, grid in DIAGRAMS.items()]
    return dict(tables=tables, links=links, groups=groups)
