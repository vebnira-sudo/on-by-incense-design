import os
import tempfile
import unittest
from pathlib import Path

import server


class StoreApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        server.DATA_DIR = Path(self.temp.name) / "data"
        server.UPLOAD_DIR = server.DATA_DIR / "uploads"
        server._storage_initialized = False
        server.flask_app.secret_key = "test-session-secret-that-is-not-used-in-production"
        server.flask_app.config["TESTING"] = True
        server.flask_app.config["SESSION_COOKIE_SECURE"] = False
        os.environ["OBI_BOOTSTRAP_SECRET"] = "test-one-time-bootstrap-secret"
        self.client = server.flask_app.test_client()
        self.client.get("/api/health")

    def tearDown(self):
        self.temp.cleanup()

    def origin(self):
        return {"Origin": "http://localhost"}

    def setup_admin(self):
        result = self.client.post("/api/admin/setup", headers={**self.origin(), "X-Bootstrap-Secret": os.environ["OBI_BOOTSTRAP_SECRET"]}, json={"password": "StrongStorePass123!"})
        self.assertEqual(result.status_code, 201, result.get_json())
        recovery_code = result.get_json()["recovery_code"]
        self.assertNotIn(recovery_code, (server.DATA_DIR / "admin.json").read_text(encoding="utf-8"))
        return recovery_code

    def login(self, password="StrongStorePass123!"):
        return self.client.post("/api/admin/login", headers=self.origin(), json={"password": password})

    def test_admin_setup_login_and_forbidden_product_write(self):
        self.assertEqual(self.client.get("/api/admin/products").status_code, 401)
        self.setup_admin()
        self.assertEqual(self.login("IncorrectPassword123!").status_code, 401)
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.client.get("/api/admin/me").status_code, 200)
        self.assertEqual(self.client.post("/api/admin/products", headers=self.origin(), json={"name": "New chair"}).status_code, 400)

    def test_products_quotes_orders_and_restart_persistence(self):
        self.setup_admin(); self.login()
        added = self.client.post("/api/admin/products", headers=self.origin(), json={
            "name": "Test Chair", "category": "Chairs", "price_paise": 125000,
            "images": ["/assets/images/WhatsApp Image 2026-11-11 at 10.19.58 AM.jpeg"],
            "availability_confirmed": True, "in_stock": True, "active": True,
        })
        self.assertEqual(added.status_code, 201, added.get_json())
        product_id = added.get_json()["id"]
        self.assertTrue(any(row["id"] == product_id for row in self.client.get("/api/products").get_json()))
        quote = self.client.post("/api/cart/quote", json={"items": [{"product_id": product_id, "quantity": 2}]})
        self.assertEqual(quote.status_code, 200, quote.get_json())
        self.assertEqual(quote.get_json()["subtotal_paise"], 250000)
        order = self.client.post("/api/orders", json={"items": [{"product_id": product_id, "quantity": 1}],
            "customer_name": "Test Customer", "phone": "9999999999", "address": "Test address",
            "city": "Delhi", "state": "Delhi"})
        self.assertEqual(order.status_code, 201, order.get_json())
        self.assertEqual(len(server.read_json("orders")), 1)
        self.assertTrue((server.DATA_DIR / "products.json").exists())

    def test_password_change_and_recovery_rotate_credentials(self):
        recovery = self.setup_admin(); self.login()
        changed = self.client.post("/api/admin/password", headers=self.origin(), json={
            "current_password": "StrongStorePass123!", "new_password": "NewStrongStorePass456!"})
        self.assertEqual(changed.status_code, 200, changed.get_json())
        self.assertEqual(self.login("StrongStorePass123!").status_code, 401)
        self.assertEqual(self.login("NewStrongStorePass456!").status_code, 200)
        reset = self.client.post("/api/admin/password-recovery", headers=self.origin(), json={
            "recovery_code": recovery, "new_password": "RecoveredStorePass789!"})
        self.assertEqual(reset.status_code, 200, reset.get_json())
        rotated = reset.get_json()["recovery_code"]
        self.assertNotEqual(recovery, rotated)
        self.assertEqual(self.client.post("/api/admin/password-recovery", headers=self.origin(), json={
            "recovery_code": recovery, "new_password": "AnotherStrongPass123!"}).status_code, 401)
        self.assertEqual(self.login("RecoveredStorePass789!").status_code, 200)

    def test_enquiry_archive_and_image_upload(self):
        self.setup_admin(); self.login()
        enquiry = self.client.post("/api/enquiries", json={"name": "Customer", "phone": "1234567890", "subject": "Chair", "message": "Please call me."})
        self.assertEqual(enquiry.status_code, 201, enquiry.get_json())
        enquiry_id = enquiry.get_json()["id"]
        self.assertEqual(self.client.get("/api/admin/enquiries").status_code, 200)
        archived = self.client.patch(f"/api/admin/enquiries/{enquiry_id}", headers=self.origin(), json={"action": "archive"})
        self.assertEqual(archived.status_code, 200, archived.get_json())
        self.assertEqual(self.client.get("/api/admin/enquiries?archived=true").get_json()["total"], 1)
        png = b"\x89PNG\r\n\x1a\n" + b"test-image"
        uploaded = self.client.post("/api/admin/uploads", headers=self.origin(), data={"file": (bytes_file(png), "chair.png", "image/png")})
        self.assertEqual(uploaded.status_code, 201, uploaded.get_json())
        image_url = uploaded.get_json()["url"]
        image_response = self.client.get(image_url)
        self.assertEqual(image_response.status_code, 200)
        image_response.close()


def bytes_file(value):
    from io import BytesIO
    return BytesIO(value)


if __name__ == "__main__":
    unittest.main()
