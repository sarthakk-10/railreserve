"""Access boundaries for the two counters and the existing reservation API."""
from contextlib import contextmanager
from datetime import datetime

import pytest
from werkzeug.security import generate_password_hash

import app as railway
import auth


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setitem(railway.app.config, "TESTING", True)
    return railway.app.test_client()


@pytest.fixture
def passenger(client, monkeypatch):
    account = dict(account_id=45, role="passenger", passenger_id=12, full_name="Taylor", auth_version=2)
    monkeypatch.setattr(auth, "read_account", lambda account_id: account)
    with client.session_transaction() as session:
        session.update(account_id=45, version=2, logout_token="test-token")
    return client


def test_direct_login_and_anonymous_access(client):
    html = client.get("/login").text
    assert 'id="passenger-form"' in html and 'id="admin-form"' in html
    assert html.count('data-switch="signup"') == 1
    assert client.get("/portal").location == "/login"
    for path in ("bookings", "stations", "passengers", "reports/queries", "admin/notices"):
        assert client.get("/api/" + path).status_code == 401
    assert client.post("/api/bookings", json={}).status_code == 401


def test_guest_trip_planning(client, monkeypatch):
    calls = []

    def query(sql, params=()):
        calls.append((sql, params))
        assert sql.strip().startswith("SELECT")
        assert all(table not in sql.lower() for table in
                   ("accounts", "bookings", "passengers", "payments"))
        return []

    monkeypatch.setattr(railway, "run_query", query)
    page = client.get("/").text
    assert 'data-passenger="/login?counter=passenger"' in page
    assert 'id="find"' in page and 'id="check-pnr"' in page
    response = client.get("/api/timetable")
    assert response.status_code == 200
    timetable = response.json
    assert timetable["stations"] == timetable["routes"] == timetable["departures"] == []
    now = datetime.fromisoformat(timetable["updated"])
    assert now.tzinfo == railway.IST
    assert timetable["today"] == now.date().isoformat()
    sql, params = next(call for call in calls if "FROM train_schedules" in call[0])
    assert "t.departure_time > %s" in sql
    assert params == (now.date(), now.date(), now.strftime("%H:%M:%S"))
    assert client.post("/api/timetable", json={}).status_code == 405
    assert client.get("/api/schedules").status_code == 401


def test_timetable_outage_hides_database_details(client, monkeypatch):
    def offline(*args):
        raise railway.DatabaseError("internal connection details")

    monkeypatch.setattr(railway, "run_query", offline)
    response = client.get("/api/timetable")
    assert response.status_code == 503
    assert response.json == {"error": "Timetable unavailable. Try again shortly."}


def test_signed_in_planning_links_to_portal(passenger):
    page = passenger.get("/").text
    assert 'data-passenger="/portal"' in page
    assert 'href="/portal#bookings"' in page


