"""Resolve public endpoints and describe itineraries supported by the topology."""

import hashlib
import json
from collections.abc import Callable
from datetime import datetime, timezone

from pytz import timezone as named_timezone

from .graph import Network, RoutingError, diagnostic
from .models import Endpoint, Route, RouteMetrics, RouteRequest, RouteSearchResult, RouteStep
from .search import Label, Order, SearchResult, SelectedPath, find_paths


BUCHAREST = named_timezone("Europe/Bucharest")


def resolve(endpoint: Endpoint, network: Network) -> str:
    if endpoint.kind == "COMPLEX" and endpoint.id in network.complexes:
        return endpoint.id
    if endpoint.kind == "SITE" and endpoint.id in network.site_complex:
        return network.site_complex[endpoint.id]
    raise RoutingError(404, "UNKNOWN_ENDPOINT", "Stația sau amplasamentul nu există în revizia publicată.")


def describe_path(network: Network, label: Label | SelectedPath, objective: Order,
                  source: str, destination: str, warnings: list) -> Route:
    steps = label.steps()
    route_hash = hashlib.sha256(json.dumps([network.dataset_id, network.revision_id, [edge.identity for edge in steps]],
                                           separators=(",", ":")).encode()).hexdigest()[:24]
    return Route(
        id=f"route:{route_hash}", objectiveApplied=objective, originComplexId=source, destinationComplexId=destination,
        steps=[RouteStep(kind=edge.kind, fromId=edge.from_id, toId=edge.to_id, lineId=edge.line_id,
                         traversalId=edge.id, servicePatternId=edge.pattern_id, direction=edge.direction,
                         fromCallId=edge.from_call, toCallId=edge.to_call, evidenceRefs=edge.evidence_refs,
                         fromSiteId=edge.from_site, toSiteId=edge.to_site, fareReentry=edge.fare_reentry)
               for edge in steps],
        metrics=RouteMetrics(transferCount=label.transfers, segmentCount=label.segments), warnings=warnings,
    )


def route(network: Network, request: RouteRequest, *, solve: Callable[[Order], SearchResult] | None = None) -> RouteSearchResult:
    instant = request.evaluatedAt or datetime.now(timezone.utc)
    origin, destination = resolve(request.origin, network), resolve(request.destination, network)
    warnings = []
    fallback = request.objective in {"FASTEST", "MIN_DISTANCE"}
    objective = "MIN_STOPS" if fallback else request.objective
    if network.service_date and network.service_date != instant.astimezone(BUCHAREST).date().isoformat():
        warnings.append(diagnostic("SERVICE_DATE_NOT_VERIFIED", f"Topologia publicată provine din {network.service_date}."))
    if fallback:
        warnings.append(diagnostic("METRIC_UNAVAILABLE", "Metrica cerută lipsește din topologie. Rezultatul este ordonat după segmente."))
    blocked_endpoints = []
    if request.markedStationsOnly:
        for station, label in ((origin, "Stația de plecare"), (destination, "Stația de destinație")):
            status = network.accessibility.get(station, "UNKNOWN")
            if status == "YES":
                continue
            reason = "nu are simbol pe harta Metrorex" if status == "NO" else "are marcaj necunoscut"
            marker = f"marker:{station}"
            refs = (marker,) if marker in network.evidence else ()
            blocked_endpoints.append(diagnostic("STATION_MARKER_REQUIRED", f"{label} {reason}.", station, refs))

    if blocked_endpoints:
        result = SearchResult([], blocked_endpoints)
    elif solve is not None:
        result = solve(objective)
    else:
        assert network.topology is not None
        starts = network.topology.starts.get(request.origin.id, set())
        goals = network.topology.ends.get(request.destination.id, set())
        allowed_transfer_sites = None
        if request.markedStationsOnly:
            allowed_transfer_sites = frozenset(site for site, station in network.site_complex.items()
                                               if network.accessibility.get(station) == "YES")
        result = find_paths(network.topology, starts, goals, objective, request.avoidFareReentry,
                            request.maxTransfers, request.alternatives + 1, allowed_transfer_sites=allowed_transfer_sites)
    diagnostics = list(dict.fromkeys(result.diagnostics))[:30]
    if not result.complete:
        outcome = "SEARCH_INCOMPLETE"
        diagnostics.append(diagnostic("SEARCH_LIMIT", "Limita de calcul a întrerupt căutarea."))
    elif not result.paths and request.markedStationsOnly:
        outcome = "NO_MARKED_ROUTE"
        if not blocked_endpoints:
            diagnostics.insert(0, diagnostic(outcome, "Nu există un itinerar care să respecte toate opțiunile alese, inclusiv folosirea stațiilor marcate la urcare, coborâre și schimb."))
    elif not result.paths:
        outcome = "NO_TOPOLOGICAL_PATH"
        diagnostics.append(diagnostic("NO_TOPOLOGICAL_PATH", "Graful publicat nu oferă un itinerar cu restricțiile selectate."))
    else:
        outcome = "OPTIMIZATION_UNAVAILABLE" if fallback else "ROUTE_FOUND"
        if request.markedStationsOnly:
            warnings.insert(0, diagnostic("MARKED_STATIONS_ONLY", "Urcarea, coborârea și schimburile folosesc stații marcate pe harta Metrorex. Accesul în timpul călătoriei rămâne neverificat."))
    paths = [describe_path(network, path, objective, origin, destination, warnings) for path in result.paths]
    diagnostics = [*diagnostics, *warnings] if outcome == "NO_MARKED_ROUTE" else [*warnings, *diagnostics]
    refs = {ref for item in diagnostics for ref in item.evidenceRefs}
    refs.update(ref for path in paths for step in path.steps for ref in step.evidenceRefs)
    return RouteSearchResult(outcome=outcome, datasetId=network.dataset_id, revisionId=network.revision_id,
                             evaluatedAt=instant, serviceDate=network.service_date, searchComplete=result.complete,
                             routes=paths, diagnostics=diagnostics, evidence={key: network.evidence[key] for key in sorted(refs)})
