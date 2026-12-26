"""Preview, explain, or explicitly apply the validated Phase 1 Neo4j import."""

import argparse
import hashlib
import json
import logging
from collections import Counter
from dataclasses import dataclass
from itertools import batched
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from neo4j import ManagedTransaction, RoutingControl
from neo4j.exceptions import DriverError, Neo4jError

from .check_aura import inspect_graph
from .connection import load_settings, open_driver
from .import_plan import DEFAULT_INPUT, ImportPlan, build_plan, canonical_json


CONSTRAINTS = (
    ("ma_entity_key", "Entity", "key"),
    ("ma_dataset_id", "Dataset", "id"),
    ("ma_revision_key", "DatasetRevision", "key"),
)
BATCH_SIZE = 400
LEASE_SECONDS = 180

LOCK_DATASET = """
MERGE (d:Dataset {id: $datasetId})
SET d._importLock = true
REMOVE d._importLock
WITH d
OPTIONAL MATCH (d)-[pointer:ACTIVE_REVISION]->(r)
RETURN count(pointer) AS pointerCount, collect(r.key) AS activeKeys, d.importOwner AS owner,
       coalesce(d.importLeaseUntil > datetime.realtime(), false) AS leaseIsLive
"""

STAGE = """
MERGE (r:DatasetRevision {key: $revisionKey})
ON CREATE SET r += $metadata, r.createdAt = datetime(), r.state = 'STAGING', r.nextBatch = 0,
              r.batchPlanHash = $batchPlanHash, r.baseActiveKey = $baseActiveKey
RETURN properties(r) AS revision
"""

READ_REVISION = "MATCH (r:DatasetRevision {key: $revisionKey}) RETURN properties(r) AS revision"
SET_LEASE = """
MATCH (d:Dataset {id: $datasetId})
SET d.importOwner = $owner, d.importLeaseUntil = datetime.realtime() + duration({seconds: $leaseSeconds})
"""
RELEASE_LEASE = """
MATCH (d:Dataset {id: $datasetId, importOwner: $owner})
REMOVE d.importOwner, d.importLeaseUntil
"""
ADVANCE_BATCH = """
MATCH (r:DatasetRevision {key: $revisionKey, state: 'STAGING', nextBatch: $position})
SET r.nextBatch = $position + 1
RETURN r.nextBatch AS nextBatch
"""

OWNED_NODES = """
MATCH (n:Entity {datasetId: $datasetId, revisionId: $revisionId})
OPTIONAL MATCH (owner)-[:CONTAINS]->(n)
RETURN n.key AS key, properties(n) AS properties, labels(n) AS labels, count(owner) AS ownerCount,
       collect(owner.key) AS ownerKeys
"""

OWNERSHIP_COUNT = """
MATCH (:DatasetRevision {key: $revisionKey})-[edge:CONTAINS]->()
RETURN count(edge) AS count
"""

OWNED_RELATIONSHIPS = """
MATCH (a:Entity {datasetId: $datasetId, revisionId: $revisionId})-[r]->(b)
RETURN a.key AS origin, type(r) AS kind, b.key AS destination
"""

FOREIGN_INCOMING = """
MATCH (a)-[r]->(b:Entity {datasetId: $datasetId, revisionId: $revisionId})
WHERE type(r) <> 'CONTAINS' AND (
    NOT a:Entity OR a.datasetId IS NULL OR a.revisionId IS NULL
    OR a.datasetId <> $datasetId OR a.revisionId <> $revisionId
)
RETURN count(r) AS count
"""

PUBLISH = """
MATCH (d:Dataset {id: $datasetId}), (r:DatasetRevision {key: $revisionKey, state: 'STAGING'})
OPTIONAL MATCH (d)-[previous:ACTIVE_REVISION]->()
WITH d, r, collect(previous) AS previousPointers
FOREACH (pointer IN previousPointers | DELETE pointer)
MERGE (d)-[:ACTIVE_REVISION]->(r)
SET r.state = 'PUBLISHED'
REMOVE d.importOwner, d.importLeaseUntil
RETURN r.key AS key
"""


def node_query(label: str) -> str:
    return f"""
    MATCH (revision:DatasetRevision {{key: $revisionKey, state: 'STAGING'}})
    UNWIND $rows AS row
    MERGE (n:Entity:{label} {{key: row.key}})
    ON CREATE SET n += row.properties
    MERGE (revision)-[:CONTAINS]->(n)
    RETURN count(n) AS count
    """


def relationship_query(kind: str) -> str:
    return f"""
    UNWIND $rows AS row
    MATCH (origin:Entity {{key: row.fromKey}}), (destination:Entity {{key: row.toKey}})
    MERGE (origin)-[r:{kind}]->(destination)
    RETURN count(r) AS count
    """


