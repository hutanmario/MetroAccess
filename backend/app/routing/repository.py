"""Read a consistent published Neo4j revision and build directed routing graphs."""

from collections import defaultdict
from itertools import product

from neo4j import Driver, ManagedTransaction, unit_of_work

from .compact_read import read_compact
from .graph import Edge, Network, Projection, RoutingError
from .models import EvidenceDetail, RouteRequest, RouteSearchResult
from .neo4j_search import calculate_route
from ..database.topology_plan import STATUS


REAL_DATASET = "metroaccess-real"
ROUTING_LABELS = ["StationComplex", "StationSite", "StationStop", "ServiceCall", "ServicePattern", "Line",
                  "PlatformReference", "TransferOption", "TransferObservation"]
READ_REVISION = """
MATCH (:Dataset {id: $dataset})-[:ACTIVE_REVISION]->(r:DatasetRevision {state: 'PUBLISHED'})
"""
READ_STAGING = """
MATCH (r:DatasetRevision {key: $key, datasetId: $dataset, state: 'STAGING'})
WHERE r.schemaVersion IN [2, 3]
"""
REVISION_FIELDS = """
RETURN r.key AS key, r.datasetId AS dataset, r.revisionId AS revision, r.serviceDate AS serviceDate,
       coalesce(r.schemaVersion, 1) AS schemaVersion, r.provenanceHash AS provenanceHash,
       r.projectionHash AS projectionHash, r.auditedProjectionHash AS auditedHash
"""
READ_ENTITIES = """
MATCH (:DatasetRevision {key: $key})-[:CONTAINS]->(n:Entity)
WHERE any(label IN labels(n) WHERE label IN $labels)
OPTIONAL MATCH (n)-[:HAS_EVIDENCE]->(e:Evidence)-[:FROM_SOURCE]->(s:DataSource)
RETURN labels(n) AS labels, properties(n) AS properties,
       collect(CASE WHEN e IS NULL THEN null ELSE {id: e.id, field: e.field, status: e.status,
          sourceId: s.id, sourceUrl: s.url, locator: e.locator, value: e.value,
          validFrom: toString(e.validFrom), validUntil: toString(e.validUntil)} END) AS evidence
"""
READ_RELATIONSHIPS = """
MATCH (revision:DatasetRevision {key: $key})-[:CONTAINS]->(a:Entity)
MATCH (a)-[rel:PART_OF_COMPLEX|SERVES_LINE|HAS_CALL|CALLS_AT|NEXT_CALL|REPORTED_PLATFORM|LOCATED_AT
  |HAS_TRANSFER|TO_STOP|FROM_PLATFORM_REFERENCE|TO_PLATFORM_REFERENCE]->(b:Entity)<-[:CONTAINS]-(revision)
RETURN a.id AS origin, type(rel) AS kind, b.id AS destination
"""


def select_revision(tx: ManagedTransaction, staging_key: str | None = None) -> dict:
    selection = READ_STAGING if staging_key else READ_REVISION
    revision = tx.run(selection + REVISION_FIELDS, dataset=REAL_DATASET, key=staging_key).data()
    if len(revision) != 1:
        raise RoutingError(503, "ROUTING_DATA_UNAVAILABLE", "Revizia publicată nu este disponibilă.")
    return revision[0]


def read_active(tx: ManagedTransaction, staging_key: str | None = None) -> tuple[dict, list[dict], list[dict]]:
    item = select_revision(tx, staging_key)
    if item["schemaVersion"] != 1:
        return item, *read_compact(tx, item)
    entities = tx.run(READ_ENTITIES, key=item["key"], labels=ROUTING_LABELS).data()
    links = tx.run(READ_RELATIONSHIPS, key=item["key"]).data()
    return item, entities, links


