"""Opt-in transaction tests. Run only on a disposable copy of the current timetable."""

import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
import pytest

import passenger_repository as repo
from db import DatabaseError

pytestmark = pytest.mark.skipif(
    os.getenv("RAIL_TEST_COPY") != "yes", reason="Requires isolated MySQL copy"
)


@pytest.fixture
def departure():
    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith(
            "test"
        ), "Refusing to write a non-test database"
        rec = repo.one(
            cur,
            """SELECT s.schedule_id,s.available_seats FROM train_schedules s JOIN trains t USING(train_id)
            WHERE TIMESTAMP(s.journey_date,t.departure_time)>%s AND s.status='Scheduled' AND s.available_seats>0
            AND NOT EXISTS (SELECT 1 FROM schedule_coaches c WHERE c.schedule_id=s.schedule_id)
            AND NOT EXISTS (SELECT 1 FROM quota_inventory q WHERE q.schedule_id=s.schedule_id)
            ORDER BY s.available_seats DESC LIMIT 1""",
            (repo.now(),),
        )
        if not rec:
            pytest.skip("No active seat-count service in this database copy")
        profiles = repo.rows(
            cur, "SELECT passenger_id,full_name,gender,age FROM passengers ORDER BY passenger_id LIMIT 2"
        )
        assert len(profiles) == 2
    owner, other = [p.pop("passenger_id") for p in profiles]
    data = dict(
        schedule=rec["schedule_id"],
        quota="",
        ids=[],
        people=[dict(**profiles[0], preference="No preference", id_type="Passport")],
    )
    result = repo.review(data)
    return (
        owner,
        other,
        data,
        result["version"],
        result["offer"]["fare"]["total"],
        rec["available_seats"],
    )


def test_hold_conflict_expiry_and_failure(departure):
    owner, other, data, version, total, before = departure
    start = Barrier(2)

    def reserve(_):
        start.wait()
        try:
            return repo.hold(owner, data, version, total)["token"]
        except DatabaseError as exc:
            assert exc.status_code == 409

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(filter(None, pool.map(reserve, range(2))))
    assert len(winners) == 1
    token = winners[0]
    with pytest.raises(DatabaseError, match="Unknown reservation"):
        repo.settle(other, token, "UPI")
    with repo.transaction() as cur:
        cur.execute(
            "UPDATE seat_holds SET expires_at=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE token=%s", (token,)
        )
    assert repo.review(data)["offer"]["available"] == before
    assert "failure" in repo.settle(owner, token, "UPI")
    token = repo.hold(owner, data, version, total)["token"]
    assert "failure" in repo.settle(owner, token, "Wallet", declined=True)
    assert repo.review(data)["offer"]["available"] == before


