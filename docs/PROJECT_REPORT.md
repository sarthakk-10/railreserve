# RailReserve | Technical overview

**Database Engine:** MySQL 8.0+ (InnoDB)  
**Application Stack:** Python (Flask) + HTML5 / CSS3 / Vanilla JavaScript  

---

## 1. Requirement Analysis & Documentation

### 1.1 Problem Statement
Manual or spreadsheet-based railway ticketing suffers from data duplication (repeating passenger and train details on every ticket), inconsistent seat counts, inability to prevent simultaneous overbooking, and slow PNR lookup. The **Railway Reservation Management System** solves this using a normalized **3NF MySQL relational database** paired with a web application that enforces ACID transactions, referential integrity, and instant seat availability updates.

### 1.2 Objectives
- Store stations, trains, coach classes, dated schedules, passengers, bookings, and payments without redundancy.
- Enable fast train route search and real-time seat availability checking.
- Guarantee zero overbooking through MySQL row-level locking (`SELECT ... FOR UPDATE`) inside transactions.
- Support instant PNR lookup and atomic ticket cancellation with seat restoration and refund tracking.

### 1.3 Functional Requirements
1. **Station & Train Management (CRUD):** Add, view, update, and delete railway stations, trains, and coach classes (`SL`, `3A`, `2A`, `1A`, `CC`).
2. **Schedule Management (CRUD):** Schedule trains on upcoming dates with real-time seat inventory and status (`Scheduled`, `Delayed`, `Cancelled`).
3. **Train Search:** Search available schedules by source station, destination station, journey date, and coach class.
4. **Passenger Management (CRUD):** Register and manage passenger profiles with unique email and phone validation.
5. **Ticket Booking & Payment:** Reserve 1–6 seats atomically, generate a unique PNR and transaction reference, deduct `available_seats`, and display a printable E-Ticket.
6. **PNR Lookup & Cancellation:** Look up full journey/payment details by PNR and cancel tickets atomically (restoring seats and marking payment `Refunded`).
7. **Analytical Reporting:** Generate train-wise revenue, schedule occupancy percentages, frequent passengers, and unscheduled station reports.

### 1.4 Non-Functional Requirements
1. **Data Integrity & Atomicity:** All multi-step writes (booking and cancellation) run inside MySQL `START TRANSACTION` blocks with `COMMIT` / `ROLLBACK`.
2. **Performance:** Composite B-Tree indexes (`idx_trains_route`, `idx_schedule_date_train`) keep route and date lookups fast.
3. **Security:** Parameterized SQL queries (`%s`) prevent SQL injection; client & server validations block invalid inputs.
4. **Usability & Error Handling:** Clear UI feedback translates database errors (duplicate keys, foreign-key restrictions, insufficient seats) into readable alerts.

---

## 2. ER Diagram & Conceptual Design

The conceptual model consists of **7 entities**:
1. `STATIONS`: Master station directory (`station_id` PK, `station_code` UK)
2. `TRAINS`: Train routes and timings (`train_id` PK, `source_station_id` FK, `destination_station_id` FK)
3. `TRAIN_CLASSES`: Coach class capacity & fare per train (`class_id` PK, `train_id` FK)
4. `TRAIN_SCHEDULES`: Daily running instances & available seats (`schedule_id` PK, `train_id` FK, `class_id` FK)
5. `PASSENGERS`: Registered passenger details (`passenger_id` PK, `email` UK, `phone` UK)
6. `BOOKINGS`: Ticket reservations (`booking_id` PK, `pnr_number` UK, `passenger_id` FK, `schedule_id` FK)
7. `PAYMENTS`: Payment & refund records (`payment_id` PK, `booking_id` FK/UK, `transaction_ref` UK)

See [ER_DIAGRAM.md](ER_DIAGRAM.md) and [er_diagram.html](er_diagram.html) for the complete diagram and cardinality specifications.

---

## 3. Normalization & Schema Design

### 3.1 Step-by-Step Normalization (UNF → 1NF → 2NF → 3NF)

#### Unnormalized Form (UNF)
Suppose all reservation data were stored in a single flat table:
`Ticket_Flat(pnr, passenger_name, phone, email, train_no, train_name, src_code, src_city, dst_code, dst_city, class_list, journey_date, seats_booked, available_seats, fare, payment_mode, txn_ref)`
- **Problems:** Repeating groups (`class_list = "SL, 3A, 2A"`), massive duplication of passenger/train/station info, and update/delete anomalies.