class Neo4jNetworkRepository:
    def __init__(self, driver: Driver, database: str | None, *, staging_key: str | None = None):
        self.driver, self.database = driver, database
        self.staging_key = staging_key

    def load(self) -> Network:
        with self.driver.session(database=self.database) as session:
            return self.load_from_session(session, self.staging_key)

    def calculate(self, request: RouteRequest) -> RouteSearchResult:
        with self.driver.session(database=self.database) as session:
            return session.execute_read(self._calculate, request)

    @unit_of_work(timeout=30)
    def _calculate(self, tx: ManagedTransaction, request: RouteRequest) -> RouteSearchResult:
        return calculate_route(tx, select_revision(tx, self.staging_key), request)

    @staticmethod
    def load_from_session(session, staging_key: str | None = None) -> Network:
        return build_projection(*session.execute_read(read_active, staging_key))


def build_projection(revision: dict, entities: list[dict], links: list[dict]) -> Network:
    labels, props, refs, evidence = {}, {}, {}, {}
    for row in entities:
        node_id = row["properties"]["id"]
        labels[node_id] = set(row["labels"])
        props[node_id] = row["properties"]
        records = [EvidenceDetail.model_validate(item) for item in row["evidence"]]
        evidence.update((item.id, item) for item in records)
        refs[node_id] = tuple(sorted(item.id for item in records))

    outgoing, incoming = defaultdict(list), defaultdict(list)
    for link in links:
        origin, destination, kind = link["origin"], link["destination"], link["kind"]
        outgoing[origin, kind].append(destination)
        incoming[destination, kind].append(origin)

    def only(table: dict, identifier: str, kind: str) -> str:
        values = table.get((identifier, kind), ())
        if len(values) != 1 or values[0] not in props:
            raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Graful publicat conține o referință ambiguă sau absentă.")
        return values[0]

    def optional(table: dict, identifier: str, kind: str) -> str | None:
        return only(table, identifier, kind) if table.get((identifier, kind)) else None

    def ids(label: str) -> list[str]:
        return sorted(key for key, item in labels.items() if label in item)

    topology = Projection()
    calls, platforms = {}, {}
    by_stop_site = defaultdict(list)
    sites_by_complex = defaultdict(list)
    site_complex = {}
    for site in ids("StationSite"):
        complex_id = only(outgoing, site, "PART_OF_COMPLEX")
        sites_by_complex[complex_id].append(site)
        site_complex[site] = complex_id
    for call in ids("ServiceCall"):
        stop = only(outgoing, call, "CALLS_AT")
        pattern = only(incoming, call, "HAS_CALL")
        complex_id = only(outgoing, stop, "PART_OF_COMPLEX")
        platform = optional(outgoing, call, "REPORTED_PLATFORM")
        site = props[call].get("siteId")
        if revision.get("schemaVersion") == 3:
            if site_complex.get(site) != complex_id or site not in props[stop]["siteIds"]:
                raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Amplasamentul apelului diferă de oprirea publicată.")
        else:
            site = (only(outgoing, platform, "LOCATED_AT") if platform else
                    sites_by_complex[complex_id][0] if len(sites_by_complex[complex_id]) == 1 else None)
        line = only(outgoing, pattern, "SERVES_LINE")
        calls[call] = (stop, pattern, platform, site, complex_id, line)
        platforms[call] = platform
        by_stop_site[stop, site].append(call)
        if props[call].get("pickupAllowed") and outgoing[call, "NEXT_CALL"]:
            topology.starts[complex_id].add(f"depart:{call}")
            if site is not None:
                topology.starts[site].add(f"depart:{call}")
        if props[call].get("dropoffAllowed"):
            topology.ends[complex_id].add(f"arrive:{call}")

    for call, (stop, pattern, _, site, _, line) in calls.items():
        if not outgoing[call, "NEXT_CALL"]:
            continue
        successor = only(outgoing, call, "NEXT_CALL")
        next_stop, next_pattern, _, next_site, _, _ = calls[successor]
        if next_pattern != pattern:
            raise RoutingError(503, "INVALID_ROUTING_GRAPH", "O relație NEXT_CALL schimbă tiparul trenului.")
        headsigns = props[pattern].get("headsigns", [])
        direction = headsigns[0] if len(headsigns) == 1 else None
        if not direction:
            terminal = max(outgoing[pattern, "HAS_CALL"], key=lambda item: props[item].get("sequence", 0))
            direction = props[calls[terminal][0]].get("name")
        for state in ("depart", "arrive"):
            edge = Edge(f"ride:{call}", f"{state}:{call}", f"arrive:{successor}", "RIDE", stop, next_stop, line,
                        evidence_refs=tuple(sorted(set(refs[call] + refs[successor]))),
                        pattern_id=pattern, from_call=call, to_call=successor,
                        from_site=site, to_site=next_site, direction=direction)
            topology.add(edge)

    forbidden_calls = {(origin, target) for origin in calls for target in outgoing[origin, "BLOCKS_TRANSFER"]}
    if any(target not in calls for _, target in forbidden_calls):
        raise RoutingError(503, "INVALID_ROUTING_GRAPH", "O regulă de transfer are un apel necunoscut.")
    forbidden = set()
    for item in ids("TransferObservation"):
        if props[item].get("transferType") == 3:
            forbidden.add((only(outgoing, item, "FROM_PLATFORM_REFERENCE"), only(outgoing, item, "TO_PLATFORM_REFERENCE")))
    for transfer in ids("TransferOption"):
        origin = only(incoming, transfer, "HAS_TRANSFER")
        destination = only(outgoing, transfer, "TO_STOP")
        record = props[transfer]
        from_site, to_site = record["fromSiteId"], record["toSiteId"]
        fare = record.get("fareReentry", False)
        for first, second in product(by_stop_site[origin, from_site], by_stop_site[destination, to_site]):
            if (calls[first][1] == calls[second][1] or not props[first].get("dropoffAllowed")
                    or not props[second].get("pickupAllowed") or not outgoing[second, "NEXT_CALL"]):
                continue
            if not fare and ((first, second) in forbidden_calls or (platforms[first], platforms[second]) in forbidden):
                continue
            topology.add(Edge(transfer, f"arrive:{first}", f"depart:{second}", "TRANSFER", origin, destination,
                              calls[second][5], evidence_refs=refs[transfer], from_site=from_site, to_site=to_site,
                              fare_reentry=fare, transfer=True,
                              pattern_id=calls[second][1],
                              from_call=first, to_call=second))

    for complex_id in ids("StationComplex"):
        # Each service call eligible for alighting has an explicit terminal edge.
        endpoints = topology.ends[complex_id]
        topology.ends[complex_id] = {f"end:{complex_id}"} if endpoints else set()
        for state in sorted(endpoints):
            call = state.removeprefix("arrive:")
            stop, pattern, _, site, _, line = calls[call]
            topology.add(Edge(f"alight:{call}", state, f"end:{complex_id}", "ALIGHT", stop, stop, line,
                              evidence_refs=refs[call],
                              pattern_id=pattern, from_call=call))
            if site is not None:
                topology.ends[site].add(f"end:{site}")
                topology.add(Edge(f"alight-site:{call}", state, f"end:{site}", "ALIGHT", stop, stop, line,
                                  evidence_refs=refs[call],
                                  pattern_id=pattern, from_call=call, from_site=site, to_site=site))

    complexes = frozenset(ids("StationComplex"))
    accessibility = {station: props[station]["accessibilityStatus"] for station in complexes
                     if "accessibilityStatus" in props[station]}
    if revision.get("schemaVersion") == 3 and (accessibility.keys() != complexes or
                                               not set(accessibility.values()) <= STATUS):
        raise RoutingError(503, "INVALID_ROUTING_GRAPH", "Marcajele de accesibilitate nu acoperă toate stațiile.")
    return Network(REAL_DATASET, revision["revision"], revision["serviceDate"], complexes,
                   topology.ordered(), evidence, site_complex, accessibility)
