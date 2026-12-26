"""Check, publish, or roll back the audited MetroAccess compact revision."""

import argparse
import json
import logging

from neo4j.exceptions import DriverError, Neo4jError

from ..routing.graph import RoutingError
from ..routing.repository import build_projection, read_active
from .compact_plan import build_compact_plan, registry_path
from .connection import load_settings, open_driver
from .import_compact import ACTIVE, audit_compact, check_active
from .import_phase1 import READ_REVISION, audit_revision, batch_plan_hash, lock_dataset, make_batches, validate_revision
from .import_plan import build_plan


MOVE_POINTER = """
MATCH (d:Dataset {id: $dataset})-[previous:ACTIVE_REVISION]->(source:DatasetRevision
      {key: $source, datasetId: $dataset, state: 'PUBLISHED'})
MATCH (target:DatasetRevision {key: $target, datasetId: $dataset, state: $targetState})
DELETE previous
CREATE (d)-[:ACTIVE_REVISION]->(target)
SET target.state = 'PUBLISHED', source.state = $sourceAfter
RETURN target.key AS key
"""


def pointer_parameters(compact, legacy, rollback: bool) -> dict:
    return {"dataset": legacy.dataset_id, "source": compact.revision_key if rollback else legacy.revision_key,
            "target": legacy.revision_key if rollback else compact.revision_key,
            "targetState": "PUBLISHED" if rollback else "STAGING",
            "sourceAfter": "STAGING" if rollback else "PUBLISHED"}


def check_legacy(tx, legacy) -> None:
    record = tx.run(READ_REVISION, revisionKey=legacy.revision_key).single(strict=True)["revision"]
    batches = make_batches(legacy)
    validate_revision(record, legacy, batch_plan_hash(batches))
    if record["state"] != "PUBLISHED" or record["nextBatch"] != len(batches):
        raise ValueError("The v1 rollback target is not fully published.")


def check_candidate(tx, compact) -> tuple[str, str, int]:
    if registry_path(compact.revision_id).read_bytes() != compact.registry:
        raise ValueError("The external provenance registry differs from the validated bundle.")
    batches = make_batches(compact)
    signature = batch_plan_hash(batches)
    record = tx.run(READ_REVISION, revisionKey=compact.revision_key).single(strict=True)["revision"]
    validate_revision(record, compact, signature)
    if record["nextBatch"] != len(batches) or record.get("auditedProjectionHash") != compact.projection_hash:
        raise ValueError("The v2 projection has unfinished batches or an invalid audit marker.")
    return record["state"], signature, len(batches)


def explain_switch(tx, compact, legacy) -> dict:
    active_key = check_active(tx, legacy)
    check_legacy(tx, legacy)
    state, _, _ = check_candidate(tx, compact)
    if state != "STAGING":
        raise ValueError("The expected v2 candidate is not in staging.")
    for rollback in (False, True):
        params = pointer_parameters(compact, legacy, rollback)
        if tx.run("EXPLAIN " + MOVE_POINTER, params).consume().plan is None:
            raise ValueError("The pointer change could not be planned.")
    return {"activeKey": active_key, "candidateState": state, "registryHash": compact.registry_hash,
            "activateExplain": "passed", "rollbackExplain": "passed"}


def switch_revision(tx, compact, legacy, rollback: bool) -> dict:
    params = pointer_parameters(compact, legacy, rollback)
    active_key, _, lease_is_live = lock_dataset(tx, legacy)
    if active_key != params["source"] or lease_is_live:
        raise ValueError("The active revision changed or an import owns the dataset.")
    check_legacy(tx, legacy)
    if rollback:
        audit = audit_revision(tx, legacy)
    else:
        _, signature, total = check_candidate(tx, compact)
        audit = audit_compact(tx, compact, active_key, signature, total)

    result = tx.run(MOVE_POINTER, params).single(strict=True)
    pointers = tx.run(ACTIVE, dataset=legacy.dataset_id).data()
    version = 1 if rollback else 2
    if result["key"] != params["target"] or pointers != [
        {"key": params["target"], "state": "PUBLISHED", "schemaVersion": version}
    ]:
        raise ValueError("The transaction did not produce exactly one expected active pointer.")
    build_projection(*read_active(tx))
    return {"previousKey": active_key, "activeKey": params["target"], "schemaVersion": version,
            "validatedTarget": audit, "routingProjection": "passed"}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--preflight", action="store_true", help="Verify metadata and EXPLAIN both changes (read-only).")
    mode.add_argument("--activate", action="store_true", help="Atomically publish the audited v2 revision.")
    mode.add_argument("--rollback", action="store_true", help="Atomically restore v1 and return v2 to staging.")
    args = parser.parse_args()
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)
    try:
        compact, legacy = build_compact_plan(), build_plan()
        settings = load_settings()
        with open_driver(settings) as driver, driver.session(database=settings.database) as session:
            if args.preflight:
                result = session.execute_read(explain_switch, compact, legacy)
            else:
                result = session.execute_write(switch_revision, compact, legacy, args.rollback)
    except (DriverError, Neo4jError) as error:
        print(json.dumps({"errorType": type(error).__name__, "code": getattr(error, "code", None)}))
        return 1
    except (ValueError, OSError, RoutingError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
