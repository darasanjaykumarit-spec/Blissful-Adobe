"""Automated test suite for the Blissful Adobe Hotel Booking System."""

import os
import re
import tempfile
import unittest
from datetime import date, timedelta

from app import create_app, get_db_connection


class BlissfulAdobeTestCase(unittest.TestCase):
    """End-to-end tests using an isolated temporary SQLite database."""

    def setUp(self) -> None:
        self.db_fd, self.db_path = tempfile.mkstemp(suffix=".db")
        os.close(self.db_fd)
        self.app = create_app(db_path=self.db_path)
        self.app.config["TESTING"] = True
        self.app.config["CSRF_ENABLED"] = False
        self.client = self.app.test_client()

        today = date.today()
        self.ci = (today + timedelta(days=15)).isoformat()
        self.co = (today + timedelta(days=18)).isoformat()

    def tearDown(self) -> None:
        if os.path.exists(self.db_path):
            os.remove(self.db_path)

    def _login(self, email: str, password: str):
        return self.client.post(
            "/login",
            data={"email": email, "password": password},
            follow_redirects=True,
        )

    def test_search_filters_sorting_rooms_and_testimonials(self) -> None:
        # Unfiltered homepage renders Popular Destinations and Guest Reviews & Testimonials
        home_resp = self.client.get("/")
        self.assertEqual(home_resp.status_code, 200)
        self.assertIn(b"Popular Destinations", home_resp.data)
        self.assertIn(b"Guest Reviews &amp; Testimonials", home_resp.data)

        # Filter by location, amenity, price range, rooms_needed, and sort
        resp = self.client.get(
            f"/?city=Goa&amenity=Infinity+Pool&min_price=5000&max_price=8000&rooms_needed=2&sort=price_asc&check_in={self.ci}&check_out={self.co}&guests=2"
        )
        self.assertEqual(resp.status_code, 200)
        listings_html = resp.data.split(b'<div class="card-grid">')[1].split(b"Guest Reviews &amp; Testimonials")[0]
        self.assertIn(b"Blissful Adobe Coastal Retreat", listings_html)
        self.assertNotIn(b"Blissful Adobe Lakefront Haveli", listings_html)
        self.assertIn(b"Book Now", listings_html)
        self.assertIn(b"View Details", listings_html)

        # Sorting by price_asc puts Munnar (starting ₹4,800) before Goa (₹5,200)
        sort_resp = self.client.get(f"/?sort=price_asc&check_in={self.ci}&check_out={self.co}")
        text = sort_resp.data.decode("utf-8")
        self.assertLess(
            text.index("Blissful Adobe Mist &amp; Canopy"),
            text.index("Blissful Adobe Coastal Retreat"),
        )

    def test_hotel_detail_gallery_policies_and_reviews(self) -> None:
        detail_resp = self.client.get(
            f"/hotel/1?check_in={self.ci}&check_out={self.co}&guests=2"
        )
        self.assertEqual(detail_resp.status_code, 200)
        self.assertIn(b"gallery-thumb", detail_resp.data)
        self.assertIn(b"Check-in Time", detail_resp.data)
        self.assertIn(b"From 2:00 PM", detail_resp.data)
        self.assertIn(b"Guest Ratings &amp; Reviews", detail_resp.data)

        # Submit a new review as logged-in customer
        self._login("guest@blissfuladobe.com", "guest123")
        rev_resp = self.client.post(
            "/hotel/1/review",
            data={
                "rating": "4",
                "title": "Wonderful sunset terrace",
                "comment": "Really enjoyed the calm courtyard and attentive room service throughout our stay.",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Thank you for sharing your review!", rev_resp.data)
        self.assertIn(b"Wonderful sunset terrace", rev_resp.data)

    def test_registration_login_and_csrf_protection(self) -> None:
        self.app.config["CSRF_ENABLED"] = True
        no_csrf = self.client.post(
            "/login",
            data={"email": "guest@blissfuladobe.com", "password": "guest123"},
        )
        self.assertEqual(no_csrf.status_code, 302)

        login_page = self.client.get("/login")
        match = re.search(rb'name="csrf_token" value="([^"]+)"', login_page.data)
        self.assertIsNotNone(match)
        token = match.group(1).decode("utf-8")

        ok_login = self.client.post(
            "/login",
            data={
                "csrf_token": token,
                "email": "guest@blissfuladobe.com",
                "password": "guest123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Welcome back, Priya Sharma.", ok_login.data)
        self.app.config["CSRF_ENABLED"] = False
        self.client.post("/logout")

        reg_resp = self.client.post(
            "/register",
            data={
                "full_name": "Ananya Verma",
                "email": "ananya@example.com",
                "phone": "+91 99001 22334",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=True,
        )
        self.assertEqual(reg_resp.status_code, 200)
        self.assertIn(b"Welcome to Blissful Adobe, Ananya Verma!", reg_resp.data)

        self.client.post("/logout")
        dup_resp = self.client.post(
            "/register",
            data={
                "full_name": "Ananya Duplicate",
                "email": "ananya@example.com",
                "phone": "+91 99001 22334",
                "password": "password123",
                "confirm_password": "password123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"already registered", dup_resp.data)

    def test_booking_contact_details_payment_verification_and_cancellation(self) -> None:
        self._login("guest@blissfuladobe.com", "guest123")

        api_resp = self.client.get(
            f"/api/availability?room_id=2&check_in={self.ci}&check_out={self.co}"
        )
        self.assertEqual(api_resp.status_code, 200)
        payload = api_resp.get_json()
        self.assertTrue(payload["available"])
        self.assertEqual(payload["total_amount"], 17472.0)

        # Invalid card (fails Luhn) must be rejected
        bad_card = self.client.post(
            "/book/2",
            data={
                "check_in": self.ci,
                "check_out": self.co,
                "guests": "2",
                "contact_name": "Priya Sharma",
                "contact_email": "guest@blissfuladobe.com",
                "contact_phone": "+91 98111 44556",
                "payment_method": "Credit Card",
                "card_number": "4242424242424241",
                "card_expiry": "12/29",
                "card_cvv": "123",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Luhn verification failed", bad_card.data)

        # Valid card proceeds to Test Payment Verification
        verify_page = self.client.post(
            "/book/2",
            data={
                "check_in": self.ci,
                "check_out": self.co,
                "guests": "2",
                "contact_name": "Priya K. Sharma",
                "contact_email": "priya.travel@example.com",
                "contact_phone": "+91 98111 99999",
                "payment_method": "Credit Card",
                "card_number": "4242424242424242",
                "card_expiry": "12/29",
                "card_cvv": "123",
                "special_requests": "Quiet corner room",
            },
            follow_redirects=True,
        )
        self.assertIn(b"Test Payment Mode", verify_page.data)

        conn = get_db_connection(self.db_path)
        row = conn.execute(
            """
            SELECT b.booking_ref, b.status, b.contact_name, p.payment_status
            FROM bookings b
            JOIN payments p ON p.booking_id = b.id
            WHERE b.room_id = 2 AND b.check_in = ?
            """,
            (self.ci,),
        ).fetchone()
        conn.close()
        self.assertEqual(row["status"], "Pending")
        self.assertEqual(row["payment_status"], "Pending")
        self.assertEqual(row["contact_name"], "Priya K. Sharma")
        booking_ref = row["booking_ref"]

        with self.client.session_transaction() as sess:
            otp = sess["pending_payment_otps"][booking_ref]

        confirmed_resp = self.client.post(
            f"/payment/verify/{booking_ref}",
            data={"action": "verify", "otp_code": otp},
            follow_redirects=True,
        )
        self.assertIn(b"Reservation Receipt", confirmed_resp.data)
        self.assertIn(b"Priya K. Sharma", confirmed_resp.data)
        self.assertIn(b"Booking: Confirmed", confirmed_resp.data)
        self.assertIn(b"Payment: Paid", confirmed_resp.data)

        # Overlapping booking for same room must be rejected
        overlap_ci = (date.fromisoformat(self.ci) + timedelta(days=1)).isoformat()
        overlap_co = (date.fromisoformat(self.co) + timedelta(days=1)).isoformat()
        double_book = self.client.post(
            "/book/2",
            data={
                "check_in": overlap_ci,
                "check_out": overlap_co,
                "guests": "1",
                "contact_name": "Priya Sharma",
                "contact_email": "guest@blissfuladobe.com",
                "contact_phone": "+91 98111 44556",
                "payment_method": "UPI",
                "upi_id": "guest@okbank",
            },
            follow_redirects=True,
        )
        self.assertIn(b"cannot be booked", double_book.data)

        # Cancel paid booking -> status Cancelled, payment Refunded, room available again
        cancel_resp = self.client.post(f"/booking/{booking_ref}/cancel", follow_redirects=True)
        self.assertIn(b"cancelled", cancel_resp.data)
        self.assertIn(b"Refunded", cancel_resp.data)

        api_after_cancel = self.client.get(
            f"/api/availability?room_id=2&check_in={self.ci}&check_out={self.co}"
        ).get_json()
        self.assertTrue(api_after_cancel["available"])

    def test_admin_dashboard_customers_pricing_and_crud(self) -> None:
        self._login("guest@blissfuladobe.com", "guest123")
        denied = self.client.get("/admin", follow_redirects=True)
        self.assertIn(b"Administrator access is required", denied.data)
        self.client.post("/logout")

        admin_resp = self._login("admin@blissfuladobe.com", "admin123")
        self.assertIn(b"Administrator Portal", admin_resp.data)
        self.assertIn(b"Total Customers", admin_resp.data)
        self.assertIn(b"Confirmed Revenue", admin_resp.data)
        self.assertIn(b"45,808.00", admin_resp.data)

        # Admin customers directory
        cust_resp = self.client.get("/admin/customers?q=Priya")
        self.assertEqual(cust_resp.status_code, 200)
        self.assertIn(b"Priya Sharma", cust_resp.data)
        self.assertIn(b"guest@blissfuladobe.com", cust_resp.data)

        # Inline room price update & negative price validation
        bad_price = self.client.post(
            "/admin/rooms/1/price",
            data={"price_per_night": "-500"},
            follow_redirects=True,
        )
        self.assertIn(b"must be greater than", bad_price.data)

        good_price = self.client.post(
            "/admin/rooms/1/price",
            data={"price_per_night": "8200"},
            follow_redirects=True,
        )
        self.assertIn(b"8,200.00", good_price.data)

        # Admin payments filter
        pay_resp = self.client.get("/admin/payments?status=Paid")
        self.assertEqual(pay_resp.status_code, 200)
        self.assertIn(b"TXN-BA-884102", pay_resp.data)


if __name__ == "__main__":
    unittest.main(verbosity=2)