#### First Normal Form (1NF)
- **Rule:** Every column must hold a single atomic value; every row must be uniquely identifiable by a Primary Key.
- **Change Applied:** Removed multi-valued `class_list` by giving each `(train_id, class_code)` its own row in `train_classes`, and assigned single-column `AUTO_INCREMENT` Primary Keys to every entity.

#### Second Normal Form (2NF)
- **Rule:** Must be in 1NF and contain **no partial dependencies** (non-key attributes must depend on the whole primary key, not part of a composite key).
- **Change Applied:** In a combined booking-schedule-train structure, `train_name` depends only on `train_id`, `base_fare` depends only on `(train_id, class_code)`, and `full_name`/`email` depend only on `passenger_id`. Splitting into `trains`, `train_classes`, and `passengers` eliminates all partial dependencies.

#### Third Normal Form (3NF)
- **Rule:** Must be in 2NF and contain **no transitive dependencies** (non-key attributes must depend *only* on the primary key, not on another non-key attribute).
- **Changes Applied:**
  1. `city` and `state` depend on `station_code` rather than `train_id` → moved to `stations`.
  2. `available_seats` depends on `(train_id, class_id, journey_date)` rather than `train_id` alone → moved to `train_schedules`.
  3. `payment_mode`, `payment_status`, and `transaction_ref` describe the payment event rather than the seat reservation → moved to `payments`.

### 3.2 Key Constraints Summary

| Table | Primary Key | Unique Keys | Foreign Keys & Delete Policy | Check Constraints |
| :--- | :--- | :--- | :--- | :--- |
| `stations` | `station_id` | `station_code` | None | None |
| `trains` | `train_id` | `train_number` | `source_station_id`, `destination_station_id` (`RESTRICT`) | `source_station_id <> destination_station_id` |
| `train_classes` | `class_id` | `(train_id, class_code)` | `train_id` (`CASCADE`) | `total_seats > 0`, `base_fare > 0` |
| `train_schedules` | `schedule_id` | `(train_id, class_id, journey_date)` | `train_id`, `class_id` (`CASCADE`) | `available_seats >= 0` |
| `passengers` | `passenger_id` | `email`, `phone` | None | `age BETWEEN 1 AND 120` |
| `bookings` | `booking_id` | `pnr_number` | `passenger_id`, `schedule_id` (`RESTRICT`) | `seats_booked BETWEEN 1 AND 6`, `total_fare >= 0` |
| `payments` | `payment_id` | `booking_id`, `transaction_ref` | `booking_id` (`CASCADE`) | `amount >= 0` |

---

## 4. SQL Query Development & Optimization

[`sql/03_queries.sql`](../sql/03_queries.sql) contains example queries. The admin **Reports** tab runs the operational reports defined in [`app.py`](../app.py).
- **Multi-Table `INNER JOIN`s:** Route search joins `train_schedules`, `trains`, `train_classes`, and `stations` twice using aliases (`src`, `dst`).
- **Aggregates (`GROUP BY`, `HAVING`, `COUNT`, `SUM`):** Revenue sums successful simulated payments. Occupancy counts seats on confirmed bookings.
- **Subqueries:** Scalar nested subquery for *Trains Earning Above Average Revenue*; correlated subquery for *Frequent Passengers (>1 booking)*.
- **Outer Join Edge Case:** `LEFT JOIN ... WHERE t.train_id IS NULL` identifies stations with zero scheduled departures.
- **Indexing & `EXPLAIN`:** Composite index `idx_trains_route(source_station_id, destination_station_id)` and `idx_schedule_date_train(journey_date, train_id, class_id)` accelerate searches; verified with `EXPLAIN`.
- **Edge Cases & Concurrency:**
  - `START TRANSACTION` + `SELECT ... FOR UPDATE` prevents race-condition overbooking.
  - Cancellation locks the reservation and departure, rejecting duplicates and requests at or after the scheduled departure time in IST.
  - Past journey dates and cancelled schedules are rejected before booking.

---

## 5. Application integration

The Flask server routes each signed-in account to a role-specific interface at `/portal`. Staff can manage schedules, look up existing tickets, publish notices, view reports and explore the ER diagram. Ticket creation requires passenger checkout. Journey labels reflect departure and arrival times while preserving the reservation history. Passengers search for a route and compare the train’s configured classes, select available places, review rules, simulate payment and download a ticket.

The core schema is extended by account, inventory, pricing and verification migrations. See the [setup guide](../README.md) for update steps, email configuration and passenger document handling.