def revision_metadata(plan: ImportPlan) -> dict:
    return plan.revision_properties()


def lock_dataset(tx: ManagedTransaction, plan: ImportPlan):
    record = tx.run(LOCK_DATASET, datasetId=plan.dataset_id).single(strict=True)
    keys, count = record["activeKeys"], record["pointerCount"]
    if count != len(keys) or count > 1:
        raise ValueError("The dataset has invalid active revision pointers.")
    return keys[0] if keys else "", record["owner"], record["leaseIsLive"]


@dataclass(frozen=True)
class Batch:
    kind: str
    name: str
    rows: list[dict]


def make_batches(plan: ImportPlan) -> list[Batch]:
    return [
        Batch(kind, name, list(batch))
        for kind, groups in (("nodes", plan.nodes), ("relationships", plan.relationships))
        for name, rows in groups.items()
        for batch in batched(rows, BATCH_SIZE)
    ]


def batch_plan_hash(batches: list[Batch]) -> str:
    layout = [
        [batch.kind, batch.name, [row["key"] for row in batch.rows]] if batch.kind == "nodes"
        else [batch.kind, batch.name, batch.rows]
        for batch in batches
    ]
    return hashlib.sha256(canonical_json(layout).encode("utf-8")).hexdigest()


def validate_revision(record: dict, plan: ImportPlan, batch_hash: str) -> None:
    expected = {**revision_metadata(plan), "batchPlanHash": batch_hash}
    if any(record.get(key) != value for key, value in expected.items()):
        raise ValueError("Revision metadata or the batch layout differs from the validated input.")


def renew_lease(tx: ManagedTransaction, plan: ImportPlan, owner: str) -> None:
    tx.run(SET_LEASE, datasetId=plan.dataset_id, owner=owner, leaseSeconds=LEASE_SECONDS).consume()


def stage_revision(tx: ManagedTransaction, plan: ImportPlan, owner: str, batch_hash: str) -> tuple[str, int]:
    active_key, current_owner, live = lock_dataset(tx, plan)
    if live and current_owner != owner:
        raise ValueError("A different import is running for this dataset.")
    record = tx.run(STAGE, revisionKey=plan.revision_key, metadata=revision_metadata(plan),
                    batchPlanHash=batch_hash, baseActiveKey=active_key).single(strict=True)["revision"]
    validate_revision(record, plan, batch_hash)
    if record["state"] == "PUBLISHED":
        return "PUBLISHED", record["nextBatch"]
    require_staging(record, active_key, plan)
    renew_lease(tx, plan, owner)
    return "STAGING", record["nextBatch"]


def require_staging(record: dict, active_key: str, plan: ImportPlan) -> None:
    if record["state"] != "STAGING" or active_key != record["baseActiveKey"] or active_key == plan.revision_key:
        raise ValueError("The staged revision or its base active pointer changed.")


def verify_lease(current_owner: str | None, live: bool, owner: str) -> None:
    if not live or current_owner != owner:
        raise ValueError("This import no longer owns the active lease.")


def commit_batch(tx: ManagedTransaction, plan: ImportPlan, owner: str, batch_hash: str, position: int, batch: Batch,
                 make_relationship_query=relationship_query) -> None:
    active_key, current_owner, live = lock_dataset(tx, plan)
    verify_lease(current_owner, live, owner)
    record = tx.run(READ_REVISION, revisionKey=plan.revision_key).single(strict=True)["revision"]
    validate_revision(record, plan, batch_hash)
    require_staging(record, active_key, plan)
    renew_lease(tx, plan, owner)
    if record["nextBatch"] == position + 1:
        return  # The previous call committed before its response was received.
    if record["nextBatch"] != position:
        raise ValueError("The persisted batch cursor does not match the requested batch.")
    statement = node_query(batch.name) if batch.kind == "nodes" else make_relationship_query(batch.name)
    count = tx.run(statement, revisionKey=plan.revision_key, rows=batch.rows).single(strict=True)["count"]
    if count != len(batch.rows):
        raise ValueError(f"Neo4j matched the wrong number of {batch.name} rows.")
    tx.run(ADVANCE_BATCH, revisionKey=plan.revision_key, position=position).single(strict=True)


def release_lease(tx: ManagedTransaction, plan: ImportPlan, owner: str) -> None:
    lock_dataset(tx, plan)
    tx.run(RELEASE_LEASE, datasetId=plan.dataset_id, owner=owner).consume()


