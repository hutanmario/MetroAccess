"""Execute MetroAccess presentation queries, with CRUD isolated in a rolled-back fixture."""

import json
import logging
import re
from pathlib import Path
from uuid import uuid4

from neo4j import RoutingControl
from neo4j.exceptions import DriverError, Neo4jError

from .check_aura import inspect_graph
from .connection import load_settings, open_driver


ROOT = Path(__file__).resolve().parents[3] / "cypher"
DATASET_ID = "metroaccess-real"
REAL_CASES = {
    "line_inventory": {},
    "neighbors": {"origin": "stop:m5:romancierilor"},
    "direct_route": {"origin": "stop:m2:pipera", "destination": "stop:m2:tudor-arghezi"},
    "reachable_without_transfer": {"origin": "stop:m2:pipera"},
    "one_transfer": {
        "origin": "stop:m5:academia-militara", "transferFrom": "stop:m5:eroilor-2",
        "transferTo": "stop:m3:eroilor-1", "destination": "stop:m3:politehnica",
    },
    "two_transfers": {
        "origin": "stop:m5:academia-militara", "firstFrom": "stop:m5:eroilor-2", "firstTo": "stop:m1:eroilor-1",
        "secondFrom": "stop:m1:basarab-1", "secondTo": "stop:m4:basarab-2", "destination": "stop:m4:grivita",
    },
    "reported_platform_connections": {"firstSite": "site:basarab-1", "secondSite": "site:basarab-2"},
    "reported_entrance_to_platform": {"siteId": "site:tudor-arghezi"},
    "equipment_provenance": {"siteId": "site:tudor-arghezi"},
    "verified_coverage": {},
}


def read_queries(path: Path) -> dict[str, str]:
    sections = re.split(r"^// @query (\w+)\s*$", path.read_text(encoding="utf-8"), flags=re.MULTILINE)
    pairs = list(zip(sections[1::2], sections[2::2], strict=True))
    if not pairs or sections[0].strip() or len(dict(pairs)) != len(pairs):
        raise ValueError("Invalid presentation query catalog.")
    return {name: query.strip().removesuffix(";") for name, query in pairs}


def ensure(condition, explanation):
    if not condition:
        raise ValueError(explanation)


def run_crud(session) -> dict:
    statements = read_queries(ROOT / "crud" / "presentation.cypher")
    fixture_id = uuid4().hex
    results = {}
    tx = session.begin_transaction()
    try:
        for label, query in (
            ("create", "create_fixture"), ("read", "read_fixture"), ("update", "update_fixture"),
            ("readAfterUpdate", "read_fixture"), ("delete", "delete_fixture"), ("remaining", "fixture_count"),
        ):
            rows = tx.run(statements[query], fixtureId=fixture_id).data()
            ensure(len(rows) == 1, f"Unexpected row count for CRUD step {label}.")
            results[label] = rows[0]
        ensure(results["create"].pop("fixtureId") == fixture_id
               and results["create"] == results["read"] == {"station": "Stația exemplu", "line": "EX", "accessibilityStatus": "UNKNOWN"},
               "The station and line were not created and read.")
        ensure(results["update"] == {"station": "Stația exemplu redenumită"}
               and results["readAfterUpdate"] == {"station": "Stația exemplu redenumită", "line": "EX", "accessibilityStatus": "UNKNOWN"},
               "The updated name could not be read.")
        ensure(results["delete"] == {"deletedNodes": 2, "deletedRelationships": 1}
               and results["remaining"] == {"remainingNodes": 0}, "The fixture was not cleared.")
    finally:
        tx.rollback()
    return {"transaction": "rolled-back", "results": results}


def run_presentation(driver, database: str | None) -> dict:
    statements = read_queries(ROOT / "traversals" / "presentation.cypher")
    ensure(set(statements) == set(REAL_CASES), "Presentation query catalog differs from its cases.")
    results = {}
    for name, data in REAL_CASES.items():
        records, summary, _ = driver.execute_query(
            statements[name], parameters_={"datasetId": DATASET_ID, **data}, database_=database, routing_=RoutingControl.READ
        )
        ensure(not summary.counters.contains_updates and bool(records), f"Unexpected result from read query {name}.")
        results[name] = [record.data() for record in records]
    ensure([row["logicalStops"] for row in results["line_inventory"]] == [22, 15, 15, 8, 10], "Unexpected line inventory.")
    ensure(results["one_transfer"][0]["transfers"] == 1 and results["two_transfers"][0]["transfers"] == 2,
           "Unexpected transfer traversal result.")
    ensure(results["direct_route"][0]["segments"] == 14 and results["reachable_without_transfer"][0]["reachable"] == 14,
           "Unexpected result for the no-transfer traversal.")
    with driver.session(database=database) as session:
        before = session.execute_read(inspect_graph)
        crud = run_crud(session)
        after = session.execute_read(inspect_graph)
    ensure(before == after, "Graph totals or constraints changed during the presentation fixture.")
    return {"realQueries": results, "crud": crud, "databaseAfterCrud": after}


def main() -> int:
    logger = logging.getLogger("neo4j")
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    try:
        settings = load_settings()
        with open_driver(settings) as driver:
            report = run_presentation(driver, settings.database)
    except (DriverError, Neo4jError, OSError, ValueError) as error:
        result = {"errorType": type(error).__name__, "code": getattr(error, "code", None)}
        if isinstance(error, ValueError):
            result["check"] = str(error)
        print(json.dumps(result))
        return 1
    print(json.dumps(report, indent=2, ensure_ascii=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
