"""Translate the compact graph into the shared routing projection input."""

import json
from collections import defaultdict
from functools import lru_cache
from hashlib import sha256
from pathlib import Path

from ..database.compact_plan import SCHEMA_VERSION, registry_path
from ..database.topology_plan import SCHEMA_VERSION as TOPOLOGY_VERSION
from .graph import RoutingError


READ_NODES = """
MATCH (:DatasetRevision {key: $key})-[:CONTAINS]->(n:Entity)
RETURN labels(n) AS labels, properties(n) AS properties
"""
READ_LINKS = """
MATCH (revision:DatasetRevision {key: $key})-[:CONTAINS]->(a:Entity)
MATCH (a)-[rel:HAS_SITE|HAS_STOP|ON_LINE|HAS_POINT|HAS_CALL|AT_STOP|USES_PLATFORM|NEXT_CALL|TRANSFER_TO|TRANSFER_RULE|BLOCKS_TRANSFER]
      ->(b:Entity)<-[:CONTAINS]-(revision)
RETURN a.id AS origin, type(rel) AS kind, b.id AS destination, properties(rel) AS properties
"""
LEGACY_NODE_LABEL = {"Station": "StationComplex", "Site": "StationSite", "Stop": "StationStop",
                     "Line": "Line", "Service": "ServicePattern", "Call": "ServiceCall"}
LEGACY_EDGE_KIND = {"ON_LINE": "SERVES_LINE", "HAS_CALL": "HAS_CALL", "AT_STOP": "CALLS_AT",
                    "USES_PLATFORM": "REPORTED_PLATFORM", "NEXT_CALL": "NEXT_CALL"}


@lru_cache(maxsize=4)
def load_claims(path: Path, expected_hash: str, dataset: str, revision: str) -> dict:
    try:
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != expected_hash:
            raise ValueError("Unexpected provenance checksum.")
        registry = json.loads(raw)
        if (registry["schemaVersion"], registry["datasetId"], registry["revisionId"]) != (1, dataset, revision):
            raise ValueError("Unexpected external provenance identity.")
        sources = registry["sources"]
        result = defaultdict(list)
        for identifier, row in registry["claims"].items():
            if row["id"] != identifier:
                raise ValueError("Claim ID does not match the registry key.")
            result[row["targetId"]].append({
                "id": identifier, "field": row["field"], "status": row["status"], "sourceId": row["sourceId"],
                "sourceUrl": sources[row["sourceId"]]["url"], "locator": row["locator"], "value": row.get("value"),
                "validFrom": row.get("validFrom"), "validUntil": row.get("validUntil"),
            })
        return dict(result)
    except (ValueError, OSError, KeyError, TypeError):
        raise RoutingError(503, "ROUTING_DATA_UNAVAILABLE", "Registrul de proveniență al reviziei nu este disponibil.") from None


def normalize(nodes: list[dict], links: list[dict], claims: dict) -> tuple[list[dict], list[dict]]:
    legacy, edges, labels = [], [], {}

    def add_node(label, properties):
        identifier = properties["id"]
        evidence = claims.get(identifier)
        if identifier in labels or not evidence:
            raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Entitate duplicată sau fără proveniență în graful compact.")
        labels[identifier] = label
        legacy.append({"labels": [label], "properties": properties, "evidence": evidence})

    def add_edge(origin, kind, destination):
        edges.append({"origin": origin, "kind": kind, "destination": destination})

    for row in nodes:
        properties = row["properties"]
        label, = set(row["labels"]) - {"Entity"}
        if label == "Point":
            kind = properties.get("kind")
            if kind not in {"ENTRANCE_REFERENCE", "BOARDING_AREA_REFERENCE", "PLATFORM_REFERENCE"}:
                raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Tip de punct necunoscut în graful compact.")
            label = "PlatformReference" if kind == "PLATFORM_REFERENCE" else "LocationObservation"
        else:
            label = LEGACY_NODE_LABEL[label]
        add_node(label, properties)
    for row in links:
        a, b, kind = row["origin"], row["destination"], row["kind"]
        if kind in {"HAS_SITE", "HAS_STOP"}:
            add_edge(b, "PART_OF_COMPLEX", a)
        elif kind == "HAS_POINT":
            add_edge(b, "LOCATED_AT" if labels[b] == "PlatformReference" else "CANDIDATE_SITE", a)
        elif kind == "TRANSFER_TO":
            props = row["properties"]
            add_node("TransferOption", props)
            add_edge(a, "HAS_TRANSFER", props["id"])
            add_edge(props["id"], "TO_STOP", b)
        elif kind == "TRANSFER_RULE":
            props = row["properties"]
            add_node("TransferObservation", props)
            add_edge(props["id"], "FROM_PLATFORM_REFERENCE", a)
            add_edge(props["id"], "TO_PLATFORM_REFERENCE", b)
        elif kind == "BLOCKS_TRANSFER":
            add_edge(a, kind, b)
        else:
            add_edge(a, LEGACY_EDGE_KIND[kind], b)
    return legacy, edges


def verified_claims(revision: dict) -> dict:
    if (revision["schemaVersion"] not in {SCHEMA_VERSION, TOPOLOGY_VERSION} or not revision["projectionHash"]
            or revision["auditedHash"] != revision["projectionHash"]):
        raise RoutingError(503, "ROUTING_DATA_UNAVAILABLE", "Revizia compactă nu a trecut auditul de import.")
    return load_claims(registry_path(revision["revision"]), revision["provenanceHash"],
                       revision["dataset"], revision["revision"])


def read_compact(tx, revision: dict) -> tuple[list[dict], list[dict]]:
    try:
        claims = verified_claims(revision)
        return normalize(tx.run(READ_NODES, key=revision["key"]).data(),
                         tx.run(READ_LINKS, key=revision["key"]).data(), claims)
    except (KeyError, ValueError, TypeError):
        raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Structură nevalidă în graful compact.") from None
