"""Project the validated Phase 1 artifacts onto the Neo4j graph schema."""

import hashlib
import json
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

from neo4j.spatial import WGS84Point


DEFAULT_INPUT = Path(__file__).resolve().parents[3] / "data" / "processed" / "phase1"
TOPOLOGY_LABELS = {
    "lines": "Line", "complexes": "StationComplex", "sites": "StationSite",
    "stationStops": "StationStop", "platformReferences": "PlatformReference",
    "servicePatterns": "ServicePattern", "serviceCalls": "ServiceCall",
    "transferOptions": "TransferOption", "transferObservations": "TransferObservation",
}
LINKS = {
    "StationSite": (("complexId", "PART_OF_COMPLEX", "out"),),
    "StationStop": (("complexId", "PART_OF_COMPLEX", "out"), ("lineId", "SERVES_LINE", "out")),
    "PlatformReference": (("siteId", "LOCATED_AT", "out"),),
    "ServicePattern": (("lineId", "SERVES_LINE", "out"),),
    "ServiceCall": (("patternId", "HAS_CALL", "in"), ("stopId", "CALLS_AT", "out"),
                    ("nextCallId", "NEXT_CALL", "out"), ("platformReferenceId", "REPORTED_PLATFORM", "out")),
    "TransferOption": (("fromStopId", "HAS_TRANSFER", "in"), ("toStopId", "TO_STOP", "out")),
    "TransferObservation": (("fromPlatformReferenceId", "FROM_PLATFORM_REFERENCE", "out"),
                            ("toPlatformReferenceId", "TO_PLATFORM_REFERENCE", "out")),
    "LocationObservation": (("candidateSiteIds", "CANDIDATE_SITE", "out"),),
    "PathwayObservation": (("fromLocationId", "FROM_LOCATION", "out"), ("toLocationId", "TO_LOCATION", "out")),
    "EquipmentInventoryObservation": (("siteId", "ABOUT_SITE", "out"),),
    "DocumentedFinding": (("aboutSiteIds", "ABOUT_SITE", "out"),),
    "Evidence": (("targetId", "HAS_EVIDENCE", "in"), ("sourceId", "FROM_SOURCE", "out")),
}


