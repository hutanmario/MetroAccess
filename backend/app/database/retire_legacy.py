"""Export and retire the exact MetroAccess v1 subgraph after v2 is published."""

import argparse
import json
import logging
from collections import defaultdict
from hashlib import sha256
from itertools import batched
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

from neo4j.exceptions import DriverError, Neo4jError
from neo4j.spatial import WGS84Point
from neo4j.time import DateTime

from .check_aura import inspect_graph
from .compact_plan import KEYED_RELATIONSHIPS, build_compact_plan
from .compact_switch import check_candidate, check_legacy
from .connection import load_settings, open_driver
from .import_compact import ACTIVE, audit_compact, relationship_constraints
from .import_phase1 import LOCK_DATASET, READ_REVISION, audit_revision, lock_dataset, verify_constraints
from .import_plan import build_plan, canonical_json


LEGACY_NODES = """
MATCH (:DatasetRevision {key: $key})-[owned:CONTAINS]->(n:Entity {datasetId: $dataset, revisionId: $revision})
RETURN n.key AS key, labels(n) AS labels, properties(n) AS properties, properties(owned) AS ownership
ORDER BY key
"""
LEGACY_EDGES = """
MATCH (a:Entity {datasetId: $dataset, revisionId: $revision})-[r]->(b:Entity)
RETURN a.key AS origin, b.key AS destination, type(r) AS kind, properties(r) AS properties
ORDER BY kind, origin, destination
"""
DELETE_ENTITIES = """
MATCH (:DatasetRevision {key: $key})-[:CONTAINS]->(n:Entity {datasetId: $dataset, revisionId: $revision})
WHERE n.key STARTS WITH $prefix
DETACH DELETE n
"""
DELETE_REVISION = "MATCH (r:DatasetRevision {key: $key, datasetId: $dataset, revisionId: $revision}) DELETE r"
INDEXES = """
SHOW INDEXES YIELD name, state, type, entityType, labelsOrTypes, properties, owningConstraint
RETURN name, state, type, entityType, labelsOrTypes, properties, owningConstraint ORDER BY name
"""


def audit_published(tx, compact) -> dict:
    pointer = tx.run(ACTIVE, dataset=compact.dataset_id).data()
    if pointer != [{"key": compact.revision_key, "state": "PUBLISHED", "schemaVersion": 2}]:
        raise ValueError("The exact audited v2 candidate must be the only active revision.")
    _, signature, total = check_candidate(tx, compact)
    audit = audit_compact(tx, compact, "", signature, total, published=True)
    snapshot = inspect_graph(tx)
    verify_constraints(snapshot["constraints"])
    if not set(KEYED_RELATIONSHIPS) <= relationship_constraints(snapshot["constraints"]):
        raise ValueError("A v2 relationship uniqueness constraint is missing.")
    return {"activePointer": pointer[0], "audit": audit, "snapshot": snapshot}


def scope(legacy) -> dict:
    return {"key": legacy.revision_key, "dataset": legacy.dataset_id, "revision": legacy.revision_id,
            "prefix": legacy.revision_key + "|"}


def encode(value):
    if isinstance(value, DateTime):
        zone = getattr(value.tzinfo, "zone", None)
        return {"$type": "datetime", "value": value.iso_format() + (f"[{zone}]" if zone else "")}
    if isinstance(value, WGS84Point):
        return {"$type": "point", "longitude": value.longitude, "latitude": value.latitude}
    if isinstance(value, dict):
        return {key: encode(member) for key, member in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode(member) for member in value]
    if type(value) in (str, int, float, bool, type(None)):
        return value
    raise TypeError(f"Unsupported Neo4j backup value: {type(value).__name__}.")


def collect_legacy(tx, legacy) -> dict:
    check_legacy(tx, legacy)
    inspected = audit_revision(tx, legacy)
    params = scope(legacy)
    revision = tx.run(READ_REVISION, revisionKey=legacy.revision_key).single(strict=True)["revision"]
    nodes = tx.run(LEGACY_NODES, params).data()
    edges = tx.run(LEGACY_EDGES, params).data()
    metadata_edges = tx.run("MATCH (r:DatasetRevision {key: $key})-[edge]-() RETURN count(edge) AS total",
                            key=legacy.revision_key).single(strict=True)["total"]
    if (len(nodes), len(edges), metadata_edges) != (inspected["entitiesChecked"],
                                                   inspected["entityRelationshipsChecked"], len(nodes)):
        raise ValueError("The v1 export has additional metadata relationships or incomplete ownership.")
    return encode({"datasetId": legacy.dataset_id, "revision": revision, "nodes": nodes, "relationships": edges})


