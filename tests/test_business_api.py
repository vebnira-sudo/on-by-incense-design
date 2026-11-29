import os
import secrets
import io
import tempfile
import time
import unittest
import uuid
from contextlib import contextmanager, redirect_stdout
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool
from fastapi.testclient import TestClient

# Keep application authentication in its isolated development-session mode even
# when the developer has a local PostgreSQL DATABASE_URL in .env.
os.environ["DATABASE_URL"] = ""
os.environ["LEGACY_JSON_MODE"] = "true"
os.environ["INITIAL_ADMIN_PASSWORD"] = ""
os.environ["INITIAL_MASTER_PASSWORD"] = ""
os.environ["INITIAL_ADMIN_SETUP_CODE"] = ""

import server
import database_store
from database import DatabaseNotConfigured, database_error_message, database_url, get_db
from sqlalchemy.exc import OperationalError
from business_api import INDIA_TZ
from models import AdminUser, Base, Customer, OrderPayment, Product, ProductCategory, Quotation, StoreOrder


class BusinessApiTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        event.listen(self.engine, "connect", self.enable_sqlite_foreign_keys)
        Base.metadata.create_all(self.engine)

        @contextmanager
        def test_database():
            with Session(self.engine, expire_on_commit=False) as session:
                try:
                    yield session
                except Exception:
                    session.rollback()
                    raise
                finally:
                    session.close()

        self.test_database = test_database

        def override_database():
            with self.test_database() as session:
                yield session

        self.original_database_override = server.app.dependency_overrides.get(get_db)
        server.app.dependency_overrides[get_db] = override_database
        self.original_production_mode = server.PRODUCTION_MODE
        self.original_railway_mode = server.RAILWAY_MODE
        server.PRODUCTION_MODE = False
        server.RAILWAY_MODE = False
        self.storage = tempfile.TemporaryDirectory()
        storage_root = Path(self.storage.name)
        test_images = storage_root / "images"
        self.storage_patches = [
            patch.object(server, "DATA_DIR", storage_root / "json"),
            patch.object(server, "IMAGE_DIR", test_images),
            patch.object(server, "PRODUCT_IMAGE_DIR", test_images / "products"),
            patch.object(server, "HOMEPAGE_IMAGE_DIR", test_images / "homepage" / "hero"),
            patch.object(server, "SOURCE_IMAGE_DIR", storage_root / "no_bundled_images"),
        ]
        for item in self.storage_patches:
            item.start()
        self.token = secrets.token_urlsafe(32)
        server._sessions[server.session_key(self.token)] = time.time() + 3600
        self.client_context = TestClient(server.app, base_url="http://127.0.0.1")
        with redirect_stdout(io.StringIO()), patch("builtins.print"):
            self.client = self.client_context.__enter__()
        self.client.cookies.set(server.COOKIE_NAME, self.token)

        with Session(self.engine, expire_on_commit=False) as session:
            category = ProductCategory(name="Sofas", slug="sofas", active=True)
            session.add(category)
            session.flush()
            product = Product(name="Oak Sofa", slug="oak-sofa", sku="SOFA-01", category_id=category.id,
                              description="Solid oak frame", dimensions="210 × 90 × 80 cm", materials="Oak and linen",
                              price=Decimal("100.00"), active=True,
                              in_stock=True, availability_confirmed=True)
            customer = Customer(name="Test Customer", phone="+91 90000 00000", phone_normalized="919000000000",
                                email="", address="Market Road", city="Delhi", notes="", status="Active")
            session.add_all([product, customer])
            session.commit()
            self.product_id = product.id
            self.customer_id = str(customer.id)

    @staticmethod
    def enable_sqlite_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    def test_database_setup_challenge_survives_restart_expires_and_is_consumed_once(self):
        factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        now = datetime.now(timezone.utc)
        setup_code = "persistent-test-setup-code-with-at-least-32-characters"
        with patch("database_store.get_session_factory", return_value=factory):
            issued = database_store.ensure_admin_setup_challenge(setup_code, now)
            restarted = database_store.ensure_admin_setup_challenge(setup_code, now + timedelta(minutes=2))
            self.assertEqual(issued["expires_at"], restarted["expires_at"])
            with Session(self.engine) as session:
                saved_challenge = session.get(database_store.BusinessSetting, database_store.ADMIN_SETUP_CHALLENGE_KEY)
                self.assertIsNotNone(saved_challenge)
                self.assertNotIn(setup_code, saved_challenge.value)

            with self.assertRaises(database_store.AdminSetupCodeExpired):
                database_store.complete_admin_setup(
                    setup_code, "admin-hash", "master-hash", "recovery-hash",
                    now=issued["expires_at"] + timedelta(seconds=1),
                )
            with self.assertRaises(database_store.AdminSetupCodeInvalid):
                database_store.complete_admin_setup("wrong-code", "admin-hash", "master-hash", "recovery-hash", now=now)

            database_store.complete_admin_setup(
                setup_code, "admin-hash", "master-hash", "recovery-hash", now=now,
            )
            self.assertTrue(database_store.admin_data()["initialized"])
            with Session(self.engine) as session:
                self.assertIsNone(session.get(database_store.BusinessSetting, database_store.ADMIN_SETUP_CHALLENGE_KEY))
            with self.assertRaises(database_store.AdminSetupAlreadyCompleted):
                database_store.complete_admin_setup(
                    setup_code, "admin-hash", "master-hash", "recovery-hash", now=now,
                )

    def test_database_setup_code_expiry_is_not_extended_by_restart(self):
        factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        now = datetime.now(timezone.utc)
        setup_code = "persistent-expiry-test-code-with-at-least-32-characters"
        with patch("database_store.get_session_factory", return_value=factory):
            original = database_store.ensure_admin_setup_challenge(setup_code, now)
            later = original["expires_at"] + timedelta(minutes=1)
            restarted = database_store.ensure_admin_setup_challenge(setup_code, later)
            self.assertEqual(restarted["expires_at"], original["expires_at"])
            with self.assertRaises(database_store.AdminSetupCodeExpired):
                database_store.complete_admin_setup(
                    setup_code, "admin-hash", "master-hash", "recovery-hash", now=later,
                )
            rotated = database_store.ensure_admin_setup_challenge(
                "rotated-expiry-test-code-with-at-least-32-characters", later,
            )
            self.assertGreater(rotated["expires_at"], later)

    def test_database_admin_recovery_uses_saved_master_and_preserves_business_data(self):
        factory = sessionmaker(bind=self.engine, autoflush=False, expire_on_commit=False)
        old_password = "Original Admin Password 123!"
        saved_master = "  Original Master Password 456!  "
        with Session(self.engine) as session:
            session.add(AdminUser(
                username="owner",
                password_hash=server.password_hash(old_password),
                master_password_hash=server.password_hash(saved_master),
            ))
            session.commit()
            before = {
                "products": session.query(Product).count(),
                "customers": session.query(Customer).count(),
                "quotations": session.query(Quotation).count(),
                "orders": session.query(StoreOrder).count(),
            }

        recovered_password = "Recovered Admin Password 789!"
        changed_env_password = "Different Bootstrap Password 890!"
        with patch("database_store.get_session_factory", return_value=factory), patch.dict(os.environ, {
            "DATABASE_URL": "isolated-test-database-url",
            "INITIAL_ADMIN_PASSWORD": changed_env_password,
            "INITIAL_MASTER_PASSWORD": saved_master,
        }):
            # Bootstrap variables must not silently replace credentials on an existing admin.
            server.initialize_admin_from_environment()
            self.assertTrue(server.verify_hash(old_password, server.admin_data()["password_hash"]))

            rejected = self.client.post("/api/admin/recover", json={
                "recovery_password": "Incorrect Master Password 567!",
                "new_password": recovered_password,
            })
            self.assertEqual(rejected.status_code, 400)

            response = self.client.post("/api/admin/recover", json={
                "recovery_password": saved_master,
                "new_password": recovered_password,
            })
            self.assertEqual(response.status_code, 200, response.text)
            self.assertTrue(response.json()["recovered_with_master_password"])
            self.assertEqual(response.json()["recovery_code"], "")

            self.assertEqual(self.client.post("/api/admin/login", json={"password": old_password}).status_code, 401)
            self.assertEqual(self.client.post("/api/admin/login", json={"password": "bad password"}).status_code, 401)
            valid_login = self.client.post("/api/admin/login", json={"password": recovered_password})
            self.assertEqual(valid_login.status_code, 200)
            self.assertEqual(self.client.post("/api/admin/login", json={"password": changed_env_password}).status_code, 401)

            changed_password = "Changed Admin Password 890!"
            changed = self.client.post("/api/admin/change-password", json={
                "current_password": recovered_password,
                "new_password": changed_password,
            })
            self.assertEqual(changed.status_code, 200, changed.text)
            self.assertEqual(self.client.post("/api/admin/login", json={"password": recovered_password}).status_code, 401)
            valid_login = self.client.post("/api/admin/login", json={"password": changed_password})
            self.assertEqual(valid_login.status_code, 200)

            # Database-backed sessions survive loss of process-local session state.
            persisted_cookie = valid_login.cookies.get(server.COOKIE_NAME)
            self.assertTrue(persisted_cookie)
            server._sessions.clear()
            with TestClient(server.app, base_url="http://127.0.0.1") as restarted_client:
                restarted_client.cookies.set(server.COOKIE_NAME, persisted_cookie)
                status = restarted_client.get("/api/admin/status")
                self.assertEqual(status.status_code, 200, status.text)
                self.assertTrue(status.json()["initialized"])
                self.assertTrue(status.json()["authenticated"])
                self.assertEqual(restarted_client.get("/api/admin/products").status_code, 200)
                restarted_client.post("/api/admin/logout")
                self.assertEqual(restarted_client.post("/api/admin/login", json={"password": changed_password}).status_code, 200)

            with Session(self.engine) as session:
                after = {
                    "products": session.query(Product).count(),
                    "customers": session.query(Customer).count(),
                    "quotations": session.query(Quotation).count(),
                    "orders": session.query(StoreOrder).count(),
                }
                self.assertEqual(before, after)
                product = session.get(Product, self.product_id)
                customer = session.get(Customer, uuid.UUID(self.customer_id))
                self.assertEqual(product.name, "Oak Sofa")
                self.assertEqual(customer.name, "Test Customer")

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        server._sessions.pop(server.session_key(self.token), None)
        if self.original_database_override is None:
            server.app.dependency_overrides.pop(get_db, None)
        else:
            server.app.dependency_overrides[get_db] = self.original_database_override
        for item in reversed(self.storage_patches):
            item.stop()
        self.storage.cleanup()
        server.PRODUCTION_MODE = self.original_production_mode
        server.RAILWAY_MODE = self.original_railway_mode
        Base.metadata.drop_all(self.engine)
        self.engine.dispose()

    def test_quotation_recalculates_tax_and_keeps_product_snapshot(self):
        response = self.client.post("/api/admin/quotations", json={
            "customer_id": self.customer_id,
            "items": [{"product_id": self.product_id, "quantity": 2, "discount_percent": "10"}],
            "discount_amount": "5.00", "tax_rate_percent": "18.00", "tax_mode": "exclusive",
        })
        self.assertEqual(response.status_code, 201, response.text)
        quote = response.json()
        self.assertEqual(quote["subtotal"], "200.00")
        self.assertEqual(quote["discount_amount"], "25.00")
        self.assertEqual(quote["tax_amount"], "31.50")
        self.assertEqual(quote["grand_total"], "206.50")
        self.assertEqual(quote["items"][0]["product_name"], "Oak Sofa")
        self.assertEqual(quote["items"][0]["unit_price"], "100.00")

        today = datetime.now(INDIA_TZ).date().isoformat()
        filtered = self.client.get(f"/api/admin/quotations?q={quote['quotation_number']}&date_from={today}&date_to={today}&min_total=200&max_total=210")
        self.assertEqual(filtered.status_code, 200, filtered.text)
        self.assertEqual(filtered.json()["total"], 1)
        by_customer = self.client.get("/api/admin/quotations", params={"q": "Test Customer", "status": "Draft"})
        self.assertEqual(by_customer.status_code, 200, by_customer.text)
        self.assertEqual([row["id"] for row in by_customer.json()["records"]], [quote["id"]])
        by_phone = self.client.get("/api/admin/quotations", params={"q": "90000 00000"})
        self.assertEqual(by_phone.json()["total"], 1)
        combined_empty = self.client.get("/api/admin/quotations", params={"q": "Test Customer", "status": "Accepted", "min_total": 200, "max_total": 210})
        self.assertEqual(combined_empty.json()["total"], 0)
        out_of_range_page = self.client.get("/api/admin/quotations", params={"min_total": 200, "per_page": 1, "page": 2})
        self.assertEqual(out_of_range_page.json()["total"], 1)
        self.assertEqual(out_of_range_page.json()["records"], [])
        self.assertEqual(self.client.get("/api/admin/quotations?min_total=300").json()["total"], 0)
        invalid_range = self.client.get("/api/admin/quotations?date_from=2030-01-02&date_to=2030-01-01")
        self.assertEqual(invalid_range.status_code, 400)

        dashboard = self.client.get("/api/admin/dashboard").json()
        self.assertEqual(dashboard["counts"]["active_products"], 1)
        self.assertEqual(dashboard["counts"]["available_products"], 1)
        self.assertEqual(dashboard["counts"]["total_quotations"], 1)
        self.assertEqual(dashboard["counts"]["pending_quotations"], 1)
        self.assertEqual(dashboard["counts"]["total_customers"], 1)
        self.assertEqual(dashboard["recent_quotations"][0]["quotation_number"], quote["quotation_number"])
        self.assertIn("recent_orders", dashboard)
        self.assertIn("due_followups", dashboard)
        self.assertTrue(dashboard["recent_activity"])

        tax_defaults = self.client.get("/api/admin/tax-settings").json()
        self.assertEqual(tax_defaults["gstin"], "")
        saved_tax = self.client.put("/api/admin/tax-settings", json={
            "gst_enabled": False, "gst_rate_percent": "0", "gst_mode": "exclusive", "gstin": "test-gstin",
        })
        self.assertEqual(saved_tax.status_code, 200, saved_tax.text)
        self.assertEqual(saved_tax.json()["gstin"], "TEST-GSTIN")
        self.assertEqual(self.client.get("/api/admin/tax-settings").json()["gstin"], "TEST-GSTIN")
        too_long_gstin = self.client.put("/api/admin/tax-settings", json={
            "gst_enabled": False, "gst_rate_percent": "0", "gst_mode": "exclusive", "gstin": "G" * 33,
        })
        self.assertEqual(too_long_gstin.status_code, 400)

        defaults = self.client.get("/api/admin/quotation-settings").json()
        self.assertEqual(defaults["currency"], "INR")
        saved_settings = self.client.put("/api/admin/quotation-settings", json={
            "currency": "usd", "default_notes": "Lead time confirmed with the showroom.", "footer": "Thank you for visiting.",
        })
        self.assertEqual(saved_settings.status_code, 200, saved_settings.text)
        self.assertEqual(saved_settings.json()["currency"], "USD")
        self.assertEqual(self.client.get("/api/admin/quotation-settings").json()["footer"], "Thank you for visiting.")
        invalid_currency = self.client.put("/api/admin/quotation-settings", json={"currency": "US1"})
        self.assertEqual(invalid_currency.status_code, 400)

        with Session(self.engine) as session:
            product = session.get(Product, self.product_id)
            product.price = Decimal("150.00")
            session.commit()
        old_quote = self.client.get(f"/api/admin/quotations/{quote['id']}")
        self.assertEqual(old_quote.status_code, 200)
        self.assertEqual(old_quote.json()["items"][0]["unit_price"], "100.00")

        duplicate = self.client.post(f"/api/admin/quotations/{quote['id']}/duplicate")
        self.assertEqual(duplicate.status_code, 201, duplicate.text)
        self.assertEqual(duplicate.json()["items"][0]["unit_price"], "100.00")
        self.assertNotEqual(duplicate.json()["quotation_number"], quote["quotation_number"])

    def test_customers_leads_conversion_and_followups(self):
        customer = self.client.post("/api/admin/customers", json={
            "name": "Test Customer", "phone": "+91 90000 00000",
        })
        self.assertEqual(customer.status_code, 201, customer.text)
        self.assertTrue(customer.json().get("already_exists"))

        lead_response = self.client.post("/api/leads", json={
            "name": "Website Visitor", "phone": "+91 98888 12345", "subject": "Dining table", "message": "Interested in a table",
        })
        self.assertEqual(lead_response.status_code, 201, lead_response.text)
        lead_id = lead_response.json()["id"]
        lead_list = self.client.get("/api/admin/leads").json()
        self.assertEqual(lead_list["total"], 1)
        self.assertEqual(lead_list["records"][0]["source"], "Website")

        activity = self.client.post(f"/api/admin/leads/{lead_id}/activities", json={
            "activity_type": "Call", "details": "Called; customer asked for a follow-up.",
        })
        self.assertEqual(activity.status_code, 201, activity.text)
        converted = self.client.post(f"/api/admin/leads/{lead_id}/convert")
        self.assertEqual(converted.status_code, 200, converted.text)
        new_customer_id = converted.json()["customer"]["id"]
        repeated_conversion = self.client.post(f"/api/admin/leads/{lead_id}/convert")
        self.assertTrue(repeated_conversion.json()["already_converted"])
        self.assertEqual(repeated_conversion.json()["customer"]["id"], new_customer_id)

        followup = self.client.post("/api/admin/followups", json={
            "customer_id": new_customer_id,
            "due_at": datetime.now(INDIA_TZ).replace(hour=10, minute=0, second=0, microsecond=0).isoformat(),
            "notes": "Call about the dining table",
        })
        self.assertEqual(followup.status_code, 201, followup.text)
        dashboard = self.client.get("/api/admin/dashboard").json()
        self.assertEqual(dashboard["counts"]["due_followups"], 1)
        self.assertEqual(dashboard["due_followups"][0]["target_name"], "Website Visitor")
        done = self.client.put(f"/api/admin/followups/{followup.json()['id']}", json={"status": "Completed"})
        self.assertEqual(done.status_code, 200, done.text)
        self.assertEqual(done.json()["status"], "Completed")

        profile = self.client.get(f"/api/admin/customers/{new_customer_id}")
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(len(profile.json()["leads"]), 1)
        self.assertNotIn("showroom_visits", profile.json())
        self.assertTrue(any("Called; customer asked" in item["details"] for item in profile.json()["leads"][0]["activities"]))
        self.assertTrue(any(item["type"] == "Call" for item in profile.json()["activity_history"]))
        self.assertEqual(len(profile.json()["followups"]), 1)

    def test_accepted_quotation_converts_to_one_linked_order(self):
        quote_response = self.client.post("/api/admin/quotations", json={
            "customer_id": self.customer_id,
            "items": [{"product_id": self.product_id, "quantity": 2}],
            "tax_rate_percent": "18", "tax_mode": "exclusive", "notes": "Delivery date to confirm",
        })
        self.assertEqual(quote_response.status_code, 201, quote_response.text)
        quote = quote_response.json()

        denied_conversion = self.client.post(f"/api/admin/quotations/{quote['id']}/convert-to-order")
        self.assertEqual(denied_conversion.status_code, 409)
        sent = self.client.patch(f"/api/admin/quotations/{quote['id']}/status", json={"status": "Sent"})
        self.assertEqual(sent.status_code, 200, sent.text)
        accepted = self.client.patch(f"/api/admin/quotations/{quote['id']}/status", json={"status": "Accepted"})
        self.assertEqual(accepted.status_code, 200, accepted.text)
        backwards = self.client.patch(f"/api/admin/quotations/{quote['id']}/status", json={"status": "Draft"})
        self.assertEqual(backwards.status_code, 409)

        converted = self.client.post(f"/api/admin/quotations/{quote['id']}/convert-to-order")
        self.assertEqual(converted.status_code, 201, converted.text)
        order = converted.json()
        self.assertTrue(order["id"].startswith("SO-"))
        self.assertEqual(order["quotation_id"], quote["id"])
        self.assertEqual(order["status"], "Confirmed")
        self.assertEqual(order["total"], quote["grand_total"])
        self.assertFalse(order["already_converted"])
        dashboard = self.client.get("/api/admin/dashboard").json()
        self.assertEqual(dashboard["recent_orders"][0]["id"], order["id"])
        self.assertEqual(dashboard["recent_orders"][0]["customer_name"], "Test Customer")

        repeated = self.client.post(f"/api/admin/quotations/{quote['id']}/convert-to-order")
        self.assertEqual(repeated.status_code, 201, repeated.text)
        self.assertTrue(repeated.json()["already_converted"])
        self.assertEqual(repeated.json()["id"], order["id"])
        saved_quote_response = self.client.get(f"/api/admin/quotations/{quote['id']}")
        self.assertEqual(saved_quote_response.json()["sales_order"]["id"], order["id"])
        customer_history = self.client.get(f"/api/admin/customers/{self.customer_id}")
        self.assertEqual(customer_history.status_code, 200, customer_history.text)
        self.assertEqual(customer_history.json()["orders"][0]["id"], order["id"])
        customer_summary = self.client.get("/api/admin/customers?q=Test+Customer")
        self.assertEqual(customer_summary.json()["records"][0]["quotation_count"], 1)
        self.assertEqual(customer_summary.json()["records"][0]["order_count"], 1)

        delivery = self.client.get(f"/api/admin/orders/{order['id']}/delivery")
        self.assertEqual(delivery.status_code, 200, delivery.text)
        self.assertEqual(delivery.json()["status"], "Pending")
        missing_date = self.client.put(f"/api/admin/orders/{order['id']}/delivery", json={"status": "Scheduled"})
        self.assertEqual(missing_date.status_code, 400)
        scheduled = self.client.put(f"/api/admin/orders/{order['id']}/delivery", json={
            "status": "Scheduled", "scheduled_date": "2030-01-02", "delivery_notes": "Call before arrival",
        })
        self.assertEqual(scheduled.status_code, 200, scheduled.text)
        self.assertEqual(scheduled.json()["status"], "Scheduled")
        invalid_delivery_transition = self.client.put(f"/api/admin/orders/{order['id']}/delivery", json={
            "status": "Pending", "scheduled_date": "2030-01-02",
        })
        self.assertEqual(invalid_delivery_transition.status_code, 409)
        out_for_delivery = self.client.put(f"/api/admin/orders/{order['id']}/delivery", json={
            "status": "Out for Delivery", "scheduled_date": "2030-01-02",
        })
        self.assertEqual(out_for_delivery.status_code, 200, out_for_delivery.text)
        delivered = self.client.put(f"/api/admin/orders/{order['id']}/delivery", json={
            "status": "Delivered", "scheduled_date": "2030-01-02", "confirmation": "Customer received the furniture.",
        })
        self.assertEqual(delivered.status_code, 200, delivered.text)
        self.assertIsNotNone(delivered.json()["delivered_at"])
        with Session(self.engine) as session:
            delivered_order = session.get(StoreOrder, order["id"])
            self.assertEqual(delivered_order.status, "Delivered")
            self.assertEqual(delivered_order.delivery_status, "Delivered")

        with Session(self.engine) as session:
            saved_order = session.get(StoreOrder, order["id"])
            self.assertEqual(saved_order.quotation_id, uuid.UUID(quote["id"]))
            self.assertEqual(saved_order.customer_name, "Test Customer")
            self.assertEqual(saved_order.total, Decimal(order["total"]))
            self.assertEqual(len(saved_order.items), 1)
            self.assertEqual(saved_order.items[0].product_name_snapshot, "Oak Sofa")
            self.assertEqual(saved_order.items[0].unit_price, Decimal("100.00"))
            self.assertEqual(session.query(StoreOrder).filter_by(quotation_id=uuid.UUID(quote["id"])).count(), 1)
            saved_quote = session.get(Quotation, uuid.UUID(quote["id"]))
            self.assertEqual(saved_quote.status, "Accepted")
            self.assertEqual(saved_quote.grand_total, Decimal(quote["grand_total"]))

        payment_key = str(uuid.uuid4())
        payment_body = {"amount": "40.50", "method": "UPI", "reference": "TXN-TEST-1", "idempotency_key": payment_key}
        first_payment = self.client.post(f"/api/admin/orders/{order['id']}/payments", json=payment_body)
        self.assertEqual(first_payment.status_code, 201, first_payment.text)
        self.assertEqual(first_payment.json()["payment_status"], "Partially Paid")
        self.assertEqual(first_payment.json()["paid"], "40.50")
        self.assertEqual(first_payment.json()["balance"], "195.50")
        retry = self.client.post(f"/api/admin/orders/{order['id']}/payments", json=payment_body)
        self.assertEqual(retry.status_code, 201, retry.text)
        self.assertTrue(retry.json()["already_recorded"])
        overpayment = self.client.post(f"/api/admin/orders/{order['id']}/payments", json={
            "amount": "195.51", "method": "Cash", "idempotency_key": str(uuid.uuid4()),
        })
        self.assertEqual(overpayment.status_code, 409)
        final_payment = self.client.post(f"/api/admin/orders/{order['id']}/payments", json={
            "amount": "195.50", "method": "Bank transfer", "idempotency_key": str(uuid.uuid4()),
        })
        self.assertEqual(final_payment.status_code, 201, final_payment.text)
        self.assertEqual(final_payment.json()["payment_status"], "Paid")
        history = self.client.get(f"/api/admin/orders/{order['id']}/payments")
        self.assertEqual(history.status_code, 200, history.text)
        self.assertEqual(history.json()["paid"], "236.00")
        self.assertEqual(history.json()["balance"], "0.00")
        self.assertEqual(len(history.json()["payments"]), 2)
        with Session(self.engine) as session:
            saved_order = session.get(StoreOrder, order["id"])
            self.assertEqual(saved_order.payment_status, "Paid")
            self.assertEqual(session.query(OrderPayment).filter_by(order_id=order["id"]).count(), 2)
        payment_counts = self.client.get("/api/admin/dashboard").json()["counts"]
        self.assertEqual(payment_counts["paid_orders"], 1)
        self.assertEqual(payment_counts["unpaid_orders"], 0)
        full_customer_history = self.client.get(f"/api/admin/customers/{self.customer_id}").json()
        self.assertEqual(full_customer_history["orders"][0]["balance_due"], "0.00")
        self.assertEqual(len(full_customer_history["orders"][0]["payments"]), 2)

    def test_authentication_and_invalid_quote_input(self):
        self.client.cookies.clear()
        denied = self.client.get("/api/admin/customers")
        self.assertEqual(denied.status_code, 401)

        self.client.cookies.set(server.COOKIE_NAME, self.token)
        bad_quote = self.client.post("/api/admin/quotations", json={
            "customer_id": self.customer_id,
            "items": [{"product_id": self.product_id, "quantity": 0}],
        })
        self.assertEqual(bad_quote.status_code, 400)

    def test_customer_list_and_create_persist_through_database_dependency(self):
        created = self.client.post("/api/admin/customers", json={
            "name": "PostgreSQL Path Customer", "phone": "+91 97777 12345",
            "email": "customer@example.test", "city": "Delhi",
        })
        self.assertEqual(created.status_code, 201, created.text)
        customer_id = created.json()["id"]

        listed = self.client.get("/api/admin/customers?q=PostgreSQL+Path&page=1&per_page=50")
        self.assertEqual(listed.status_code, 200, listed.text)
        self.assertEqual(listed.json()["total"], 1)
        self.assertEqual(listed.json()["records"][0]["id"], customer_id)
        self.assertEqual(listed.json()["records"][0]["quotation_count"], 0)
        self.assertEqual(listed.json()["records"][0]["order_count"], 0)

        duplicate = self.client.post("/api/admin/customers", json={
            "name": "Duplicate Name", "phone": "(+91) 97777-12345",
        })
        self.assertTrue(duplicate.json()["already_exists"])
        self.assertEqual(duplicate.json()["id"], customer_id)

        duplicate_edit = self.client.put(f"/api/admin/customers/{customer_id}", json={
            "phone": "+91 90000 00000",
        })
        self.assertEqual(duplicate_edit.status_code, 409)

        edited = self.client.put(f"/api/admin/customers/{customer_id}", json={
            "name": "Updated Customer Name", "city": "Jaipur", "notes": "Prefers afternoon calls",
        })
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["name"], "Updated Customer Name")
        self.assertEqual(edited.json()["city"], "Jaipur")
        self.assertEqual(self.client.get("/api/admin/customers?q=Updated+Customer").json()["total"], 1)

        # A separate request uses a fresh SQLAlchemy session, like a server restart.
        retrieved = self.client.get(f"/api/admin/customers/{customer_id}")
        self.assertEqual(retrieved.status_code, 200, retrieved.text)
        self.assertEqual(retrieved.json()["email"], "customer@example.test")
        self.assertEqual(retrieved.json()["notes"], "Prefers afternoon calls")

    def test_customer_archive_is_soft_and_can_be_restored(self):
        created = self.client.post("/api/admin/customers", json={
            "name": "Archive Workflow Customer", "phone": "+91 96666 12345",
        })
        self.assertEqual(created.status_code, 201, created.text)
        customer_id = created.json()["id"]
        archived = self.client.post(f"/api/admin/customers/{customer_id}/archive")
        self.assertEqual(archived.status_code, 200, archived.text)
        self.assertIsNotNone(archived.json()["customer"]["archived_at"])
        self.assertEqual(self.client.get("/api/admin/customers?q=Archive+Workflow").json()["total"], 0)
        archived_list = self.client.get("/api/admin/customers", params={"q": "Archive Workflow", "include_archived": True})
        self.assertEqual(archived_list.json()["total"], 1)
        self.assertEqual(self.client.get(f"/api/admin/customers/{customer_id}").status_code, 404)
        archived_profile = self.client.get(f"/api/admin/customers/{customer_id}?include_archived=true")
        self.assertEqual(archived_profile.status_code, 200, archived_profile.text)
        restored = self.client.post(f"/api/admin/customers/{customer_id}/restore")
        self.assertEqual(restored.status_code, 200, restored.text)
        self.assertIsNone(restored.json()["customer"]["archived_at"])
        self.assertEqual(self.client.get("/api/admin/customers?q=Archive+Workflow").json()["total"], 1)

    def test_showroom_visit_endpoints_are_removed(self):
        self.assertEqual(self.client.get("/api/admin/showroom-visits").status_code, 404)
        # FastAPI's final GET-only static fallback handles unmatched paths and
        # returns 405 for POST, confirming there is no visit write endpoint.
        self.assertEqual(self.client.post("/api/admin/showroom-visits", json={}).status_code, 405)
        dashboard = self.client.get("/api/admin/dashboard")
        self.assertEqual(dashboard.status_code, 200, dashboard.text)
        self.assertNotIn("recent_visits", dashboard.json())

    def test_missing_database_url_returns_clear_503_from_customer_endpoints(self):
        original = server.app.dependency_overrides.pop(get_db, None)
        try:
            os.environ["DATABASE_URL"] = ""
            listed = self.client.get("/api/admin/customers")
            self.assertEqual(listed.status_code, 503)
            self.assertIn("DATABASE_URL", listed.json()["detail"])

            created = self.client.post("/api/admin/customers", json={
                "name": "No Database", "phone": "+91 96666 12345",
            })
            self.assertEqual(created.status_code, 503)
            self.assertIn("DATABASE_URL", created.json()["detail"])
        finally:
            if original is not None:
                server.app.dependency_overrides[get_db] = original

    def test_missing_database_url_cannot_start_legacy_json_mode_implicitly(self):
        isolated_data = Path(self.storage.name) / "must-not-be-created"
        isolated_images = Path(self.storage.name) / "images-must-not-be-created"
        with patch.object(server, "LEGACY_JSON_MODE", False), \
             patch.object(server, "DATA_DIR", isolated_data), \
             patch.object(server, "IMAGE_DIR", isolated_images), \
             patch.dict(os.environ, {"DATABASE_URL": ""}):
            with self.assertRaisesRegex(RuntimeError, "LEGACY_JSON_MODE"):
                server.initialize_storage()
        self.assertFalse(isolated_data.exists())
        self.assertFalse(isolated_images.exists())

    def test_database_url_uses_psycopg3_and_requires_a_database_name(self):
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://owner:secret@localhost:5432/furniture_business"}):
            url = database_url()
            self.assertEqual(url.drivername, "postgresql+psycopg")
            self.assertEqual(url.username, "owner")
            self.assertEqual(url.database, "furniture_business")
            self.assertEqual(url.password, "secret")
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://owner:secret@localhost:5432/"}):
            with self.assertRaisesRegex(DatabaseNotConfigured, "database name"):
                database_url()

    def test_database_url_decodes_escaped_password_components_safely(self):
        # This fake password exists only in the isolated test process.
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql+psycopg://owner:p%40ss%3Aword%25@localhost:5432/furniture_business"}):
            url = database_url()
            self.assertEqual(url.password, "p@ss:word%")
            from sqlalchemy import create_engine

            engine = create_engine(url)
            try:
                self.assertEqual(engine.url.password, "p@ss:word%")
            finally:
                engine.dispose()

    def test_database_failures_get_distinct_safe_diagnostics(self):
        class DriverFailure(Exception):
            def __init__(self, sqlstate):
                self.sqlstate = sqlstate

        def message(sqlstate):
            return database_error_message(OperationalError("query", {}, DriverFailure(sqlstate)))

        self.assertIn("rejected the configured login", message("28P01"))
        self.assertIn("does not exist", message("3D000"))
        self.assertIn("alembic upgrade head", message("42P01"))

    def test_health_checks_postgres_readiness_when_configured(self):
        from unittest.mock import patch

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql+psycopg://owner:secret@localhost:5432/furniture_business"}), \
             patch("database.check_database", side_effect=RuntimeError("PostgreSQL is unavailable.")):
            response = self.client.get("/api/health")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["detail"], "PostgreSQL is unavailable.")

    def test_product_adapter_saves_optional_catalog_details(self):
        import database_store

        @contextmanager
        def store_session():
            with Session(self.engine, expire_on_commit=False) as session:
                try:
                    yield session
                    session.commit()
                except Exception:
                    session.rollback()
                    raise

        payload = {
            "id": 77, "slug": "woven-lounge-chair", "name": "Woven Lounge Chair", "sku": "WL-77",
            "category": "Lounge Chairs", "description": "Hand-finished lounge chair",
            "dimensions": "82 × 76 × 91 cm", "materials": "Teak frame, woven cane",
            "price_paise": 425000, "cost_price_paise": None, "sale_price_paise": None,
            "images": ["https://images.example.test/woven-chair.jpg"], "active": True,
            "in_stock": True, "availability_confirmed": True,
        }
        with patch.object(database_store, "session_scope", store_session):
            saved = database_store.save_product(payload)
            self.assertEqual(saved["dimensions"], payload["dimensions"])
            self.assertEqual(saved["materials"], payload["materials"])
            edited_payload = {
                **payload,
                "name": "Woven Lounge Chair Updated",
                "slug": "woven-lounge-chair-updated",
                "images": ["https://images.example.test/woven-chair-updated.jpg"],
            }
            edited = database_store.save_product(edited_payload)
            self.assertEqual(edited["id"], payload["id"])
            self.assertEqual(edited["images"], edited_payload["images"])
            listed = database_store.products(admin=True)
        product = next(row for row in listed if row["id"] == 77)
        self.assertEqual(product["name"], edited_payload["name"])
        self.assertEqual(product["dimensions"], edited_payload["dimensions"])
        self.assertEqual(product["materials"], edited_payload["materials"])
        self.assertEqual(product["images"], edited_payload["images"])


if __name__ == "__main__":
    unittest.main()
