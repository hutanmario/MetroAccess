"""Back up, stage, publish and retire the MetroAccess topology migration."""

import argparse
import json
import logging
from dataclasses import replace
from hashlib import sha256
from itertools import batched
from pathlib import Path
from uuid import uuid4
from zipfile import ZIP_DEFLATED, ZipFile

from neo4j import unit_of_work
from neo4j.exceptions import DriverError, Neo4jError

from .check_aura import inspect_graph
from .compact_plan import build_compact_plan, registry_path
from .compact_switch import MOVE_POINTER
from .connection import load_settings, open_driver
from .import_compact import ACTIVE, audit_compact, write_registry
from .import_phase1 import (
    ADVANCE_BATCH, READ_REVISION, batch_plan_hash, commit_batch, lock_dataset, make_batches, release_lease,
    renew_lease, require_staging, stage_revision, validate_revision, verify_lease,
)
from .import_plan import canonical_json
from .retire_legacy import INDEXES, audit_published, encode, restore_statements
from .topology_plan import build_topology_plan


def require(condition, description):
    if not condition:
        raise ValueError(description)


def collect_v2(tx, plan):
    key = plan.revision_key
    revision = tx.run("MATCH (v:DatasetRevision {key:$key}) RETURN properties(v) AS props",
                      key=key).single(strict=True)["props"]
    nodes = tx.run("""
        MATCH (:DatasetRevision {key:$key})-[owned:CONTAINS]->(n:Entity)
        RETURN n.key AS key, labels(n) AS labels, properties(n) AS properties, properties(owned) AS ownership
        ORDER BY key
    """, key=key).data()
    for node in nodes:
        node["labels"].sort()
    links = tx.run("""
        MATCH (v:DatasetRevision {key:$key})-[:CONTAINS]->(a:Entity)-[r]->(b:Entity)
        WHERE EXISTS { MATCH (v)-[:CONTAINS]->(b) }
        RETURN a.key AS origin, b.key AS destination, type(r) AS kind, properties(r) AS properties
        ORDER BY kind, origin, destination, r.id
    """, key=key).data()
    return encode({"datasetId": plan.dataset_id, "revision": revision, "nodes": nodes, "relationships": links})


def export_backup(session, old, path):
    def snapshot(tx):
        audit = audit_published(tx, old)
        graph = collect_v2(tx, old)
        counts = (len(graph["nodes"]) + 2, len(graph["relationships"]) + len(graph["nodes"]) + 1)
        require(counts == (audit["snapshot"]["nodes"], audit["snapshot"]["relationships"]),
                "The export does not account for the entire v2 graph.")
        return graph, {**audit["snapshot"], "indexes": tx.run(INDEXES).data()}

    graph, schema = session.execute_read(snapshot)
    statements = list(restore_statements(graph))
    for statement in (statements[0], next(q for q in statements if "point(" in q), statements[-2], statements[-1]):
        require(session.execute_read(lambda tx, q: tx.run("EXPLAIN " + q).consume().plan, statement),
                "Neo4j could not plan restoration.")
    path.parent.mkdir(parents=True, exist_ok=True)
    with ZipFile(path, "x", compression=ZIP_DEFLATED) as bundle:
        bundle.writestr("graph.json", canonical_json(graph) + "\n")
        bundle.writestr("restore-v2.cypher", ";\n\n".join(statements) + ";\n")
        bundle.writestr("schema.json", canonical_json(encode(schema)) + "\n")
        bundle.writestr("provenance.json", registry_path(old.revision_id).read_bytes())
        bundle.writestr("README.txt", "Restore into an empty Neo4j database. Run restore-v2.cypher in order. "
                        "The original constraints are listed in schema.json. Restore provenance.json with the original revision ID filename.\n")
    loaded = read_backup(path, old)
    require(loaded == graph, "The backup round trip changed the graph.")
    return {"path": str(path), "sha256": sha256(path.read_bytes()).hexdigest(),
            "nodes": schema["nodes"], "relationships": schema["relationships"], "restoreExplain": True}


def read_backup(path, old):
    with ZipFile(path) as bundle:
        require(bundle.testzip() is None, "The ZIP integrity check failed.")
        graph = json.loads(bundle.read("graph.json"))
        require(graph["revision"]["key"] == old.revision_key
                and sha256(bundle.read("provenance.json")).hexdigest() == old.registry_hash
                and len(graph["nodes"]) + 2 == old.summary()["nodes"]
                and len(graph["relationships"]) + len(graph["nodes"]) + 1 == old.summary()["relationships"],
                "The backup is not the complete v2 revision.")
        require(bundle.read("restore-v2.cypher").decode() == ";\n\n".join(restore_statements(graph)) + ";\n",
                "The backup restoration script differs from the archived data.")
    return graph