def audit_revision(tx: ManagedTransaction, plan: ImportPlan) -> dict:
    params = {"datasetId": plan.dataset_id, "revisionId": plan.revision_id}
    expected_nodes = {row["key"]: (label, row["properties"]) for label, rows in plan.nodes.items() for row in rows}
    count = tx.run(OWNERSHIP_COUNT, revisionKey=plan.revision_key).single(strict=True)["count"]
    if count != len(expected_nodes):
        raise ValueError("The revision has an incorrect number of ownership relationships.")
    for record in tx.run(OWNED_NODES, params):
        key = record["key"]
        if key not in expected_nodes:
            raise ValueError("Unexpected or duplicate entity in the revision.")
        label, props = expected_nodes.pop(key)
        if (record["ownerCount"] != 1 or record["ownerKeys"] != [plan.revision_key]
                or set(record["labels"]) != {"Entity", label} or record["properties"] != {"key": key, **props}):
            raise ValueError(f"Imported node differs from the validated {label} record.")
    if expected_nodes:
        raise ValueError("Expected entities are missing from the revision.")

    expected_edges = Counter((row["fromKey"], kind, row["toKey"]) for kind, rows in plan.relationships.items() for row in rows)
    actual_edges = Counter((r["origin"], r["kind"], r["destination"]) for r in tx.run(OWNED_RELATIONSHIPS, params))
    if actual_edges != expected_edges or tx.run(FOREIGN_INCOMING, params).single(strict=True)["count"]:
        raise ValueError("Revision relationships differ from the validated graph plan.")
    return {"status": "passed", "entitiesChecked": count, "entityRelationshipsChecked": actual_edges.total(),
            "ownershipRelationshipsChecked": count, "evidenceChecked": len(plan.nodes["Evidence"]),
            "foreignIncomingRelationships": 0}


def finalize_revision(tx: ManagedTransaction, plan: ImportPlan, owner: str, batch_hash: str, total: int) -> tuple[str, dict]:
    active_key, current_owner, live = lock_dataset(tx, plan)
    record = tx.run(READ_REVISION, revisionKey=plan.revision_key).single(strict=True)["revision"]
    validate_revision(record, plan, batch_hash)
    if record["nextBatch"] != total:
        raise ValueError("The expected batches have not all committed.")
    if record["state"] == "PUBLISHED":
        status = "already-active" if active_key == plan.revision_key else "already-published"
        return status, audit_revision(tx, plan)
    verify_lease(current_owner, live, owner)
    require_staging(record, active_key, plan)
    audit = audit_revision(tx, plan)
    tx.run(PUBLISH, datasetId=plan.dataset_id, revisionKey=plan.revision_key).single(strict=True)
    return "activated", audit


def uniqueness_constraints(records: list[dict]) -> set:
    return {(tuple(record["labelsOrTypes"]), tuple(record["properties"])) for record in records
            if record["entityType"] == "NODE" and record["type"] in {"UNIQUENESS", "NODE_PROPERTY_UNIQUENESS"}}


def prepare_constraints(session, records: list[dict], committed: Counter) -> int:
    available = uniqueness_constraints(records)
    added = 0
    for name, label, property_name in CONSTRAINTS:
        if ((label,), (property_name,)) in available:
            continue
        result = session.run(
            f"CREATE CONSTRAINT {name} IF NOT EXISTS FOR (n:{label}) REQUIRE n.{property_name} IS UNIQUE",
        ).consume()
        committed["schema"] += 1
        added += result.counters.constraints_added
    return added


def verify_constraints(records: list[dict]) -> None:
    available = uniqueness_constraints(records)
    if any(((label,), (property_name,)) not in available for _, label, property_name in CONSTRAINTS):
        raise ValueError("Expected Neo4j uniqueness constraints are absent.")


def execution_snapshot(tx: ManagedTransaction, plan: ImportPlan) -> dict:
    snapshot = inspect_graph(tx)
    target = tx.run(
        "OPTIONAL MATCH (r:DatasetRevision {key: $revisionKey}) RETURN r.state AS state, r.nextBatch AS nextBatch",
        revisionKey=plan.revision_key,
    ).single(strict=True)
    active = tx.run(
        "MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(r:DatasetRevision) RETURN r.revisionId AS id",
        datasetId=plan.dataset_id,
    ).value("id")
    return {**snapshot, "targetState": target["state"], "nextBatch": target["nextBatch"], "activeRevisionIds": active}


