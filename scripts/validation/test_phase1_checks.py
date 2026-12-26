import unittest

from phase1_checks import validate_boarding_model


class BoardingCardinalityTests(unittest.TestCase):
    def setUp(self):
        self.topology = {
            "sites": [{"id": "a"}, {"id": "b"}],
            "stationStops": [{"id": "logical", "siteIds": ["a", "b"]}],
            "platformReferences": [{"id": "ref", "siteId": "a", "physicalPlatformFaceId": "face-a"}],
            "serviceCalls": [{"id": "call", "stopId": "logical", "platformReferenceId": "ref",
                              "platformFaceId": "face-a", "pickupAllowed": True, "dropoffAllowed": True}],
            "platformFaces": [{"id": "face-a", "siteId": "a"}, {"id": "face-b", "siteId": "b"},
                              {"id": "alternate-face-a", "siteId": "a"}],
            "boardingPoints": [{"id": "point", "platformFaceId": "face-a", "siteId": "a"}],
            "boardingInterfaces": [{"id": "board", "serviceCallId": "call", "boardingPointId": "point", "kind": "BOARD"},
                                   {"id": "alight", "serviceCallId": "call", "boardingPointId": "point", "kind": "ALIGHT"}],
        }

    def test_board_and_alight_are_distinct(self):
        validate_boarding_model(self.topology)

    def test_unmapped_call_is_allowed_without_boarding_interfaces(self):
        self.topology["serviceCalls"][0]["platformFaceId"] = None
        self.topology["boardingInterfaces"] = []
        validate_boarding_model(self.topology)

    def test_cross_site_face_is_rejected_even_in_same_logical_stop(self):
        self.topology["serviceCalls"][0]["platformFaceId"] = "face-b"
        with self.assertRaisesRegex(ValueError, "contradicts its reference site"):
            validate_boarding_model(self.topology)

    def test_call_cannot_conflict_with_mapped_reference(self):
        self.topology["serviceCalls"][0]["platformFaceId"] = "alternate-face-a"
        with self.assertRaisesRegex(ValueError, "conflicts with the mapped PlatformReference"):
            validate_boarding_model(self.topology)

    def test_boarding_cannot_jump_to_another_face(self):
        self.topology["boardingPoints"][0]["platformFaceId"] = "alternate-face-a"
        with self.assertRaisesRegex(ValueError, "crosses platform faces"):
            validate_boarding_model(self.topology)

    def test_duplicate_interface_is_rejected(self):
        same_boarding = {**self.topology["boardingInterfaces"][0], "id": "duplicate"}
        self.topology["boardingInterfaces"].append(same_boarding)
        with self.assertRaisesRegex(ValueError, "Duplicate boarding interface"):
            validate_boarding_model(self.topology)

    def test_boarding_respects_pickup_policy(self):
        self.topology["serviceCalls"][0]["pickupAllowed"] = False
        with self.assertRaisesRegex(ValueError, "conflicts with the published stop policy"):
            validate_boarding_model(self.topology)


if __name__ == "__main__":
    unittest.main()
