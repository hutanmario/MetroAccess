"""Preview, stage, or audit the compact Neo4j graph. This module has no publication command."""

import argparse
import json
import logging
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter
from uuid import uuid4

from neo4j.exceptions import DriverError, Neo4jError

from .check_aura import inspect_graph
from .compact_plan import KEYED_RELATIONSHIPS, CompactPlan, build_compact_plan, registry_path
from .connection import load_settings, open_driver
from .import_phase1 import (
    OWNERSHIP_COUNT, READ_REVISION, audit_revision as audit_v1, batch_plan_hash, commit_batch, lock_dataset,
    make_batches, release_lease, require_staging, stage_revision, validate_revision, verify_constraints, verify_lease,
)
from .import_plan import DEFAULT_INPUT, build_plan, canonical_json


ACTIVE = """
MATCH (:Dataset {id: $dataset})-[:ACTIVE_REVISION]->(r:DatasetRevision)
RETURN r.key AS key, r.state AS state, coalesce(r.schemaVersion, 1) AS schemaVersion
"""
OWNED_NODES = """
MATCH (n:Entity) WHERE n.key STARTS WITH $prefix
OPTIONAL MATCH (owner)-[:CONTAINS]->(n)
RETURN n.key AS key, labels(n) AS labels, properties(n) AS properties,
       count(owner) AS owners, collect(owner.key) AS ownerKeys
"""
OUTGOING = """
MATCH (a:Entity)-[r]->(b) WHERE a.key STARTS WITH $prefix
RETURN a.key AS origin, b.key AS destination, type(r) AS kind, properties(r) AS properties
"""
FOREIGN_INCOMING = """
MATCH (a)-[r]->(b:Entity)
WHERE b.key STARTS WITH $prefix AND type(r) <> 'CONTAINS'
      AND (NOT a:Entity OR NOT coalesce(a.key STARTS WITH $prefix, false))
RETURN count(r) AS count
"""


def relationship_query(kind: str) -> str:
    keyed = kind in KEYED_RELATIONSHIPS
    identity = " {key: row.properties.key}" if keyed else ""
    attributes = "ON CREATE SET r += row.properties" if keyed else ""
    return f"""
    MATCH (revision:DatasetRevision {{key: $revisionKey, state: 'STAGING'}})
    UNWIND $rows AS row
    MATCH (revision)-[:CONTAINS]->(a:Entity {{key: row.fromKey}})
    MATCH (revision)-[:CONTAINS]->(b:Entity {{key: row.toKey}})
    MERGE (a)-[r:{kind}{identity}]->(b)
    {attributes}
    RETURN count(r) AS count
    """


def check_active(tx, legacy) -> str:
    rows = tx.run(ACTIVE, dataset=legacy.dataset_id).data()
    if rows != [{"key": legacy.revision_key, "state": "PUBLISHED", "schemaVersion": 1}]:
        raise ValueError("The expected published v1 revision is required for compact staging.")
    return rows[0]["key"]


