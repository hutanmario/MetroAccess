"""Run and report read-only Aura connectivity and schema checks."""

import json
import logging

from neo4j import ManagedTransaction, RoutingControl, __version__
from neo4j.exceptions import DriverError, Neo4jError

from .connection import load_settings, open_driver


def inspect_graph(tx: ManagedTransaction) -> dict:
    nodes = tx.run("MATCH (n) RETURN count(n) AS count").single(strict=True)["count"]
    relationships = tx.run("MATCH ()-[r]->() RETURN count(r) AS count").single(strict=True)["count"]
    constraints = tx.run(
        "SHOW CONSTRAINTS YIELD name, type, entityType, labelsOrTypes, properties "
        "RETURN name, type, entityType, labelsOrTypes, properties ORDER BY name"
    ).data()
    return {"nodes": nodes, "relationships": relationships, "constraints": constraints}


def main() -> int:
    logger = logging.getLogger("neo4j")
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    report = {"pythonDriver": __version__, "verify_connectivity": False}
    try:
        settings = load_settings()
        with open_driver(settings) as driver:
            driver.verify_connectivity()
            report["verify_connectivity"] = True
            records, summary, _ = driver.execute_query(
                "RETURN $value AS probe", value=1, database_=settings.database, routing_=RoutingControl.READ
            )
            report["readProbe"] = records[0]["probe"]
            report["serverAgent"] = summary.server.agent
            with driver.session(database=settings.database) as session:
                report.update(session.execute_read(inspect_graph))
    except (DriverError, Neo4jError, OSError, ValueError) as error:
        report["errorType"] = type(error).__name__
        print(json.dumps(report, indent=2))
        return 1
    print(json.dumps(report, indent=2))
    return 0 if report["readProbe"] == 1 else 1


if __name__ == "__main__":
    raise SystemExit(main())
