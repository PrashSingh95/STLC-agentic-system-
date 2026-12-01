import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("stlc_run", ROOT / "scripts" / "stlc_run.py")
stlc_run = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stlc_run)
SCHEMA = stlc_run.load_json(ROOT / "schemas" / "run-request.schema.json")


class RunContractTests(unittest.TestCase):
    def test_website_requires_exact_allowed_origin(self):
        request = {"mode": "website_url", "target": {"url": "http://127.0.0.1:8085/"},
                   "authorization": {"allowed_origins": ["http://127.0.0.1:8085"]}}
        self.assertEqual(stlc_run.validate_request(request, SCHEMA), [])
        request["authorization"]["allowed_origins"] = ["http://localhost:8085"]
        self.assertIn("website target origin must be explicitly authorized", stlc_run.validate_request(request, SCHEMA))

    def test_mobile_mode_is_valid_contract_input(self):
        request = {"mode": "mobile_app", "target": {"build": "demo.apk", "platform": "android"}, "authorization": {}}
        self.assertEqual(stlc_run.validate_request(request, SCHEMA), [])

    def test_request_schema_rejects_unknown_fields(self):
        request = {"mode": "website_url", "target": {"url": "https://example.test"},
                   "authorization": {"allowed_origins": ["https://example.test"]}, "surprise": True}
        self.assertIn("unknown request field: surprise", stlc_run.validate_request(request, SCHEMA))


if __name__ == "__main__":
    unittest.main()