def test_no_public_admin_signup_or_role_switch(client):
    assert client.post("/api/auth/signup", json={"role": "admin"}).status_code == 403
    assert client.post("/api/auth/login", json={"role": "driver"}).status_code == 400
    assert client.post("/api/auth/login", data={"role": "admin"}).status_code == 415
    assert client.post("/api/auth/login", json={}, headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403


def test_signup_validation(client):
    data = dict(role="passenger", full_name="Taylor", email="t@example.test",
                phone="1234567890", age="22", gender="Other", password="test-password")
    for name, value in (("full_name", ""), ("phone", "none"), ("password", "short"),
                        ("age", "121"), ("gender", ""), ("email", "wrong")):
        response = client.post("/api/auth/signup", json={**data, name: value})
        assert response.status_code == 400
        assert response.json["field"] == name


def test_passenger_portal_and_admin_api_boundaries(passenger):
    page = passenger.get("/portal")
    assert "My bookings" in page.text
    assert "view-manage" not in page.text and "view-sqllab" not in page.text
    assert "view-diagram" not in page.text
    assert passenger.get("/api/admin/er-diagram").status_code == 403
    assert "book-passenger-id" not in page.text
    for path in ("passengers", "stats", "reports/queries", "reports/queries/route_join", "admin/notices"):
        assert passenger.get("/api/" + path).status_code == 403
    for path in ("stations", "trains", "train-classes", "schedules", "passengers",
                 "admin/notices", "admin/notices/1/withdraw"):
        assert passenger.post("/api/" + path, json={"role": "admin"}).status_code == 403
    assert passenger.delete("/api/stations/1").status_code == 403


def test_ownership_is_in_the_query(passenger, monkeypatch):
    queries = []

    def query(sql, params, fetch="all"):
        queries.append((sql, params))
        return [] if fetch == "all" else None

    monkeypatch.setattr(railway, "run_query", query)
    assert passenger.get("/api/bookings?passenger_id=15&status=Confirmed").json == []
    assert queries[-1][1] == (12, "Confirmed")
    assert passenger.get("/api/bookings/pnr/OTHER").status_code == 404
    assert queries[-1][1] == ("OTHER", 12)
    assert all("b.passenger_id = %s" in sql for sql, params in queries)
    data = dict(schedule_id=1, seats_booked=1, payment_mode="UPI")
    for other in (dict(passenger_id=15), dict(new_passenger={"email": "other@example.test"})):
        assert passenger.post("/api/bookings", json={**data, **other}).status_code == 403


def test_logout_and_invalid_sessions(passenger):
    assert passenger.post("/logout", data={"token": "invalid"}).status_code == 403
    assert passenger.post("/logout", data={"token": "test-token"}).status_code == 303
    assert passenger.get("/api/bookings").status_code == 401
    with passenger.session_transaction() as session:
        session.update(account_id=45, version=1)
    assert passenger.get("/portal").location == "/login"


def test_login_checks_role_and_password(client, monkeypatch):
    stored = generate_password_hash("test-password")

    class Cursor:
        def execute(self, sql, params):
            assert "a.role = %s" in sql
            self.role, self.email = params

        def fetchone(self):
            if self.role == "passenger":
                return dict(account_id=6, auth_version=4, password_hash=stored)

    @contextmanager
    def transaction():
        yield Cursor()

    monkeypatch.setattr(auth, "transaction", transaction)
    payload = dict(role="passenger", email="user@example.test", password="test-password")
    for wrong in (dict(role="admin"), dict(password="wrong")):
        assert client.post("/api/auth/login", json={**payload, **wrong}).status_code == 401
    assert client.post("/api/auth/login", json=payload).json["redirect"] == "/portal"
    with client.session_transaction() as session:
        assert (session["account_id"], session["version"]) == (6, 4)


def test_recovery_failures(client, monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    delivery = client.post("/api/auth/forgot", json={"email": "u@example.test", "role": "admin"})
    assert delivery.status_code == 503 and "try again" in delivery.json["error"]
    signup = client.post("/api/auth/send-code", json={"email": "u@example.test", "role": "passenger"})
    assert signup.status_code == 503 and "admin" not in signup.json["error"]
    invalid = client.post("/api/auth/reset", json={"token": "not-valid", "password": "test-password"})
    assert invalid.status_code == 400


def test_reset_links_use_the_stored_address_and_work_only_once(client, monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "mail.example.test")
    monkeypatch.setenv("SMTP_FROM", "help@example.test")
    sent = []
    monkeypatch.setattr(auth, "send_reset", lambda email, link: sent.append((email, link)))

    class Cursor:
        version = 3
        rowcount = 0

        def execute(self, sql, params):
            if "UPDATE accounts" in sql:
                assert "AND auth_version = %s" in sql
                assert params[0] != "new-password"
                self.rowcount = int(params[1:] == (11, self.version))
                self.version += self.rowcount

        def fetchone(self):
            return dict(account_id=11, auth_version=self.version, email="user@example.test")

    cursor = Cursor()

    @contextmanager
    def transaction():
        yield cursor

    monkeypatch.setattr(auth, "transaction", transaction)
    data = dict(role="passenger", email="User@example.test")
    assert client.post("/api/auth/forgot", json=data).status_code == 200
    email, link = sent.pop()
    assert email == "user@example.test"
    payload = dict(password="new-password", token=link.split("#reset=")[1])
    assert client.post("/api/auth/reset", json=payload).status_code == 200
    assert client.post("/api/auth/reset", json=payload).status_code == 400


def test_passenger_checkout_boundaries(passenger):
    # Booking cannot bypass the hold or acknowledge the rules with a string.
    assert passenger.post("/api/bookings",json={"schedule_id":1,"payment_mode":"UPI","seats_booked":1}).status_code==409
    assert passenger.post("/api/passenger/hold",json={"accepted":"true"}).status_code==400
    assert passenger.post("/api/passenger/payment",json={"method":"Cash","token":"invalid","declined":False}).status_code==400
    assert passenger.post("/api/passenger/search",json={"journey_date":"invalid"}).status_code==400
    assert passenger.post("/api/passenger/review",json={"people":[]}).status_code==400
    assert passenger.post("/api/passenger/review",json={"people":[{}],"ids":[1,1]}).status_code==400


def test_anonymous_passenger_routes(client):
    assert client.get("/api/admin/er-diagram").status_code == 401
    for route in ("home", "intent/1", "ticket/PNR1", "ticket/PNR1.pdf"):
        assert client.get("/api/passenger/" + route).status_code == 401
    for route in ("search","coaches","review","hold","payment","release"):
        assert client.post("/api/passenger/" + route,json={}).status_code == 401


def test_local_sender_setup_hides_credentials_and_requires_delivery(monkeypatch):
    import delivery
    from cryptography.fernet import Fernet
    from unittest.mock import MagicMock
    import smtplib

    key = Fernet.generate_key()
    monkeypatch.setenv("SMTP_HOST", delivery.GMAIL)
    monkeypatch.setenv("SMTP_FROM", "")
    monkeypatch.setenv("MAIL_ENCRYPTION_KEY", key.decode())
    cursor = MagicMock()
    cursor.fetchone.return_value = None

    @contextmanager
    def connection():
        yield cursor

    monkeypatch.setattr(delivery, "mailbox_db", connection)
    send = MagicMock(side_effect=smtplib.SMTPAuthenticationError(535, b"Authentication failure"))
    monkeypatch.setattr(delivery, "send_message", send)
    runner = railway.app.test_cli_runner()
    prompt = "sender@example.invalid\nxxxx yyyy zzzz aaaa\n"
    rejected = runner.invoke(args=["connect-gmail"], input=prompt)
    assert rejected.exit_code != 0 and "xxxx" not in rejected.output
    assert all("INSERT" not in call.args[0] for call in cursor.execute.call_args_list)
    send.side_effect = None
    ok = runner.invoke(args=["connect-gmail"], input=prompt)
    assert ok.exit_code == 0 and "xxxx" not in ok.output
    message, settings = send.call_args.args
    assert message["To"] == settings["address"] == "sender@example.invalid"
    stored = cursor.execute.call_args.args[1][1]
    assert Fernet(key).decrypt(stored) == b"xxxxyyyyzzzzaaaa"