def execute_import(session, plan: ImportPlan, stop_after: int | None = None) -> dict:
    started = perf_counter()
    batches = make_batches(plan)
    layout = batch_plan_hash(batches)
    owner = uuid4().hex
    committed = Counter()
    callback_attempts = Counter()

    def transact(method, phase, program, *args):
        def tracked(tx):
            callback_attempts[phase] += 1
            return program(tx, *args)

        result = method(tracked)
        committed[phase] += 1
        return result

    before = transact(session.execute_read, "snapshot", execution_snapshot, plan)
    added = prepare_constraints(session, before["constraints"], committed)
    if committed["schema"]:
        after_schema = transact(session.execute_read, "schemaVerification", inspect_graph)
        verify_constraints(after_schema["constraints"])
    else:
        verify_constraints(before["constraints"])

    state, cursor = transact(session.execute_write, "stage", stage_revision, plan, owner, layout)
    holding_lease = state == "STAGING"
    try:
        if not 0 <= cursor <= len(batches):
            raise ValueError("The persisted batch cursor is outside the plan.")
        end = len(batches) if stop_after is None else min(cursor + stop_after, len(batches))
        for position in range(cursor, end):
            batch = batches[position]
            transact(session.execute_write, f"{batch.kind}Batch", commit_batch, plan, owner, layout, position, batch)
        if end < len(batches):
            status, audit = "paused-in-staging", None
        else:
            status, audit = transact(session.execute_write, "auditAndActivation", finalize_revision, plan, owner, layout, len(batches))
            holding_lease = False
    finally:
        if holding_lease:
            transact(session.execute_write, "release", release_lease, plan, owner)

    after = transact(session.execute_read, "snapshot", execution_snapshot, plan)
    return {
        "status": status, "durationSeconds": round(perf_counter() - started, 3), "constraintsCreated": added,
        "before": before, "after": after, "nodesAdded": after["nodes"] - before["nodes"],
        "relationshipsAdded": after["relationships"] - before["relationships"],
        "plannedBatches": len(batches), "startingBatch": cursor, "endingBatch": after["nextBatch"],
        "transactionsCommitted": committed.total(), "committedByPhase": dict(committed),
        "managedAttempts": callback_attempts.total(),
        "driverRetries": sum(max(0, attempts - committed[phase]) for phase, attempts in callback_attempts.items()),
        "integrityAudit": audit,
    }


def explain_queries(driver, database: str | None, plan: ImportPlan) -> int:
    scope = {"datasetId": plan.dataset_id, "revisionId": plan.revision_id, "revisionKey": plan.revision_key}
    statements = [(LOCK_DATASET, scope), (STAGE, {**scope, "metadata": revision_metadata(plan), "batchPlanHash": "preview", "baseActiveKey": ""}),
                  (READ_REVISION, scope), (SET_LEASE, {**scope, "owner": "preview", "leaseSeconds": LEASE_SECONDS}),
                  (RELEASE_LEASE, {**scope, "owner": "preview"}), (ADVANCE_BATCH, {**scope, "position": 0}),
                  (OWNED_NODES, scope), (OWNERSHIP_COUNT, scope), (OWNED_RELATIONSHIPS, scope),
                  (FOREIGN_INCOMING, scope), (PUBLISH, scope)]
    statements.extend((node_query(label), {**scope, "rows": rows[:1]}) for label, rows in plan.nodes.items())
    statements.extend((relationship_query(kind), {"rows": rows[:1]}) for kind, rows in plan.relationships.items())
    for statement, parameters in statements:
        records, summary, _ = driver.execute_query("EXPLAIN " + statement, parameters_=parameters, database_=database)
        if records or summary.plan is None or summary.counters.contains_updates:
            raise ValueError("Neo4j did not return a no-write execution plan.")
    return len(statements)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="write and activate the validated revision")
    mode.add_argument("--explain", action="store_true", help="ask Aura to plan the Cypher, without writes")
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--stop-after-batches", type=int, help="pause with persisted progress after this number of batches")
    args = parser.parse_args()
    if args.stop_after_batches is not None and (not args.apply or args.stop_after_batches < 1):
        parser.error("--stop-after-batches requires --apply and a positive integer")
    logger = logging.getLogger("neo4j")
    logger.handlers = [logging.NullHandler()]
    logger.propagate = False
    try:
        plan = build_plan(args.input)
        report = plan.summary()
        if args.explain or args.apply:
            settings = load_settings()
            with open_driver(settings) as driver:
                if args.explain:
                    report.update(mode="explain", explainedQueries=explain_queries(driver, settings.database, plan))
                else:
                    with driver.session(database=settings.database) as session:
                        report.update(mode="apply", **execute_import(session, plan, args.stop_after_batches))
        else:
            report["mode"] = "preview"
    except (DriverError, Neo4jError) as error:
        print(json.dumps({"errorType": type(error).__name__, "code": getattr(error, "code", None)}))
        return 1
    except (KeyError, ValueError, OSError) as error:
        parser.error(str(error))
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
