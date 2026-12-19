# RailReserve | Railway Reservation Management System

RailReserve supports train search, passenger reservations, ticket downloads and railway operations. It uses Flask, MySQL, HTML, CSS and JavaScript.

---

## Project Structure

```text
railreserve/
├── app.py                   # Flask REST API & web server (explicit parameterized MySQL queries)
├── auth.py                  # Account access, password recovery and internal admin commands
├── db.py                    # MySQL connection helper & friendly error translator
├── delivery.py              # TLS mail and encrypted Gmail sender configuration
├── identity.py              # Identity reference validation and protection
├── fares.py                 # Shared class and payment pricing
├── passenger.py             # Passenger API, validation and in-place upgrade command
├── passenger_repository.py  # Search, seat locks, payments and private tickets
├── ticket_pdf.py            # In-memory PDF rendering
├── init_db.py               # One-command database + seed data initializer
├── requirements.txt         # Python dependencies
├── .env.example             # Sample MySQL connection settings
├── sql/
│   ├── 01_schema.sql        # 3NF 7-table schema, PK/FK/UNIQUE/CHECK constraints & indexes
│   ├── 02_seed_data.sql     # Sample stations, trains, classes, upcoming schedules & bookings
│   ├── 03_queries.sql       # Analytical & reporting SQL queries (JOINs, GROUP BY, subqueries, EXPLAIN, transactions)
│   ├── 04_auth.sql          # Account table for new and existing databases
│   ├── 05_passenger_portal.sql # Inventory, passenger details and payment holds
│   ├── 06_booking_rules.sql # Sourced travel guidance
│   └── 07_verification.sql  # Email verification and protected document references
├── templates/
│   ├── landing.html         # Station, trip planner and departure board
│   ├── login.html           # Passenger and administrator ticket counters
│   ├── partials/            # Shared hall, train, station artwork and page sections
│   ├── passenger.html       # Passenger search, checkout and tickets
│   └── index.html           # Admin dashboard, bookings, records and reports
├── static/
│   ├── assets/              # Local fonts, photos, artwork and credits
│   ├── css/
│   └── js/
├── docs/
│   ├── PROJECT_REPORT.md    # Architecture and data model
│   ├── ER_DIAGRAM.md        # Mermaid ER diagram + entity/cardinality specification
│   └── er_diagram.html      # Printable standalone ER diagram (open in browser -> Print/PDF)
└── tests/
    ├── test_auth.py
    └── test_app.py          # Automated Flask API & SQL static validation tests
```

---

## Quick Setup Guide (On Any Laptop with MySQL / XAMPP)

### Step 1: Start MySQL
- **If using XAMPP (Windows/Mac):** Open XAMPP Control Panel and click **Start** on **MySQL** (default user: `root`, empty password).
- **If using MySQL Server / Workbench:** Ensure the MySQL service is running and note your `root` password.

### Step 2: Configure Environment
Copy `.env.example` to `.env` and edit `DB_PASSWORD` if your MySQL `root` user has a password:

```bash
cp .env.example .env
```
*(On Windows PowerShell: `copy .env.example .env`)*

Generate a private session key with `python -c "import secrets; print(secrets.token_hex(32))"` and put the result in `SECRET_KEY` in the untracked `.env` file. Set `PUBLIC_URL` to the actual app address for recovery links. Without a persistent key, restarting the server invalidates sessions and reset links.

### Step 3: Install Python Packages
```bash
pip install -r requirements.txt
```

### Step 4: Prepare the database

**Existing database** — Run both commands with a database account allowed to create and alter tables. They preserve accounts and bookings.

```bash
python -m flask --app app init-auth
python -m flask --app app init-portal
```

**New database only** — The full initializer **deletes and recreates the railway database**, including accounts. Use it only when starting from scratch.

```bash
python init_db.py
```

For a manual installation on an empty database, run `sql/01_schema.sql`, `sql/02_seed_data.sql`, `sql/04_auth.sql`, `sql/05_passenger_portal.sql`, `sql/06_booking_rules.sql` and `sql/07_verification.sql` in that order.

### Step 5: Start the Web Application
```bash
python app.py
```
Open **`http://127.0.0.1:5000`** in your browser.

---

## Planning a journey

Search by city, station name or code, or choose a departure from the board. The public `GET /api/timetable` endpoint reads the project's stations, routes, fares and upcoming schedules. The board uses Indian Standard Time and the schedule status saved in MySQL. Select **Refresh** to fetch updates. The route map also includes routes without a scheduled departure.

