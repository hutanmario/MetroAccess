"""Run the published topology search in Neo4j and adapt its results to the API."""

from pathlib import Path

from neo4j import ManagedTransaction

from ..database.topology_plan import SCHEMA_VERSION, STATUS
from .compact_read import verified_claims
from .graph import Edge, Network, RoutingError, diagnostic
from .models import EvidenceDetail, RouteRequest, RouteSearchResult
from .search import SEARCH_LIMIT, Order, SearchResult, SelectedPath
from .service import route


SEARCH = Path(__file__).with_name("search.cypher").read_text(encoding="utf-8")
READ_ENDPOINTS = """
MATCH (revision:DatasetRevision {key: $revisionKey})
UNWIND $endpoints AS endpoint
MATCH (revision)-[:CONTAINS]->(node:Entity {id: endpoint.id})
WHERE (endpoint.kind = 'COMPLEX' AND node:Station) OR (endpoint.kind = 'SITE' AND node:Site)
OPTIONAL MATCH (revision)-[:CONTAINS]->(parent:Station)-[:HAS_SITE]->(node)
WITH endpoint, coalesce(parent, node) AS station
WHERE station:Station
RETURN endpoint.id AS id, endpoint.kind AS kind, station.id AS station,
       station.accessibilityStatus AS status
"""
BLOCKED_MESSAGES = {
    "FARE_REENTRY_REQUIRED": "Schimbarea de tren cere ieșire și revalidare.",
    "TRANSFER_LIMIT": "Limita cumulată de transferuri este depășită.",
}


def calculate_route(tx: ManagedTransaction, revision: dict, request: RouteRequest) -> RouteSearchResult:
    if revision["schemaVersion"] != SCHEMA_VERSION:
        raise RoutingError(503, "ROUTING_DATA_UNAVAILABLE", "Rutarea Cypher cere schema topologică v3.")
    claims = verified_claims(revision)
    endpoints = tx.run(READ_ENDPOINTS, revisionKey=revision["key"],
                       endpoints=[request.origin.model_dump(), request.destination.model_dump()]).data()
    if any(row["status"] not in STATUS for row in endpoints):
        raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Revizia publicată are marcaje de accesibilitate invalide.")
    network = Network(
        revision["dataset"], revision["revision"], revision["serviceDate"],
        frozenset(row["station"] for row in endpoints), None,
        {item["id"]: EvidenceDetail.model_validate(item) for group in claims.values() for item in group},
        {row["id"]: row["station"] for row in endpoints if row["kind"] == "SITE"},
        {row["station"]: row["status"] for row in endpoints},
    )

    def solve(objective: Order) -> SearchResult:
        return search(tx, revision["key"], request, objective, claims)

    return route(network, request, solve=solve)


def search(tx: ManagedTransaction, revision_key: str, request: RouteRequest,
           objective: Order, claims: dict) -> SearchResult:
    def evidence(ids: list[str]) -> tuple[str, ...]:
        try:
            return tuple(sorted({item["id"] for entity in ids for item in claims[entity]}))
        except KeyError:
            raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Un pas al traseului nu are proveniență în registru.") from None

    result = SearchResult([], [])
    excluded = []
    for _ in range(request.alternatives + 1):
        row = tx.run(
            SEARCH, revisionKey=revision_key, origin=request.origin.id, originKind=request.origin.kind,
            destination=request.destination.id, destinationKind=request.destination.kind, objective=objective,
            markedStationsOnly=request.markedStationsOnly, avoidFareReentry=request.avoidFareReentry,
            maxTransfers=request.maxTransfers, excluded=excluded, limit=SEARCH_LIMIT,
        ).single(strict=True)
        path = row["path"]
        result.complete = row["complete"]
        result.diagnostics.extend(diagnostic(item["code"], BLOCKED_MESSAGES[item["code"]], item["id"],
                                             evidence(item["claims"])) for item in row["diagnostics"])
        if path is None:
            break
        steps = []
        for item in path["steps"]:
            refs = evidence(item["claims"])
            steps.append(Edge(**{key: value for key, value in item.items() if key not in {"claims", "signature"}},
                              evidence_refs=refs))
        result.paths.append(SelectedPath(steps, path["segments"], path["transfers"]))
        excluded.append([row["signature"] for row in path["steps"]])
    return result
