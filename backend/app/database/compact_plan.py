"""Project the frozen Phase 1 bundle onto the compact schema and its external registry."""

from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from .import_plan import DEFAULT_INPUT, ImportPlan, canonical_json, entity_properties, read_validated_bundle, stable_key


SCHEMA_VERSION = 2
KEY_COMPONENT = "compact-v2"
KEYED_RELATIONSHIPS = ("TRANSFER_TO", "TRANSFER_RULE", "PATH_TO")
REGISTRY_DIRECTORY = DEFAULT_INPUT.parents[1] / "metadata" / "compact-provenance"


@dataclass(frozen=True)
class CompactPlan(ImportPlan):
    registry: bytes
    quotas: dict

    @property
    def revision_key(self) -> str:
        return stable_key(self.dataset_id, KEY_COMPONENT, self.revision_id)

    @property
    def registry_hash(self) -> str:
        return sha256(self.registry).hexdigest()

    @property
    def projection_hash(self) -> str:
        return sha256(canonical_json([self.nodes, self.relationships]).encode("utf-8")).hexdigest()

    def revision_properties(self) -> dict:
        return {**super().revision_properties(), "schemaVersion": SCHEMA_VERSION,
                "provenanceHash": self.registry_hash, "projectionHash": self.projection_hash}


def registry_path(revision_id: str, directory: Path = REGISTRY_DIRECTORY) -> Path:
    if len(revision_id) != 64 or any(c not in "0123456789abcdef" for c in revision_id):
        raise ValueError("The provenance registry requires a SHA-256 content revision.")
    return directory / f"{revision_id}.json"


def build_registry(topology: dict, observations: dict, provenance: dict, known_targets: dict) -> bytes:
    sources = {row["id"]: row for row in provenance["sources"]}
    claims = {row["id"]: row for row in provenance["evidence"]}
    if len(sources) != len(provenance["sources"]) or len(claims) != len(provenance["evidence"]):
        raise ValueError("Duplicate provenance IDs in the validated bundle.")
    for finding in observations["documentedFindings"]:
        identifier = f"ev:{finding['id']}"
        if identifier in claims:
            raise ValueError("A derived finding duplicates an evidence ID.")
        claims[identifier] = {"id": identifier, "targetId": finding["id"], "field": finding["field"],
                              "sourceId": finding["sourceId"], "locator": finding["locator"],
                              "status": finding["evidenceStatus"]}
    by_target = defaultdict(set)
    for row in claims.values():
        if row["sourceId"] not in sources or not row["locator"].strip():
            raise ValueError("An external claim has an invalid source or locator.")
        by_target[row["targetId"]].add(row["id"])
    if set(by_target) != set(known_targets) or any(by_target[key] != refs for key, refs in known_targets.items()):
        raise ValueError("External provenance is incomplete or contains an unexpected target.")
    registry = {"datasetId": topology["datasetId"], "revisionId": topology["revisionId"], "schemaVersion": 1,
                "sources": sources, "claims": claims, "documentedFindings": observations["documentedFindings"]}
    return (canonical_json(registry) + "\n").encode("utf-8")


