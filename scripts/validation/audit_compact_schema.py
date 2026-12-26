"""Estimate the proposed compact Neo4j revision from the frozen artifacts without database access."""

import json
from collections import Counter

from backend.app.database.import_plan import DEFAULT_INPUT, build_plan, read_validated_bundle


def directed_edge_counts(rows, origin_field, destination_field, endpoint_ids):
    identifiers = {row["id"] for row in rows}
    if len(identifiers) != len(rows):
        raise ValueError("A proposed relationship has a duplicated domain ID.")
    pairs = Counter((row[origin_field], row[destination_field]) for row in rows)
    if any(origin not in endpoint_ids or destination not in endpoint_ids for origin, destination in pairs):
        raise ValueError("A proposed relationship references a missing endpoint.")
    return {
        "rows": len(rows),
        "distinctDirectedPairs": len(pairs),
        "pairsWithMultipleRelationships": sum(count > 1 for count in pairs.values()),
        "rowsLostByEndpointOnlyMerge": len(rows) - len(pairs),
        "selfLoops": sum(count for (origin, destination), count in pairs.items() if origin == destination),
    }


def measure():
    topology, access, provenance, _ = read_validated_bundle(DEFAULT_INPUT)
    current = build_plan(DEFAULT_INPUT).summary()
    platform_ids = {row["id"] for row in topology["platformReferences"]}
    location_ids = {row["id"] for row in access["locations"]}
    if platform_ids & location_ids:
        raise ValueError("Platform and location IDs overlap in the unified Point namespace.")
    nodes = {
        "Station": len(topology["complexes"]),
        "Site": len(topology["sites"]),
        "Stop": len(topology["stationStops"]),
        "Line": len(topology["lines"]),
        "Service": len(topology["servicePatterns"]),
        "Call": len(topology["serviceCalls"]),
        "Point": len(platform_ids | location_ids),
    }
    transfers = directed_edge_counts(topology["transferOptions"], "fromStopId", "toStopId",
                                     {row["id"] for row in topology["stationStops"]})
    rules = directed_edge_counts(topology["transferObservations"], "fromPlatformReferenceId",
                                 "toPlatformReferenceId", platform_ids)
    paths = directed_edge_counts(access["pathways"], "fromLocationId", "toLocationId", platform_ids | location_ids)
    inventory = access["historicalEquipmentInventory"]["records"]
    if len({row["siteId"] for row in inventory}) != len(inventory):
        raise ValueError("A single historical inventory record per site is required for the compact projection.")

    old = current["relationshipsByType"]
    relationships = {
        "HAS_SITE": nodes["Site"], "HAS_STOP": nodes["Stop"], "ON_LINE": old["SERVES_LINE"],
        "HAS_CALL": old["HAS_CALL"], "AT_STOP": old["CALLS_AT"], "NEXT_CALL": old["NEXT_CALL"],
        "USES_PLATFORM": old["REPORTED_PLATFORM"], "HAS_POINT": old["LOCATED_AT"] + old["CANDIDATE_SITE"],
        "TRANSFER_TO": transfers["rows"], "TRANSFER_RULE": rules["rows"], "PATH_TO": paths["rows"],
        "CONTAINS": sum(nodes.values()), "ACTIVE_REVISION": 1,
    }
    compact = {"nodes": sum(nodes.values()) + 2, "relationships": sum(relationships.values()),
               "nodesByLabel": {**nodes, "Dataset": 1, "DatasetRevision": 1}, "relationshipsByType": relationships}
    return {
        "contentRevision": current["revisionId"],
        "current": {key: current[key] for key in ("nodes", "relationships", "nodesByLabel", "relationshipsByType")},
        "compactWhenOnlyRevision": compact,
        "coexistenceWithOneActivePointer": {
            "nodes": current["nodes"] + compact["nodes"] - 1,
            "relationships": current["relationships"] + compact["relationships"] - 1,
        },
        "directedEdgeIdentity": {"TRANSFER_TO": transfers, "TRANSFER_RULE": rules, "PATH_TO": paths},
        "transferRulesProhibitingConnection": sum(row["transferType"] == 3 for row in topology["transferObservations"]),
        "explicitFareReentryOptions": sum(row["fareReentry"] for row in topology["transferOptions"]),
        "stopsWithMultipleCandidateSites": [row["id"] for row in topology["stationStops"] if len(row["siteIds"]) > 1],
        "pointsByKind": {**Counter(row["kind"] for row in access["locations"]), "PLATFORM_REFERENCE": len(platform_ids)},
        "pathRowsByMode": dict(Counter(row["mode"] for row in access["pathways"])),
        "historicalInventoryRecords": len(inventory),
        "externalProvenance": {"claimsInArtifact": len(provenance["evidence"]), "sources": len(provenance["sources"]),
                               "documentedFindings": len(access["documentedFindings"])},
    }


if __name__ == "__main__":
    print(json.dumps(measure(), indent=2))