def make_relationship_query(kind):
    identity = " {key:row.properties.key}" if kind == "TRANSFER_TO" else ""
    return f"""
    MATCH (v:DatasetRevision {{key:$revisionKey, state:'STAGING'}})
    UNWIND $rows AS row
    CALL (v, row) {{
      MATCH (a:Entity {{key:row.fromKey}}), (b:Entity {{key:row.toKey}})
      USING INDEX a:Entity(key)
      USING INDEX b:Entity(key)
      WHERE EXISTS {{ MATCH (v)-[:CONTAINS]->(a) }}
        AND EXISTS {{ MATCH (v)-[:CONTAINS]->(b) }}
      MERGE (a)-[r:{kind}{identity}]->(b)
      ON CREATE SET r += coalesce(row.properties, {{}})
      RETURN 1 AS created
    }}
    RETURN count(created) AS count
    """


def audit_candidate(tx, plan, old, published=False):
    batches = make_batches(plan)
    return audit_compact(tx, plan, old.revision_key, batch_plan_hash(batches), len(batches), published=published)


def stage(session, plan, old):
    owner, batches = uuid4().hex, make_batches(plan)
    signature = batch_plan_hash(batches)
    write_registry(plan)

    def start(tx):
        require(tx.run(ACTIVE, dataset=old.dataset_id).data()
                == [{"key": old.revision_key, "state": "PUBLISHED", "schemaVersion": 2}],
                "Staging requires the current active v2 revision.")
        return stage_revision(tx, plan, owner, signature)[1]

    def finish(tx):
        key, holder, live = lock_dataset(tx, plan)
        require((key, holder, live) == (old.revision_key, owner, True), "The staging lease was lost.")
        audit = audit_candidate(tx, plan, old)
        tx.run("MATCH (v:DatasetRevision {key:$key}) SET v.auditedProjectionHash = v.projectionHash",
               key=plan.revision_key).consume()
        return audit

    def relationship_chunk(tx, position, batch, rows):
        key, holder, live = lock_dataset(tx, plan)
        verify_lease(holder, live, owner)
        revision = tx.run(READ_REVISION, revisionKey=plan.revision_key).single(strict=True)["revision"]
        validate_revision(revision, plan, signature)
        require_staging(revision, key, plan)
        renew_lease(tx, plan, owner)
        if revision["nextBatch"] == position + 1:
            return
        require(revision["nextBatch"] == position, "The staged batch cursor changed.")
        if rows:
            result = tx.run(make_relationship_query(batch.name), revisionKey=plan.revision_key,
                            rows=list(rows)).single(strict=True)["count"]
            require(result == len(rows), "The relationship chunk did not match all endpoints.")
        else:
            tx.run(ADVANCE_BATCH, revisionKey=plan.revision_key, position=position).single(strict=True)

    cursor = session.execute_write(start)
    try:
        bounded_batch = unit_of_work(timeout=45)(commit_batch)
        bounded_chunk = unit_of_work(timeout=25)(relationship_chunk)
        for index in range(cursor, len(batches)):
            batch = batches[index]
            if batch.kind == "relationships":
                # Each MERGE is idempotent if execution is interrupted before the logical cursor advances.
                for rows in batched(batch.rows, 30):
                    session.execute_write(bounded_chunk, index, batch, rows)
                session.execute_write(bounded_chunk, index, batch, ())
            else:
                session.execute_write(bounded_batch, plan, owner, signature, index, batch)
            print(f"Staged batch {index + 1}/{len(batches)} ({batch.name}).", flush=True)
        return {"batchesApplied": len(batches) - cursor, "audit": session.execute_write(finish)}
    finally:
        session.execute_write(release_lease, plan, owner)


def publish(tx, plan, old, backup):
    key, _, leased = lock_dataset(tx, plan)
    if key == plan.revision_key and not leased:
        return audit_candidate(tx, plan, old, published=True)
    require(key == old.revision_key and not leased, "The v2 pointer or migration lock changed.")
    audit_published(tx, old)
    require(collect_v2(tx, old) == backup, "The active v2 revision changed since the backup.")
    audit_candidate(tx, plan, old)
    tx.run(MOVE_POINTER, dataset=plan.dataset_id, source=key, target=plan.revision_key,
           targetState="STAGING", sourceAfter="RETIRED").single(strict=True)
    return audit_candidate(tx, plan, old, published=True)


def rollback(tx, plan, old):
    key, _, leased = lock_dataset(tx, plan)
    require(key == plan.revision_key and not leased, "Rollback requires active v3 and the retained v2 revision.")
    tx.run(MOVE_POINTER, dataset=plan.dataset_id, source=key, target=old.revision_key,
           targetState="RETIRED", sourceAfter="STAGING").single(strict=True)
    return audit_published(tx, old)


