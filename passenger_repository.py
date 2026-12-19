"""Passenger read models and reservation transactions for the existing MySQL database."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from fares import price
import json
import secrets

from db import DatabaseError, get_connection, serialize_rows

IST = timezone(timedelta(hours=5, minutes=30))


def now():
    return datetime.now(IST).replace(tzinfo=None)


@contextmanager
def transaction():
    conn = get_connection()
    try:
        conn.start_transaction(isolation_level="READ COMMITTED")
        with conn.cursor(dictionary=True) as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def rows(cur, sql, args=()):
    cur.execute(sql, args)
    return serialize_rows(cur.fetchall())


def one(cur, sql, args=()):
    cur.execute(sql, args)
    return cur.fetchone()


def home(owner):
    with transaction() as cur:
        today = now().date()
        return dict(
            today=today.isoformat(),
            profile=profile(cur, owner),
            stations=rows(
                cur, "SELECT station_id,station_code,station_name,city FROM stations ORDER BY city"
            ),
            classes=rows(cur, "SELECT DISTINCT class_code FROM train_classes ORDER BY class_code"),
            quotas=rows(cur, "SELECT DISTINCT quota FROM quota_inventory ORDER BY quota"),
            popular=rows(
                cur,
                """
                SELECT t.source_station_id source_id,t.destination_station_id destination_id
                FROM bookings b JOIN train_schedules s USING(schedule_id) JOIN trains t USING(train_id)
                WHERE b.booking_status='Confirmed'
                GROUP BY t.source_station_id,t.destination_station_id
                ORDER BY SUM(b.seats_booked) DESC, MAX(b.booking_date) DESC, destination_id LIMIT 4""",
            ),
            recent=rows(
                cur,
                """SELECT source_id,destination_id,journey_date,class_code,quota,travellers
                FROM recent_searches WHERE passenger_id=%s ORDER BY searched_at DESC LIMIT 4""",
                (owner,),
            ),
            notices=rows(
                cur,
                """SELECT message FROM announcements
                WHERE published_at<=%s AND (expires_at IS NULL OR expires_at>%s)
                ORDER BY published_at DESC, announcement_id DESC LIMIT 3""",
                (now(), now()),
            ),
            disruptions=rows(
                cur,
                """SELECT DISTINCT t.train_number,t.train_name,s.status,s.journey_date
                FROM train_schedules s JOIN trains t USING(train_id)
                WHERE s.status<>'Scheduled' AND TIMESTAMP(s.journey_date,t.departure_time)>%s
                ORDER BY s.journey_date LIMIT 3""",
                (now(),),
            ),
        )


# Only current holds consume availability. Expiration does not depend on a browser timer.
OFFER = """
 SELECT s.schedule_id,s.train_id,s.journey_date,s.status,s.available_seats capacity_left,
 t.train_number,t.train_name,t.train_type,t.source_station_id source_id,
 t.destination_station_id destination_id,t.departure_time,t.arrival_time,
 TIMESTAMP(s.journey_date,t.departure_time) departure_at,
 c.class_code,c.base_fare,c.total_seats,COALESCE(q.quota,'') quota,
 q.queue_kind,q.queue_position,
 GREATEST(0, LEAST(s.available_seats -
 (SELECT COALESCE(SUM(h.quantity),0) FROM seat_holds h WHERE h.schedule_id=s.schedule_id
 AND h.state='active' AND h.expires_at>UTC_TIMESTAMP(6)),
 COALESCE(q.available,s.available_seats) -
 (SELECT COALESCE(SUM(h.quantity),0) FROM seat_holds h WHERE h.schedule_id=s.schedule_id
 AND h.state='active' AND h.expires_at>UTC_TIMESTAMP(6) AND h.quota=COALESCE(q.quota,'')))) available,
 f.reservation,f.superfast,f.gst,f.convenience,
 (SELECT GROUP_CONCAT(r.weekday_no ORDER BY r.weekday_no) FROM train_running_days r
 WHERE r.train_id=t.train_id) running,
 (SELECT MAX(day_offset) FROM train_stops st WHERE st.train_id=t.train_id
 AND st.station_id=t.destination_station_id) arrival_day,
 (SELECT GROUP_CONCAT(a.station_code ORDER BY st.sequence_no SEPARATOR ' · ')
 FROM train_stops st JOIN stations a USING(station_id) WHERE st.train_id=t.train_id
 AND st.station_id NOT IN(t.source_station_id,t.destination_station_id)) stops
 FROM train_schedules s JOIN trains t USING(train_id)
 JOIN train_classes c ON c.class_id=s.class_id AND c.train_id=t.train_id
 LEFT JOIN quota_inventory q ON q.schedule_id=s.schedule_id
 LEFT JOIN fare_components f ON f.schedule_id=s.schedule_id AND f.quota=COALESCE(q.quota,'')
