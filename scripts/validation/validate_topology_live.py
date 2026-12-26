"""Verify the v3 projection and route API using data read from AuraDB."""

import argparse
import json
import logging
from collections import Counter
from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.database.compact_plan import build_compact_plan
from backend.app.database.connection import load_settings, open_driver
from backend.app.database.migrate_topology import audit_candidate, require
from backend.app.database.topology_plan import build_topology_plan
from backend.app.main import create_app
from backend.app.routing.repository import Neo4jNetworkRepository
from scripts.validation.validate_topology_migration import verify_projections


class SnapshotRepository:
    def __init__(self, network):
        self.network = network

    def load(self):
        return self.network


CONTROLS = (
    ("pipera", "tudor-arghezi", "MIN_STOPS", 14, 0),
    ("valea-ialomitei", "raul-doamnei", "MIN_STOPS", 3, 1),
    ("academia-militara", "grivita", "MIN_STOPS", 6, 2),
    ("eroilor", "piata-victoriei", "MIN_STOPS", 5, 1),
    ("eroilor", "piata-victoriei", "MIN_TRANSFERS", 6, 0),
)


def check_api(network):
    results = []
    with TestClient(create_app(SnapshotRepository(network))) as client:
        index = client.get("/api/stations").json()
        distribution = Counter(index["statuses"].values())
        require(len(index["statuses"]) == 57 and distribution == {"YES": 51, "NO": 6}, "Unexpected map statuses.")
        require(index["revisionId"] == network.revision_id, "Marker index revision differs.")
        for origin, target, objective, segments, changes in CONTROLS:
            payload = {"origin": {"kind": "COMPLEX", "id": origin}, "destination": {"kind": "COMPLEX", "id": target},
                       "objective": objective, "avoidFareReentry": True, "alternatives": 2}
            response = client.post("/api/routes", json=payload)
            require(response.status_code == 200, f"Route API failed for {origin} to {target}.")
            value = response.json()
            paths = value["routes"]
            actual = paths[0]["metrics"]
            require((actual["segmentCount"], actual["transferCount"]) == (segments, changes)
                    and value["searchComplete"] and actual["durationS"] is None, "Control route differs.")
            results.append({"origin": origin, "destination": target, "objective": objective,
                            "segments": segments, "transfers": changes, "alternatives": len(paths) - 1})
        invalid = dict(payload, profile={"type": "WHEELCHAIR"})
        require(client.post("/api/routes", json=invalid).status_code == 422, "Obsolete profile was accepted.")
    return results, {**distribution, "UNKNOWN": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--staging", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)
    cfg = load_settings()
    plan, old = build_topology_plan(), build_compact_plan()
    with open_driver(cfg) as driver, driver.session(database=cfg.database) as session:
        audit = session.execute_read(audit_candidate, plan, old, not args.staging)
        candidate = Neo4jNetworkRepository(driver, cfg.database, staging_key=plan.revision_key if args.staging else None).load()
        if args.staging:
            live_v2 = Neo4jNetworkRepository(driver, cfg.database).load()
            verify_projections(live_v2, candidate, plan)
    controls, distribution = check_api(candidate)
    result = {"projectionHash": plan.projection_hash, "revisionId": candidate.revision_id, "graphAudit": audit,
              "liveProjectionParity": args.staging, "controls": controls, "byStatus": distribution}
    args.output.write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({"controls": len(controls), "byStatus": distribution, "state": audit["state"]}), flush=True)


if __name__ == "__main__":
    main()
