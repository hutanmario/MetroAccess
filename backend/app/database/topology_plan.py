"""Materialize the station-to-station projection without interior entities."""

import json
from collections import defaultdict
from dataclasses import dataclass
from hashlib import sha256
from itertools import product

from .compact_plan import CompactPlan, build_compact_plan
from .import_plan import DEFAULT_INPUT, canonical_json, read_validated_bundle, stable_key


SCHEMA_VERSION = 3
KEY_COMPONENT = "topology-v3"
MARKERS = DEFAULT_INPUT.parents[1] / "metadata" / "metrorex-map-markers.json"
STATUS = {"YES", "NO", "UNKNOWN"}
MAP_URL = "https://www.metrorex.ro/storage/documents/1732693185harta_metrorex.pdf"
MAP_SHA256 = "5580b6ca28856bc36ec63b0e121dba958b8349c01bf689c4ba5799be1ccd8001"


@dataclass(frozen=True)
class TopologyPlan(CompactPlan):
    @property
    def revision_key(self) -> str:
        return stable_key(self.dataset_id, KEY_COMPONENT, self.revision_id)

    def revision_properties(self) -> dict:
        return {**super().revision_properties(), "schemaVersion": SCHEMA_VERSION}


def build_topology_plan() -> TopologyPlan:
    old = build_compact_plan()
    topology, _, _, _ = read_validated_bundle(DEFAULT_INPUT)
    marker_bytes = MARKERS.read_bytes()
    markers = json.loads(marker_bytes)
    if (markers["url"], markers["sha256"], markers["page"]) != (MAP_URL, MAP_SHA256, 1):
        raise ValueError("Unexpected accessibility map source.")
    records = markers["stations"]
    if set(records) != {row["id"] for row in topology["complexes"]}:
        raise ValueError("The map transcription must cover every station exactly once.")
    for row in records.values():
        if (row["accessibilityStatus"] not in STATUS
                or (row["accessibilityStatus"] == "YES") != bool(row["symbolBox"])):
            raise ValueError("Inconsistent map transcription.")
    revision = sha256(f"{old.revision_id}:{sha256(marker_bytes).hexdigest()}:{KEY_COMPONENT}".encode()).hexdigest()
    prefix = stable_key(old.dataset_id, KEY_COMPONENT, revision)
    old_prefix = old.revision_key + "|"
    point_sites = {row["id"]: row["siteId"] for row in topology["platformReferences"]}
    call_sites = {row["id"]: point_sites[row["platformReferenceId"]] for row in topology["serviceCalls"]}
    nodes = {}
    for label, rows in old.nodes.items():
        if label == "Point":
            continue
        nodes[label] = []
        for row in rows:
            props = dict(row["properties"])
            identifier = props["id"]
            if label == "Station":
                props["accessibilityStatus"] = records[identifier]["accessibilityStatus"]
            if label == "Site":
                props = {key: props[key] for key in ("id", "name", "location") if key in props}
            if label == "Call":
                props["siteId"] = call_sites[identifier]
            nodes[label].append({"key": f"{prefix}|{identifier}", "properties": props})

    allowed = {"HAS_SITE", "HAS_STOP", "ON_LINE", "HAS_CALL", "AT_STOP", "NEXT_CALL", "TRANSFER_TO"}
    edges = {}
    for kind, rows in old.relationships.items():
        if kind not in allowed:
            continue
        edges[kind] = []
        for row in rows:
            item = {key: f"{prefix}|{row[key].removeprefix(old_prefix)}" for key in ("fromKey", "toKey")}
            if kind == "TRANSFER_TO":
                props = {key: value for key, value in row["properties"].items()
                         if key not in {"structuralStatus", "operationalStatus", "key"}}
                item["properties"] = {**props, "key": f"{prefix}|{props['id']}"}
            edges[kind].append(item)

    calls_at_point = defaultdict(list)
    for call in topology["serviceCalls"]:
        calls_at_point[call["platformReferenceId"]].append(call["id"])
    rules = defaultdict(set)
    retained_rules = set()
    for rule in topology["transferObservations"]:
        if rule["transferType"] == 0:
            continue  # Recommended transfer, no hard filter in v2.
        if rule["transferType"] != 3:
            raise ValueError("An unhandled GTFS transfer type requires review before migration.")
        retained_rules.add(rule["id"])
        for origin, target in product(calls_at_point[rule["fromPlatformReferenceId"]],
                                      calls_at_point[rule["toPlatformReferenceId"]]):
            rules[origin, target].add(rule["id"])
    if set().union(*rules.values()) != retained_rules:
        raise ValueError("A hard restriction could not be represented with service calls.")
    edges["BLOCKS_TRANSFER"] = [
        {"fromKey": f"{prefix}|{origin}", "toKey": f"{prefix}|{target}", "properties": {"ruleIds": sorted(ids)}}
        for (origin, target), ids in sorted(rules.items())
    ]

    retained = {item["properties"]["id"] for rows in nodes.values() for item in rows}
    retained.update(item["properties"]["id"] for item in edges["TRANSFER_TO"])
    registry = json.loads(old.registry)
    claims = {key: claim for key, claim in registry["claims"].items()
              if claim["targetId"] in retained | retained_rules}
    for identifier, row in records.items():
        claim_id = "marker:" + identifier
        locator = f"p. 1, {identifier}"
        if row["symbolBox"]:
            locator += f" · PDF {row['symbolBox']}"
        claims[claim_id] = {"id": claim_id, "targetId": identifier, "field": "accessibilityStatus",
                            "sourceId": "metrorex-map", "status": "VERIFIED_REAL", "locator": locator,
                            "value": row["accessibilityStatus"]}
    used_sources = {row["sourceId"] for row in claims.values()}
    registry = {"datasetId": old.dataset_id, "revisionId": revision, "schemaVersion": 1,
                "sources": {key: value for key, value in registry["sources"].items() if key in used_sources},
                "claims": claims}
    return TopologyPlan(old.dataset_id, revision, old.service_date, old.source_hash,
                        {**old.artifact_hashes, MARKERS.name: sha256(marker_bytes).hexdigest()},
                        nodes, edges, (canonical_json(registry) + "\n").encode(), old.quotas)