"""


def route_minutes(departure, arrival, offset=None):
    # Use the published destination day when present. Otherwise take the next
    # occurrence of the arrival clock time, including next-day arrivals.
    day = offset if offset is not None else int(arrival <= departure)
    return int((arrival - departure + timedelta(days=day)).total_seconds() // 60), day


def describe(row, travellers):
    row["fare"] = price(row, travellers)
    row["duration"], row["arrival_day"] = route_minutes(
        row["departure_time"], row["arrival_time"], row["arrival_day"]
    )
    row["open"] = row["departure_at"] > now() and row["status"] != "Cancelled"
    return serialize_rows([row])[0]


def add_class_options(cur, scheduled, count):
    """Fill missing classes only on dates with a real run. Never fabricate a schedule ID."""
    if not scheduled:
        return []
    train_ids = sorted({s["train_id"] for s in scheduled})
    slots = ",".join(["%s"] * len(train_ids))
    cur.execute(
        f"""SELECT train_id,class_code,base_fare,total_seats FROM train_classes
                WHERE train_id IN ({slots}) ORDER BY class_code""",
        tuple(train_ids),
    )
    catalogue = {}
    for item in cur.fetchall():
        catalogue.setdefault(item["train_id"], []).append(item)
    runs = {}
    for row in scheduled:
        runs.setdefault((row["train_id"], row["journey_date"]), []).append(row)
    result = []
    for (train_id, _), run in runs.items():
        example = next((r for r in run if r["status"] != "Cancelled"), None)
        if not example:
            continue
        for item in catalogue[train_id]:
            matches = [
                r for r in run if r["class_code"] == item["class_code"] and r["status"] != "Cancelled"
            ]
            if matches:
                result.extend(describe(r.copy(), count) for r in matches)
            else:
                display = {
                    **example,
                    **item,
                    "available": 0,
                    "schedule_id": None,
                    "capacity_left": 0,
                    "queue_kind": None,
                    "queue_position": None,
                    "reservation": None,
                    "superfast": None,
                    "gst": None,
                    "convenience": None,
                }
                result.append(describe(display, count))
    return result


def search(owner, data):
    start, end = data["source_id"], data["destination_id"]
    day, code, quota = data["journey_date"], data["class_code"], data["quota"]
    with transaction() as cur:
        if (
            one(cur, "SELECT COUNT(*) n FROM stations WHERE station_id IN (%s,%s)", (start, end))["n"]
            != 2
        ):
            raise ValueError("Choose two different stations in the station list.")
        if code and not one(cur, "SELECT class_code FROM train_classes WHERE class_code=%s", (code,)):
            raise ValueError("Unknown travel class.")
        if quota and not one(cur, "SELECT quota FROM quota_inventory WHERE quota=%s", (quota,)):
            raise ValueError("Unknown quota.")
        cur.execute(
            OFFER
            + """
            WHERE t.source_station_id=%s AND t.destination_station_id=%s
            AND s.journey_date BETWEEN %s AND %s AND (%s='' OR q.quota=%s)
            ORDER BY s.journey_date,t.departure_time,s.train_id,c.class_code,q.quota""",
            (start, end, day - timedelta(days=3), day + timedelta(days=3), quota, quota),
        )
        results = add_class_options(cur, cur.fetchall(), data["travellers"])
        cur.execute(
            """INSERT INTO recent_searches
            (passenger_id,source_id,destination_id,journey_date,class_code,quota,travellers,searched_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(6))
            ON DUPLICATE KEY UPDATE searched_at=UTC_TIMESTAMP(6)""",
            (owner, start, end, day, code, quota, data["travellers"]),
        )
        return results


def intent(schedule_id):
    with transaction() as cur:
        result = rows(
            cur,
            """SELECT t.source_station_id source_id,t.destination_station_id destination_id,
             s.journey_date,c.class_code FROM train_schedules s JOIN trains t USING(train_id)
             JOIN train_classes c USING(class_id) WHERE s.schedule_id=%s
             AND TIMESTAMP(s.journey_date,t.departure_time)>%s AND s.status<>'Cancelled'""",
            (schedule_id, now()),
        )
        if not result:
            raise DatabaseError("That departure is no longer available. Choose another train.", 409)
        return result[0]


def get_offer(cur, schedule, quota, count):
    row = one(cur, OFFER + " WHERE s.schedule_id=%s AND COALESCE(q.quota,'')=%s", (schedule, quota))
    if not row or row["status"] == "Cancelled" or row["departure_at"] <= now():
        raise DatabaseError("This departure is closed. Choose a different train.", 409)
    if row["available"] < count:
        raise DatabaseError("There are no longer enough seats. Choose a different departure.", 409)
    return row


def inventory(cur, offer, lock=False):
    # A layout alone cannot identify seats occupied by legacy bookings.
    # Require the complete schedule manifest and reconcile it with sold capacity.
    sql = """
        SELECT i.inventory_id,i.berth_no,i.quota,sc.coach_code,b.grid_x,b.grid_y,b.kind,
        i.booking_id IS NOT NULL sold, i.blocked,
        (h.state='active' AND h.expires_at>UTC_TIMESTAMP(6)) held
        FROM schedule_coaches sc
        JOIN coach_layouts l ON l.layout_id=sc.layout_id
        JOIN berth_inventory i ON i.coach_id=sc.coach_id
        JOIN berths b ON b.layout_id=i.layout_id AND b.berth_no=i.berth_no
        LEFT JOIN seat_holds h ON h.token=i.hold_token
        WHERE sc.schedule_id=%s AND l.class_code=%s ORDER BY i.inventory_id"""
    seats = rows(cur, sql + (" FOR UPDATE" if lock else ""), (offer["schedule_id"], offer["class_code"]))
    configured = one(
        cur, "SELECT COUNT(*) n FROM schedule_coaches WHERE schedule_id=%s", (offer["schedule_id"],)
    )["n"]
    if not configured:
        return []
    if (
        len(seats) != offer["total_seats"]
        or sum(1 for b in seats if not b["sold"] and not b["blocked"]) != offer["capacity_left"]
    ):
        raise DatabaseError("The coach chart is incomplete. Please choose another service.", 409)
    for b in seats:
        b["state"] = (
            "Booked"
            if b.pop("sold")
            else (
                "Blocked"
                if b["blocked"] or b["quota"] != offer["quota"]
                else "Held" if b["held"] else "Available"
            )
        )
    return seats


def coaches(schedule, quota, count):
    with transaction() as cur:
        offer = get_offer(cur, schedule, quota, count)
        return dict(offer=describe(offer, count), berths=inventory(cur, offer))


def profile(cur, owner):
    return one(cur, "SELECT full_name,age,gender FROM passengers WHERE passenger_id=%s", (owner,))


def rules(cur):
    import hashlib

    items = rows(cur, "SELECT topic,summary,source_url,checked_on FROM booking_rules ORDER BY topic")
    if len(items) < 6:
        raise DatabaseError("Booking rules are unavailable. Please try again later.", 503)
    version = hashlib.sha256(json.dumps(items, sort_keys=True).encode()).hexdigest()
    return items, version


def validate_places(cur, offer, ids, people, lock=False):
    count = len(people)
    types = {
        "CC": {"Window", "Centre", "Aisle"},
        "1A": {"Lower", "Upper"},
        "2A": {"Lower", "Upper", "Side Lower", "Side Upper"},
    }
    allowed = types.get(offer["class_code"], {"Lower", "Middle", "Upper", "Side Lower", "Side Upper"})
    if any(p["preference"] != "No preference" and p["preference"] not in allowed for p in people):
        raise ValueError("Check the berth preference for this class.")
    seats = inventory(cur, offer, lock)
    available = {s["inventory_id"] for s in seats if s["state"] == "Available"}
    if (seats and len(ids) != count) or not set(ids) <= available:
        raise DatabaseError("One or more places are unavailable. Choose your berths again.", 409)


def review(data):
    with transaction() as cur:
        offer = get_offer(cur, data["schedule"], data["quota"], len(data["people"]))
        validate_places(cur, offer, data["ids"], data["people"])
        items, version = rules(cur)
        return dict(rules=items, version=version, offer=describe(offer, len(data["people"])))


# Serialize changes to a departure before locking its individual places.
# A committed hold, never an open transaction, spans the payment screen.
def lock_schedule(cur, schedule):
    row = one(
        cur,
        """SELECT s.available_seats,s.status,TIMESTAMP(s.journey_date,t.departure_time) departure_at
        FROM train_schedules s JOIN trains t USING(train_id) WHERE s.schedule_id=%s FOR UPDATE""",
        (schedule,),
    )
    if not row:
        raise DatabaseError("This departure is unavailable.", 404)
    return row


def release(cur, token, state):
    cur.execute("UPDATE berth_inventory SET hold_token=NULL WHERE hold_token=%s", (token,))
    cur.execute(
        "UPDATE seat_holds SET state=%s,details=JSON_OBJECT() WHERE token=%s AND state='active'",
        (state, token),
    )


def hold(owner, data, version, total):
    count = len(data["people"])
    schedule = data["schedule"]
    with transaction() as cur:
        lock_schedule(cur, schedule)
        cur.execute(
            """SELECT token FROM seat_holds WHERE schedule_id=%s AND state='active'
                       AND expires_at<=UTC_TIMESTAMP(6) FOR UPDATE""",
            (schedule,),
        )
        for stale in cur.fetchall():
            release(cur, stale["token"], "expired")
        if one(
            cur,
            """SELECT token FROM seat_holds WHERE schedule_id=%s AND passenger_id=%s
                    AND state='active' FOR UPDATE""",
            (schedule, owner),
        ):
            raise DatabaseError(
                "You already have a payment open for this departure. Finish it or wait for the hold to expire.",
                409,
            )
        offer = get_offer(cur, schedule, data["quota"], count)
        validate_places(cur, offer, data["ids"], data["people"], lock=True)
        fare = price(offer, count)
        upi = price(offer, count, "UPI")
        if fare["total"] != total or rules(cur)[1] != version:
            raise DatabaseError("The fare or rules changed. Review them again before paying.", 409)
        token = secrets.token_hex(16)
        cur.execute(
            """INSERT INTO seat_holds
            (token,passenger_id,schedule_id,quantity,quota,details,quote,rules_version,created_at,expires_at)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,UTC_TIMESTAMP(6),
              LEAST(UTC_TIMESTAMP(6)+INTERVAL 5 MINUTE,%s))""",
            (
                token,
                owner,
                schedule,
                count,
                data["quota"],
                json.dumps(data),
                json.dumps(dict(regular=fare, upi=upi)),
                version,
                offer["departure_at"] - timedelta(minutes=330),
            ),
        )
        for seat in sorted(data["ids"]):
            cur.execute(
                """UPDATE berth_inventory SET hold_token=%s WHERE inventory_id=%s
                AND hold_token IS NULL AND booking_id IS NULL AND blocked=0""",
                (token, seat),
            )
            if cur.rowcount != 1:
                raise DatabaseError("A berth was taken. Pick another one.", 409)
        remaining = one(
            cur,
            """SELECT TIMESTAMPDIFF(MICROSECOND,UTC_TIMESTAMP(6),expires_at) us
                                FROM seat_holds WHERE token=%s""",
            (token,),
        )
        return dict(token=token, remaining_ms=max(0, remaining["us"] // 1000), fare=fare, upi=upi)


def confirm(cur, h, owner, method):
    data = json.loads(h["details"])
    quotes = json.loads(h["quote"])
    fare = quotes.get("upi" if method == "UPI" else "regular", quotes)
    seats = h["quantity"]
    token = h["token"]
    schedule = h["schedule_id"]
    cur.execute(
        """SELECT inventory_id FROM berth_inventory WHERE hold_token=%s
                   AND booking_id IS NULL AND blocked=0 ORDER BY inventory_id FOR UPDATE""",
        (token,),
    )
    if [row["inventory_id"] for row in cur.fetchall()] != sorted(data["ids"]):
        raise DatabaseError("Your berth selection changed. Recheck availability.", 409)
    cur.execute(
        """UPDATE train_schedules SET available_seats=available_seats-%s
                   WHERE schedule_id=%s AND available_seats>=%s""",
        (seats, schedule, seats),
    )
    if cur.rowcount != 1:
        raise DatabaseError("Capacity changed during payment. No payment was taken.", 409)
    if h["quota"]:
        cur.execute(
            """UPDATE quota_inventory SET available=available-%s
            WHERE schedule_id=%s AND quota=%s AND available>=%s""",
            (seats, schedule, h["quota"], seats),
        )
        if cur.rowcount != 1:
            raise DatabaseError("Quota no longer available.", 409)
    pnr = "PNR" + secrets.token_hex(5)[:9].upper()
    cur.execute(
        """INSERT INTO bookings
        (pnr_number,passenger_id,schedule_id,seats_booked,total_fare,booking_status)
        VALUES (%s,%s,%s,%s,%s,'Confirmed')""",
        (pnr, owner, schedule, seats, Decimal(fare["total"])),
    )
    booking = cur.lastrowid
    for i, p in enumerate(data["people"], 1):
        cur.execute(
            """INSERT INTO booking_passengers
            (booking_id,person_no,full_name,age,gender,preference,id_type)
            VALUES (%s,%s,%s,%s,%s,%s,%s)""",
            (booking, i, p["full_name"], p["age"], p["gender"], p["preference"], p["id_type"]),
        )
        proof = p.get("identity")
        if proof:
            cur.execute(
                """INSERT INTO booking_identity(booking_id,person_no,suffix,encrypted_number)
                           VALUES (%s,%s,%s,%s)""",
                (booking, i, proof["suffix"], proof["encrypted"]),
            )
        if data["ids"]:
            seat = data["ids"][i - 1]
            cur.execute(
                "INSERT INTO booking_berths (booking_id,person_no,inventory_id) VALUES (%s,%s,%s)",
                (booking, i, seat),
            )
            cur.execute(
                """UPDATE berth_inventory SET booking_id=%s,hold_token=NULL
                           WHERE inventory_id=%s AND hold_token=%s""",
                (booking, seat, token),
            )
            if cur.rowcount != 1:
                raise DatabaseError("Reservation changed. Recheck your berths.", 409)
    cur.execute(
        """INSERT INTO payments (booking_id,amount,payment_mode,payment_status,transaction_ref)
                   VALUES (%s,%s,%s,'Success',%s)""",
        (booking, Decimal(fare["total"]), method, "SIM" + secrets.token_hex(10).upper()),
    )
    cur.execute(
        """UPDATE seat_holds SET state='paid',booking_id=%s,details=JSON_OBJECT()
                   WHERE token=%s AND state='active' AND expires_at>UTC_TIMESTAMP(6)""",
        (booking, token),
    )
    if cur.rowcount != 1:
        raise DatabaseError("Your reservation expired. Please retry.", 409)
    return dict(pnr=pnr)


def settle(owner, token, method=None, declined=False):
    with transaction() as cur:
        link = one(
            cur, "SELECT schedule_id FROM seat_holds WHERE token=%s AND passenger_id=%s", (token, owner)
        )
        if not link:
            raise DatabaseError("Unknown reservation.", 404)
        schedule = lock_schedule(cur, link["schedule_id"])
        h = one(
            cur,
            """SELECT *,expires_at<=UTC_TIMESTAMP(6) expired FROM seat_holds
                     WHERE token=%s AND passenger_id=%s FOR UPDATE""",
            (token, owner),
        )
        if h["state"] == "paid":
            return one(
                cur,
                "SELECT pnr_number pnr FROM bookings WHERE booking_id=%s AND passenger_id=%s",
                (h["booking_id"], owner),
            )
        if h["state"] != "active":
            return dict(failure="This hold has ended. Please retry.")
        if h["expired"] or schedule["departure_at"] <= now() or schedule["status"] == "Cancelled":
            release(cur, token, "expired")
            return dict(failure="The hold expired or this departure closed. No payment was taken.")
        if method is None:
            release(cur, token, "released")
            return dict(released=True)
        cur.execute(
            """INSERT INTO payment_attempts (token,method,succeeded,attempted_at)
                       VALUES (%s,%s,%s,UTC_TIMESTAMP())""",
            (token, method, not declined),
        )
        if declined:
            release(cur, token, "failed")
            return dict(failure="The simulated payment was declined. Your seats have been released.")
        return confirm(cur, h, owner, method)


def restore_places(cur, booking):
    cur.execute(
        "UPDATE berth_inventory SET booking_id=NULL WHERE booking_id=%s", (booking["booking_id"],)
    )
    cur.execute(
        """UPDATE quota_inventory q JOIN seat_holds h
        ON q.schedule_id=h.schedule_id AND q.quota=h.quota
        SET q.available=q.available+h.quantity WHERE h.booking_id=%s""",
        (booking["booking_id"],),
    )


PNR_DETAILS_SQL = """
    SELECT
        b.booking_id,
        b.pnr_number,
        b.seats_booked,
        b.total_fare,
        b.booking_status,
        b.booking_date,
        p.passenger_id,
        p.full_name       AS passenger_name,
        p.email           AS passenger_email,
        p.phone           AS passenger_phone,
        p.age             AS passenger_age,
        p.gender          AS passenger_gender,
        ts.schedule_id,
        ts.journey_date,
        ts.status         AS schedule_status,
        t.train_number,
        t.train_name,
        t.train_type,
        t.departure_time,
        t.arrival_time,
        COALESCE((SELECT MAX(st.day_offset) FROM train_stops st WHERE st.train_id=t.train_id
             AND st.station_id=t.destination_station_id),t.arrival_time<=t.departure_time) AS arrival_day,
        (TIME_TO_SEC(t.arrival_time)-TIME_TO_SEC(t.departure_time)) DIV 60 +
         1440*COALESCE((SELECT MAX(st.day_offset) FROM train_stops st WHERE st.train_id=t.train_id
             AND st.station_id=t.destination_station_id),t.arrival_time<=t.departure_time) AS duration,
        src.station_code  AS source_code,
        src.city          AS source_city,
        src.station_name  AS source_name,
        dst.station_code  AS destination_code,
        dst.city          AS destination_city,
        dst.station_name  AS destination_name,
        tc.class_code,
        tc.base_fare,
        pay.payment_mode,
        pay.payment_status,
        pay.transaction_ref,
        pay.paid_at
    FROM bookings b
    INNER JOIN passengers p       ON b.passenger_id = p.passenger_id
    INNER JOIN train_schedules ts ON b.schedule_id = ts.schedule_id
    INNER JOIN trains t           ON ts.train_id = t.train_id
    INNER JOIN train_classes tc   ON ts.class_id = tc.class_id
    INNER JOIN stations src       ON t.source_station_id = src.station_id
    INNER JOIN stations dst       ON t.destination_station_id = dst.station_id
    LEFT  JOIN payments pay       ON b.booking_id = pay.booking_id