def final_audit(tx, plan, old):
    audit_candidate(tx, plan, old, published=True)
    snapshot = inspect_graph(tx)
    expected = plan.summary()
    require(all(snapshot[key] == expected[key] for key in ("nodes", "relationships")), "Unexpected final totals.")
    revisions = tx.run("MATCH (v:DatasetRevision) RETURN v.key AS key").value()
    require(revisions == [plan.revision_key] and tx.run(ACTIVE, dataset=plan.dataset_id).data()
            == [{"key": plan.revision_key, "state": "PUBLISHED", "schemaVersion": 3}], "Unexpected final revision.")
    require(tx.run("MATCH (n:Point) RETURN count(n) AS total").single()["total"] == 0,
            "Interior nodes remain.")
    distribution = tx.run("""
        MATCH (s:Station) RETURN s.accessibilityStatus AS status, count(*) AS count ORDER BY status
    """).data()
    statuses = {"YES": 0, "NO": 0, "UNKNOWN": 0} | {row["status"]: row["count"] for row in distribution}
    require(statuses == {"YES": 51, "NO": 6, "UNKNOWN": 0}, "The station marker distribution differs.")
    return {**snapshot, "byStatus": statuses,
            "nodesByLabel": expected["nodesByLabel"], "relationshipsByType": expected["relationshipsByType"]}


def retire(tx, plan, old, backup):
    key, _, leased = lock_dataset(tx, plan)
    require(key == plan.revision_key and not leased, "Retirement requires the active v3 revision.")
    audit_candidate(tx, plan, old, published=True)
    remaining = tx.run("MATCH (v:DatasetRevision {key:$key}) RETURN count(v) AS n",
                       key=old.revision_key).single()["n"]
    if remaining == 0:
        return final_audit(tx, plan, old)
    actual = collect_v2(tx, old)
    require(actual["revision"]["state"] == "RETIRED", "The removal target is not the retired revision.")
    actual["revision"]["state"] = "PUBLISHED"
    require(actual == backup, "The retired data does not match the verified v2 backup.")
    metadata = tx.run("MATCH (v:DatasetRevision {key:$key})-[edge]-() RETURN count(edge) AS n",
                      key=old.revision_key).single()["n"]
    incident = tx.run("""
        MATCH (v:DatasetRevision {key:$key})-[:CONTAINS]->(n:Entity)
        MATCH (n)-[edge]-()
        RETURN count(DISTINCT edge) AS n
    """, key=old.revision_key).single()["n"]
    require(metadata == len(backup["nodes"]) and incident == metadata + len(backup["relationships"]),
            "The retired revision has external relationships.")
    summary = tx.run("""
        MATCH (:DatasetRevision {key:$key, state:'RETIRED'})-[:CONTAINS]->(n:Entity)
        WHERE n.key STARTS WITH $prefix
        DETACH DELETE n
    """, key=old.revision_key, prefix=old.revision_key + "|").consume().counters
    require((summary.nodes_deleted, summary.relationships_deleted) == (len(backup["nodes"]), incident),
            "Unexpected scoped retirement counters.")
    tx.run("MATCH (v:DatasetRevision {key:$key, state:'RETIRED'}) DELETE v",
           key=old.revision_key).consume()
    return final_audit(tx, plan, old)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("backup", "stage", "publish", "rollback", "retire", "verify"))
    parser.add_argument("--backup", type=Path, required=True)
    parser.add_argument("--parity", type=Path)
    parser.add_argument("--preflight", type=Path)
    parser.add_argument("--direct", action="store_true", help="Use the same Aura host with TLS-verified Bolt without routing discovery.")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)
    old, plan = build_compact_plan(), build_topology_plan()
    settings = load_settings()
    if args.direct:
        settings = replace(settings, uri=settings.uri.replace("neo4j+s://", "bolt+s://", 1), database=None)
    with open_driver(settings) as driver, driver.session(database=settings.database) as session:
        if args.action == "backup":
            result = export_backup(session, old, args.backup)
        else:
            backup = read_backup(args.backup, old)
            if args.action in {"publish", "retire"}:
                require(args.parity is not None and args.preflight is not None,
                        "A recorded parity validation and live preflight are required.")
                report = json.loads(args.parity.read_bytes())
                preflight = json.loads(args.preflight.read_bytes())
                require(report["projectionHash"] == plan.projection_hash and report["orderedPairs"] == 3192
                        and report["mismatches"] == 0 and report["alternativesRequested"] == 2,
                        "The parity report does not approve this exact topology.")
                require(preflight["projectionHash"] == plan.projection_hash and preflight["liveProjectionParity"],
                        "The live staging projection is not verified.")
            if args.action == "stage":
                result = stage(session, plan, old)
            elif args.action == "publish":
                result = session.execute_write(publish, plan, old, backup)
            elif args.action == "rollback":
                result = session.execute_write(rollback, plan, old)
            elif args.action == "retire":
                session.execute_write(retire, plan, old, backup)
                for name in ("ma_compact_path_to_key", "ma_compact_transfer_rule_key"):
                    session.run(f"DROP CONSTRAINT {name} IF EXISTS").consume()
                result = session.execute_read(final_audit, plan, old)
                require(len(result["constraints"]) == 4, "Unexpected final constraints.")
            else:
                result = session.execute_read(final_audit, plan, old)
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{args.action} passed.")


if __name__ == "__main__":
    try:
        main()
    except (DriverError, Neo4jError) as error:
        raise SystemExit(f"Migration connection or query failed ({type(error).__name__}, {getattr(error, 'code', None)}).") from None
