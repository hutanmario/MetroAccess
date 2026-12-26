from dataclasses import replace
from functools import partial
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from neo4j.exceptions import ServiceUnavailable

from backend.app.main import create_app
from backend.app.routing.graph import Edge, Network, Projection
from backend.app.routing.models import RouteRequest
from backend.app.routing.repository import build_projection
from backend.app.routing.search import find_paths
from backend.app.routing.service import route


WHEN = "2026-11-18T10:00:00+02:00"


def make_test_network():
    graph = Projection()
    graph.starts["origin"].add("start")
    graph.ends["dest"].add("end")
    graph.add(Edge("first", "start", "first", "RIDE", "first-stop", "hub1", "line:x"))
    graph.add(Edge("fare", "first", "end", "TRANSFER", "hub1", "hub2", "line:y",
                   from_site="site:hub1", to_site="site:hub2", fare_reentry=True, transfer=True))
    graph.add(Edge("next", "first", "last", "RIDE", "hub1", "next-stop", "line:x"))
    graph.add(Edge("last", "last", "end", "RIDE", "next-stop", "last-stop", "line:x"))
    return Network("test-real", "rev1", "2026-11-18", frozenset({"origin", "dest"}), graph.ordered(), {},
                   site_complex={"site:hub1": "hub", "site:hub2": "hub"},
                   accessibility={"origin": "YES", "dest": "NO"})


def network_request(**changes):
    return {"origin": {"kind": "COMPLEX", "id": "origin"}, "destination": {"kind": "COMPLEX", "id": "dest"},
            "evaluatedAt": WHEN, **changes}


