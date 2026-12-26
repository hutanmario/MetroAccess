import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.app.database import compact_switch as switch


class CompactSwitchTest(unittest.TestCase):
    legacy = SimpleNamespace(dataset_id="metroaccess-real", revision_key="legacy")
    compact = SimpleNamespace(revision_key="compact")

    def test_writes_reject_live_lease_or_unexpected_pointer(self):
        for state in (("legacy", "owner", True), ("other", None, False)):
            with self.subTest(state=state), patch.object(switch, "lock_dataset", return_value=state):
                tx = Mock()
                with self.assertRaisesRegex(ValueError, "active revision changed or an import owns"):
                    switch.switch_revision(tx, self.compact, self.legacy, rollback=False)
                tx.run.assert_not_called()

    def test_failed_candidate_audit_prevents_pointer_write(self):
        with (patch.object(switch, "lock_dataset", return_value=("legacy", None, False)),
              patch.object(switch, "check_legacy"),
              patch.object(switch, "check_candidate", return_value=("STAGING", "hash", 25)),
              patch.object(switch, "audit_compact", side_effect=ValueError("audit failed"))):
            tx = Mock()
            with self.assertRaisesRegex(ValueError, "audit failed"):
                switch.switch_revision(tx, self.compact, self.legacy, rollback=False)
            tx.run.assert_not_called()

    def test_rollback_uses_v1_even_when_v2_registry_is_unavailable(self):
        tx = Mock()
        moved, active = Mock(), Mock()
        moved.single.return_value = {"key": "legacy"}
        active.data.return_value = [{"key": "legacy", "state": "PUBLISHED", "schemaVersion": 1}]
        tx.run.side_effect = [moved, active]
        with (patch.object(switch, "lock_dataset", return_value=("compact", None, False)),
              patch.object(switch, "check_legacy"),
              patch.object(switch, "check_candidate", side_effect=OSError) as candidate,
              patch.object(switch, "audit_revision", return_value={"status": "passed"}),
              patch.object(switch, "read_active", return_value=({}, [], [])),
              patch.object(switch, "build_projection")):
            result = switch.switch_revision(tx, self.compact, self.legacy, rollback=True)
        self.assertEqual(result["activeKey"], "legacy")
        self.assertEqual(tx.run.call_args_list[0].args, (switch.MOVE_POINTER, {
            "dataset": "metroaccess-real", "source": "compact", "target": "legacy",
            "targetState": "PUBLISHED", "sourceAfter": "STAGING",
        }))
        candidate.assert_not_called()