def test_idempotent_payment(departure):
    owner, _, data, version, total, before = departure
    token = repo.hold(owner, data, version, total)["token"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(lambda _: repo.settle(owner, token, "UPI"), range(2))
    assert a["pnr"] == b["pnr"]
    with repo.transaction() as cur:
        result = repo.one(
            cur,
            """SELECT COUNT(*) n FROM bookings b JOIN payments p USING(booking_id)
          JOIN booking_passengers bp USING(booking_id) WHERE b.pnr_number=%s AND b.passenger_id=%s""",
            (a["pnr"], owner),
        )
        assert result["n"] == 1
        assert (
            repo.one(
                cur,
                "SELECT available_seats n FROM train_schedules WHERE schedule_id=%s",
                (data["schedule"],),
            )["n"]
            == before - 1
        )


@pytest.fixture
def staff_client():
    from app import app

    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith("test")
        account = repo.one(
            cur, "SELECT account_id,auth_version FROM accounts WHERE role='admin' LIMIT 1"
        )
    if not account:
        pytest.skip("No admin account in the isolated copy")
    with app.test_client() as client:
        with client.session_transaction() as session:
            session.update(account_id=account["account_id"], version=account["auth_version"])
        yield client


def test_staff_schedule_holds_and_single_refund(staff_client, departure):
    owner, _, data, version, total, before = departure
    key = data["schedule"]
    path = f"/api/schedules/{key}"
    row = next(row for row in staff_client.get("/api/schedules").json if row["schedule_id"] == key)
    assert staff_client.post("/api/bookings", json={"schedule_id": key}).status_code == 403
    assert staff_client.post("/api/passenger/hold", json={}).status_code == 403
    assert staff_client.delete(f"/api/trains/{row['train_id']}").status_code == 409
    change = dict(available_seats=row["total_seats"] + 1, status="Scheduled")
    assert staff_client.put(path, json=change).status_code == 409
    token = repo.hold(owner, data, version, total)["token"]
    cancel = dict(available_seats=before, status="Cancelled")
    assert staff_client.put(path, json=cancel).status_code == 409
    assert staff_client.put(path, json=dict(available_seats=0, status="Delayed")).status_code == 409
    pnr = repo.settle(owner, token, "UPI")["pnr"]
    assert staff_client.put(path, json=cancel).status_code == 409
    stale = dict(status="Delayed", available_seats=before, previous_seats=before)
    assert staff_client.put(path, json=stale).status_code == 409
    assert staff_client.delete(path).status_code == 409
    ticket = staff_client.get("/api/bookings/pnr/" + pnr).json
    assert ticket["ticket_status"] == "Confirmed" and ticket["can_cancel"]
    assert ticket["travellers"] == [
        dict(full_name=data["people"][0]["full_name"], coach_code=None, berth_no=None)
    ]
    refund = staff_client.post("/api/bookings/cancel/" + pnr, json={})
    assert refund.status_code == 200 and refund.json["payment_status"] == "Refunded"
    assert refund.json["ticket_status"] == "Cancelled" and not refund.json["can_cancel"]
    assert staff_client.post("/api/bookings/cancel/" + pnr, json={}).status_code == 409
    assert repo.review(data)["offer"]["available"] == before


def test_departure_closes_edits_and_both_ticket_views(staff_client, departure, monkeypatch):
    import app as railway

    owner, _, data, version, total, before = departure
    token = repo.hold(owner, data, version, total)["token"]
    pnr = repo.settle(owner, token, "UPI")["pnr"]
    with repo.transaction() as cur:
        at = repo.lock_schedule(cur, data["schedule"])["departure_at"]
    path = "/api/schedules/" + str(data["schedule"])
    with monkeypatch.context() as clock:
        clock.setattr(railway, "now", lambda: at)
        clock.setattr(repo, "now", lambda: at)
        passenger_ticket = repo.ticket(owner, pnr)
        admin_ticket = staff_client.get("/api/bookings/pnr/" + pnr).json
        for ticket in (passenger_ticket, admin_ticket):
            assert ticket["ticket_status"] == "Departed" and not ticket["can_cancel"]
        assert staff_client.delete(path).status_code == 409
        change = dict(available_seats=before, status="Delayed")
        assert staff_client.put(path, json=change).status_code == 409
        assert staff_client.post("/api/bookings/cancel/" + pnr, json={}).status_code == 409
        assert repo.ticket(owner, pnr)["payment_status"] == "Success"
    # The simulated clock was scoped to the checks above. Release the test seat.
    assert staff_client.post("/api/bookings/cancel/" + pnr, json={}).status_code == 200


def test_notice_visibility_and_immediate_withdrawal(staff_client, departure, monkeypatch):
    import app as railway
    import secrets

    owner = departure[0]
    instant = repo.now().replace(microsecond=950000)
    monkeypatch.setattr(railway, "now", lambda: instant)
    monkeypatch.setattr(repo, "now", lambda: instant)
    url = "/api/admin/notices"
    message = "Platform change " + secrets.token_hex(5)
    assert (
        staff_client.post(url, json=dict(message=message, expires_at="2001-02-01T00:00")).status_code
        == 400
    )
    created = staff_client.post(url, json=dict(message=message))
    assert created.status_code == 201
    assert {"message": message} in repo.home(owner)["notices"]
    withdraw = f"{url}/{created.json['announcement_id']}/withdraw"
    assert staff_client.post(withdraw, json={}).status_code == 200
    assert {"message": message} not in repo.home(owner)["notices"]
    assert staff_client.post(withdraw, json={}).status_code == 409


def test_ticket_routes_are_private():
    from app import app

    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith("test")
        acct = repo.one(
            cur,
            "SELECT account_id,auth_version,passenger_id FROM accounts WHERE role='passenger' LIMIT 1",
        )
        if not acct:
            pytest.skip("No existing passenger account")
        other = repo.one(
            cur,
            "SELECT pnr_number FROM bookings WHERE passenger_id<>%s LIMIT 1",
            (acct["passenger_id"],),
        )
        if not other:
            pytest.skip("No second passenger's booking")
    pnr = other["pnr_number"]
    with app.test_client() as client:
        with client.session_transaction() as session:
            session.update(account_id=acct["account_id"], version=acct["auth_version"])
        for path in (
            "/api/passenger/ticket/" + pnr,
            "/api/passenger/ticket/" + pnr + ".pdf",
            "/api/bookings/pnr/" + pnr,
        ):
            assert client.get(path).status_code == 404
        assert client.post("/api/bookings/cancel/" + pnr, json={}).status_code == 404


def test_race_for_verified_berth():
    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith("test")
        place = repo.one(
            cur,
            """SELECT s.schedule_id,i.inventory_id,i.quota FROM berth_inventory i
            JOIN schedule_coaches c USING(coach_id) JOIN train_schedules s USING(schedule_id)
            JOIN trains t USING(train_id) WHERE TIMESTAMP(s.journey_date,t.departure_time)>%s
            AND s.status='Scheduled' AND i.booking_id IS NULL AND i.blocked=0 AND i.hold_token IS NULL
            AND s.available_seats>0 LIMIT 1""",
            (repo.now(),),
        )
        if not place:
            pytest.skip("No verified coach inventory in this database")
        owners = repo.rows(cur, "SELECT passenger_id,full_name,age,gender FROM passengers LIMIT 2")
    start = Barrier(2)

    def reserve(p):
        owner = p.pop("passenger_id")
        data = dict(
            schedule=place["schedule_id"],
            quota=place["quota"],
            ids=[place["inventory_id"]],
            people=[dict(**p, preference="No preference", id_type="Passport")],
        )
        quote = repo.review(data)
        start.wait(timeout=5)
        try:
            return (
                owner,
                repo.hold(owner, data, quote["version"], quote["offer"]["fare"]["total"])["token"],
            )
        except DatabaseError as exc:
            assert exc.status_code == 409

    with ThreadPoolExecutor(max_workers=2) as pool:
        winners = list(filter(None, pool.map(reserve, owners)))
    assert len(winners) == 1
    assert repo.settle(*winners[0])["released"]


def test_signup_requires_one_time_email_grant(monkeypatch):
    """Capture locally. No message is sent and no account is created before verification."""
    from app import app
    import auth
    import re
    import secrets

    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith("test")
    monkeypatch.setenv("SMTP_HOST", "mail.example.invalid")
    monkeypatch.setenv("SMTP_FROM", "checks@example.invalid")
    sent = []
    monkeypatch.setattr(auth, "send_message", lambda msg: sent.append(msg.get_content()))
    addr = "check-" + secrets.token_hex(6) + "@example.invalid"
    data = dict(role="passenger", email=addr)
    details = dict(
        **data,
        age="25",
        gender="Other",
        phone=str(10**10 + secrets.randbelow(10**10)),
        password=secrets.token_hex(10),
        full_name="Verification Test",
    )
    send = "/api/auth/send-code"
    verify = "/api/auth/verify-code"
    signup = "/api/auth/signup"
    with app.test_client() as client:
        res = client.post(send, json=data)
        assert res.status_code == 200
        code = re.search(r"\b[0-9]{6}\b", sent[0]).group()
        assert code not in res.text and client.post(send, json=data).status_code == 429
        assert (
            client.post(
                verify, json=dict(**data, otp=str((int(code) + 1) % 1000000).zfill(6))
            ).status_code
            == 400
        )
        assert client.post(verify, json=dict(**data, otp=code)).status_code == 200
        assert client.post(verify, json=dict(**data, otp=code)).status_code == 409
        assert (
            client.post(signup, json={**details, "email": "changed@example.invalid"}).status_code == 403
        )
        with repo.transaction() as cur:
            assert not repo.one(cur, "SELECT passenger_id FROM passengers WHERE email=%s", (addr,))
        assert client.post(signup, json=details).status_code == 201
        with repo.transaction() as cur:
            assert repo.one(
                cur,
                "SELECT account_id FROM accounts JOIN passengers USING(passenger_id) WHERE email=%s",
                (addr,),
            )


def test_expired_signup_code(monkeypatch):
    from app import app
    import auth
    import re
    import secrets

    monkeypatch.setenv("SMTP_HOST", "mail.example.invalid")
    monkeypatch.setenv("SMTP_FROM", "checks@example.invalid")
    messages = []
    monkeypatch.setattr(auth, "send_message", lambda msg: messages.append(msg.get_content()))
    address = "expired-" + secrets.token_hex(6) + "@example.invalid"
    data = dict(email=address, role="passenger")
    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith("test")
    with app.test_client() as client:
        assert client.post("/api/auth/send-code", json=data).status_code == 200
        code = re.search(r"\b[0-9]{6}\b", messages[0]).group()
        with repo.transaction() as cur:
            cur.execute(
                "UPDATE signup_codes SET expires_at=UTC_TIMESTAMP()-INTERVAL 1 SECOND WHERE email_key=%s",
                (auth.digest("address", address),),
            )
        assert client.post("/api/auth/verify-code", json=dict(**data, otp=code)).status_code == 409


def test_passenger_signup_finishes_on_otp(monkeypatch):
    """The passenger never needs a staff session. Two simultaneous submits yield one account."""
    from app import app
    import auth
    import re
    import secrets
    from werkzeug.security import check_password_hash

    with repo.transaction() as cur:
        assert repo.one(cur, "SELECT DATABASE() db")["db"].endswith("test")
    monkeypatch.setenv("SMTP_HOST", "mail.example.invalid")
    monkeypatch.setenv("SMTP_FROM", "checks@example.invalid")
    outbox = []
    monkeypatch.setattr(auth, "send_message", lambda msg: outbox.append(msg))
    profile = dict(
        email=secrets.token_hex(10) + "@example.invalid",
        role="passenger",
        age="31",
        gender="Other",
        phone=str(10**10 + secrets.randbelow(10**10)),
        password=secrets.token_hex(12),
        full_name="Registration Check",
    )
    send = "/api/auth/send-code"
    signup = "/api/auth/signup"
    client = app.test_client()
    assert client.post(send, json={**profile, "password": "short"}).status_code == 400
    assert not outbox
    response = client.post(send, json=profile)
    assert response.status_code == 200
    assert outbox[0]["To"] == profile["email"]
    code = re.search(r"\b[0-9]{6}\b", outbox[0].get_content()).group()
    assert code not in response.text and profile["password"] not in outbox[0].get_content()
    retry = client.post(send, json=profile)
    assert retry.status_code == 429 and retry.json["code_pending"]
    assert len(outbox) == 1
    assert client.post(signup, json=profile).status_code == 403
    assert client.post(signup, json={**profile, "otp": code, "role": "admin"}).status_code == 403
    assert (
        client.post(
            signup, json={**profile, "otp": code, "email": "changed@example.invalid"}
        ).status_code
        == 409
    )
    wrong = str((int(code) + 1) % 1000000).zfill(6)
    invalid = client.post(signup, json={**profile, "otp": wrong})
    assert invalid.status_code == 400 and invalid.json["field"] == "otp"
    with repo.transaction() as cur:
        assert not repo.one(
            cur, "SELECT passenger_id FROM passengers WHERE email=%s", (profile["email"],)
        )

    barrier = Barrier(2)

    def submit(_):
        browser = app.test_client()
        barrier.wait()
        result = browser.post(signup, json={**profile, "otp": code})
        if result.status_code == 201:
            assert result.json["redirect"] == "/portal"
            assert browser.get("/portal").status_code == 200
            assert browser.get("/api/admin/email").status_code == 403
        else:
            assert browser.get("/portal").status_code == 302
        return result.status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit, range(2))) == [201, 409]
    with repo.transaction() as cur:
        rows = repo.rows(
            cur,
            """SELECT role, password_hash FROM accounts
                         JOIN passengers USING(passenger_id) WHERE email=%s""",
            (profile["email"],),
        )
        assert len(rows) == 1 and rows[0]["role"] == "passenger"
        assert check_password_hash(rows[0]["password_hash"], profile["password"])
    assert client.post("/api/auth/login", json=profile).status_code == 200
