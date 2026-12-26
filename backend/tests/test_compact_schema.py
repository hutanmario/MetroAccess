from collections import Counter
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from backend.app.database.compact_plan import build_compact_plan
from backend.app.routing.compact_read import load_claims
from backend.app.routing.graph import RoutingError


class CompactSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.plan = build_compact_plan()

    def test_compact_counts_and_relationship_identity(self):
        plan = self.plan
        self.assertEqual((plan.summary()["nodes"], plan.summary()["relationships"]), (1030, 4888))
        self.assertEqual(set(plan.nodes), {"Station", "Site", "Stop", "Line", "Service", "Call", "Point"})
        for kind, rows, pairs in (("PATH_TO", 1429, 979), ("TRANSFER_TO", 38, 35), ("TRANSFER_RULE", 66, 66)):
            edges = plan.relationships[kind]
            self.assertEqual(len({edge["properties"]["key"] for edge in edges}), rows)
            self.assertEqual(len({(edge["fromKey"], edge["toKey"]) for edge in edges}), pairs)
        self.assertEqual(sum(edge["fromKey"] == edge["toKey"] for edge in plan.relationships["TRANSFER_TO"]), 4)
        self.assertEqual(Counter(edge["properties"]["transferType"] for edge in plan.relationships["TRANSFER_RULE"])[3], 6)

    def test_pathway_claims_do_not_imply_structural_or_operational_confirmation(self):
        paths = self.plan.relationships["PATH_TO"]
        self.assertEqual(sum(row["properties"]["mode"] == "elevator" for row in paths), 368)
        self.assertTrue(all(row["properties"]["structuralStatus"] == row["properties"]["operationalStatus"] == "UNKNOWN"
                            for row in paths))

    def test_external_provenance_validates_hash_and_fails_closed(self):
        plan = self.plan
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "registry.json"
            with self.assertRaisesRegex(RoutingError, "Registrul"):
                load_claims(path, plan.registry_hash, plan.dataset_id, plan.revision_id)
            path.write_bytes(plan.registry)
            claims = load_claims(path, plan.registry_hash, plan.dataset_id, plan.revision_id)
            self.assertEqual(sum(map(len, claims.values())), 3139)
            bad_hash = sha256(b"incorrect registry").hexdigest()
            with self.assertRaisesRegex(RoutingError, "Registrul"):
                load_claims(path, bad_hash, plan.dataset_id, plan.revision_id)