"""


def journey_state(row, instant=None):
    """Timetable phase in IST, independent of the stored reservation and payment."""
    instant = instant or now()
    day = row["journey_date"]
    depart = datetime.fromisoformat(day + "T" + row["departure_time"])
    arrive = datetime.fromisoformat(day + "T" + row["arrival_time"]) + timedelta(
        days=int(row["arrival_day"])
    )
    status = row.get("schedule_status", row.get("status"))
    if status == "Cancelled":
        phase = "Cancelled"
    elif instant >= arrive:
        phase = "Completed"
    elif instant >= depart:
        phase = "Departed"
    else:
        phase = status
    row.update(
        journey_status=phase,
        departure_at=depart.isoformat() + "+05:30",
        arrival_at=arrive.isoformat() + "+05:30",
        closed=instant >= depart,
    )
    if "booking_status" in row:
        reservation = row["booking_status"]
        if reservation == "Cancelled":
            label = "Cancelled"
        elif status == "Cancelled":
            label = "Service cancelled"
        else:
            label = phase if row["closed"] else reservation
        row.update(ticket_status=label, can_cancel=reservation != "Cancelled" and instant < depart)
    return row


def ticket(owner, pnr):
    with transaction() as cur:
        result = rows(
            cur, PNR_DETAILS_SQL + " WHERE b.pnr_number=%s AND b.passenger_id=%s", (pnr, owner)
        )
        if not result:
            raise DatabaseError("No matching PNR in your bookings. Check the number and try again.", 404)
        t = result[0]
        t["people"] = rows(
            cur,
            """SELECT p.full_name,p.age,p.gender,p.preference,p.id_type,proof.suffix,
              i.berth_no,c.coach_code,b.kind FROM booking_passengers p
              LEFT JOIN booking_identity proof ON proof.booking_id=p.booking_id AND proof.person_no=p.person_no
              LEFT JOIN booking_berths bb ON p.booking_id=bb.booking_id AND p.person_no=bb.person_no
              LEFT JOIN berth_inventory i ON i.inventory_id=bb.inventory_id
              LEFT JOIN schedule_coaches c ON i.coach_id=c.coach_id
              LEFT JOIN berths b ON b.layout_id=i.layout_id AND b.berth_no=i.berth_no
              WHERE p.booking_id=%s ORDER BY p.person_no""",
            (t["booking_id"],),
        )
        paid = one(
            cur, "SELECT quote FROM seat_holds WHERE booking_id=%s AND state='paid'", (t["booking_id"],)
        )
        if paid:
            options = json.loads(paid["quote"])
            t["fare"] = options.get("upi" if t["payment_mode"] == "UPI" else "regular", options)
        return journey_state(t)
