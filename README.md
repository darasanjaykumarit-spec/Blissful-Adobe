# Blissful Adobe — Hotel Booking System

A Flask + SQLite web application for searching hotels, checking real-time room availability, completing reservations (with sandbox payment verification), and managing properties, rooms, bookings, payments, and customers via an admin portal.

## Project Structure

- `APP.PY/app.py` — Flask application, SQLite schema/migrations, seed data, booking & admin routes
- `APP.PY/test_app.py` — Automated `unittest` end-to-end test suite
- `APP.PY/requirements.txt` — Python dependencies (`Flask>=3.0.0`, `Werkzeug>=3.0.0`)
- `TEMPLATE/` — Jinja2 HTML templates and `static/` assets (CSS, JS, images)

## Quick Start

```bash
pip install -r APP.PY/requirements.txt
python APP.PY/app.py
```

By default the server listens on `http://127.0.0.1:5000` and initializes `APP.PY/blissful_adobe.db` automatically.

### Environment Variables (Optional)

- `BLISSFUL_ADOBE_SECRET` — Flask session secret key (set a strong random value in production)
- `BLISSFUL_ADOBE_DB` — Custom path for the SQLite database file
- `PORT` — HTTP port (defaults to `5000`)

## Running Tests

```bash
python -m unittest discover -s APP.PY -p "test_*.py" -v
```