class NetworkAndApiTests(unittest.TestCase):
    def test_missing_optional_platform_reference_preserves_direct_route(self):
        rows = []
        links = []

        def node(identifier, label, **properties):
            rows.append({"properties": {"id": identifier, **properties}, "labels": [label], "evidence": []})

        def link(origin, kind, destination):
            links.append({"origin": origin, "kind": kind, "destination": destination})

        node("line", "Line")
        node("pattern", "ServicePattern")
        link("pattern", "SERVES_LINE", "line")
        for complex_id in ("origin", "dest"):
            stop, call = f"stop:{complex_id}", f"call:{complex_id}"
            node(complex_id, "StationComplex")
            node(stop, "StationStop")
            node(call, "ServiceCall", pickupAllowed=True, dropoffAllowed=True)
            link(stop, "PART_OF_COMPLEX", complex_id)
            link("pattern", "HAS_CALL", call)
            link(call, "CALLS_AT", stop)
        link("call:origin", "NEXT_CALL", "call:dest")
        network = build_projection({"revision": "test", "serviceDate": "2026-11-18"}, rows, links)
        result = route(network, RouteRequest.model_validate(network_request()))
        self.assertEqual(result.outcome, "ROUTE_FOUND")
        segment = result.routes[0].steps[0]
        self.assertEqual((segment.servicePatternId, segment.fromCallId, segment.toCallId), ("pattern", "call:origin", "call:dest"))

    def test_fare_reentry_and_max_transfers_are_enforced(self):
        network = make_test_network()
        normal = route(network, RouteRequest.model_validate(network_request()))
        self.assertEqual(normal.routes[0].metrics.transferCount, 1)
        restricted = route(network, RouteRequest.model_validate(
            network_request(avoidFareReentry=True, maxTransfers=0)))
        self.assertEqual(restricted.routes[0].metrics.segmentCount, 3)
        self.assertEqual(restricted.routes[0].metrics.transferCount, 0)
        self.assertIn("FARE_REENTRY_REQUIRED", {item.code for item in restricted.diagnostics})

    def test_http_contract_for_published_routes(self):
        class Repository:
            def load(self):
                return make_test_network()

        with TestClient(create_app(Repository())) as client:
            response = client.post("/api/routes", json=network_request())
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["outcome"], "ROUTE_FOUND")
            restricted = client.post("/api/routes", json=network_request(markedStationsOnly=True)).json()
            self.assertEqual(restricted["outcome"], "NO_MARKED_ROUTE")
            self.assertEqual(restricted["diagnostics"][0]["entityId"], "dest")
            paths = client.get("/openapi.json").json()["paths"]
            self.assertEqual({path for path in paths if path.startswith("/api/")}, {"/api/routes", "/api/stations"})
            self.assertEqual(client.post("/api/routes", json=network_request(dataset="DEMO")).status_code, 422)
            self.assertEqual(client.post("/api/routes", json=network_request(scenarioId="old")).status_code, 422)
            self.assertEqual(client.get("/api/stations").json()["statuses"], {"dest": "NO", "origin": "YES"})
            invalid = network_request(profile={"type": "WHEELCHAIR"})
            self.assertEqual(client.post("/api/routes", json=invalid).status_code, 422)
            invalid = network_request(evaluatedAt="2026-11-18T10:00:00")
            self.assertEqual(client.post("/api/routes", json=invalid).status_code, 422)
            missing = network_request(destination={"kind": "COMPLEX", "id": "missing"})
            self.assertEqual(client.post("/api/routes", json=missing).status_code, 404)

    def test_marker_filter_excludes_unmarked_and_unknown_boarding_and_alighting(self):
        network = replace(make_test_network(), accessibility={"origin": "UNKNOWN", "dest": "NO"})
        result = route(network, RouteRequest.model_validate(network_request(markedStationsOnly=True)))
        self.assertEqual(result.outcome, "NO_MARKED_ROUTE")
        self.assertFalse(result.routes)
        self.assertEqual([item.entityId for item in result.diagnostics], ["origin", "dest"])

    def test_marker_filter_preserves_rides_through_unmarked_stations_and_filters_alternatives(self):
        network = replace(make_test_network(), accessibility={"origin": "YES", "dest": "YES", "hub": "NO"})
        request = RouteRequest.model_validate(network_request(markedStationsOnly=True, alternatives=2))
        result = route(network, request)
        self.assertEqual(result.outcome, "ROUTE_FOUND")
        self.assertEqual(len(result.routes), 1)
        self.assertEqual(result.routes[0].metrics.segmentCount, 3)
        self.assertEqual(result.routes[0].metrics.transferCount, 0)
        self.assertEqual(result.routes[0].steps[0].toId, "hub1")

        marked_hub = replace(network, accessibility={**network.accessibility, "hub": "YES"})
        self.assertEqual([option.metrics.transferCount for option in route(marked_hub, request).routes], [1, 0])
        without_reentry = request.model_copy(update={"avoidFareReentry": True})
        self.assertEqual([option.metrics.transferCount for option in route(marked_hub, without_reentry).routes], [0])

    def test_search_limit_and_unavailable_metric_have_explicit_status(self):
        network = make_test_network()
        request = RouteRequest.model_validate(network_request(objective="FASTEST"))
        result = route(network, request)
        self.assertEqual(result.outcome, "OPTIMIZATION_UNAVAILABLE")
        self.assertIsNone(result.routes[0].metrics.durationS)
        self.assertEqual(result.routes[0].objectiveApplied, "MIN_STOPS")
        with patch("backend.app.routing.service.find_paths", partial(find_paths, limit=1)):
            result = route(network, request)
        self.assertEqual(result.outcome, "SEARCH_INCOMPLETE")
        self.assertFalse(result.searchComplete)
        self.assertIn("SEARCH_LIMIT", {item.code for item in result.diagnostics})

    def test_direction_and_determinism(self):
        network = make_test_network()
        forward = RouteRequest.model_validate(network_request())
        self.assertEqual(route(network, forward), route(network, forward))
        reverse = RouteRequest.model_validate(network_request(origin=forward.destination, destination=forward.origin))
        self.assertFalse(route(network, reverse).routes)

    def test_http_503_sanitizes_driver_error(self):
        class Repository:
            def load(self):
                raise ServiceUnavailable("private server URL")

        with TestClient(create_app(Repository())) as client:
            response = client.post("/api/routes", json=network_request())
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private server URL", response.text)