**Book now** carries the chosen departure and seat count through passenger login or registration. The portal checks availability again and asks for confirmation. The server checks the departure time and remaining seats while holding the schedule lock. PNR details and bookings require authentication.

The sample schedules cover the first two days after database initialization. When they run out, the board shows route times for reference and marks the route as having no service. An administrator can add future departures under **Network → Schedules**. Reinitializing the database erases existing accounts and bookings.

On the landing page, **Login** starts the train and plays synthesized sound when the browser allows audio. Use **Skip** or Escape to go straight to the counters. Reduced motion uses a short, silent fade. Opening `/login` directly bypasses the departure.

## Using the ticket office

Open `/` for the station, `/login` for both counters, or `/login?counter=passenger` for passenger sign-in. The local Mac launcher uses port 5001. Set `CONTACT_URL` to a help address (including `mailto:`) or support page. It defaults to the project's issue tracker.

- Open **Passenger → Sign up** or go directly to `/login?counter=passenger&mode=signup`. Fill in your details and choose **Send OTP**. Enter the six-digit code and choose **Verify & sign in**. RailReserve consumes the code and creates both the passenger profile and account in one transaction, then signs you in automatically. No staff approval is involved.
- Codes expire after 10 minutes. Each code allows five attempts, with 60 seconds between sends. Existing logins work without email delivery. Existing sample passenger records have no credentials. A matching email or phone blocks registration to protect earlier bookings.
- The passenger portal at `/portal` supports booking up to six seats, reprinting e-tickets, checking PNRs and cancelling the signed-in passenger's bookings. Payments are simulated.
- Administrators can access management, reports and all bookings. Create an administrator locally using the command below. Use a private password when prompted. No demo administrator is installed.

```bash
python -m flask --app app create-admin admin@example.com
```

### Admin operations

- **Overview** shows upcoming trains, delays, active tickets, payment holds and successful simulated payments. Select a total to inspect the relevant departures or bookings. Each row covers one travel class. When there are no upcoming trains, **Repeat** starts a new schedule using the previous train and class.
- **Bookings** supports PNR lookup, journey and payment filters, and printable reservation details. Only passengers can create tickets through checkout. Both roles can cancel eligible tickets before the scheduled departure. Passengers can only access their own reservations.
- **Departed** and **Completed** follow the scheduled departure and arrival in IST, including overnight journeys. A delay flag alone does not change the scheduled cutoff. The original booking and payment records are retained. Past departures are read-only.
- **Network** manages stations, trains, classes, schedules and passenger records. Departures with active tickets or payment holds cannot be cancelled. Route and clock changes are locked for trains with saved departures.
- **Notices** publishes updates to the passenger home page. Each can have an expiry in IST or be withdrawn manually. The three newest active notices are shown.
- **Reports** includes upcoming departures, revenue, occupancy, repeat passengers and stations without departures. Occupancy uses confirmed seats. Revenue uses successful simulated payments and excludes refunds.

### ER diagram

In the admin sidebar, choose **ER Diagram** below **Reports**. Select a diagram to explore a group of tables. Click a table or press Enter on it to highlight related tables. Expand **Relationships and key columns** to inspect composite keys. **Print / Save PDF** prints the selected diagram.

The admin view reads column and key definitions from the connected MySQL database. It displays no row values. **Refresh** reloads the definitions after a migration.

### One-time sender setup for the site owner

Keep `SMTP_HOST=smtp.gmail.com`, `SMTP_PORT=465` and leave `SMTP_FROM`, `SMTP_USER` and `SMTP_PASSWORD` blank to use the administrator connection form. Generate a separate encryption key for `MAIL_ENCRYPTION_KEY` in your private `.env`. Restart the server after changing environment variables.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