def identifier(value: str) -> str:
    return "`" + value.replace("`", "``") + "`"


def cypher(value) -> str:
    if isinstance(value, dict):
        if value.get("$type") == "datetime":
            return "datetime(" + cypher(value["value"]) + ")"
        if value.get("$type") == "point":
            return "point(" + cypher({"longitude": value["longitude"], "latitude": value["latitude"]}) + ")"
        return "{" + ",".join(f"{identifier(key)}:{cypher(member)}" for key, member in sorted(value.items())) + "}"
    if isinstance(value, list):
        return "[" + ",".join(map(cypher, value)) + "]"
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def restore_statements(graph: dict):
    dataset, revision = cypher(graph["datasetId"]), graph["revision"]
    key = cypher(revision["key"])
    yield f"MERGE (:Dataset {{id:{dataset}}}) CREATE (:DatasetRevision {cypher(revision)})"
    labels, kinds = defaultdict(list), defaultdict(list)
    for row in graph["nodes"]:
        label, = set(row["labels"]) - {"Entity"}
        labels[label].append({"props": row["properties"], "ownership": row["ownership"]})
    for label, rows in sorted(labels.items()):
        for batch in batched(rows, 400):
            yield (f"MATCH (rev:DatasetRevision {{key:{key}}}) UNWIND {cypher(list(batch))} AS row "
                   f"CREATE (n:Entity:{identifier(label)}) SET n = row.props "
                   "CREATE (rev)-[owned:CONTAINS]->(n) SET owned = row.ownership")
    for row in graph["relationships"]:
        kinds[row["kind"]].append({field: row[field] for field in ("origin", "destination", "properties")})
    for kind, rows in sorted(kinds.items()):
        for batch in batched(rows, 400):
            yield (f"UNWIND {cypher(list(batch))} AS row MATCH (a:Entity {{key:row.origin}}), "
                   f"(b:Entity {{key:row.destination}}) CREATE (a)-[r:{identifier(kind)}]->(b) SET r = row.properties")
    yield (f"MATCH (d:Dataset {{id:{dataset}}}), (r:DatasetRevision {{key:{key}}}) "
           "WHERE NOT EXISTS { MATCH (d)-[:ACTIVE_REVISION]->() } CREATE (d)-[:ACTIVE_REVISION]->(r)")


def read_backup(path: Path) -> tuple[dict, str]:
    with ZipFile(path) as bundle:
        if bundle.testzip() is not None:
            raise ValueError("The external v1 archive failed its ZIP integrity test.")
        graph = json.loads(bundle.read("graph.json"))
        cypher_text = ";\n\n".join(restore_statements(graph)) + ";\n"
        if bundle.read("restore-v1.cypher") != cypher_text.encode("utf-8"):
            raise ValueError("The restoration script does not match the archived graph.")
    return graph, sha256(path.read_bytes()).hexdigest()


def export_legacy(session, compact, legacy, path: Path) -> dict:
    session.execute_read(audit_published, compact)
    graph = session.execute_read(collect_legacy, legacy)
    statements = list(restore_statements(graph))
    # Plan the literal snapshot restore in Neo4j without ever recreating the legacy graph in AuraDB.
    with session.begin_transaction() as tx:
        for statement in (statements[0], next(s for s in statements if "point(" in s), statements[-2], statements[-1]):
            if tx.run("EXPLAIN " + statement).consume().plan is None:
                raise ValueError("A restore statement could not be planned by Neo4j.")
        location = next(row["properties"]["location"] for row in graph["nodes"] if "location" in row["properties"])
        stamp = graph["revision"]["createdAt"]
        probe = tx.run("RETURN " + cypher(stamp) + " AS stamp, " + cypher(location) + " AS location").single(strict=True)
        if encode(probe["stamp"]) != stamp or encode(probe["location"]) != location:
            raise ValueError("A native Neo4j property failed restoration round-trip.")
        tx.rollback()
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as bundle:
        bundle.writestr("graph.json", canonical_json(graph) + "\n")
        bundle.writestr("restore-v1.cypher", ";\n\n".join(statements) + ";\n")
        bundle.writestr("README.txt", "Restore into an empty Neo4j database. Run the Cypher statements in order.\n"
                        "The shared Dataset and optional active pointer are recreated in the target database.\n"
                        "The graph contains only the exported v1 revision and its owned nodes and edges.\n")
    restored, digest = read_backup(path)
    if restored != graph:
        raise ValueError("The v1 archive failed its graph round-trip.")
    return {"archive": str(path), "sha256": digest, "bytes": path.stat().st_size, "readBack": "passed",
            "restoreExplain": "passed", "restoreStatements": len(statements), "revisionKey": legacy.revision_key,
            "revisionNodes": len(graph["nodes"]) + 1, "revisionRelationships": len(graph["nodes"]) + len(graph["relationships"])}