def write_registry(plan: CompactPlan) -> Path:
    path = registry_path(plan.revision_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_bytes() != plan.registry:
            raise ValueError("The external provenance registry differs from the frozen bundle.")
        return path
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        name = Path(temp.name)
        temp.write(plan.registry)
    try:
        name.replace(path)
    finally:
        name.unlink(missing_ok=True)
    return path


def relationship_constraints(records) -> set[str]:
    return {rec["labelsOrTypes"][0] for rec in records if rec["entityType"] == "RELATIONSHIP"
            and rec["type"] in {"RELATIONSHIP_PROPERTY_UNIQUENESS", "UNIQUENESS"}
            and rec["properties"] == ["key"] and len(rec["labelsOrTypes"]) == 1}


def audit_compact(tx, plan: CompactPlan, legacy_key: str, batch_hash: str, total_batches: int,
                  *, published: bool = False) -> dict:
    record = tx.run(READ_REVISION, revisionKey=plan.revision_key).single(strict=True)["revision"]
    validate_revision(record, plan, batch_hash)
    if published:
        if record["state"] != "PUBLISHED" or record.get("auditedProjectionHash") != plan.projection_hash:
            raise ValueError("The compact revision is not published with the expected audit marker.")
    else:
        require_staging(record, legacy_key, plan)
    if record["nextBatch"] != total_batches:
        raise ValueError("The compact revision has uncommitted batches.")
    prefix = f"{plan.revision_key}|"
    expected = {row["key"]: (label, row["properties"]) for label, rows in plan.nodes.items() for row in rows}
    ownership = tx.run(OWNERSHIP_COUNT, revisionKey=plan.revision_key).single(strict=True)["count"]
    if ownership != len(expected):
        raise ValueError("Unexpected number of compact ownership relationships.")
    labels = Counter()
    for node in tx.run(OWNED_NODES, prefix=prefix):
        key = node["key"]
        label, props = expected.pop(key, (None, None))
        if (label is None or set(node["labels"]) != {"Entity", label}
                or node["properties"] != {"key": key, **props}
                or node["owners"] != 1 or node["ownerKeys"] != [plan.revision_key]):
            raise ValueError(f"Compact entity or owner differs for {key}.")
        labels[label] += 1
    if expected:
        raise ValueError("Expected compact nodes are missing.")
    expected_edges = Counter((kind, row["fromKey"], row["toKey"], canonical_json(row.get("properties", {})))
                             for kind, rows in plan.relationships.items() for row in rows)
    actual_edges = Counter((r["kind"], r["origin"], r["destination"], canonical_json(r["properties"]))
                           for r in tx.run(OUTGOING, prefix=prefix))
    foreign = tx.run(FOREIGN_INCOMING, prefix=prefix).single(strict=True)["count"]
    if actual_edges != expected_edges or foreign:
        raise ValueError("Compact relationship identity, direction, properties or isolation differ from the plan.")
    kinds = Counter()
    for (kind, *_), count in actual_edges.items():
        kinds[kind] += count
    return {"status": "passed", "nodesByLabel": dict(labels), "relationshipsByType": dict(kinds),
            "domainNodes": labels.total(), "domainRelationships": actual_edges.total(), "ownership": ownership,
            "revisionNodes": labels.total() + 1, "revisionRelationships": actual_edges.total() + ownership,
            "foreignRelationships": foreign, "state": record["state"], "registryHash": plan.registry_hash,
            "projectionHash": plan.projection_hash}


def execute(session, plan: CompactPlan, legacy, apply=False, stop_after=None) -> dict:
    started = perf_counter()
    batches = make_batches(plan)
    batch_hash = batch_plan_hash(batches)
    counts, attempts = Counter(), Counter()

    def transact(method, name, action, *args):
        def work(tx):
            attempts[name] += 1
            return action(tx, *args)
        result = method(work)
        counts[name] += 1
        return result

    read, write = session.execute_read, session.execute_write
    before = transact(read, "snapshot", inspect_graph)
    legacy_key = transact(read, "v1Pointer", check_active, legacy)
    verify_constraints(before["constraints"])
    baseline = transact(read, "v1Audit", audit_v1, legacy)
    capacity = {field: before[field] + plan.summary()[field] for field in ("nodes", "relationships")}
    if any(number > plan.quotas[field] for field, number in capacity.items()):
        raise ValueError("The candidate plus existing graph exceeds the conservative AuraDB limits.")
    added = 0
    owner = uuid4().hex
    cursor, end = None, None
    audit = None
    if apply:
        write_registry(plan)
        verified = relationship_constraints(before["constraints"])
        for kind in KEYED_RELATIONSHIPS:
            if kind not in verified:
                result = session.run(f"CREATE CONSTRAINT ma_compact_{kind.lower()}_key IF NOT EXISTS "
                                     f"FOR ()-[edge:{kind}]-() REQUIRE edge.key IS UNIQUE").consume()
                counts["schema"] += 1
                added += result.counters.constraints_added
        checks = transact(read, "schemaVerification", inspect_graph)
        if not set(KEYED_RELATIONSHIPS) <= relationship_constraints(checks["constraints"]):
            raise ValueError("The expected uniqueness constraints for compact relationships are missing.")

        def stage(tx):
            check_active(tx, legacy)
            status, position = stage_revision(tx, plan, owner, batch_hash)
            if status != "STAGING":
                raise ValueError("The compact importer accepts only a staging revision.")
            return position

        cursor = transact(write, "stage", stage)
        try:
            if not 0 <= cursor <= len(batches):
                raise ValueError("Invalid compact batch cursor.")
            end = len(batches) if stop_after is None else min(len(batches), cursor + stop_after)
            for position in range(cursor, end):
                batch = batches[position]
                transact(write, f"{batch.kind}Batch", commit_batch, plan, owner, batch_hash,
                         position, batch, relationship_query)
            if end == len(batches):
                def audit_while_leased(tx):
                    active_key, holder, live = lock_dataset(tx, plan)
                    verify_lease(holder, live, owner)
                    result = audit_compact(tx, plan, active_key, batch_hash, len(batches))
                    tx.run("MATCH (r:DatasetRevision {key: $key, state: 'STAGING'}) "
                           "SET r.auditedProjectionHash = r.projectionHash",
                           key=plan.revision_key).consume()
                    return result
                audit = transact(write, "stagingAudit", audit_while_leased)
        finally:
            transact(write, "release", release_lease, plan, owner)
    else:
        if not set(KEYED_RELATIONSHIPS) <= relationship_constraints(before["constraints"]):
            raise ValueError("Missing compact relationship constraints.")
        if registry_path(plan.revision_id).read_bytes() != plan.registry:
            raise ValueError("The external provenance registry failed validation.")
        audit = transact(read, "stagingAudit", audit_compact, plan, legacy_key, batch_hash, len(batches))

    after = transact(read, "snapshot", inspect_graph)
    if (transact(read, "v1Pointer", check_active, legacy) != legacy_key
            or transact(read, "v1Audit", audit_v1, legacy) != baseline):
        raise ValueError("The published v1 baseline differs after staging.")
    return {"status": "staging-audited" if audit else "staging-partial", "revisionKey": plan.revision_key,
            "activeV1Key": legacy_key, "plannedBatches": len(batches), "startingBatch": cursor, "endingBatch": end,
            "before": before, "after": after, "nodesAdded": after["nodes"] - before["nodes"],
            "relationshipsAdded": after["relationships"] - before["relationships"], "constraintsCreated": added,
            "audit": audit, "activeV1Integrity": baseline, "conservativeCapacityCheck": capacity,
            "transactions": dict(counts), "managedAttempts": dict(attempts),
            "durationSeconds": round(perf_counter() - started, 3)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--stage", action="store_true")
    mode.add_argument("--audit", action="store_true")
    parser.add_argument("--stop-after-batches", type=int)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.stop_after_batches is not None and (not args.stage or args.stop_after_batches < 1):
        parser.error("--stop-after-batches requires --stage and a positive integer")
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)
    try:
        plan = build_compact_plan(args.input)
        result = {"projectedSingleRevision": plan.summary(), "revisionKey": plan.revision_key,
                  "registryHash": plan.registry_hash, "registryBytes": len(plan.registry)}
        if args.stage or args.audit:
            legacy = build_plan(args.input)
            settings = load_settings()
            with open_driver(settings) as driver, driver.session(database=settings.database) as session:
                result.update(execute(session, plan, legacy, args.stage, args.stop_after_batches))
    except (DriverError, Neo4jError) as error:
        print(json.dumps({"errorType": type(error).__name__, "code": getattr(error, "code", None)}))
        return 1
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    payload = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(payload, encoding="utf-8")
    print(payload, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