On the sending Google account, turn on [2-Step Verification](https://myaccount.google.com/signinoptions/two-step-verification) and create a [Google app password](https://myaccount.google.com/apppasswords) named RailReserve. With MySQL running, double-click **Connect Gmail.command** in Finder on a Mac using the project's `.venv`. On any platform you can also run the following from the project folder with the virtual environment activated.

```bash
python -m flask --app app connect-gmail
```

Enter the sender address and paste the app password at the hidden prompt. The setup runs locally without a RailReserve account. Google must accept a test message to the sender before RailReserve saves the encrypted credential. All passengers can then receive signup codes and recovery links automatically. Keep `PUBLIC_URL` set to the address your users can reach. Keep secrets out of terminal command history and Git.

An existing administrator can also manage the sender in **Overview → Email settings** from localhost or an HTTPS deployment.

To disconnect, open the same panel, select **Disconnect** and revoke the app password in Google. If your account doesn't support app passwords, consult [Google's account requirements](https://support.google.com/accounts/answer/185833).

### Other mail providers

For signup codes and recovery links, configure `SMTP_HOST`, `SMTP_PORT`, `SMTP_FROM` and any required `SMTP_USER` and `SMTP_PASSWORD` for your outgoing mail server. Port 465 uses TLS on connection. Other ports use STARTTLS. Codes expire after ten minutes. Links expire after 15 minutes. A successful reset invalidates previous links and sessions. For an offline demo, an administrator can verify the user's identity and generate a private link locally with the same `SECRET_KEY` and `PUBLIC_URL` as the running app.

```bash
python -m flask --app app reset-link passenger user@example.com
```

Use `admin` in place of `passenger` for staff recovery. For HTTPS deployments set `COOKIE_SECURE=1` and disable debugging. Use a production server and add request throttling before serving public traffic.

Photo credits and licenses are in [static/assets/credits.txt](static/assets/credits.txt). Font licenses are alongside the local font files.

## Passenger documents

Set `ID_ENCRYPTION_KEY` in your private environment before taking bookings with a passport, voter ID, PAN or driving licence. Generate this once after installing dependencies.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Save the generated value privately and share it only with trusted application instances. Keep the key out of version control and database backups. Existing encrypted records depend on that key. Only the last four digits of Aadhaar are collected. For other document types the server encrypts the number before writing a hold or booking. Tickets show only a masked reference. Use test credentials and test identity references for simulated reservations.

## Simulated fare policy

`fares.py` applies [reservation and supplementary charges](https://ncr.indianrailways.gov.in/ministry/our-department/preview/217) per passenger. RailReserve treats Superfast, Rajdhani and Shatabdi services as eligible for the supplement. It applies [5% GST on AC rail travel](https://www.pib.gov.in/PressReleasePage.aspx?PRID=1494265) to the base plus rail charges. The [convenience fee](https://sansad.in/getFile/loksabhaquestions/annex/1711/AU1059.pdf) is applied once per order, with 18% GST included in the displayed fee. The regular fee is used for cards, net banking, wallets and pay later. UPI has a reduced fee. Prices are simulated and rounded to paise. This model omits catering, dynamic pricing and concessions. Existing ticket totals stay unchanged.

Journey duration uses the recorded destination day when present. Otherwise the next occurrence of the arrival clock time is used. Add day offsets to `train_stops` for multi-day trains.

## Passenger inventory and payments

Existing installations need the two upgrade commands above and the current Python requirements. The portal uses the dates in `train_schedules` and searches the recorded origin and destination. A missing day is shown as no service. Import verified schedules before the current timetable expires. The admin can add departures under Network → Schedules.

* Populate `train_stops` in route order, including the destination with its arrival day offset. Weekdays in `train_running_days` use Monday as 0.
* Seat-count services retain unassigned places. Exact selection requires a verified `coach_layouts` record, `berths` with zero-based grid coordinates, `schedule_coaches` and a `berth_inventory` row for every place. Allow space in the grid for the aisle. Reconcile historic allocations and available counts before publishing the manifest in one transaction. The application blocks an incomplete chart.
* Without `quota_inventory` rows the portal uses the existing unsplit capacity and an empty quota key. Queue labels are read from verified inventory. Waiting-list places cannot be manually assigned. A populated `fare_components` row overrides the standard charge policy for that schedule and quota.
* A server-side hold lasts up to five minutes or until departure. Expired holds immediately stop consuming availability. The next reservation on the service clears stale references. A declined payment or leaving checkout releases the hold. Retry rechecks inventory. No real payment details are requested. Downloaded tickets are simulated.
* The sources and dates for the six booking rules are in `sql/06_booking_rules.sql`. Update the corresponding `booking_rules` rows when the guidance changes. Changes invalidate old review acknowledgements.

## Running Automated Tests
```bash
pytest -v
```


The optional tests in `tests/test_passenger_live.py` need a disposable MySQL copy with a database name ending in `test`, two existing passenger profiles and a scheduled departure with capacity. Include a passenger login and an administrator account to exercise both roles. Point the usual DB environment variables to that copy. Run `RAIL_TEST_COPY=yes pytest tests/test_passenger_live.py` only there. These tests commit simulated bookings.
