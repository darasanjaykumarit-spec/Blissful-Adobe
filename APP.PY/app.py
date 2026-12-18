"""Blissful Adobe - Web-based Hotel Booking System built with Flask and SQLite."""

from __future__ import annotations

import os
import re
import secrets
import sqlite3
from datetime import date, datetime, timedelta
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "blissful_adobe.db")
TEMPLATE_DIR = os.path.abspath(os.path.join(BASE_DIR, "..", "TEMPLATE"))
STATIC_DIR = os.path.join(TEMPLATE_DIR, "static")


# ------------------------------------------------------------------
# Database Connection, Schema, Migrations & Seed Data
# ------------------------------------------------------------------
def get_db_connection(db_path: str | None = None) -> sqlite3.Connection:
    """Return a SQLite connection with row factory and foreign keys enabled."""
    target_path = db_path or os.environ.get("BLISSFUL_ADOBE_DB", DEFAULT_DB_PATH)
    conn = sqlite3.connect(target_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(db_path: str | None = None) -> None:
    """Create tables if missing, run non-destructive migrations, and seed when empty."""
    conn = get_db_connection(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                phone TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'customer' CHECK (role IN ('customer', 'admin')),
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS hotels (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                city TEXT NOT NULL,
                address TEXT NOT NULL,
                description TEXT NOT NULL,
                rating REAL NOT NULL DEFAULT 4.5,
                amenities TEXT NOT NULL,
                image_url TEXT NOT NULL,
                checkin_time TEXT NOT NULL DEFAULT '2:00 PM',
                checkout_time TEXT NOT NULL DEFAULT '11:00 AM',
                policies TEXT NOT NULL DEFAULT 'Valid photo ID required at check-in. Complimentary cancellation prior to arrival.',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );

            CREATE TABLE IF NOT EXISTS rooms (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hotel_id INTEGER NOT NULL,
                room_number TEXT NOT NULL,
                room_type TEXT NOT NULL,
                price_per_night REAL NOT NULL CHECK (price_per_night > 0),
                capacity INTEGER NOT NULL CHECK (capacity > 0),
                bed_type TEXT NOT NULL,
                amenities TEXT NOT NULL,
                description TEXT NOT NULL,
                is_available INTEGER NOT NULL DEFAULT 1 CHECK (is_available IN (0, 1)),
                image_url TEXT NOT NULL,
                UNIQUE (hotel_id, room_number),
                FOREIGN KEY (hotel_id) REFERENCES hotels(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS bookings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_ref TEXT NOT NULL UNIQUE,
                user_id INTEGER NOT NULL,
                hotel_id INTEGER NOT NULL,
                room_id INTEGER NOT NULL,
                check_in TEXT NOT NULL,
                check_out TEXT NOT NULL,
                guests INTEGER NOT NULL CHECK (guests > 0),
                nights INTEGER NOT NULL CHECK (nights > 0),
                subtotal REAL NOT NULL,
                tax_amount REAL NOT NULL,
                total_amount REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'Confirmed'
                    CHECK (status IN ('Pending', 'Confirmed', 'Checked-In', 'Completed', 'Cancelled')),
                special_requests TEXT DEFAULT '',
                contact_name TEXT DEFAULT '',
                contact_email TEXT DEFAULT '',
                contact_phone TEXT DEFAULT '',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (hotel_id) REFERENCES hotels(id) ON DELETE CASCADE,
                FOREIGN KEY (room_id) REFERENCES rooms(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS hotel_images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hotel_id INTEGER NOT NULL,
                image_url TEXT NOT NULL,
                caption TEXT NOT NULL DEFAULT '',
                FOREIGN KEY (hotel_id) REFERENCES hotels(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS reviews (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                hotel_id INTEGER NOT NULL,
                user_id INTEGER,
                guest_name TEXT NOT NULL,
                rating INTEGER NOT NULL CHECK (rating BETWEEN 1 AND 5),
                title TEXT NOT NULL,
                comment TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (hotel_id) REFERENCES hotels(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                payment_method TEXT NOT NULL
                    CHECK (payment_method IN ('Credit Card', 'Debit Card', 'UPI', 'Net Banking', 'Pay at Hotel')),
                transaction_id TEXT NOT NULL UNIQUE,
                card_last4 TEXT DEFAULT '',
                payment_status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK (payment_status IN ('Pending', 'Paid', 'Refunded', 'Cancelled')),
                paid_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            """
        )

        user_count = conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        if user_count == 0:
            _seed_data(conn)

        _migrate_existing_db(conn)
        _seed_gallery_and_reviews(conn)

        conn.commit()
    finally:
        conn.close()


def _column_exists(conn: sqlite3.Connection, table: str, column: str) -> bool:
    cols = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return any(col["name"] == column for col in cols)


def _migrate_existing_db(conn: sqlite3.Connection) -> None:
    """Safely upgrade existing database records and constraints without data loss."""
    hotel_migrations = [
        ("checkin_time", "TEXT NOT NULL DEFAULT '2:00 PM'"),
        ("checkout_time", "TEXT NOT NULL DEFAULT '11:00 AM'"),
        (
            "policies",
            "TEXT NOT NULL DEFAULT 'Valid photo ID required at check-in. Complimentary cancellation prior to arrival.'",
        ),
    ]
    for col_name, col_def in hotel_migrations:
        if not _column_exists(conn, "hotels", col_name):
            conn.execute(f"ALTER TABLE hotels ADD COLUMN {col_name} {col_def}")

    booking_migrations = [
        ("contact_name", "TEXT DEFAULT ''"),
        ("contact_email", "TEXT DEFAULT ''"),
        ("contact_phone", "TEXT DEFAULT ''"),
    ]
    for col_name, col_def in booking_migrations:
        if not _column_exists(conn, "bookings", col_name):
            conn.execute(f"ALTER TABLE bookings ADD COLUMN {col_name} {col_def}")

    conn.execute(
        """
        UPDATE bookings
        SET contact_name = COALESCE(NULLIF(contact_name, ''), (SELECT full_name FROM users WHERE users.id = bookings.user_id)),
            contact_email = COALESCE(NULLIF(contact_email, ''), (SELECT email FROM users WHERE users.id = bookings.user_id)),
            contact_phone = COALESCE(NULLIF(contact_phone, ''), (SELECT phone FROM users WHERE users.id = bookings.user_id))
        WHERE contact_name = '' OR contact_email = '' OR contact_phone = ''
        """
    )

    conn.execute(
        """
        UPDATE hotels
        SET image_url = REPLACE(image_url, '.svg', '.png')
        WHERE image_url LIKE '/static/images/%.svg'
        """
    )
    conn.execute(
        """
        UPDATE rooms
        SET image_url = REPLACE(image_url, '.svg', '.png')
        WHERE image_url LIKE '/static/images/%.svg'
        """
    )

    payments_sql_row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'payments'"
    ).fetchone()
    if payments_sql_row and "'Cancelled'" not in payments_sql_row["sql"]:
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.executescript(
            """
            CREATE TABLE payments_new (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                booking_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                amount REAL NOT NULL,
                payment_method TEXT NOT NULL
                    CHECK (payment_method IN ('Credit Card', 'Debit Card', 'UPI', 'Net Banking', 'Pay at Hotel')),
                transaction_id TEXT NOT NULL UNIQUE,
                card_last4 TEXT DEFAULT '',
                payment_status TEXT NOT NULL DEFAULT 'Pending'
                    CHECK (payment_status IN ('Pending', 'Paid', 'Refunded', 'Cancelled')),
                paid_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                FOREIGN KEY (booking_id) REFERENCES bookings(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );
            INSERT INTO payments_new (id, booking_id, user_id, amount, payment_method, transaction_id, card_last4, payment_status, paid_at)
            SELECT id, booking_id, user_id, amount, payment_method, transaction_id, card_last4, payment_status, paid_at
            FROM payments;
            DROP TABLE payments;
            ALTER TABLE payments_new RENAME TO payments;
            """
        )
        conn.execute("PRAGMA foreign_keys = ON")


def _seed_data(conn: sqlite3.Connection) -> None:
    """Populate default users, hotels, rooms, and sample reservations."""
    users = [
        (
            "Aarav Mehta",
            "admin@blissfuladobe.com",
            "+91 98200 11223",
            generate_password_hash("admin123"),
            "admin",
        ),
        (
            "Priya Sharma",
            "guest@blissfuladobe.com",
            "+91 98111 44556",
            generate_password_hash("guest123"),
            "customer",
        ),
        (
            "Rohan Nair",
            "rohan.nair@example.com",
            "+91 97400 77889",
            generate_password_hash("rohan123"),
            "customer",
        ),
    ]
    conn.executemany(
        "INSERT INTO users (full_name, email, phone, password_hash, role) VALUES (?, ?, ?, ?, ?)",
        users,
    )

    hotels = [
        (
            "Blissful Adobe Coastal Retreat",
            "Goa",
            "14 Sunset Promenade, Candolim Beach, North Goa 403515",
            "Sun-drenched oceanfront sanctuary featuring private plunge pools, coastal botanical gardens, and open-air Konkani dining overlooking the Arabian Sea.",
            4.9,
            "Beachfront, Infinity Pool, Ayur Spa, High-Speed Wi-Fi, Airport Shuttle, Breakfast Included",
            "/static/images/hotel-coastal.png",
        ),
        (
            "Blissful Adobe Lakefront Haveli",
            "Udaipur",
            "8 Pichola Heritage Ghat, Old City, Udaipur 313001",
            "Restored Mewar courtyard palace with hand-carved sandstone balconies, rooftop candlelit dining, and serene views across Lake Pichola.",
            4.8,
            "Lake View, Rooftop Dining, Heritage Courtyard, Butler Service, High-Speed Wi-Fi, Cultural Evenings",
            "/static/images/hotel-heritage.png",
        ),
        (
            "Blissful Adobe Mist & Canopy",
            "Munnar",
            "42 Tea Ridge Estate, Devikulam Hills, Munnar 685613",
            "Elevated timber-and-stone mountain lodge nestled amid emerald tea plantations with heated infinity decks and fireplace lounges.",
            4.7,
            "Mountain View, Fireplace Lounge, Tea Tasting, Heated Pool, Guided Treks, High-Speed Wi-Fi",
            "/static/images/hotel-mountain.png",
        ),
        (
            "Blissful Adobe Urban Sanctuary",
            "Bengaluru",
            "21 Lavelle Boulevard, Central Business District, Bengaluru 560001",
            "Architectural boutique residence designed for modern travelers, combining tranquil courtyard greenery with executive suites and artisanal dining.",
            4.6,
            "City Center, Executive Lounge, Fitness Studio, EV Charging, Co-Working Loft, High-Speed Wi-Fi",
            "/static/images/hotel-urban.png",
        ),
    ]
    conn.executemany(
        """
        INSERT INTO hotels (name, city, address, description, rating, amenities, image_url)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        hotels,
    )

    rooms = [
        (1, "101", "Deluxe Sea View", 7500.0, 2, "King Bed", "Ocean Balcony, Rain Shower, Mini Bar, Smart TV", "Airy coastal room opening onto swaying palms and Arabian Sea breezes.", 1, "/static/images/room-deluxe.png"),
        (1, "102", "Garden Standard", 5200.0, 2, "Queen Bed", "Garden Patio, Workspace, Coffee Maker, Wi-Fi", "Quiet ground-level retreat surrounded by frangipani trees.", 1, "/static/images/room-standard.png"),
        (1, "201", "Oceanfront Pool Suite", 13800.0, 4, "1 King + Sofa Bed", "Private Plunge Pool, Living Salon, Soaking Tub, Butler", "Expansive corner suite with uninterrupted sunset views and a heated plunge pool.", 1, "/static/images/room-suite.png"),
        (1, "301", "Horizon Penthouse", 19500.0, 4, "2 King Beds", "Rooftop Terrace, Outdoor Jacuzzi, Pantry, Airport Transfer", "Two-bedroom coastal penthouse designed for families and celebratory stays.", 1, "/static/images/room-penthouse.png"),
        (2, "101", "Courtyard Heritage Room", 6400.0, 2, "Queen Bed", "Jharokha Window, Marble Bath, Tea Service, Wi-Fi", "Intimate heritage chamber overlooking the central lotus fountain.", 1, "/static/images/room-standard.png"),
        (2, "202", "Deluxe Lakeview", 9200.0, 2, "King Bed", "Lake Balcony, Daybed, Brass Soaking Tub, Breakfast", "Sunlit upper-floor room framing Lake Pichola and the Aravalli hills.", 1, "/static/images/room-deluxe.png"),
        (2, "301", "Maharana Royal Suite", 16500.0, 3, "King Bed + Diwan", "Private Terrace, Chandelier Salon, Butler Service", "Palatial suite adorned with hand-painted frescoes and private sunset seating.", 1, "/static/images/room-suite.png"),
        (3, "104", "Canopy Standard", 4800.0, 2, "Queen Bed", "Valley Window, Electric Blanket, Kettle, Wi-Fi", "Warm cedar-lined room perched above rolling tea gardens.", 1, "/static/images/room-standard.png"),
        (3, "201", "Mist Deluxe Chalet", 7800.0, 3, "King Bed", "Wood Fireplace, Private Deck, Rain Shower, Mini Bar", "Stand-alone hillside chalet with panoramic morning mist views.", 1, "/static/images/room-deluxe.png"),
        (3, "302", "Estate Villa Suite", 12400.0, 4, "2 Queen Beds", "Wraparound Porch, Fireplace, Dining Nook, Bathtub", "Spacious family ridge suite crafted from reclaimed teak and local granite.", 1, "/static/images/room-suite.png"),
        (4, "401", "Executive Studio", 5900.0, 2, "King Bed", "Ergonomic Desk, Espresso Machine, High-Speed Fiber, Smart TV", "Tailored for productive business stays with soundproofed glazing.", 1, "/static/images/room-standard.png"),
        (4, "502", "Boulevard Deluxe", 7900.0, 2, "King Bed", "Park View, Deep Bathtub, Lounge Chair, Breakfast", "Refined corner room overlooking tree-lined Lavelle Boulevard.", 1, "/static/images/room-deluxe.png"),
        (4, "801", "Skyline Residence Suite", 14200.0, 4, "1 King + Living Room", "Kitchenette, Boardroom Nook, City Skyline View, Lounge Access", "Full residential suite ideal for extended stays and executive hospitality.", 1, "/static/images/room-suite.png"),
    ]
    conn.executemany(
        """
        INSERT INTO rooms (
            hotel_id, room_number, room_type, price_per_night, capacity,
            bed_type, amenities, description, is_available, image_url
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rooms,
    )

    today = date.today()
    ci_1 = (today + timedelta(days=5)).isoformat()
    co_1 = (today + timedelta(days=8)).isoformat()
    ci_2 = (today - timedelta(days=10)).isoformat()
    co_2 = (today - timedelta(days=8)).isoformat()

    conn.execute(
        """
        INSERT INTO bookings (
            booking_ref, user_id, hotel_id, room_id, check_in, check_out,
            guests, nights, subtotal, tax_amount, total_amount, status, special_requests
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "BA-2026-1001",
            2,
            1,
            1,
            ci_1,
            co_1,
            2,
            3,
            22500.0,
            2700.0,
            25200.0,
            "Confirmed",
            "High floor with early check-in if available.",
        ),
    )
    conn.execute(
        """
        INSERT INTO payments (
            booking_id, user_id, amount, payment_method, transaction_id, card_last4, payment_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (1, 2, 25200.0, "Credit Card", "TXN-BA-884102", "4242", "Paid"),
    )

    conn.execute(
        """
        INSERT INTO bookings (
            booking_ref, user_id, hotel_id, room_id, check_in, check_out,
            guests, nights, subtotal, tax_amount, total_amount, status, special_requests
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            "BA-2026-1002",
            3,
            2,
            6,
            ci_2,
            co_2,
            2,
            2,
            18400.0,
            2208.0,
            20608.0,
            "Completed",
            "Lake-facing table reservation for dinner.",
        ),
    )
    conn.execute(
        """
        INSERT INTO payments (
            booking_id, user_id, amount, payment_method, transaction_id, card_last4, payment_status
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (2, 3, 20608.0, "UPI", "TXN-BA-773915", "", "Paid"),
    )


def _seed_gallery_and_reviews(conn: sqlite3.Connection) -> None:
    """Ensure every seeded hotel has multiple gallery photographs and guest reviews."""
    hotels = conn.execute("SELECT id, name, image_url FROM hotels ORDER BY id").fetchall()
    if not hotels:
        return

    img_count = conn.execute("SELECT COUNT(*) FROM hotel_images").fetchone()[0]
    if img_count == 0:
        gallery_rows = []
        for h in hotels:
            gallery_rows.extend(
                [
                    (h["id"], h["image_url"], f"{h['name']} — Exterior & Grounds"),
                    (h["id"], "/static/images/hero-resort.png", "Evening Courtyard & Infinity Pool"),
                    (h["id"], "/static/images/room-deluxe.png", "Deluxe Balcony Accommodation"),
                    (h["id"], "/static/images/room-suite.png", "Signature Suite Interior"),
                ]
            )
        conn.executemany(
            "INSERT INTO hotel_images (hotel_id, image_url, caption) VALUES (?, ?, ?)",
            gallery_rows,
        )

    review_count = conn.execute("SELECT COUNT(*) FROM reviews").fetchone()[0]
    if review_count == 0:
        hotel_ids = [h["id"] for h in hotels]
        sample_reviews = [
            (
                hotel_ids[0],
                2,
                "Priya Sharma",
                5,
                "Serene coastal sanctuary with effortless check-in",
                "Waking up to the ocean breeze from our balcony and enjoying breakfast by the infinity pool made our Goa trip unforgettable.",
            ),
            (
                hotel_ids[0],
                3,
                "Rohan Nair",
                5,
                "Impeccable hospitality and spotless suites",
                "The real-time booking confirmation and attentive staff exceeded expectations. Would gladly return with family.",
            ),
        ]
        if len(hotel_ids) > 1:
            sample_reviews.append(
                (
                    hotel_ids[1],
                    3,
                    "Rohan Nair",
                    5,
                    "Magical evening views over Lake Pichola",
                    "The sandstone architecture and candlelit rooftop dinner were extraordinary. Rooms felt authentic yet thoroughly modern.",
                )
            )
        if len(hotel_ids) > 2:
            sample_reviews.append(
                (
                    hotel_ids[2],
                    2,
                    "Priya Sharma",
                    5,
                    "Misty mornings amid the tea hills",
                    "Warm timber interiors, cozy fireplace lounge, and guided estate walks made Munnar feel deeply restorative.",
                )
            )
        if len(hotel_ids) > 3:
            sample_reviews.append(
                (
                    hotel_ids[3],
                    2,
                    "Priya Sharma",
                    4,
                    "Quiet executive retreat right in the city center",
                    "Fast fiber Wi-Fi, calm landscaped courtyard, and seamless express checkout for business travel.",
                )
            )
        conn.executemany(
            """
            INSERT INTO reviews (hotel_id, user_id, guest_name, rating, title, comment)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            sample_reviews,
        )

TAX_RATE = 0.12
ALLOWED_PAYMENT_METHODS = (
    "Credit Card",
    "Debit Card",
    "UPI",
    "Net Banking",
    "Pay at Hotel",
)
ONLINE_PAYMENT_METHODS = ("Credit Card", "Debit Card", "UPI", "Net Banking")
NETBANKING_BANKS = (
    "State Bank of India",
    "HDFC Bank",
    "ICICI Bank",
    "Axis Bank",
    "Kotak Mahindra Bank",
)
ALLOWED_BOOKING_STATUSES = (
    "Pending",
    "Confirmed",
    "Checked-In",
    "Completed",
    "Cancelled",
)
ALLOWED_PAYMENT_STATUSES = ("Pending", "Paid", "Refunded", "Cancelled")

HOTEL_IMAGE_CHOICES = [
    ("/static/images/hotel-coastal.png", "Coastal Retreat"),
    ("/static/images/hotel-heritage.png", "Heritage Haveli"),
    ("/static/images/hotel-mountain.png", "Mountain Lodge"),
    ("/static/images/hotel-urban.png", "Urban Sanctuary"),
]

ROOM_IMAGE_CHOICES = [
    ("/static/images/room-standard.png", "Standard Room"),
    ("/static/images/room-deluxe.png", "Deluxe Room"),
    ("/static/images/room-suite.png", "Signature Suite"),
    ("/static/images/room-penthouse.png", "Penthouse / Villa"),
]


def _luhn_valid(card_digits: str) -> bool:
    """Validate card number digits using the Luhn checksum algorithm."""
    if not card_digits.isdigit() or not (12 <= len(card_digits) <= 19):
        return False
    total = 0
    reverse_digits = card_digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        n = int(ch)
        if idx % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _expiry_valid(expiry_str: str) -> bool:
    """Verify MM/YY expiry is valid and not in the past."""
    match = re.match(r"^(0[1-9]|1[0-2])/(\d{2})$", expiry_str.strip())
    if not match:
        return False
    month = int(match.group(1))
    year = 2000 + int(match.group(2))
    today = date.today()
    return (year, month) >= (today.year, today.month)


def create_app(db_path: str | None = None) -> Flask:
    """Application factory for Blissful Adobe."""
    application = Flask(
        __name__,
        template_folder=TEMPLATE_DIR,
        static_folder=STATIC_DIR,
        static_url_path="/static",
    )
    application.secret_key = os.environ.get(
        "BLISSFUL_ADOBE_SECRET", "blissful-adobe-dev-secret-2026"
    )
    application.config["DB_PATH"] = db_path
    application.config["SESSION_COOKIE_HTTPONLY"] = True
    application.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    application.config["CSRF_ENABLED"] = True

    init_db(db_path)

    def get_csrf_token() -> str:
        token = session.get("_csrf_token")
        if not token:
            token = secrets.token_urlsafe(24)
            session["_csrf_token"] = token
        return token

    @application.before_request
    def load_user_and_verify_csrf() -> None:
        g.db = get_db_connection(application.config.get("DB_PATH"))
        user_id = session.get("user_id")
        if user_id is None:
            g.user = None
        else:
            g.user = g.db.execute(
                "SELECT id, full_name, email, phone, role FROM users WHERE id = ?",
                (user_id,),
            ).fetchone()
            if g.user is None:
                session.clear()

        if request.method == "POST" and application.config.get("CSRF_ENABLED", True):
            sent_token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            expected_token = session.get("_csrf_token")
            if not expected_token or not sent_token or not secrets.compare_digest(sent_token, expected_token):
                abort(400, description="Security validation failed (invalid or missing CSRF token).")

    @application.teardown_request
    def close_db_connection(_exc: BaseException | None) -> None:
        db = g.pop("db", None)
        if db is not None:
            db.close()

    @application.context_processor
    def inject_globals() -> dict:
        today = date.today()
        return {
            "current_user": g.get("user"),
            "today_iso": today.isoformat(),
            "tomorrow_iso": (today + timedelta(days=1)).isoformat(),
            "tax_percent": int(TAX_RATE * 100),
            "csrf_token": get_csrf_token,
        }

    @application.errorhandler(400)
    def handle_bad_request(err):
        flash(getattr(err, "description", "Invalid request."), "danger")
        return redirect(request.referrer or url_for("index"))

    @application.errorhandler(404)
    def handle_not_found(_err):
        return render_template("error.html", code=404, title="Page Not Found", message="The page you requested could not be found."), 404

    @application.errorhandler(500)
    def handle_server_error(_err):
        return render_template("error.html", code=500, title="Server Error", message="An unexpected error occurred. Please try again."), 500

    # ------------------------------------------------------------------
    # Helper functions
    # ------------------------------------------------------------------
    def login_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                flash("Please sign in to continue your reservation.", "warning")
                return redirect(url_for("login", next=request.full_path.rstrip("?")))
            return view(*args, **kwargs)

        return wrapped

    def admin_required(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if g.user is None:
                flash("Please sign in as an administrator.", "warning")
                return redirect(url_for("login", next=request.full_path.rstrip("?")))
            if g.user["role"] != "admin":
                flash("Administrator access is required for that page.", "danger")
                return redirect(url_for("index"))
            return view(*args, **kwargs)

        return wrapped

    def _safe_next_url(next_url: str | None) -> str:
        if next_url and next_url.startswith("/") and not next_url.startswith("//"):
            return next_url
        return url_for("index")

    def _parse_stay_dates(
        check_in_str: str | None,
        check_out_str: str | None,
        require_future_checkin: bool = True,
    ) -> tuple[date | None, date | None, int, str | None]:
        if not check_in_str or not check_out_str:
            return None, None, 0, "Both check-in and check-out dates are required."
        try:
            ci = datetime.strptime(check_in_str.strip(), "%Y-%m-%d").date()
            co = datetime.strptime(check_out_str.strip(), "%Y-%m-%d").date()
        except ValueError:
            return None, None, 0, "Invalid date format. Please use YYYY-MM-DD."
        if require_future_checkin and ci < date.today():
            return None, None, 0, "Check-in date cannot be in the past."
        if co <= ci:
            return None, None, 0, "Check-out date must be after check-in date."
        nights = (co - ci).days
        if nights > 60:
            return None, None, 0, "Online stays are limited to 60 nights per booking."
        return ci, co, nights, None

    def _default_dates() -> tuple[str, str]:
        today = date.today()
        return (today + timedelta(days=1)).isoformat(), (today + timedelta(days=3)).isoformat()

    def _check_room_availability(
        conn: sqlite3.Connection,
        room_id: int,
        check_in_iso: str,
        check_out_iso: str,
    ) -> tuple[bool, str]:
        room = conn.execute(
            "SELECT id, is_available FROM rooms WHERE id = ?", (room_id,)
        ).fetchone()
        if room is None:
            return False, "Room not found."
        if not room["is_available"]:
            return False, "Currently closed for maintenance."
        conflict = conn.execute(
            """
            SELECT booking_ref FROM bookings
            WHERE room_id = ?
              AND status != 'Cancelled'
              AND check_in < ?
              AND check_out > ?
            LIMIT 1
            """,
            (room_id, check_out_iso, check_in_iso),
        ).fetchone()
        if conflict is not None:
            return False, "Already reserved for selected dates."
        return True, "Available"

    def _calculate_pricing(price_per_night: float, nights: int) -> tuple[float, float, float]:
        subtotal = round(price_per_night * nights, 2)
        tax_amount = round(subtotal * TAX_RATE, 2)
        total_amount = round(subtotal + tax_amount, 2)
        return subtotal, tax_amount, total_amount

    def _generate_booking_ref(conn: sqlite3.Connection) -> str:
        year = date.today().year
        for _ in range(10):
            token = f"BA-{year}-{secrets.randbelow(9000) + 1000}"
            exists = conn.execute(
                "SELECT 1 FROM bookings WHERE booking_ref = ?", (token,)
            ).fetchone()
            if exists is None:
                return token
        return f"BA-{year}-{secrets.token_hex(3).upper()}"

    # ------------------------------------------------------------------
    # Public & Search Routes
    # ------------------------------------------------------------------
    @application.route("/")
    def index():
        default_ci, default_co = _default_dates()
        query = request.args.get("q", "").strip()
        city_filter = request.args.get("city", "").strip()
        check_in_str = request.args.get("check_in", default_ci).strip() or default_ci
        check_out_str = request.args.get("check_out", default_co).strip() or default_co
        guests_raw = request.args.get("guests", "2").strip() or "2"
        rooms_raw = request.args.get("rooms_needed", "1").strip() or "1"
        room_type_filter = request.args.get("room_type", "").strip()
        amenity_filter = request.args.get("amenity", "").strip()
        min_price_raw = request.args.get("min_price", "").strip()
        max_price_raw = request.args.get("max_price", "").strip()
        sort_by = request.args.get("sort", "rating_desc").strip() or "rating_desc"

        try:
            guests = max(1, min(10, int(guests_raw)))
        except ValueError:
            guests = 2

        try:
            rooms_needed = max(1, min(5, int(rooms_raw)))
        except ValueError:
            rooms_needed = 1

        min_price = None
        if min_price_raw:
            try:
                min_price = float(min_price_raw)
                if min_price <= 0:
                    min_price = None
            except ValueError:
                min_price = None

        max_price = None
        if max_price_raw:
            try:
                max_price = float(max_price_raw)
                if max_price <= 0:
                    max_price = None
            except ValueError:
                max_price = None

        if min_price is not None and max_price is not None and min_price > max_price:
            flash("Minimum price cannot exceed maximum price; price range was swapped.", "warning")
            min_price, max_price = max_price, min_price
            min_price_raw, max_price_raw = str(int(min_price)), str(int(max_price))

        _, _, nights, date_error = _parse_stay_dates(
            check_in_str, check_out_str, require_future_checkin=True
        )
        if date_error:
            flash(date_error, "warning")
            check_in_str, check_out_str = default_ci, default_co
            _, _, nights, _ = _parse_stay_dates(
                check_in_str, check_out_str, require_future_checkin=True
            )

        hotel_sql = "SELECT * FROM hotels WHERE 1=1"
        params: list = []
        if query:
            hotel_sql += " AND (LOWER(name) LIKE ? OR LOWER(city) LIKE ? OR LOWER(description) LIKE ?)"
            like_q = f"%{query.lower()}%"
            params.extend([like_q, like_q, like_q])
        if city_filter:
            hotel_sql += " AND LOWER(city) = ?"
            params.append(city_filter.lower())
        if amenity_filter:
            hotel_sql += " AND LOWER(amenities) LIKE ?"
            params.append(f"%{amenity_filter.lower()}%")
        hotel_sql += " ORDER BY rating DESC, id ASC"

        hotels = g.db.execute(hotel_sql, params).fetchall()
        room_types = [
            row["room_type"]
            for row in g.db.execute(
                "SELECT DISTINCT room_type FROM rooms ORDER BY room_type"
            ).fetchall()
        ]
        all_hotels_meta = g.db.execute("SELECT city, amenities FROM hotels ORDER BY city").fetchall()
        cities = sorted({row["city"] for row in all_hotels_meta})
        amenity_options = sorted(
            {
                am.strip()
                for row in all_hotels_meta
                for am in row["amenities"].split(",")
                if am.strip()
            }
        )

        destinations = g.db.execute(
            """
            SELECT h.city,
                   COUNT(DISTINCT h.id) AS hotel_count,
                   MIN(r.price_per_night) AS min_price,
                   MIN(h.image_url) AS image_url
            FROM hotels h
            LEFT JOIN rooms r ON r.hotel_id = h.id
            GROUP BY h.city
            ORDER BY hotel_count DESC, h.city ASC
            """
        ).fetchall()

        review_counts = {
            row["hotel_id"]: row["cnt"]
            for row in g.db.execute(
                "SELECT hotel_id, COUNT(*) AS cnt FROM reviews GROUP BY hotel_id"
            ).fetchall()
        }

        enriched_hotels = []
        guests_per_room = max(1, (guests + rooms_needed - 1) // rooms_needed)
        for hotel in hotels:
            rooms = g.db.execute(
                "SELECT * FROM rooms WHERE hotel_id = ? ORDER BY price_per_night ASC",
                (hotel["id"],),
            ).fetchall()

            matching_available_rooms = []
            min_available_price = None
            for room in rooms:
                if room["capacity"] < guests_per_room:
                    continue
                if room_type_filter and room["room_type"].lower() != room_type_filter.lower():
                    continue
                if min_price is not None and room["price_per_night"] < min_price:
                    continue
                if max_price is not None and room["price_per_night"] > max_price:
                    continue
                is_avail, _ = _check_room_availability(
                    g.db, room["id"], check_in_str, check_out_str
                )
                if is_avail:
                    matching_available_rooms.append(room)
                    if (
                        min_available_price is None
                        or room["price_per_night"] < min_available_price
                    ):
                        min_available_price = room["price_per_night"]

            if (
                room_type_filter
                or min_price is not None
                or max_price is not None
                or rooms_needed > 1
            ) and len(matching_available_rooms) < rooms_needed:
                continue

            min_any_price = min((r["price_per_night"] for r in rooms), default=0)
            best_room_id = matching_available_rooms[0]["id"] if matching_available_rooms else None
            enriched_hotels.append(
                {
                    "hotel": hotel,
                    "amenity_list": [a.strip() for a in hotel["amenities"].split(",") if a.strip()],
                    "total_rooms": len(rooms),
                    "available_count": len(matching_available_rooms),
                    "starting_price": min_available_price if min_available_price is not None else min_any_price,
                    "best_room_id": best_room_id,
                    "review_count": review_counts.get(hotel["id"], 0),
                }
            )

        if sort_by == "price_asc":
            enriched_hotels.sort(key=lambda item: (item["starting_price"], -item["hotel"]["rating"]))
        elif sort_by == "price_desc":
            enriched_hotels.sort(key=lambda item: (-item["starting_price"], -item["hotel"]["rating"]))
        elif sort_by == "name_asc":
            enriched_hotels.sort(key=lambda item: item["hotel"]["name"].lower())
        else:
            sort_by = "rating_desc"
            enriched_hotels.sort(key=lambda item: (-item["hotel"]["rating"], item["starting_price"]))

        testimonials = g.db.execute(
            """
            SELECT rv.*, h.name AS hotel_name, h.city AS hotel_city
            FROM reviews rv
            JOIN hotels h ON h.id = rv.hotel_id
            ORDER BY rv.rating DESC, rv.created_at DESC
            LIMIT 4
            """
        ).fetchall()

        has_active_filters = any(
            [
                query,
                city_filter,
                room_type_filter,
                amenity_filter,
                min_price_raw,
                max_price_raw,
                rooms_needed > 1,
            ]
        )

        return render_template(
            "index.html",
            hotels=enriched_hotels,
            destinations=destinations,
            testimonials=testimonials,
            cities=cities,
            room_types=room_types,
            amenity_options=amenity_options,
            search_q=query,
            city_filter=city_filter,
            check_in=check_in_str,
            check_out=check_out_str,
            guests=guests,
            rooms_needed=rooms_needed,
            nights=nights,
            room_type_filter=room_type_filter,
            amenity_filter=amenity_filter,
            min_price=min_price_raw,
            max_price=max_price_raw,
            sort_by=sort_by,
            has_active_filters=has_active_filters,
        )

    @application.route("/hotel/<int:hotel_id>")
    def hotel_detail(hotel_id: int):
        hotel = g.db.execute("SELECT * FROM hotels WHERE id = ?", (hotel_id,)).fetchone()
        if hotel is None:
            flash("The requested hotel could not be found.", "danger")
            return redirect(url_for("index"))

        default_ci, default_co = _default_dates()
        check_in_str = request.args.get("check_in", default_ci).strip() or default_ci
        check_out_str = request.args.get("check_out", default_co).strip() or default_co
        guests_raw = request.args.get("guests", "2").strip() or "2"
        try:
            guests = max(1, min(10, int(guests_raw)))
        except ValueError:
            guests = 2

        _, _, nights, date_error = _parse_stay_dates(
            check_in_str, check_out_str, require_future_checkin=True
        )
        if date_error:
            flash(date_error, "warning")
            check_in_str, check_out_str = default_ci, default_co
            _, _, nights, _ = _parse_stay_dates(
                check_in_str, check_out_str, require_future_checkin=True
            )

        rooms = g.db.execute(
            "SELECT * FROM rooms WHERE hotel_id = ? ORDER BY price_per_night ASC",
            (hotel_id,),
        ).fetchall()

        gallery_images = g.db.execute(
            "SELECT image_url, caption FROM hotel_images WHERE hotel_id = ? ORDER BY id ASC",
            (hotel_id,),
        ).fetchall()
        if not gallery_images:
            gallery_images = [{"image_url": hotel["image_url"], "caption": hotel["name"]}]

        reviews = g.db.execute(
            "SELECT * FROM reviews WHERE hotel_id = ? ORDER BY created_at DESC, id DESC",
            (hotel_id,),
        ).fetchall()

        room_cards = []
        available_rooms_count = 0
        for room in rooms:
            is_avail, reason = _check_room_availability(
                g.db, room["id"], check_in_str, check_out_str
            )
            capacity_ok = room["capacity"] >= guests
            if is_avail and capacity_ok:
                available_rooms_count += 1
            subtotal, tax_amount, total_amount = _calculate_pricing(
                room["price_per_night"], nights
            )
            room_cards.append(
                {
                    "room": room,
                    "amenities": [a.strip() for a in room["amenities"].split(",") if a.strip()],
                    "is_available": is_avail,
                    "availability_reason": reason,
                    "capacity_ok": capacity_ok,
                    "subtotal": subtotal,
                    "tax_amount": tax_amount,
                    "total_amount": total_amount,
                }
            )

        return render_template(
            "hotel_detail.html",
            hotel=hotel,
            hotel_amenities=[a.strip() for a in hotel["amenities"].split(",") if a.strip()],
            gallery_images=gallery_images,
            reviews=reviews,
            rooms=room_cards,
            available_rooms_count=available_rooms_count,
            check_in=check_in_str,
            check_out=check_out_str,
            guests=guests,
            nights=nights,
        )

    @application.route("/hotel/<int:hotel_id>/review", methods=["POST"])
    @login_required
    def submit_hotel_review(hotel_id: int):
        hotel = g.db.execute("SELECT id, name FROM hotels WHERE id = ?", (hotel_id,)).fetchone()
        if hotel is None:
            flash("Hotel not found.", "danger")
            return redirect(url_for("index"))

        title = request.form.get("title", "").strip()[:120]
        comment = request.form.get("comment", "").strip()[:600]
        try:
            rating = int(request.form.get("rating", "5"))
        except ValueError:
            rating = 0

        if rating < 1 or rating > 5 or len(title) < 3 or len(comment) < 10:
            flash("Please provide a rating (1-5), headline, and at least 10 characters of feedback.", "danger")
            return redirect(url_for("hotel_detail", hotel_id=hotel_id))

        g.db.execute(
            """
            INSERT INTO reviews (hotel_id, user_id, guest_name, rating, title, comment)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (hotel_id, g.user["id"], g.user["full_name"], rating, title, comment),
        )
        avg_row = g.db.execute(
            "SELECT ROUND(AVG(rating), 1) AS avg_rating FROM reviews WHERE hotel_id = ?",
            (hotel_id,),
        ).fetchone()
        if avg_row and avg_row["avg_rating"] is not None:
            g.db.execute(
                "UPDATE hotels SET rating = ? WHERE id = ?",
                (avg_row["avg_rating"], hotel_id),
            )
        g.db.commit()
        flash("Thank you for sharing your review!", "success")
        return redirect(url_for("hotel_detail", hotel_id=hotel_id))

    @application.route("/api/availability")
    def api_availability():
        room_id = request.args.get("room_id", type=int)
        check_in_str = request.args.get("check_in", "").strip()
        check_out_str = request.args.get("check_out", "").strip()

        if not room_id:
            return jsonify({"available": False, "reason": "Missing room_id."}), 400

        room = g.db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if room is None:
            return jsonify({"available": False, "reason": "Room not found."}), 404

        _, _, nights, err = _parse_stay_dates(
            check_in_str, check_out_str, require_future_checkin=True
        )
        if err:
            return jsonify({"available": False, "reason": err}), 400

        is_avail, reason = _check_room_availability(
            g.db, room_id, check_in_str, check_out_str
        )
        subtotal, tax_amount, total_amount = _calculate_pricing(
            room["price_per_night"], nights
        )
        return jsonify(
            {
                "available": is_avail,
                "reason": reason,
                "nights": nights,
                "price_per_night": room["price_per_night"],
                "subtotal": subtotal,
                "tax_amount": tax_amount,
                "total_amount": total_amount,
            }
        )

    # ------------------------------------------------------------------
    # Authentication Routes
    # ------------------------------------------------------------------
    @application.route("/register", methods=["GET", "POST"])
    def register():
        if g.user is not None:
            return redirect(url_for("index"))

        if request.method == "POST":
            full_name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            phone = request.form.get("phone", "").strip()
            password = request.form.get("password", "")
            confirm_password = request.form.get("confirm_password", "")

            errors = []
            if len(full_name) < 2 or len(full_name) > 100:
                errors.append("Please enter your full name (2 to 100 characters).")
            if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
                errors.append("Please enter a valid email address.")
            if not re.match(r"^[+\d\s\-()]{7,20}$", phone):
                errors.append("Please enter a valid contact phone number.")
            if len(password) < 6:
                errors.append("Password must be at least 6 characters long.")
            if password != confirm_password:
                errors.append("Passwords do not match.")

            if not errors:
                existing = g.db.execute(
                    "SELECT id FROM users WHERE email = ?", (email,)
                ).fetchone()
                if existing is not None:
                    errors.append("An account with this email is already registered.")

            if errors:
                for msg in errors:
                    flash(msg, "danger")
                return render_template(
                    "register.html",
                    full_name=full_name,
                    email=email,
                    phone=phone,
                )

            cur = g.db.execute(
                """
                INSERT INTO users (full_name, email, phone, password_hash, role)
                VALUES (?, ?, ?, ?, 'customer')
                """,
                (full_name, email, phone, generate_password_hash(password)),
            )
            g.db.commit()

            session.clear()
            session["user_id"] = cur.lastrowid
            session["_csrf_token"] = secrets.token_urlsafe(24)
            flash(f"Welcome to Blissful Adobe, {full_name}!", "success")
            return redirect(url_for("index"))

        return render_template("register.html")

    @application.route("/login", methods=["GET", "POST"])
    def login():
        if g.user is not None:
            return redirect(url_for("index"))

        next_url = request.args.get("next") or request.form.get("next")
        if request.method == "POST":
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")

            user = g.db.execute(
                "SELECT * FROM users WHERE email = ?", (email,)
            ).fetchone()
            if user is None or not check_password_hash(user["password_hash"], password):
                flash("Invalid email or password. Please try again.", "danger")
                return render_template("login.html", email=email, next_url=next_url)

            session.clear()
            session["user_id"] = user["id"]
            session["_csrf_token"] = secrets.token_urlsafe(24)
            flash(f"Welcome back, {user['full_name']}.", "success")

            if user["role"] == "admin" and not next_url:
                return redirect(url_for("admin_dashboard"))
            return redirect(_safe_next_url(next_url))

        return render_template("login.html", next_url=next_url)

    @application.route("/logout", methods=["POST"])
    def logout():
        session.clear()
        flash("You have been signed out.", "info")
        return redirect(url_for("index"))

    # ------------------------------------------------------------------
    # Booking & Payment Verification Routes
    # ------------------------------------------------------------------
    @application.route("/book/<int:room_id>", methods=["GET", "POST"])
    @login_required
    def book_room(room_id: int):
        room = g.db.execute(
            """
            SELECT r.*, h.name AS hotel_name, h.city AS hotel_city, h.address AS hotel_address
            FROM rooms r
            JOIN hotels h ON h.id = r.hotel_id
            WHERE r.id = ?
            """,
            (room_id,),
        ).fetchone()
        if room is None:
            flash("Selected room was not found.", "danger")
            return redirect(url_for("index"))

        default_ci, default_co = _default_dates()
        if request.method == "GET":
            check_in_str = request.args.get("check_in", default_ci).strip() or default_ci
            check_out_str = request.args.get("check_out", default_co).strip() or default_co
            guests_raw = request.args.get("guests", "1").strip() or "1"
            try:
                guests = max(1, min(room["capacity"], int(guests_raw)))
            except ValueError:
                guests = 1

            _, _, nights, err = _parse_stay_dates(
                check_in_str, check_out_str, require_future_checkin=True
            )
            if err:
                flash(err, "warning")
                check_in_str, check_out_str = default_ci, default_co
                _, _, nights, _ = _parse_stay_dates(check_in_str, check_out_str)

            is_avail, reason = _check_room_availability(
                g.db, room_id, check_in_str, check_out_str
            )
            subtotal, tax_amount, total_amount = _calculate_pricing(
                room["price_per_night"], nights
            )
            return render_template(
                "book_room.html",
                room=room,
                check_in=check_in_str,
                check_out=check_out_str,
                guests=guests,
                nights=nights,
                subtotal=subtotal,
                tax_amount=tax_amount,
                total_amount=total_amount,
                is_available=is_avail,
                availability_reason=reason,
                payment_methods=ALLOWED_PAYMENT_METHODS,
                netbanking_banks=NETBANKING_BANKS,
            )

        # POST: Validate inputs & atomically hold room before verification/settlement
        check_in_str = request.form.get("check_in", "").strip()
        check_out_str = request.form.get("check_out", "").strip()
        guests_raw = request.form.get("guests", "1").strip()
        contact_name = (request.form.get("contact_name") or g.user["full_name"]).strip()
        contact_email = (request.form.get("contact_email") or g.user["email"]).strip().lower()
        contact_phone = (request.form.get("contact_phone") or g.user["phone"]).strip()
        payment_method = request.form.get("payment_method", "").strip()
        card_number = re.sub(r"\D", "", request.form.get("card_number", ""))
        card_expiry = request.form.get("card_expiry", "").strip()
        card_cvv = re.sub(r"\D", "", request.form.get("card_cvv", ""))
        upi_id = request.form.get("upi_id", "").strip()
        netbanking_bank = request.form.get("netbanking_bank", "").strip()
        special_requests = request.form.get("special_requests", "").strip()[:500]

        errors = []
        if len(contact_name) < 2 or len(contact_name) > 100:
            errors.append("Please enter a valid primary guest name.")
        if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", contact_email):
            errors.append("Please enter a valid guest contact email.")
        if not re.match(r"^[+\d\s\-()]{7,20}$", contact_phone):
            errors.append("Please enter a valid guest contact phone number.")
        _, _, nights, date_err = _parse_stay_dates(
            check_in_str, check_out_str, require_future_checkin=True
        )
        if date_err:
            errors.append(date_err)

        try:
            guests = int(guests_raw)
        except ValueError:
            guests = 0

        if guests < 1 or guests > room["capacity"]:
            errors.append(f"Guest count must be between 1 and {room['capacity']} for this room.")

        if payment_method not in ALLOWED_PAYMENT_METHODS:
            errors.append("Please choose a valid payment method.")

        card_last4 = ""
        if payment_method in ("Credit Card", "Debit Card"):
            if not _luhn_valid(card_number):
                errors.append("Please enter a valid card number (Luhn verification failed).")
            if not _expiry_valid(card_expiry):
                errors.append("Card expiry must be a valid future date in MM/YY format.")
            if len(card_cvv) not in (3, 4):
                errors.append("Please enter a valid 3 or 4 digit CVV.")
            card_last4 = card_number[-4:] if len(card_number) >= 4 else ""
        elif payment_method == "UPI":
            if not re.match(r"^[\w.\-]{2,}@[a-zA-Z]{2,}$", upi_id):
                errors.append("Please enter a valid UPI ID (e.g. name@okbank).")
        elif payment_method == "Net Banking":
            if netbanking_bank not in NETBANKING_BANKS:
                errors.append("Please select a valid bank for Net Banking.")

        if errors:
            for msg in errors:
                flash(msg, "danger")
            safe_nights = nights if nights > 0 else 1
            subtotal, tax_amount, total_amount = _calculate_pricing(
                room["price_per_night"], safe_nights
            )
            return render_template(
                "book_room.html",
                room=room,
                check_in=check_in_str or default_ci,
                check_out=check_out_str or default_co,
                guests=max(1, min(room["capacity"], guests or 1)),
                nights=safe_nights,
                subtotal=subtotal,
                tax_amount=tax_amount,
                total_amount=total_amount,
                is_available=True,
                availability_reason="Available",
                payment_methods=ALLOWED_PAYMENT_METHODS,
                netbanking_banks=NETBANKING_BANKS,
                selected_method=payment_method,
                selected_bank=netbanking_bank,
                special_requests=special_requests,
                contact_name=contact_name,
                contact_email=contact_email,
                contact_phone=contact_phone,
            )

        subtotal, tax_amount, total_amount = _calculate_pricing(
            room["price_per_night"], nights
        )

        # Hold booking in 'Pending' state until front-desk settlement or online verification succeeds
        try:
            g.db.execute("BEGIN IMMEDIATE")
            is_avail, reason = _check_room_availability(
                g.db, room_id, check_in_str, check_out_str
            )
            if not is_avail:
                g.db.rollback()
                flash(f"Sorry, this room cannot be booked: {reason}", "danger")
                return redirect(
                    url_for(
                        "hotel_detail",
                        hotel_id=room["hotel_id"],
                        check_in=check_in_str,
                        check_out=check_out_str,
                        guests=guests,
                    )
                )

            booking_ref = _generate_booking_ref(g.db)
            cur = g.db.execute(
                """
                INSERT INTO bookings (
                    booking_ref, user_id, hotel_id, room_id, check_in, check_out,
                    guests, nights, subtotal, tax_amount, total_amount, status,
                    special_requests, contact_name, contact_email, contact_phone
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?, ?)
                """,
                (
                    booking_ref,
                    g.user["id"],
                    room["hotel_id"],
                    room_id,
                    check_in_str,
                    check_out_str,
                    guests,
                    nights,
                    subtotal,
                    tax_amount,
                    total_amount,
                    special_requests,
                    contact_name,
                    contact_email,
                    contact_phone,
                ),
            )
            booking_id = cur.lastrowid
            txn_id = f"TXN-BA-{secrets.token_hex(4).upper()}"
            g.db.execute(
                """
                INSERT INTO payments (
                    booking_id, user_id, amount, payment_method, transaction_id, card_last4, payment_status
                ) VALUES (?, ?, ?, ?, ?, ?, 'Pending')
                """,
                (
                    booking_id,
                    g.user["id"],
                    total_amount,
                    payment_method,
                    txn_id,
                    card_last4,
                ),
            )
            g.db.commit()
        except sqlite3.Error:
            g.db.rollback()
            flash("An unexpected error occurred while saving your booking.", "danger")
            return redirect(url_for("hotel_detail", hotel_id=room["hotel_id"]))

        if payment_method == "Pay at Hotel":
            flash(
                f"Reservation {booking_ref} held with Pay at Hotel (payment remains Pending until check-in).",
                "info",
            )
            return redirect(url_for("booking_receipt", booking_ref=booking_ref))

        otp_map = session.get("pending_payment_otps", {})
        otp_map[booking_ref] = f"{secrets.randbelow(900000) + 100000}"
        session["pending_payment_otps"] = otp_map
        return redirect(url_for("verify_payment", booking_ref=booking_ref))

    @application.route("/payment/verify/<booking_ref>", methods=["GET", "POST"])
    @login_required
    def verify_payment(booking_ref: str):
        booking = g.db.execute(
            """
            SELECT b.*, h.name AS hotel_name, h.city AS hotel_city,
                   r.room_number, r.room_type,
                   p.id AS payment_id, p.payment_method, p.transaction_id,
                   p.card_last4, p.payment_status
            FROM bookings b
            JOIN hotels h ON h.id = b.hotel_id
            JOIN rooms r ON r.id = b.room_id
            JOIN payments p ON p.booking_id = b.id
            WHERE b.booking_ref = ?
            """,
            (booking_ref,),
        ).fetchone()
        if booking is None:
            flash("Booking reference not found.", "danger")
            return redirect(url_for("my_bookings"))

        if booking["user_id"] != g.user["id"] and g.user["role"] != "admin":
            flash("You are not authorized to verify this payment.", "danger")
            return redirect(url_for("my_bookings"))

        if booking["payment_status"] != "Pending" or booking["status"] == "Cancelled":
            return redirect(url_for("booking_receipt", booking_ref=booking_ref))

        otp_map = session.get("pending_payment_otps", {})
        demo_otp = otp_map.get(booking_ref)
        if not demo_otp:
            demo_otp = f"{secrets.randbelow(900000) + 100000}"
            otp_map[booking_ref] = demo_otp
            session["pending_payment_otps"] = otp_map

        if request.method == "POST":
            action = request.form.get("action", "verify")
            if action == "abort":
                g.db.execute(
                    "UPDATE bookings SET status = 'Cancelled' WHERE id = ?",
                    (booking["id"],),
                )
                g.db.execute(
                    "UPDATE payments SET payment_status = 'Cancelled' WHERE id = ?",
                    (booking["payment_id"],),
                )
                g.db.commit()
                otp_map.pop(booking_ref, None)
                session["pending_payment_otps"] = otp_map
                flash(
                    f"Payment aborted. Reservation {booking_ref} was cancelled and the room was released.",
                    "info",
                )
                return redirect(url_for("my_bookings"))

            submitted_otp = request.form.get("otp_code", "").strip()
            if not submitted_otp or not secrets.compare_digest(submitted_otp, demo_otp):
                flash(
                    "Invalid verification code. Enter the 6-digit sandbox verification code shown below.",
                    "danger",
                )
                return render_template(
                    "verify_payment.html", booking=booking, demo_otp=demo_otp
                )

            g.db.execute(
                "UPDATE payments SET payment_status = 'Paid', paid_at = CURRENT_TIMESTAMP WHERE id = ?",
                (booking["payment_id"],),
            )
            g.db.execute(
                "UPDATE bookings SET status = 'Confirmed' WHERE id = ?",
                (booking["id"],),
            )
            g.db.commit()
            otp_map.pop(booking_ref, None)
            session["pending_payment_otps"] = otp_map

            flash(
                f"Sandbox payment verified! Reservation {booking_ref} is now Confirmed.",
                "success",
            )
            return redirect(url_for("booking_receipt", booking_ref=booking_ref))

        return render_template("verify_payment.html", booking=booking, demo_otp=demo_otp)

    @application.route("/booking/<booking_ref>")
    @login_required
    def booking_receipt(booking_ref: str):
        booking = g.db.execute(
            """
            SELECT b.*,
                   h.name AS hotel_name, h.city AS hotel_city, h.address AS hotel_address,
                   h.checkin_time, h.checkout_time,
                   r.room_number, r.room_type, r.bed_type, r.price_per_night,
                   COALESCE(NULLIF(b.contact_name, ''), u.full_name) AS guest_name,
                   COALESCE(NULLIF(b.contact_email, ''), u.email) AS guest_email,
                   COALESCE(NULLIF(b.contact_phone, ''), u.phone) AS guest_phone,
                   p.payment_method, p.transaction_id, p.card_last4, p.payment_status, p.paid_at
            FROM bookings b
            JOIN hotels h ON h.id = b.hotel_id
            JOIN rooms r ON r.id = b.room_id
            JOIN users u ON u.id = b.user_id
            LEFT JOIN payments p ON p.booking_id = b.id
            WHERE b.booking_ref = ?
            """,
            (booking_ref,),
        ).fetchone()
        if booking is None:
            flash("Booking reference not found.", "danger")
            return redirect(url_for("my_bookings"))

        if booking["user_id"] != g.user["id"] and g.user["role"] != "admin":
            flash("You are not authorized to view that reservation.", "danger")
            return redirect(url_for("my_bookings"))

        return render_template("booking_receipt.html", booking=booking)

    @application.route("/my-bookings")
    @login_required
    def my_bookings():
        bookings = g.db.execute(
            """
            SELECT b.*,
                   h.name AS hotel_name, h.city AS hotel_city, h.image_url AS hotel_image,
                   r.room_number, r.room_type,
                   p.payment_method, p.payment_status, p.transaction_id
            FROM bookings b
            JOIN hotels h ON h.id = b.hotel_id
            JOIN rooms r ON r.id = b.room_id
            LEFT JOIN payments p ON p.booking_id = b.id
            WHERE b.user_id = ?
            ORDER BY b.created_at DESC, b.id DESC
            """,
            (g.user["id"],),
        ).fetchall()
        return render_template("my_bookings.html", bookings=bookings)

    @application.route("/booking/<booking_ref>/cancel", methods=["POST"])
    @login_required
    def cancel_booking(booking_ref: str):
        booking = g.db.execute(
            "SELECT * FROM bookings WHERE booking_ref = ?", (booking_ref,)
        ).fetchone()
        if booking is None:
            flash("Booking not found.", "danger")
            return redirect(url_for("my_bookings"))

        if booking["user_id"] != g.user["id"] and g.user["role"] != "admin":
            flash("Unauthorized cancellation attempt.", "danger")
            return redirect(url_for("my_bookings"))

        if booking["status"] not in ("Pending", "Confirmed"):
            flash(f"Cannot cancel a booking with status '{booking['status']}'.", "warning")
            return redirect(url_for("booking_receipt", booking_ref=booking_ref))

        g.db.execute(
            "UPDATE bookings SET status = 'Cancelled' WHERE id = ?", (booking["id"],)
        )
        g.db.execute(
            """
            UPDATE payments
            SET payment_status = CASE
                WHEN payment_status = 'Paid' THEN 'Refunded'
                ELSE 'Cancelled'
            END
            WHERE booking_id = ?
            """,
            (booking["id"],),
        )
        g.db.commit()
        flash(
            f"Booking {booking_ref} has been cancelled. Paid transactions are marked Refunded and unpaid holds Cancelled.",
            "info",
        )
        next_target = request.form.get("redirect_to")
        if next_target == "admin":
            return redirect(url_for("admin_bookings"))
        return redirect(url_for("my_bookings"))

    # ------------------------------------------------------------------
    # Administrator Management Routes
    # ------------------------------------------------------------------
    @application.route("/admin")
    @admin_required
    def admin_dashboard():
        today_iso = date.today().isoformat()
        total_hotels = g.db.execute("SELECT COUNT(*) FROM hotels").fetchone()[0]
        total_rooms = g.db.execute("SELECT COUNT(*) FROM rooms").fetchone()[0]
        total_customers = g.db.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'customer'"
        ).fetchone()[0]
        operational_rooms = g.db.execute(
            "SELECT COUNT(*) FROM rooms WHERE is_available = 1"
        ).fetchone()[0]
        occupied_rooms = g.db.execute(
            """
            SELECT COUNT(DISTINCT room_id) FROM bookings
            WHERE status IN ('Confirmed', 'Checked-In')
              AND check_in <= ? AND check_out > ?
            """,
            (today_iso, today_iso),
        ).fetchone()[0]
        available_rooms = max(0, operational_rooms - occupied_rooms)
        total_bookings = g.db.execute("SELECT COUNT(*) FROM bookings").fetchone()[0]
        active_bookings = g.db.execute(
            "SELECT COUNT(*) FROM bookings WHERE status IN ('Pending', 'Confirmed', 'Checked-In')"
        ).fetchone()[0]
        confirmed_revenue = g.db.execute(
            """
            SELECT COALESCE(SUM(total_amount), 0) FROM bookings
            WHERE status IN ('Confirmed', 'Checked-In', 'Completed')
            """
        ).fetchone()[0]
        collected_revenue = g.db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE payment_status = 'Paid'"
        ).fetchone()[0]
        pending_revenue = g.db.execute(
            "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE payment_status = 'Pending'"
        ).fetchone()[0]

        stats = {
            "total_hotels": total_hotels,
            "total_rooms": total_rooms,
            "total_customers": total_customers,
            "operational_rooms": operational_rooms,
            "available_rooms": available_rooms,
            "occupied_rooms": occupied_rooms,
            "total_bookings": total_bookings,
            "active_bookings": active_bookings,
            "confirmed_revenue": confirmed_revenue,
            "collected_revenue": collected_revenue,
            "pending_revenue": pending_revenue,
        }

        recent_bookings = g.db.execute(
            """
            SELECT b.*, h.name AS hotel_name, r.room_number, r.room_type,
                   u.full_name AS guest_name, p.payment_status, p.payment_method
            FROM bookings b
            JOIN hotels h ON h.id = b.hotel_id
            JOIN rooms r ON r.id = b.room_id
            JOIN users u ON u.id = b.user_id
            LEFT JOIN payments p ON p.booking_id = b.id
            ORDER BY b.created_at DESC, b.id DESC
            LIMIT 8
            """
        ).fetchall()

        return render_template(
            "admin/dashboard.html", stats=stats, recent_bookings=recent_bookings
        )

    @application.route("/admin/hotels", methods=["GET", "POST"])
    @admin_required
    def admin_hotels():
        if request.method == "POST":
            name = request.form.get("name", "").strip()
            city = request.form.get("city", "").strip()
            address = request.form.get("address", "").strip()
            description = request.form.get("description", "").strip()
            amenities = request.form.get("amenities", "").strip()
            image_url = request.form.get("image_url", HOTEL_IMAGE_CHOICES[0][0]).strip()
            checkin_time = (request.form.get("checkin_time") or "2:00 PM").strip()
            checkout_time = (request.form.get("checkout_time") or "11:00 AM").strip()
            policies = (
                request.form.get("policies")
                or "Valid photo ID required at check-in. Complimentary cancellation prior to arrival."
            ).strip()
            try:
                rating = max(1.0, min(5.0, float(request.form.get("rating", "4.5"))))
            except ValueError:
                rating = 4.5

            if not all([name, city, address, description, amenities]):
                flash("All hotel fields are required.", "danger")
            else:
                cur = g.db.execute(
                    """
                    INSERT INTO hotels (
                        name, city, address, description, rating, amenities,
                        image_url, checkin_time, checkout_time, policies
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        city,
                        address,
                        description,
                        rating,
                        amenities,
                        image_url,
                        checkin_time,
                        checkout_time,
                        policies,
                    ),
                )
                new_hotel_id = cur.lastrowid
                g.db.executemany(
                    "INSERT INTO hotel_images (hotel_id, image_url, caption) VALUES (?, ?, ?)",
                    [
                        (new_hotel_id, image_url, f"{name} — Exterior"),
                        (new_hotel_id, "/static/images/hero-resort.png", "Evening Courtyard"),
                        (new_hotel_id, "/static/images/room-deluxe.png", "Deluxe Room"),
                    ],
                )
                g.db.commit()
                flash(f"Hotel '{name}' added successfully.", "success")
                return redirect(url_for("admin_hotels"))

        search_q = request.args.get("q", "").strip()
        city_filter = request.args.get("city", "").strip()
        sql = """
            SELECT h.*,
                   COUNT(r.id) AS room_count,
                   SUM(CASE WHEN r.is_available = 1 THEN 1 ELSE 0 END) AS open_room_count
            FROM hotels h
            LEFT JOIN rooms r ON r.hotel_id = h.id
            WHERE 1=1
        """
        params: list = []
        if search_q:
            like_q = f"%{search_q.lower()}%"
            sql += " AND (LOWER(h.name) LIKE ? OR LOWER(h.city) LIKE ? OR LOWER(h.address) LIKE ?)"
            params.extend([like_q, like_q, like_q])
        if city_filter:
            sql += " AND LOWER(h.city) = ?"
            params.append(city_filter.lower())
        sql += " GROUP BY h.id ORDER BY h.id DESC"

        hotels = g.db.execute(sql, params).fetchall()
        cities = [
            row["city"]
            for row in g.db.execute("SELECT DISTINCT city FROM hotels ORDER BY city").fetchall()
        ]
        return render_template(
            "admin/hotels.html",
            hotels=hotels,
            cities=cities,
            search_q=search_q,
            city_filter=city_filter,
            image_choices=HOTEL_IMAGE_CHOICES,
        )

    @application.route("/admin/hotels/<int:hotel_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_edit_hotel(hotel_id: int):
        hotel = g.db.execute("SELECT * FROM hotels WHERE id = ?", (hotel_id,)).fetchone()
        if hotel is None:
            flash("Hotel not found.", "danger")
            return redirect(url_for("admin_hotels"))

        if request.method == "POST":
            name = request.form.get("name", "").strip()
            city = request.form.get("city", "").strip()
            address = request.form.get("address", "").strip()
            description = request.form.get("description", "").strip()
            amenities = request.form.get("amenities", "").strip()
            image_url = request.form.get("image_url", hotel["image_url"]).strip()
            checkin_time = (request.form.get("checkin_time") or hotel["checkin_time"]).strip()
            checkout_time = (request.form.get("checkout_time") or hotel["checkout_time"]).strip()
            policies = (request.form.get("policies") or hotel["policies"]).strip()
            try:
                rating = max(1.0, min(5.0, float(request.form.get("rating", hotel["rating"]))))
            except ValueError:
                rating = hotel["rating"]

            if not all([name, city, address, description, amenities]):
                flash("All hotel fields are required.", "danger")
            else:
                g.db.execute(
                    """
                    UPDATE hotels
                    SET name = ?, city = ?, address = ?, description = ?,
                        rating = ?, amenities = ?, image_url = ?,
                        checkin_time = ?, checkout_time = ?, policies = ?
                    WHERE id = ?
                    """,
                    (
                        name,
                        city,
                        address,
                        description,
                        rating,
                        amenities,
                        image_url,
                        checkin_time,
                        checkout_time,
                        policies,
                        hotel_id,
                    ),
                )
                g.db.commit()
                flash(f"Updated '{name}'.", "success")
                return redirect(url_for("admin_hotels"))

        return render_template(
            "admin/edit_hotel.html",
            hotel=hotel,
            image_choices=HOTEL_IMAGE_CHOICES,
        )

    @application.route("/admin/hotels/<int:hotel_id>/delete", methods=["POST"])
    @admin_required
    def admin_delete_hotel(hotel_id: int):
        active_count = g.db.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE hotel_id = ? AND status IN ('Pending', 'Confirmed', 'Checked-In')
            """,
            (hotel_id,),
        ).fetchone()[0]
        if active_count > 0:
            flash(
                "Cannot delete a hotel with active reservations. Cancel or complete them first.",
                "warning",
            )
            return redirect(url_for("admin_hotels"))

        g.db.execute("DELETE FROM hotels WHERE id = ?", (hotel_id,))
        g.db.commit()
        flash("Hotel deleted.", "info")
        return redirect(url_for("admin_hotels"))

    @application.route("/admin/rooms", methods=["GET", "POST"])
    @admin_required
    def admin_rooms():
        if request.method == "POST":
            hotel_id = request.form.get("hotel_id", type=int)
            room_number = request.form.get("room_number", "").strip()
            room_type = request.form.get("room_type", "").strip()
            bed_type = request.form.get("bed_type", "").strip()
            amenities = request.form.get("amenities", "").strip()
            description = request.form.get("description", "").strip()
            image_url = request.form.get("image_url", ROOM_IMAGE_CHOICES[0][0]).strip()
            is_available = 1 if request.form.get("is_available") == "1" else 0
            try:
                price_per_night = float(request.form.get("price_per_night", "0"))
                capacity = int(request.form.get("capacity", "2"))
            except ValueError:
                price_per_night = 0
                capacity = 0

            if (
                not all([hotel_id, room_number, room_type, bed_type, amenities, description])
                or price_per_night <= 0
                or capacity <= 0
            ):
                flash("Please fill in all room fields with valid price and capacity.", "danger")
            else:
                try:
                    g.db.execute(
                        """
                        INSERT INTO rooms (
                            hotel_id, room_number, room_type, price_per_night, capacity,
                            bed_type, amenities, description, is_available, image_url
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            hotel_id,
                            room_number,
                            room_type,
                            price_per_night,
                            capacity,
                            bed_type,
                            amenities,
                            description,
                            is_available,
                            image_url,
                        ),
                    )
                    g.db.commit()
                    flash(f"Room {room_number} ({room_type}) added.", "success")
                    return redirect(url_for("admin_rooms"))
                except sqlite3.IntegrityError:
                    flash(
                        f"Room number {room_number} already exists in the selected hotel.",
                        "danger",
                    )

        hotel_filter = request.args.get("hotel_id", type=int)
        availability_filter = request.args.get("availability", "").strip()
        search_q = request.args.get("q", "").strip()

        hotels = g.db.execute("SELECT id, name, city FROM hotels ORDER BY name").fetchall()
        sql = """
            SELECT r.*, h.name AS hotel_name, h.city AS hotel_city
            FROM rooms r
            JOIN hotels h ON h.id = r.hotel_id
            WHERE 1=1
        """
        params: list = []
        if hotel_filter:
            sql += " AND r.hotel_id = ?"
            params.append(hotel_filter)
        if availability_filter in ("0", "1"):
            sql += " AND r.is_available = ?"
            params.append(int(availability_filter))
        if search_q:
            like_q = f"%{search_q.lower()}%"
            sql += " AND (LOWER(r.room_number) LIKE ? OR LOWER(r.room_type) LIKE ? OR LOWER(h.name) LIKE ?)"
            params.extend([like_q, like_q, like_q])
        sql += " ORDER BY h.name, r.room_number"
        rooms = g.db.execute(sql, params).fetchall()

        return render_template(
            "admin/rooms.html",
            rooms=rooms,
            hotels=hotels,
            hotel_filter=hotel_filter,
            availability_filter=availability_filter,
            search_q=search_q,
            image_choices=ROOM_IMAGE_CHOICES,
        )

    @application.route("/admin/rooms/<int:room_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_edit_room(room_id: int):
        room = g.db.execute("SELECT * FROM rooms WHERE id = ?", (room_id,)).fetchone()
        if room is None:
            flash("Room not found.", "danger")
            return redirect(url_for("admin_rooms"))

        hotels = g.db.execute("SELECT id, name, city FROM hotels ORDER BY name").fetchall()
        if request.method == "POST":
            hotel_id = request.form.get("hotel_id", type=int)
            room_number = request.form.get("room_number", "").strip()
            room_type = request.form.get("room_type", "").strip()
            bed_type = request.form.get("bed_type", "").strip()
            amenities = request.form.get("amenities", "").strip()
            description = request.form.get("description", "").strip()
            image_url = request.form.get("image_url", room["image_url"]).strip()
            is_available = 1 if request.form.get("is_available") == "1" else 0
            try:
                price_per_night = float(request.form.get("price_per_night", "0"))
                capacity = int(request.form.get("capacity", "2"))
            except ValueError:
                price_per_night = 0
                capacity = 0

            if (
                not all([hotel_id, room_number, room_type, bed_type, amenities, description])
                or price_per_night <= 0
                or capacity <= 0
            ):
                flash("Please provide valid room details.", "danger")
            else:
                try:
                    g.db.execute(
                        """
                        UPDATE rooms
                        SET hotel_id = ?, room_number = ?, room_type = ?, price_per_night = ?,
                            capacity = ?, bed_type = ?, amenities = ?, description = ?,
                            is_available = ?, image_url = ?
                        WHERE id = ?
                        """,
                        (
                            hotel_id,
                            room_number,
                            room_type,
                            price_per_night,
                            capacity,
                            bed_type,
                            amenities,
                            description,
                            is_available,
                            image_url,
                            room_id,
                        ),
                    )
                    g.db.commit()
                    flash(f"Room {room_number} updated.", "success")
                    return redirect(url_for("admin_rooms"))
                except sqlite3.IntegrityError:
                    flash("Room number already exists for that hotel.", "danger")

        return render_template(
            "admin/edit_room.html",
            room=room,
            hotels=hotels,
            image_choices=ROOM_IMAGE_CHOICES,
        )

    @application.route("/admin/rooms/<int:room_id>/toggle", methods=["POST"])
    @admin_required
    def admin_toggle_room(room_id: int):
        room = g.db.execute(
            "SELECT id, is_available, room_number FROM rooms WHERE id = ?", (room_id,)
        ).fetchone()
        if room is not None:
            new_state = 0 if room["is_available"] else 1
            g.db.execute("UPDATE rooms SET is_available = ? WHERE id = ?", (new_state, room_id))
            g.db.commit()
            state_label = "Available" if new_state else "Maintenance"
            flash(f"Room {room['room_number']} marked as {state_label}.", "info")
        return redirect(url_for("admin_rooms"))

    @application.route("/admin/rooms/<int:room_id>/price", methods=["POST"])
    @admin_required
    def admin_update_room_price(room_id: int):
        room = g.db.execute(
            "SELECT id, room_number FROM rooms WHERE id = ?", (room_id,)
        ).fetchone()
        if room is None:
            flash("Room not found.", "danger")
            return redirect(url_for("admin_rooms"))
        try:
            new_price = float(request.form.get("price_per_night", "0"))
        except ValueError:
            new_price = 0
        if new_price <= 0 or new_price > 500000:
            flash("Room rate must be greater than ₹0 and at most ₹500,000.", "danger")
            return redirect(url_for("admin_rooms"))
        g.db.execute(
            "UPDATE rooms SET price_per_night = ? WHERE id = ?", (round(new_price, 2), room_id)
        )
        g.db.commit()
        flash(f"Updated Room {room['room_number']} nightly rate to ₹{new_price:,.2f}.", "success")
        return redirect(url_for("admin_rooms"))

    @application.route("/admin/rooms/<int:room_id>/delete", methods=["POST"])
    @admin_required
    def admin_delete_room(room_id: int):
        active_count = g.db.execute(
            """
            SELECT COUNT(*) FROM bookings
            WHERE room_id = ? AND status IN ('Pending', 'Confirmed', 'Checked-In')
            """,
            (room_id,),
        ).fetchone()[0]
        if active_count > 0:
            flash("Cannot delete a room with active bookings.", "warning")
            return redirect(url_for("admin_rooms"))

        g.db.execute("DELETE FROM rooms WHERE id = ?", (room_id,))
        g.db.commit()
        flash("Room removed.", "info")
        return redirect(url_for("admin_rooms"))

    @application.route("/admin/bookings")
    @admin_required
    def admin_bookings():
        status_filter = request.args.get("status", "").strip()
        search_q = request.args.get("q", "").strip()

        sql = """
            SELECT b.*,
                   h.name AS hotel_name, h.city AS hotel_city,
                   r.room_number, r.room_type,
                   u.full_name AS guest_name, u.email AS guest_email, u.phone AS guest_phone,
                   p.payment_method, p.payment_status, p.transaction_id
            FROM bookings b
            JOIN hotels h ON h.id = b.hotel_id
            JOIN rooms r ON r.id = b.room_id
            JOIN users u ON u.id = b.user_id
            LEFT JOIN payments p ON p.booking_id = b.id
            WHERE 1=1
        """
        params: list = []
        if status_filter and status_filter in ALLOWED_BOOKING_STATUSES:
            sql += " AND b.status = ?"
            params.append(status_filter)
        if search_q:
            like_q = f"%{search_q.lower()}%"
            sql += " AND (LOWER(b.booking_ref) LIKE ? OR LOWER(u.full_name) LIKE ? OR LOWER(h.name) LIKE ?)"
            params.extend([like_q, like_q, like_q])
        sql += " ORDER BY b.created_at DESC, b.id DESC"

        bookings = g.db.execute(sql, params).fetchall()
        return render_template(
            "admin/bookings.html",
            bookings=bookings,
            status_filter=status_filter,
            search_q=search_q,
            allowed_statuses=ALLOWED_BOOKING_STATUSES,
        )

    @application.route("/admin/bookings/<int:booking_id>/status", methods=["POST"])
    @admin_required
    def admin_update_booking_status(booking_id: int):
        new_status = request.form.get("status", "").strip()
        payment_action = request.form.get("payment_action", "").strip()

        booking = g.db.execute("SELECT * FROM bookings WHERE id = ?", (booking_id,)).fetchone()
        if booking is None:
            flash("Booking not found.", "danger")
            return redirect(url_for("admin_bookings"))

        if new_status in ALLOWED_BOOKING_STATUSES:
            g.db.execute(
                "UPDATE bookings SET status = ? WHERE id = ?", (new_status, booking_id)
            )
            if new_status == "Cancelled":
                g.db.execute(
                    """
                    UPDATE payments
                    SET payment_status = CASE
                        WHEN payment_status = 'Paid' THEN 'Refunded'
                        ELSE 'Cancelled'
                    END
                    WHERE booking_id = ?
                    """,
                    (booking_id,),
                )
            flash(f"Reservation {booking['booking_ref']} updated to {new_status}.", "success")

        if payment_action == "mark_paid":
            g.db.execute(
                "UPDATE payments SET payment_status = 'Paid', paid_at = CURRENT_TIMESTAMP WHERE booking_id = ?",
                (booking_id,),
            )
            if booking["status"] == "Pending":
                g.db.execute(
                    "UPDATE bookings SET status = 'Confirmed' WHERE id = ?",
                    (booking_id,),
                )
            flash(f"Payment recorded for {booking['booking_ref']}.", "success")

        g.db.commit()
        return redirect(url_for("admin_bookings"))

    @application.route("/admin/payments")
    @admin_required
    def admin_payments():
        status_filter = request.args.get("status", "").strip()
        method_filter = request.args.get("method", "").strip()
        search_q = request.args.get("q", "").strip()

        sql = """
            SELECT p.*,
                   b.booking_ref, b.status AS booking_status, b.check_in, b.check_out,
                   h.name AS hotel_name,
                   u.full_name AS guest_name, u.email AS guest_email
            FROM payments p
            JOIN bookings b ON b.id = p.booking_id
            JOIN hotels h ON h.id = b.hotel_id
            JOIN users u ON u.id = p.user_id
            WHERE 1=1
        """
        params: list = []
        if status_filter and status_filter in ALLOWED_PAYMENT_STATUSES:
            sql += " AND p.payment_status = ?"
            params.append(status_filter)
        if method_filter and method_filter in ALLOWED_PAYMENT_METHODS:
            sql += " AND p.payment_method = ?"
            params.append(method_filter)
        if search_q:
            like_q = f"%{search_q.lower()}%"
            sql += " AND (LOWER(p.transaction_id) LIKE ? OR LOWER(b.booking_ref) LIKE ? OR LOWER(u.full_name) LIKE ?)"
            params.extend([like_q, like_q, like_q])
        sql += " ORDER BY p.paid_at DESC, p.id DESC"

        payments = g.db.execute(sql, params).fetchall()
        totals = {
            "paid": g.db.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE payment_status = 'Paid'"
            ).fetchone()[0],
            "pending": g.db.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE payment_status = 'Pending'"
            ).fetchone()[0],
            "refunded": g.db.execute(
                "SELECT COALESCE(SUM(amount), 0) FROM payments WHERE payment_status = 'Refunded'"
            ).fetchone()[0],
        }

        return render_template(
            "admin/payments.html",
            payments=payments,
            totals=totals,
            status_filter=status_filter,
            method_filter=method_filter,
            search_q=search_q,
            allowed_payment_statuses=ALLOWED_PAYMENT_STATUSES,
            allowed_payment_methods=ALLOWED_PAYMENT_METHODS,
        )

    @application.route("/admin/payments/<int:payment_id>/update", methods=["POST"])
    @admin_required
    def admin_update_payment(payment_id: int):
        new_status = request.form.get("payment_status", "").strip()
        payment = g.db.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone()
        if payment is None or new_status not in ALLOWED_PAYMENT_STATUSES:
            flash("Invalid payment update request.", "danger")
            return redirect(url_for("admin_payments"))

        g.db.execute(
            "UPDATE payments SET payment_status = ?, paid_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_status, payment_id),
        )
        if new_status == "Paid":
            g.db.execute(
                "UPDATE bookings SET status = 'Confirmed' WHERE id = ? AND status = 'Pending'",
                (payment["booking_id"],),
            )
        elif new_status in ("Refunded", "Cancelled"):
            g.db.execute(
                "UPDATE bookings SET status = 'Cancelled' WHERE id = ? AND status IN ('Pending', 'Confirmed')",
                (payment["booking_id"],),
            )
        g.db.commit()
        flash(f"Payment {payment['transaction_id']} updated to {new_status}.", "success")
        return redirect(url_for("admin_payments"))

    @application.route("/admin/customers")
    @admin_required
    def admin_customers():
        search_q = request.args.get("q", "").strip()
        sql = """
            SELECT u.id, u.full_name, u.email, u.phone, u.created_at,
                   COUNT(b.id) AS booking_count,
                   COALESCE(SUM(CASE WHEN b.status IN ('Confirmed', 'Checked-In', 'Completed') THEN b.total_amount ELSE 0 END), 0) AS total_spent
            FROM users u
            LEFT JOIN bookings b ON b.user_id = u.id
            WHERE u.role = 'customer'
        """
        params: list = []
        if search_q:
            like_q = f"%{search_q.lower()}%"
            sql += " AND (LOWER(u.full_name) LIKE ? OR LOWER(u.email) LIKE ? OR LOWER(u.phone) LIKE ?)"
            params.extend([like_q, like_q, like_q])
        sql += " GROUP BY u.id ORDER BY u.created_at DESC, u.id DESC"

        customers = g.db.execute(sql, params).fetchall()
        return render_template("admin/customers.html", customers=customers, search_q=search_q)

    return application


app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="127.0.0.1", port=port, debug=False)