def canonical_json(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stable_key(*parts: str) -> str:
    if any(not part or "|" in part for part in parts):
        raise ValueError("Invalid dataset, revision or entity identifier.")
    return "|".join(parts)


@dataclass(frozen=True)
class ImportPlan:
    dataset_id: str
    revision_id: str
    service_date: str
    source_hash: str
    artifact_hashes: dict[str, str]
    nodes: dict[str, list[dict]]
    relationships: dict[str, list[dict]]

    @property
    def revision_key(self) -> str:
        return stable_key(self.dataset_id, self.revision_id)

    def revision_properties(self) -> dict:
        return {"datasetId": self.dataset_id, "revisionId": self.revision_id, "contentHash": self.revision_id,
                "serviceDate": self.service_date, "sourceSha256": self.source_hash,
                "artifactHashesJson": canonical_json(self.artifact_hashes)}

    def summary(self) -> dict:
        node_counts = {label: len(rows) for label, rows in self.nodes.items()}
        relationship_counts = {kind: len(rows) for kind, rows in self.relationships.items()}
        owned_nodes = sum(node_counts.values())
        relationship_counts.update(CONTAINS=owned_nodes, ACTIVE_REVISION=1)
        node_counts.update(Dataset=1, DatasetRevision=1)
        return {
            "datasetId": self.dataset_id, "revisionId": self.revision_id, "serviceDate": self.service_date,
            "nodes": sum(node_counts.values()), "relationships": sum(relationship_counts.values()),
            "nodesByLabel": node_counts, "relationshipsByType": relationship_counts,
        }


def read_validated_bundle(directory: Path) -> tuple[dict, dict, dict, dict]:
    report = json.loads((directory / "validation-report.json").read_bytes())
    names = ("topology.json", "accessibility-observations.json", "provenance.json")
    if set(report["artifactSha256"]) != set(names):
        raise ValueError("The Phase 1 manifest must identify exactly the three dataset artifacts.")
    artifacts = []
    for name in names:
        content = (directory / name).read_bytes()
        if hashlib.sha256(content).hexdigest() != report["artifactSha256"][name]:
            raise ValueError(f"Phase 1 checksum mismatch for {name}.")
        artifacts.append(json.loads(content))
    topology, observations, provenance = artifacts
    for artifact in artifacts:
        if artifact["schemaVersion"] != 1 or artifact["datasetId"] != topology["datasetId"]:
            raise ValueError("Unsupported Phase 1 schema version or mixed datasets.")
        for field in ("revisionId", "serviceDate", "sourceSha256"):
            if artifact[field] != report[field]:
                raise ValueError(f"Phase 1 artifacts disagree on {field}.")
    payload = [{key: value for key, value in artifact.items() if key != "revisionId"} for artifact in artifacts]
    revision = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    if revision != report["revisionId"]:
        raise ValueError("The revision ID does not match the Phase 1 content.")
    if any(topology[key] for key in ("platformFaces", "boardingPoints", "boardingInterfaces")) or observations["operationalObservations"]:
        raise ValueError("Review the import mapping before importing physical or operational entities.")
    return topology, observations, provenance, report


def entity_properties(record: dict) -> dict:
    props = {name: value for name, value in record.items() if value is not None}
    if "location" in props:
        location = props["location"]
        props["location"] = WGS84Point((location["longitude"], location["latitude"]))
    if "value" in props:
        props["valueJson"] = canonical_json(props.pop("value"))
    return props


def build_plan(directory: Path = DEFAULT_INPUT) -> ImportPlan:
    topology, observations, provenance, report = read_validated_bundle(directory)
    dataset = topology["datasetId"]
    revision = topology["revisionId"]
    groups = {label: topology[key] for key, label in TOPOLOGY_LABELS.items()}
    rail_ids = {row["id"] for row in topology["railSegments"]}
    groups.update(
        LocationObservation=observations["locations"], PathwayObservation=observations["pathways"],
        EquipmentInventoryObservation=observations["historicalEquipmentInventory"]["records"],
        DataSource=provenance["sources"], DocumentedFinding=[],
        Evidence=[row for row in provenance["evidence"] if row["targetId"] not in rail_ids],
    )
    for finding in observations["documentedFindings"]:
        target_ids = [] if finding["target"] == "network" else finding["target"].split(" + ")
        evidence_id = f"ev:{finding['id']}"
        groups["DocumentedFinding"].append({**finding, "aboutSiteIds": target_ids, "evidenceIds": [evidence_id]})
        groups["Evidence"].append({
            "id": evidence_id, "targetId": finding["id"], "field": finding["field"],
            "sourceId": finding["sourceId"], "locator": finding["locator"], "status": finding["evidenceStatus"],
        })

    nodes = {}
    labels_by_id = {}
    for label, records in groups.items():
        nodes[label] = []
        for record in records:
            identifier = record["id"]
            if identifier in labels_by_id:
                raise ValueError(f"Duplicate import entity ID {identifier}.")
            labels_by_id[identifier] = label
            props = entity_properties(record)
            props.update(datasetId=dataset, revisionId=revision)
            nodes[label].append({"key": stable_key(dataset, revision, identifier), "properties": props})

    pairs = defaultdict(set)
    evidence_by_target = defaultdict(set)
    for label, records in groups.items():
        for record in records:
            identifier = record["id"]
            for field, kind, direction in LINKS.get(label, ()):
                targets = record[field]
                if targets is None and field == "nextCallId":
                    continue
                if isinstance(targets, str):
                    targets = [targets]
                for target in targets:
                    if target not in labels_by_id:
                        raise ValueError(f"Missing relationship endpoint {target} for {identifier}.")
                    origin, destination = (identifier, target) if direction == "out" else (target, identifier)
                    pair = (stable_key(dataset, revision, origin), stable_key(dataset, revision, destination))
                    if pair in pairs[kind]:
                        raise ValueError(f"Duplicate {kind} relationship for {identifier}.")
                    pairs[kind].add(pair)
            if label == "Evidence":
                if labels_by_id[record["sourceId"]] != "DataSource" or not record["locator"].strip():
                    raise ValueError(f"Invalid source or locator for {identifier}.")
                evidence_by_target[record["targetId"]].add(identifier)

    for label, records in groups.items():
        if label in {"DataSource", "Evidence"}:
            continue
        for record in records:
            reference_ids = set(record["evidenceIds"])
            if not reference_ids or reference_ids != evidence_by_target[record["id"]]:
                raise ValueError(f"Incomplete evidence for {record['id']}.")

    relationships = {kind: [{"fromKey": start, "toKey": end} for start, end in sorted(edges)] for kind, edges in pairs.items()}
    plan = ImportPlan(dataset, revision, topology["serviceDate"], topology["sourceSha256"], report["artifactSha256"], nodes, relationships)
    limits = report["auraDbFreeEstimate"]["conservativeAuraFreeLimits"]
    if any(2 * plan.summary()[key] > limits[key] for key in ("nodes", "relationships")):
        raise ValueError("Two projected revisions exceed the conservative AuraDB Free limits.")
    return plan