def build_compact_plan(directory: Path = DEFAULT_INPUT) -> CompactPlan:
    topology, access, provenance, report = read_validated_bundle(directory)
    dataset, revision = topology["datasetId"], topology["revisionId"]
    scope = stable_key(dataset, KEY_COMPONENT, revision)
    nodes, edges, labels, targets = defaultdict(list), defaultdict(list), {}, {}
    edge_keys = set()

    def track(row: dict) -> None:
        identifier = row["id"]
        if identifier in targets:
            raise ValueError(f"Duplicate compact record ID: {identifier}.")
        targets[identifier] = set(row["evidenceIds"])

    def node(label: str, row: dict, *fields: str, **extras) -> None:
        track(row)
        identifier = row["id"]
        labels[identifier] = label
        props = {field: row.get(field) for field in fields}
        nodes[label].append({"key": stable_key(dataset, KEY_COMPONENT, revision, identifier),
                             "properties": entity_properties({"id": identifier, **props, **extras})})

    def edge(kind: str, origin: str, destination: str, from_label: str, to_label: str, record=None, fields=()) -> None:
        if labels.get(origin) != from_label or labels.get(destination) != to_label:
            raise ValueError(f"Invalid {kind} endpoints for {origin} and {destination}.")
        key = (kind, origin, destination, record["id"] if record else None)
        if key in edge_keys:
            raise ValueError(f"Duplicate relationship in compact plan: {key}.")
        edge_keys.add(key)
        row = {"fromKey": f"{scope}|{origin}", "toKey": f"{scope}|{destination}"}
        if record is not None:
            track(record)
            props = {field: record.get(field) for field in fields}
            identifier = record["id"]
            row["properties"] = entity_properties({"key": stable_key(dataset, KEY_COMPONENT, revision, identifier),
                                                   "id": identifier, **props})
        edges[kind].append(row)

    inventory = {}
    for row in access["historicalEquipmentInventory"]["records"]:
        track(row)
        if row["siteId"] in inventory:
            raise ValueError("The compact schema supports one historical inventory row per site.")
        inventory[row["siteId"]] = {
            "inventoryId": row["id"], "inventoryYear": row["referenceYear"],
            "inventoryStructuralStatus": row["structuralStatus"], "inventoryOperationalStatus": row["operationalStatus"],
            **{name: row.get(name) for name in ("liftCount", "escalatorCount", "inclinedMobilePlatformCount")},
        }
    for row in topology["complexes"]:
        node("Station", row, "name", "location")
    for row in topology["sites"]:
        node("Site", row, "name", "location", **inventory.pop(row["id"], {}))
        edge("HAS_SITE", row["complexId"], row["id"], "Station", "Site")
    if inventory:
        raise ValueError("A historical equipment inventory points to a missing site.")
    for row in topology["lines"]:
        node("Line", row, "code", "name", "displayColor")
    for row in topology["stationStops"]:
        node("Stop", row, "name", "siteIds")
        edge("HAS_STOP", row["complexId"], row["id"], "Station", "Stop")
        edge("ON_LINE", row["id"], row["lineId"], "Stop", "Line")
    for row in topology["servicePatterns"]:
        node("Service", row, "directionCode", "headsigns")
        edge("ON_LINE", row["id"], row["lineId"], "Service", "Line")
    for row in topology["platformReferences"]:
        node("Point", row, "name", "location", "platformCode", "sourceStopId", "sourceLevelId", kind="PLATFORM_REFERENCE")
        edge("HAS_POINT", row["siteId"], row["id"], "Site", "Point")
    for row in access["locations"]:
        if row["kind"] not in {"ENTRANCE_REFERENCE", "BOARDING_AREA_REFERENCE"}:
            raise ValueError("Review the compact mapping for new point types.")
        node("Point", row, "kind", "name", "location", "sourceStopId", "sourceLevelId", "structuralStatus", "operationalStatus")
        for site in row["candidateSiteIds"]:
            edge("HAS_POINT", site, row["id"], "Site", "Point")
    for row in topology["serviceCalls"]:
        node("Call", row, "sequence", "pickupAllowed", "dropoffAllowed", "pickupType", "dropoffType")
    for row in topology["serviceCalls"]:
        edge("HAS_CALL", row["patternId"], row["id"], "Service", "Call")
        edge("AT_STOP", row["id"], row["stopId"], "Call", "Stop")
        edge("USES_PLATFORM", row["id"], row["platformReferenceId"], "Call", "Point")
        if row["nextCallId"]:
            edge("NEXT_CALL", row["id"], row["nextCallId"], "Call", "Call")
    for row in topology["transferOptions"]:
        edge("TRANSFER_TO", row["fromStopId"], row["toStopId"], "Stop", "Stop", row,
             ("fromSiteId", "toSiteId", "kind", "fareReentry", "structuralStatus", "operationalStatus"))
    for row in topology["transferObservations"]:
        edge("TRANSFER_RULE", row["fromPlatformReferenceId"], row["toPlatformReferenceId"], "Point", "Point", row,
             ("transferType", "sameComplex", "minTransferTime"))
    for row in access["pathways"]:
        edge("PATH_TO", row["fromLocationId"], row["toLocationId"], "Point", "Point", row,
             ("mode", "sourcePathwayId", "reversed", "structuralStatus", "operationalStatus"))
    for row in topology["railSegments"]:
        track(row)
    for row in access["documentedFindings"]:
        track({"id": row["id"], "evidenceIds": [f"ev:{row['id']}"]})

    registry = build_registry(topology, access, provenance, targets)
    return CompactPlan(dataset, revision, topology["serviceDate"], topology["sourceSha256"], report["artifactSha256"],
                       dict(nodes), dict(edges), registry, report["auraDbFreeEstimate"]["conservativeAuraFreeLimits"])