def verify_final(tx, compact, legacy) -> dict:
    result = audit_published(tx, compact)
    datasets = tx.run("MATCH (d:Dataset) RETURN d.id AS id").value("id")
    revisions = tx.run("MATCH (r:DatasetRevision) RETURN r.key AS key, r.state AS state").data()
    remaining = tx.run("MATCH (n) WHERE n.key = $key OR n.key STARTS WITH $prefix "
                       "OR (n:Entity AND n.datasetId = $dataset AND n.revisionId = $revision) RETURN count(n) AS total",
                       scope(legacy)).single(strict=True)["total"]
    remaining_edges = tx.run("MATCH (a)-[edge]->(b) WHERE any(endpoint IN [a, b] WHERE endpoint.key = $key "
                             "OR endpoint.key STARTS WITH $prefix) RETURN count(edge) AS total",
                             scope(legacy)).single(strict=True)["total"]
    indexes = tx.run(INDEXES).data()
    expected = compact.summary()
    if (datasets != [compact.dataset_id] or revisions != [{"key": compact.revision_key, "state": "PUBLISHED"}]
            or remaining or remaining_edges
            or any(result["snapshot"][field] != expected[field] for field in ("nodes", "relationships"))):
        raise ValueError("The final AuraDB graph disagrees with the approved single-revision plan.")
    if any(row["owningConstraint"] and row["state"] != "ONLINE" for row in indexes):
        raise ValueError("A Neo4j constraint index is not online.")
    return {**result, "datasets": datasets, "revisions": revisions, "legacyNodes": remaining,
            "legacyRelationships": remaining_edges, "indexes": indexes}


def delete_legacy(tx, compact, legacy, graph: dict) -> dict:
    active, _, leased = lock_dataset(tx, legacy)
    if active != compact.revision_key or leased:
        raise ValueError("The expected v2 pointer or maintenance lock is unavailable.")
    before = audit_published(tx, compact)
    if graph != collect_legacy(tx, legacy):
        raise ValueError("The live v1 subgraph differs from its verified backup.")
    params = scope(legacy)
    entities = tx.run(DELETE_ENTITIES, params).consume().counters
    revision = tx.run(DELETE_REVISION, params).consume().counters
    deleted = {"nodes": entities.nodes_deleted + revision.nodes_deleted,
               "relationships": entities.relationships_deleted + revision.relationships_deleted}
    expected = {"nodes": len(graph["nodes"]) + 1, "relationships": len(graph["nodes"]) + len(graph["relationships"])}
    if deleted != expected:
        raise ValueError("The scoped deletion changed a different number of records than the backup.")
    final = verify_final(tx, compact, legacy)
    return {"before": before["snapshot"], "deleted": deleted, "after": final}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--export", type=Path)
    action.add_argument("--delete", type=Path, metavar="VERIFIED_BACKUP")
    action.add_argument("--verify", action="store_true")
    parser.add_argument("--backup-sha256")
    args = parser.parse_args()
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)
    try:
        compact, legacy, settings = build_compact_plan(), build_plan(), load_settings()
        if args.delete:
            if not args.backup_sha256:
                parser.error("--delete requires the SHA-256 reported by --export")
            graph, digest = read_backup(args.delete)
            if digest != args.backup_sha256 or graph["revision"]["key"] != legacy.revision_key:
                raise ValueError("The selected backup hash or revision does not match the authorized deletion.")
        with open_driver(settings) as driver, driver.session(database=settings.database) as session:
            if args.export:
                result = export_legacy(session, compact, legacy, args.export)
            elif args.delete:
                result = session.execute_write(delete_legacy, compact, legacy, graph)
            else:
                result = session.execute_read(verify_final, compact, legacy)
    except (DriverError, Neo4jError) as error:
        print(json.dumps({"errorType": type(error).__name__, "code": getattr(error, "code", None)}))
        return 1
    except (ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
