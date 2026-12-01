import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

# Keep legacy storefront tests on their temporary JSON fixtures, even when a
# developer has a PostgreSQL URL in .env.
os.environ["DATABASE_URL"] = ""
os.environ["LEGACY_JSON_MODE"] = "true"
os.environ["INITIAL_ADMIN_PASSWORD"] = ""
os.environ["INITIAL_MASTER_PASSWORD"] = ""
os.environ["INITIAL_ADMIN_SETUP_CODE"] = ""

import server


class StoreBackendFlowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.temp_root = Path(self.temp.name)
        self.data_dir = self.temp_root / "json"
        self.image_dir = self.temp_root / "images"
        self.data_dir.mkdir()
        isolated_data = {
            "products": [],
            "settings": {},
            "discounts": {},
            "orders": {"records": []},
            "enquiries": {"records": []},
            "images": {"records": []},
        }
        for name in ("products", "settings", "discounts", "orders", "enquiries", "images"):
            (self.data_dir / f"{name}.json").write_text(json.dumps(isolated_data[name]), encoding="utf-8")
        (self.data_dir / "admin.json").write_text(json.dumps({"initialized": False, "password_hash": "", "recovery_hash": "", "master_password_hash": ""}), encoding="utf-8")
        self.originals = {
            "DATA_DIR": server.DATA_DIR,
            "IMAGE_DIR": server.IMAGE_DIR,
            "PRODUCT_IMAGE_DIR": server.PRODUCT_IMAGE_DIR,
            "HOMEPAGE_IMAGE_DIR": server.HOMEPAGE_IMAGE_DIR,
            "_setup_code_expires_at": server._setup_code_expires_at,
        }
        self.uploaded = []
        server._enquiry_attempts.clear()
        self.patches = [
            patch.object(server, "DATA_DIR", self.data_dir),
            patch.object(server, "IMAGE_DIR", self.image_dir),
            patch.object(server, "PRODUCT_IMAGE_DIR", self.image_dir / "products"),
            patch.object(server, "HOMEPAGE_IMAGE_DIR", self.image_dir / "homepage" / "hero"),
            patch.object(server, "PRODUCTION_MODE", False),
            patch.object(server, "RAILWAY_MODE", False),
        ]
        for item in self.patches:
            item.start()
        self.client_context = TestClient(server.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
        with redirect_stdout(io.StringIO()), patch("builtins.print"):
            self.client = self.client_context.__enter__()

    def tearDown(self):
        self.client_context.__exit__(None, None, None)
        for item in self.patches:
            item.stop()
        for path in self.uploaded:
            path.unlink(missing_ok=True)
        for name, value in self.originals.items():
            setattr(server, name, value)
        self.temp.cleanup()

    def post_remote_setup(self, setup_code, configured_code, expires_at=None):
        with patch.dict(os.environ, {"INITIAL_ADMIN_SETUP_CODE": configured_code}):
            with TestClient(server.app, base_url="https://store.example", client=("192.0.2.10", 50002)) as client:
                if expires_at is not None:
                    server._setup_code_expires_at = expires_at
                return client.post("/api/admin/setup", json={
                    "setup_code": setup_code,
                    "password": "Valid Admin Password 123!",
                    "master_password": "Valid Master Password 456!",
                })

    def test_remote_first_admin_setup_accepts_current_code_once(self):
        setup_code = "case-sensitive-setup-token-with-at-least-32-characters"
        server._setup_code_expires_at = server.time.time() + 3600
        response = self.post_remote_setup(f"  {setup_code}  ", setup_code)
        self.assertEqual(response.status_code, 200, response.text)
        saved = json.loads((self.data_dir / "admin.json").read_text(encoding="utf-8"))
        self.assertNotIn("Valid Admin Password 123!", json.dumps(saved))
        self.assertNotIn("Valid Master Password 456!", json.dumps(saved))
        self.assertNotIn(setup_code, json.dumps(saved))
        self.assertTrue(saved["password_hash"].startswith("pbkdf2_sha256$"))
        repeated = self.post_remote_setup(setup_code, setup_code)
        self.assertEqual(repeated.status_code, 409)

    def test_remote_admin_setup_rejects_invalid_code(self):
        configured_code = "current-setup-token-with-at-least-32-characters"
        server._setup_code_expires_at = server.time.time() + 3600
        response = self.post_remote_setup("incorrect-setup-token", configured_code)
        self.assertEqual(response.status_code, 403)
        self.assertIn("incorrect", response.json()["detail"].lower())
        self.assertFalse(server.admin_data()["initialized"])

    def test_remote_admin_setup_rejects_expired_code(self):
        setup_code = "expired-setup-token-with-at-least-32-characters"
        response = self.post_remote_setup(setup_code, setup_code, expires_at=0)
        self.assertEqual(response.status_code, 403)
        self.assertIn("expired", response.json()["detail"].lower())
        self.assertFalse(server.admin_data()["initialized"])

    def test_remote_admin_setup_reports_already_completed(self):
        self.set_up_admin()
        response = self.post_remote_setup("already-used-setup-token", "already-used-setup-token-with-at-least-32-characters")
        self.assertEqual(response.status_code, 409)
        self.assertIn("already been completed", response.json()["detail"])

    def upload(self, kind="product", content=None, filename="chair.jpg"):
        fake_jpeg = content or (b"\xff\xd8\xff\xe0" + b"0" * 16)
        response = self.client.post("/api/admin/upload-image", data={"kind": kind}, files={"file": (filename, fake_jpeg, "image/jpeg")})
        self.assertEqual(response.status_code, 200, response.text)
        url = response.json()["url"]
        self.uploaded.append(server.IMAGE_DIR / url.split("?", 1)[0].removeprefix("/images/"))
        return url

    def save_hero_settings(self, image_url):
        settings = self.client.get("/api/admin/settings").json()
        settings["hero_image"] = image_url.split("?", 1)[0]
        response = self.client.put("/api/admin/settings", json=settings)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def set_up_admin(self):
        with redirect_stdout(io.StringIO()):
            response = self.client.post("/api/admin/setup", json={"password": "Strong Password 123!", "master_password": "Master Recovery 456!"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["recovery_code"])
        self.assertIn("httponly", response.headers.get("set-cookie", "").lower())
        return response.json()["recovery_code"]

    def test_complete_customer_and_admin_flow(self):
        self.assertEqual(self.client.get("/api/health").json(), {"status": "ok"})
        self.assertEqual(self.client.get("/").status_code, 200)
        self.assertEqual(self.client.get("/shop.html").status_code, 200)
        setup_page = self.client.get("/admin-setup.html")
        self.assertEqual(setup_page.status_code, 200)
        self.assertIn("no-store", setup_page.headers.get("cache-control", ""))
        setup_script = self.client.get("/js/admin-setup.js")
        self.assertEqual(setup_script.status_code, 200)
        self.assertIn("no-store", setup_script.headers.get("cache-control", ""))
        self.assertEqual(self.client.get("/api/admin/status").json()["initialized"], False)
        self.assertEqual(self.client.get("/js/main.js").status_code, 200)
        self.assertIn("text/javascript", self.client.get("/js/main.js").headers.get("content-type", ""))
        for page in ("product.html", "cart.html", "checkout.html", "contact.html", "confirmation.html", "about.html"):
            page_response = self.client.get(f"/{page}")
            self.assertEqual(page_response.status_code, 200)
            self.assertIn('/js/main.js', page_response.text, f"{page} must load the storefront JavaScript")
        admin_html = self.client.get("/admin.html").text
        self.assertIn('href="/"', admin_html)
        self.assertIn("View website", admin_html)
        initial_catalog = self.client.get("/api/products")
        self.assertEqual(initial_catalog.status_code, 200)
        self.assertEqual(initial_catalog.json(), [])
        self.assertEqual(self.client.get("/api/admin/products").status_code, 401)
        self.assertEqual(self.client.get("/api/admin/discounts").status_code, 401)
        with patch("builtins.print"), TestClient(server.app, base_url="http://127.0.0.1", client=("192.0.2.10", 50001)) as remote_client:
            self.assertEqual(remote_client.post("/api/admin/setup", json={"password": "Strong Password 123!"}).status_code, 403)
        self.assertEqual(self.client.get("/json/products.json").status_code, 404)
        self.assertEqual(self.client.get("/data/admin.json").status_code, 404)

        recovery = self.set_up_admin()
        saved_master = json.loads((self.data_dir / "admin.json").read_text(encoding="utf-8"))["master_password_hash"]
        self.assertTrue(saved_master.startswith("pbkdf2_sha256$"))
        self.assertNotIn("Master Recovery 456!", (self.data_dir / "admin.json").read_text(encoding="utf-8"))
        self.assertEqual(self.client.post("/api/admin/recovery-password", json={"current_password": "wrong", "master_password": "Updated Master 567!"}).status_code, 400)
        master_update = self.client.post("/api/admin/recovery-password", json={"current_password": "Strong Password 123!", "master_password": "Updated Master 567!"})
        self.assertEqual(master_update.status_code, 200, master_update.text)
        self.assertEqual(self.client.post("/api/admin/login", json={"password": "incorrect"}).status_code, 401)
        admin_list = self.client.get("/api/admin/products")
        self.assertEqual(admin_list.status_code, 200, admin_list.text)

        old_image_index = json.loads((self.data_dir / "images.json").read_text(encoding="utf-8"))
        product_photo = self.upload()
        updated_image_index = json.loads((self.data_dir / "images.json").read_text(encoding="utf-8"))
        if isinstance(old_image_index, list):
            self.assertEqual(updated_image_index[:-1], old_image_index)
        self.assertGreaterEqual(len(updated_image_index), len(old_image_index))
        product = {
            "name": "Test Oak Chair", "category": "Chairs", "price_paise": 250000,
            "sale_price_paise": None, "sale_active": False,
            "description": "Test furniture", "dimensions": "45 × 50 × 85 cm", "materials": "Oak and linen",
            "images": [product_photo],
            "availability_confirmed": True, "in_stock": True, "active": True,
            "featured": True, "bestseller": False, "new_arrival": True,
            "discount_eligible": True,
        }
        added = self.client.post("/api/admin/products", json=product)
        self.assertEqual(added.status_code, 200, added.text)
        self.assertEqual(added.json()["dimensions"], "45 × 50 × 85 cm")
        self.assertEqual(added.json()["materials"], "Oak and linen")
        product_id = added.json()["id"]
        product_page = self.client.get("/api/admin/products/page?page=1&per_page=1&q=Oak&status=available")
        self.assertEqual(product_page.status_code, 200)
        self.assertEqual(product_page.json()["total"], 1)
        self.assertEqual(product_page.json()["records"][0]["id"], product_id)
        self.assertEqual(self.client.get("/api/products/test-oak-chair").status_code, 200)
        product_image_response = self.client.get(product_photo.split("?", 1)[0])
        self.assertEqual(product_image_response.status_code, 200)
        self.assertIn("immutable", product_image_response.headers.get("cache-control", ""))

        updated = {**added.json(), "price_paise": 275000}
        self.assertEqual(self.client.put(f"/api/admin/products/{product_id}", json=updated).json()["price_paise"], 275000)
        self.assertEqual(self.client.get("/api/products/test-oak-chair").json()["price_paise"], 275000)
        drive_image = "https://drive.google.com/thumbnail?id=TestDriveImageID123&sz=w1200"
        linked_product = {**updated, "images": [drive_image]}
        linked = self.client.put(f"/api/admin/products/{product_id}", json=linked_product)
        self.assertEqual(linked.status_code, 200, linked.text)
        self.assertEqual(linked.json()["images"], [drive_image])
        invalid_link = self.client.put(f"/api/admin/products/{product_id}", json={**linked_product, "images": ["http://example.com/chair.jpg"]})
        self.assertEqual(invalid_link.status_code, 400)
        self.assertEqual(self.client.put(f"/api/admin/products/{product_id}", json=updated).status_code, 200)

        homepage_photo = self.upload("homepage")
        # Retired homepage copy is hidden from storefront/admin payloads without
        # deleting old saved values from the existing store data.
        stored_settings = server.read_json("settings")
        stored_settings.update({"announcement": "Retired announcement", "promotional_heading": "Buy More. Save More."})
        server.write_json("settings", stored_settings)
        settings = self.client.get("/api/admin/settings").json()
        self.assertNotIn("announcement", settings)
        self.assertNotIn("promotional_heading", settings)
        settings.update({"homepage_heading": "A Better Chair", "hero_image": homepage_photo.split("?", 1)[0]})
        saved_settings = self.client.put("/api/admin/settings", json=settings)
        self.assertEqual(saved_settings.status_code, 200, saved_settings.text)
        self.assertNotIn("announcement", saved_settings.json())
        self.assertNotIn("promotional_heading", saved_settings.json())
        public_settings = self.client.get("/api/settings").json()
        self.assertEqual(public_settings["hero_image"], homepage_photo.split("?", 1)[0])
        self.assertNotIn("announcement", public_settings)
        self.assertNotIn("promotional_heading", public_settings)
        self.assertEqual(server.read_json("settings")["announcement"], "Retired announcement")

        legacy_discounts = {"tiers": [{"min_items": 1, "percent": 0}, {"min_items": 2, "percent": 5}], "discounts_enabled": True}
        server.write_json("discounts", legacy_discounts)
        public_discounts = self.client.get("/api/discounts").json()
        self.assertFalse(public_discounts["automatic_discount_enabled"])
        self.assertNotIn("tiers", public_discounts)
        self.assertEqual(self.client.put("/api/admin/discounts", json={"automatic_discount_enabled": True, "automatic_discount_percent": 10}).status_code, 200)
        saved_discounts = self.client.get("/api/admin/discounts").json()
        self.assertEqual(saved_discounts["tiers"], legacy_discounts["tiers"], "Saving the simple offer must preserve archived tier data.")
        quote = self.client.post("/api/cart/quote", json={"items": [{"product_id": product_id, "quantity": 2}]})
        self.assertEqual(quote.status_code, 200)
        self.assertEqual(quote.json()["total_paise"], 495000)
        self.assertEqual(quote.json()["discount_paise"], 55000)
        self.assertEqual(quote.json()["lines"][0]["name"], "Test Oak Chair")
        self.assertEqual(quote.json()["lines"][0]["quantity"], 2)

        unavailable_product = {**updated, "in_stock": False}
        self.assertEqual(self.client.put(f"/api/admin/products/{product_id}", json=unavailable_product).status_code, 200)
        unavailable_quote = self.client.post("/api/cart/quote", json={"items": [{"product_id": product_id, "quantity": 1}]})
        self.assertEqual(unavailable_quote.status_code, 400)
        self.assertIn("unavailable", unavailable_quote.json()["detail"].lower())
        self.assertEqual(self.client.put(f"/api/admin/products/{product_id}", json=updated).status_code, 200)

        order_body = {"idempotency_key": "c45bd081-d02c-4b7a-b32a-7f274fcdd292", "items": [{"product_id": product_id, "quantity": 1}], "customer": {"name": "Test Customer", "phone": "+91 90000 00000", "house": "Flat 4", "street": "Test Street", "landmark": "Test landmark", "city": "Delhi", "state": "Delhi", "pincode": "110015", "delivery_notes": "Call on arrival"}}
        order = self.client.post("/api/orders", json=order_body)
        self.assertEqual(order.status_code, 200, order.text)
        self.assertTrue(order.json()["whatsapp_url"].startswith("https://wa.me/919217299927?"))
        self.assertEqual(order.json()["quote"]["lines"][0]["name"], "Test Oak Chair")
        self.assertEqual(order.json()["quote"]["lines"][0]["quantity"], 1)
        self.assertEqual(order.json()["quote"]["total_paise"], 247500)
        from urllib.parse import parse_qs, urlsplit
        whatsapp_text = parse_qs(urlsplit(order.json()["whatsapp_url"]).query)["text"][0]
        self.assertIn("Order request " + order.json()["id"], whatsapp_text)
        self.assertIn("Unit price: INR 2,750.00", whatsapp_text)
        self.assertIn("Furniture discount (10%): − INR 275.00", whatsapp_text)
        self.assertIn("Merchandise total: INR 2,475.00", whatsapp_text)
        self.assertIn("Status: Pending showroom confirmation · Unpaid", whatsapp_text)
        self.assertIn("PIN code: 110015", whatsapp_text)
        replay = self.client.post("/api/orders", json=order_body)
        self.assertEqual(replay.status_code, 200, replay.text)
        self.assertEqual(replay.json()["id"], order.json()["id"])
        self.assertEqual(len(self.client.get("/api/admin/orders").json()), 1)
        self.assertNotIn("idempotency_key", self.client.get("/api/admin/orders").json()[0])
        self.assertEqual(self.client.get("/api/admin/orders").json()[0]["id"], order.json()["id"])
        paged_orders = self.client.get("/api/admin/orders/page?per_page=1&page=1")
        self.assertEqual(paged_orders.status_code, 200)
        self.assertEqual(paged_orders.json()["total"], 1)
        self.assertEqual(paged_orders.json()["records"][0]["id"], order.json()["id"])
        self.assertNotIn("idempotency_key", paged_orders.json()["records"][0])

        enquiry = self.client.post("/api/enquiries", json={"name": "Test Customer", "phone": "+91 90000 00000", "email": "customer@example.com", "subject": "Chair", "message": "Is this in stock?"})
        self.assertEqual(enquiry.status_code, 200, enquiry.text)
        self.assertIn("wa.me", enquiry.json()["whatsapp_url"])
        self.assertEqual(self.client.get("/api/admin/enquiries").json()[0]["id"], enquiry.json()["id"])
        for number in range(9):
            created = self.client.post("/api/enquiries", json={"name": f"Customer {number}", "phone": "9000000000", "message": "Another furniture question"})
            self.assertEqual(created.status_code, 200)
        blocked_enquiry = self.client.post("/api/enquiries", json={"name": "Rate Limited", "phone": "9000000000", "message": "This should be rate limited"})
        self.assertEqual(blocked_enquiry.status_code, 429)
        def add_historical_enquiries(data):
            data.setdefault("records", [])
            data["records"].extend({
                "id": f"HIST{number:02d}", "created_at": server.now_iso(), "status": "New",
                "archived": False, "name": f"Historical customer {number}", "phone": "9000000000",
                "email": "", "subject": "", "message": "Imported historical enquiry",
            } for number in range(11))
            return data
        server.update_json("enquiries", add_historical_enquiries)
        first_page = self.client.get("/api/admin/enquiries/page?per_page=20&page=1")
        second_page = self.client.get("/api/admin/enquiries/page?per_page=20&page=2")
        self.assertEqual(first_page.json()["total"], 21)
        self.assertEqual(len(first_page.json()["records"]), 20)
        self.assertEqual(len(second_page.json()["records"]), 1)
        searched_page = self.client.get("/api/admin/enquiries/page?q=Test%20Customer&status=New")
        self.assertEqual(searched_page.status_code, 200)
        self.assertEqual(searched_page.json()["total"], 1)
        self.assertEqual(self.client.get("/api/admin/enquiries/page?per_page=100").status_code, 422)
        self.assertEqual(self.client.get("/api/admin/enquiries/page?status=Replied").json()["total"], 0)
        self.assertEqual(self.client.get("/api/admin/enquiries/page?date_range=older").json()["total"], 0)
        archived = self.client.put(f"/api/admin/enquiries/{enquiry.json()['id']}", json={"action": "archive"})
        self.assertTrue(archived.json()["archived"])
        self.assertEqual(self.client.get("/api/admin/enquiries/page?archived=true").json()["total"], 1)
        restored = self.client.put(f"/api/admin/enquiries/{enquiry.json()['id']}", json={"action": "restore"})
        self.assertFalse(restored.json()["archived"])

        data_file = self.data_dir / "products.json"
        self.assertTrue(data_file.exists())
        self.assertEqual(json.loads(data_file.read_text(encoding="utf-8"))[0]["name"], "Test Oak Chair")

        self.assertEqual(self.client.post("/api/admin/change-password", json={"current_password": "wrong", "new_password": "Changed Password 456!"}).status_code, 400)
        changed = self.client.post("/api/admin/change-password", json={"current_password": "Strong Password 123!", "new_password": "Changed Password 456!"})
        self.assertEqual(changed.status_code, 200, changed.text)
        self.client.post("/api/admin/logout")
        self.assertEqual(self.client.post("/api/admin/login", json={"password": "Strong Password 123!"}).status_code, 401)
        self.assertEqual(self.client.post("/api/admin/login", json={"password": "Changed Password 456!"}).status_code, 200)
        self.client.post("/api/admin/logout")

        recovery_result = self.client.post("/api/admin/recover", json={"recovery_code": recovery, "new_password": "Recovered Password 789!"})
        self.assertEqual(recovery_result.status_code, 200, recovery_result.text)
        self.assertNotEqual(recovery_result.json()["recovery_code"], recovery)
        self.client.post("/api/admin/logout")
        self.assertEqual(self.client.post("/api/admin/recover", json={"recovery_code": recovery, "new_password": "Another Password 890!"}).status_code, 400)
        persistent_recovery = self.client.post("/api/admin/recover", json={"recovery_password": "Updated Master 567!", "new_password": "Master Reset Password 567!"})
        self.assertEqual(persistent_recovery.status_code, 200, persistent_recovery.text)
        self.assertTrue(persistent_recovery.json()["recovered_with_master_password"])
        self.assertEqual(persistent_recovery.json()["recovery_code"], "")
        self.client.post("/api/admin/logout")
        repeated_recovery = self.client.post("/api/admin/recover", json={"recovery_password": "Updated Master 567!", "new_password": "Final Admin Password 678!"})
        self.assertEqual(repeated_recovery.status_code, 200, repeated_recovery.text)
        self.assertTrue(repeated_recovery.json()["recovered_with_master_password"])
        self.client.post("/api/admin/logout")
        self.assertEqual(self.client.post("/api/admin/login", json={"password": "Master Reset Password 567!"}).status_code, 401)
        self.assertEqual(self.client.post("/api/admin/login", json={"password": "Final Admin Password 678!"}).status_code, 200)

        deleted = self.client.delete(f"/api/admin/products/{product_id}")
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertEqual(self.client.get("/api/products/test-oak-chair").status_code, 404)
        deleted_quote = self.client.post("/api/cart/quote", json={"items": [{"product_id": product_id, "quantity": 1}]})
        self.assertEqual(deleted_quote.status_code, 400)
        self.assertEqual(self.client.delete(f"/api/admin/orders/{order.json()['id']}").status_code, 200)
        self.assertEqual(self.client.get("/api/admin/orders").json(), [])
        self.assertEqual(self.client.delete(f"/api/admin/orders/{order.json()['id']}").status_code, 404)
        self.assertEqual(self.client.delete(f"/api/admin/enquiries/{enquiry.json()['id']}").status_code, 200)
        self.assertEqual(self.client.delete(f"/api/admin/enquiries/{enquiry.json()['id']}").status_code, 404)
        self.assertTrue(self.uploaded[0].exists(), "Deleting a product must leave its uploaded photo intact.")

    def test_single_automatic_discount_eligibility_and_order_snapshot(self):
        self.set_up_admin()
        products = [
            {"id": 1, "slug": "eligible-sofa", "name": "Eligible Sofa", "category": "Sofas", "price_paise": 1000000, "sale_price_paise": None, "sale_active": False, "sale_stack_discounts": False, "images": [], "active": True, "is_demo": False, "availability_confirmed": True, "in_stock": True, "discount_eligible": True},
            {"id": 2, "slug": "excluded-table", "name": "Excluded Table", "category": "Tables", "price_paise": 500000, "sale_price_paise": None, "sale_active": False, "sale_stack_discounts": False, "images": [], "active": True, "is_demo": False, "availability_confirmed": True, "in_stock": True, "discount_eligible": False},
        ]
        server.write_json("products", products)
        legacy = {"tiers": [{"min_items": 2, "percent": 5}], "discounts_enabled": True, "min_eligible_price_paise": 0}
        server.write_json("discounts", legacy)

        public = self.client.get("/api/settings").json()["discounts"]
        self.assertFalse(public["automatic_discount_enabled"], "Old tier settings must not silently activate an offer.")
        self.assertNotIn("tiers", public)
        self.assertNotIn("tiers", self.client.get("/api/discounts").json())

        enabled = self.client.put("/api/admin/discounts", json={"automatic_discount_enabled": True, "automatic_discount_percent": 10})
        self.assertEqual(enabled.status_code, 200, enabled.text)
        self.assertEqual(self.client.get("/api/admin/discounts").json()["tiers"], legacy["tiers"])
        eligible_quote = self.client.post("/api/cart/quote", json={"items": [{"product_id": 1, "quantity": 1}]}).json()
        self.assertEqual(eligible_quote["subtotal_paise"], 1000000)
        self.assertEqual(eligible_quote["discount_paise"], 100000)
        self.assertEqual(eligible_quote["total_paise"], 900000)

        mixed_items = [{"product_id": 1, "quantity": 1}, {"product_id": 2, "quantity": 1}]
        mixed_10 = self.client.post("/api/cart/quote", json={"items": mixed_items}).json()
        self.assertEqual(mixed_10["subtotal_paise"], 1500000)
        self.assertEqual(mixed_10["discount_paise"], 100000)
        self.assertEqual(mixed_10["total_paise"], 1400000)
        self.assertFalse(mixed_10["lines"][1]["discount_eligible"])

        customer = {"name": "Fixture Customer", "phone": "+91 90000 00000", "house": "Flat 12", "street": "Market Road", "city": "Delhi", "state": "Delhi", "pincode": "110015"}
        order_10_body = {"idempotency_key": "bb751c68-37d6-49cf-abbe-33462edba12e", "items": mixed_items, "customer": customer, "total_paise": 1}
        order_10 = self.client.post("/api/orders", json=order_10_body)
        self.assertEqual(order_10.status_code, 200, order_10.text)
        self.assertEqual(order_10.json()["quote"]["total_paise"], 1400000, "Client totals must not control the saved quote.")
        self.assertEqual(order_10.json()["payment_status"], "Unpaid")
        saved_10 = self.client.get("/api/admin/orders").json()[0]
        snapshot_10 = saved_10["quote_snapshot"]
        self.assertEqual(saved_10["total_paise"], 1400000)
        self.assertEqual(snapshot_10["lines"][0]["total_after_discount_paise"], 900000)
        self.assertEqual(snapshot_10["lines"][1]["total_after_discount_paise"], 500000)

        from urllib.parse import parse_qs, urlsplit
        whatsapp_10 = parse_qs(urlsplit(order_10.json()["whatsapp_url"]).query)["text"][0]
        for expected_line in (
            "Eligible Sofa", "Quantity: 1 · Unit price: INR 10,000.00",
            "Item subtotal: INR 10,000.00", "Furniture discount: − INR 1,000.00",
            "Item total: INR 9,000.00", "Excluded Table",
            "Quantity: 1 · Unit price: INR 5,000.00", "Item total: INR 5,000.00",
            "Subtotal: INR 15,000.00", "Furniture discount (10%): − INR 1,000.00",
            "Merchandise total: INR 14,000.00", "Delivery charges: To be confirmed by the showroom",
            "Recipient: Fixture Customer", "Phone: +91 90000 00000",
            "Delivery address: Flat 12, Market Road", "PIN code: 110015",
            "Status: Pending showroom confirmation · Unpaid",
        ):
            self.assertIn(expected_line, whatsapp_10)

        changed = self.client.put("/api/admin/discounts", json={"automatic_discount_enabled": True, "automatic_discount_percent": 15})
        self.assertEqual(changed.status_code, 200, changed.text)
        mixed_15 = self.client.post("/api/cart/quote", json={"items": mixed_items}).json()
        self.assertEqual(mixed_15["discount_paise"], 150000)
        self.assertEqual(mixed_15["total_paise"], 1350000)

        order_15_body = {"idempotency_key": "81655eec-0055-44f5-b868-ad93ca5c2a2a", "items": mixed_items, "customer": customer}
        order_15 = self.client.post("/api/orders", json=order_15_body)
        self.assertEqual(order_15.status_code, 200, order_15.text)
        self.assertEqual(order_15.json()["quote"]["total_paise"], 1350000)
        self.assertEqual(order_15.json()["payment_status"], "Unpaid")
        saved_orders = self.client.get("/api/admin/orders").json()
        saved_15 = next(row for row in saved_orders if row["id"] == order_15.json()["id"])
        self.assertEqual(saved_15["quote_snapshot"]["discount_percent"], 15)
        self.assertEqual(saved_15["quote_snapshot"]["total_paise"], 1350000)

        self.client.put("/api/admin/discounts", json={"automatic_discount_enabled": False, "automatic_discount_percent": 15})
        disabled_quote = self.client.post("/api/cart/quote", json={"items": mixed_items}).json()
        self.assertEqual(disabled_quote["discount_paise"], 0)
        self.assertEqual(disabled_quote["total_paise"], 1500000)
        replay_10 = self.client.post("/api/orders", json=order_10_body)
        self.assertEqual(replay_10.status_code, 200, replay_10.text)
        self.assertEqual(replay_10.json()["id"], order_10.json()["id"])
        self.assertEqual(replay_10.json()["quote"], snapshot_10, "A later offer change must not rewrite the ₹14,000 order snapshot.")
        replay_15 = self.client.post("/api/orders", json=order_15_body)
        self.assertEqual(replay_15.status_code, 200, replay_15.text)
        self.assertEqual(replay_15.json()["id"], order_15.json()["id"])
        self.assertEqual(len(self.client.get("/api/admin/orders").json()), 2, "Repeated submissions should not create duplicate orders.")

        invalid_rate = self.client.put("/api/admin/discounts", json={"automatic_discount_enabled": True, "automatic_discount_percent": 100.01})
        self.assertEqual(invalid_rate.status_code, 400)
        missing_pin = self.client.post("/api/orders", json={"idempotency_key": "afaf33b7-5d28-4a82-9d82-760be89f49ea", "items": mixed_items, "customer": {**customer, "pincode": ""}})
        self.assertEqual(missing_pin.status_code, 400)

    def test_bootstrap_environment_never_overwrites_initialized_admin(self):
        self.set_up_admin()
        sentinels = {
            "products": [{"id": 81, "name": "Saved Chair"}],
            "settings": {"business_name": "Saved Store"},
            "discounts": {"tiers": [{"min_items": 2, "percent": 5}]},
            "orders": {"records": [{"id": "TEST-ORDER", "customer_name": "Fixture Customer"}]},
            "enquiries": {"records": [{"id": "TEST-MESSAGE", "message": "Fixture enquiry"}]},
            "images": {"records": [{"path": "/images/products/fixture.jpg"}]},
        }
        for name, value in sentinels.items():
            server.write_json(name, value)
        saved_data = {name: server.read_json(name) for name in sentinels}
        original = server.admin_data()
        original_password_hash = original["password_hash"]
        original_master_hash = original["master_password_hash"]
        with patch.dict(os.environ, {
            "INITIAL_ADMIN_PASSWORD": "Ignored Bootstrap Admin 234!",
            "INITIAL_MASTER_PASSWORD": "Ignored Bootstrap Master 567!",
        }):
            server.initialize_admin_from_environment()
            self.assertEqual(server.admin_data()["password_hash"], original_password_hash)
            self.assertEqual(server.admin_data()["master_password_hash"], original_master_hash)
            self.assertEqual(self.client.post("/api/admin/login", json={"password": "Ignored Bootstrap Admin 234!"}).status_code, 401)
            self.assertEqual(self.client.post("/api/admin/login", json={"password": "Strong Password 123!"}).status_code, 200)
            # A second initialization call models another application startup.
            server.initialize_admin_from_environment()
            self.assertEqual(server.admin_data()["password_hash"], original_password_hash)

        self.assertEqual({name: server.read_json(name) for name in sentinels}, saved_data)


    def test_homepage_hero_replacement_is_atomic_unique_and_restart_safe(self):
        self.set_up_admin()
        product_url = self.upload("product", content=b"\xff\xd8\xff\xe0" + b"PRODUCT" * 4)
        product_path = self.image_dir / product_url.split("?", 1)[0].removeprefix("/images/")
        product_bytes = product_path.read_bytes()

        hero_a_bytes = b"\xff\xd8\xff\xe0" + b"HERO-A" * 4
        hero_a_url = self.upload("homepage", content=hero_a_bytes, filename="hero-a.jpg")
        hero_a_path = self.image_dir / hero_a_url.split("?", 1)[0].removeprefix("/images/")
        self.assertIn("/homepage/hero/hero_", hero_a_url)
        self.assertTrue(hero_a_path.is_file())
        self.assertNotEqual(self.client.get("/api/settings").json()["hero_image"], hero_a_url.split("?", 1)[0])

        saved_a = self.save_hero_settings(hero_a_url)
        self.assertEqual(saved_a["hero_image"], hero_a_url.split("?", 1)[0])
        self.assertEqual(self.client.get("/api/settings").json()["hero_image"], saved_a["hero_image"])
        self.assertEqual(self.client.get(saved_a["hero_image"]).content, hero_a_bytes)
        self.assertIn("immutable", self.client.get(saved_a["hero_image"]).headers.get("cache-control", ""))

        hero_b_bytes = b"\xff\xd8\xff\xe0" + b"HERO-B" * 4
        hero_b_url = self.upload("homepage", content=hero_b_bytes, filename="hero-b.jpg")
        hero_b_path = self.image_dir / hero_b_url.split("?", 1)[0].removeprefix("/images/")
        self.assertTrue(hero_a_path.is_file(), "The active image must remain until its replacement is activated.")
        self.assertTrue(hero_b_path.is_file())
        self.assertEqual(self.client.get("/api/settings").json()["hero_image"], saved_a["hero_image"])

        saved_b = self.save_hero_settings(hero_b_url)
        hero_b_url = saved_b["hero_image"]
        hero_b_path = self.image_dir / hero_b_url.removeprefix("/images/")
        self.assertEqual(self.client.get("/api/settings").json()["hero_image"], hero_b_url)
        self.assertFalse(hero_a_path.exists())
        self.assertEqual([path for path in (self.image_dir / "homepage" / "hero").iterdir() if path.is_file()], [hero_b_path])
        self.assertEqual(self.client.get(hero_b_url).content, hero_b_bytes)
        self.assertEqual(self.client.get(hero_a_url.split("?", 1)[0]).status_code, 404)
        self.assertTrue(product_path.is_file())
        self.assertEqual(product_path.read_bytes(), product_bytes)
        self.assertEqual(self.client.get(product_url.split("?", 1)[0]).content, product_bytes)

        image_index = server.read_json("images")
        indexed_text = json.dumps(image_index)
        self.assertIn(product_url.split("?", 1)[0], indexed_text)
        self.assertNotIn("homepage/hero/", indexed_text)

        failed_upload = self.client.post("/api/admin/upload-image", data={"kind": "homepage"}, files={"file": ("broken.jpg", b"not an image", "image/jpeg")})
        self.assertEqual(failed_upload.status_code, 400)
        self.assertEqual(self.client.get("/api/settings").json()["hero_image"], hero_b_url)
        self.assertEqual(list((self.image_dir / "homepage" / "hero").iterdir()), [hero_b_path])

        # Close and reopen the app against the same settings and image storage.
        self.client_context.__exit__(None, None, None)
        self.client_context = TestClient(server.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))
        with redirect_stdout(io.StringIO()), patch("builtins.print"):
            self.client = self.client_context.__enter__()
        self.assertEqual(self.client.get("/api/settings").json()["hero_image"], hero_b_url)
        self.assertEqual(self.client.get(hero_b_url).content, hero_b_bytes)
        self.assertFalse(hero_a_path.exists())
        self.assertTrue(product_path.is_file())

    def test_robots_and_sitemap_use_runtime_origin_and_hide_admin_pages(self):
        with patch.dict(os.environ, {"PUBLIC_SITE_URL": ""}):
            robots = self.client.get("/robots.txt")
            sitemap = self.client.get("/sitemap.xml")
        self.assertEqual(robots.status_code, 200)
        self.assertIn("Disallow: /admin.html", robots.text)
        self.assertIn("Disallow: /admin-setup.html", robots.text)
        self.assertNotIn("localhost", robots.text)
        self.assertEqual(sitemap.status_code, 200)
        self.assertIn("http://127.0.0.1/", sitemap.text)
        self.assertNotIn("localhost", sitemap.text)
        with patch.dict(os.environ, {"PUBLIC_SITE_URL": "https://shop.example.test/"}):
            self.assertEqual(server.configured_public_site_url(), "https://shop.example.test")
        with patch.dict(os.environ, {"PUBLIC_SITE_URL": "http://shop.example.test"}):
            with self.assertRaisesRegex(RuntimeError, "HTTPS origin"):
                server.configured_public_site_url()


class RailwayStorageTests(unittest.TestCase):
    def test_json_storage_defaults_to_railway_volume(self):
        with tempfile.TemporaryDirectory() as temporary:
            volume = Path(temporary).resolve()
            with patch.dict(os.environ, {
                "RAILWAY_VOLUME_MOUNT_PATH": str(volume),
                "STORAGE_DIR": "",
                "DATA_DIR": "",
            }, clear=True):
                self.assertEqual(server.configured_storage_root(), volume)
                self.assertEqual(server.configured_data_dir(), volume / "json")

    def test_startup_preserves_existing_json_records_and_admin_credentials(self):
        with tempfile.TemporaryDirectory() as temporary:
            volume = Path(temporary).resolve()
            data_dir = volume / "json"
            image_dir = volume / "images"
            data_dir.mkdir()
            originals = {
                "products": [{"id": 51, "name": "Keep this product"}],
                "settings": {"business_name": "Keep this store"},
                "discounts": {"tiers": [{"min_items": 3, "percent": 7}]},
                "orders": {"records": [{"id": "KEEP-ORDER"}]},
                "enquiries": {"records": [{"id": "KEEP-ENQUIRY"}]},
                "admin": {
                    "initialized": True,
                    "password_hash": "preserve-admin-hash",
                    "master_password_hash": "preserve-master-hash",
                    "recovery_hash": "preserve-recovery-hash",
                },
            }
            original_bytes = {}
            for name, value in originals.items():
                path = data_dir / f"{name}.json"
                path.write_text(json.dumps(value), encoding="utf-8")
                original_bytes[name] = path.read_bytes()
            patches = [
                patch.object(server, "STORAGE_ROOT", volume),
                patch.object(server, "DATA_DIR", data_dir),
                patch.object(server, "IMAGE_DIR", image_dir),
                patch.object(server, "PRODUCT_IMAGE_DIR", image_dir / "products"),
                patch.object(server, "HOMEPAGE_IMAGE_DIR", image_dir / "homepage" / "hero"),
                patch.object(server, "PRODUCTION_MODE", False),
                patch.object(server, "RAILWAY_MODE", False),
            ]
            with patch.dict(os.environ, {"DATABASE_URL": "", "LEGACY_JSON_MODE": "true"}, clear=True):
                for item in patches:
                    item.start()
                try:
                    server.initialize_storage(bootstrap_admin=True)
                    for name, saved_bytes in original_bytes.items():
                        self.assertEqual((data_dir / f"{name}.json").read_bytes(), saved_bytes)
                finally:
                    for item in reversed(patches):
                        item.stop()

    def test_database_credentials_migrate_only_into_missing_json_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary) / "json"
            legacy_admin = {
                "initialized": True,
                "password_hash": "existing-admin-hash",
                "master_password_hash": "existing-master-hash",
                "recovery_hash": "existing-recovery-hash",
                "user_id": "existing-admin-id",
            }
            with patch.object(server, "DATA_DIR", data_dir), \
                    patch.dict(os.environ, {"DATABASE_URL": "configured"}, clear=True), \
                    patch("database_store.admin_data", return_value=legacy_admin):
                server.initialize_admin_from_environment()
                saved = json.loads((data_dir / "admin.json").read_text(encoding="utf-8"))
                self.assertEqual(saved, legacy_admin)
                original_bytes = (data_dir / "admin.json").read_bytes()
                server.initialize_admin_from_environment()
                self.assertEqual((data_dir / "admin.json").read_bytes(), original_bytes)

    def test_missing_json_primary_is_restored_from_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            data_dir = Path(temporary)
            backup_data = {"records": [{"id": "KEEP-BACKUP-ORDER"}]}
            backup_path = data_dir / "orders.json.bak"
            backup_path.write_text(json.dumps(backup_data), encoding="utf-8")
            original_backup = backup_path.read_bytes()
            with patch.object(server, "DATA_DIR", data_dir):
                server.restore_json_backups(("orders",))
                self.assertEqual(server.read_json("orders"), backup_data)
                self.assertEqual(backup_path.read_bytes(), original_backup)

    def test_production_requires_postgres_before_initializing_json_storage(self):
        with tempfile.TemporaryDirectory() as temporary:
            storage = Path(temporary)
            data_dir = storage / "json"
            image_dir = storage / "images"
            environment = {
                "APP_ENV": "production",
                "STORAGE_DIR": str(storage),
                "RAILWAY_VOLUME_MOUNT_PATH": str(storage),
                "SESSION_SECRET": "S" * 48,
                "INITIAL_ADMIN_PASSWORD": "Production Admin 123!",
                "INITIAL_MASTER_PASSWORD": "Production Master 456!",
            }
            patches = [
                patch.object(server, "PRODUCTION_MODE", True),
                patch.object(server, "RAILWAY_MODE", True),
                patch.object(server, "SESSION_SECRET_CONFIGURED", True),
                patch.object(server, "SESSION_SECRET", environment["SESSION_SECRET"]),
                patch.object(server, "STORAGE_ROOT", storage),
                patch.object(server, "DATA_DIR", data_dir),
                patch.object(server, "IMAGE_DIR", image_dir),
                patch.object(server, "PRODUCT_IMAGE_DIR", image_dir / "products"),
                patch.object(server, "HOMEPAGE_IMAGE_DIR", image_dir / "homepage" / "hero"),
            ]
            with patch.dict("os.environ", environment, clear=True):
                for item in patches:
                    item.start()
                try:
                    with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
                        server.initialize_storage()
                    self.assertFalse(data_dir.exists())
                    self.assertFalse(image_dir.exists())
                finally:
                    for item in reversed(patches):
                        item.stop()

    def test_starting_images_copy_once_without_overwriting_saved_photos(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source_images = root / "source"
            persistent_images = root / "persistent"
            source_photo = source_images / "products" / "oak-chair.jpg"
            source_photo.parent.mkdir(parents=True)
            source_photo.write_bytes(b"bundled-photo")
            with patch.object(server, "SOURCE_IMAGE_DIR", source_images), patch.object(server, "IMAGE_DIR", persistent_images):
                server.copy_starting_images()
                saved_photo = persistent_images / "products" / "oak-chair.jpg"
                self.assertEqual(saved_photo.read_bytes(), b"bundled-photo")
                saved_photo.write_bytes(b"owner-managed-photo")
                source_photo.write_bytes(b"new-photo-from-a-later-deploy")
                server.copy_starting_images()
                self.assertEqual(saved_photo.read_bytes(), b"owner-managed-photo")


if __name__ == "__main__":
    unittest.main()
