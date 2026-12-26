"""Check the read-only app against the recorded route controls."""
from pathlib import Path
import json
import unittest

from fastapi.testclient import TestClient
from backend.app.demo import app


class SnapshotTests(unittest.TestCase):
    def test_graph_and_route_controls(self):
        path = Path(__file__).resolve().parents[2] / "docs/topology-v3-api.json"
        reference = json.loads(path.read_text(encoding="utf-8"))
        with TestClient(app) as client:
            stations = client.get("/api/stations").json()
            self.assertEqual(stations["revisionId"], reference["revisionId"])
            self.assertEqual(len(stations["statuses"]), 57)
            for case in reference["controls"]:
                with self.subTest(case=case):
                    body = {key: {"kind": "COMPLEX", "id": case[key]}
                            for key in ("origin", "destination")}
                    body.update(objective=case["objective"], alternatives=case["alternatives"])
                    response = client.post("/api/routes", json=body)
                    self.assertEqual(response.status_code, 200)
                    result = response.json()
                    self.assertEqual(result["outcome"], "ROUTE_FOUND")
                    best = result["routes"][0]["metrics"]
                    self.assertEqual(best["segmentCount"], case["segments"])
                    self.assertEqual(best["transferCount"], case["transfers"])
