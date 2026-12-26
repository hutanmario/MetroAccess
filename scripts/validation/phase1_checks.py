"""Validate Phase 1 data and exercise network-only itineraries before any database import."""

from collections import Counter, defaultdict, deque
from heapq import heappop, heappush
from itertools import product
from math import isfinite

from audit_gtfs import indexed, links, station_name


TOPOLOGY_COLLECTIONS = (
    "lines", "complexes", "sites", "stationStops", "platformReferences", "servicePatterns", "serviceCalls",
    "railSegments", "transferOptions", "transferObservations", "platformFaces", "boardingPoints", "boardingInterfaces",
)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def locate(index, key, owner):
    require(key in index, f"Invalid reference {key} on {owner}")
    return index[key]


def validate_boarding_model(topology):
    sites = indexed(topology["sites"], "id")
    stops = indexed(topology["stationStops"], "id")
    references = indexed(topology["platformReferences"], "id")
    calls = indexed(topology["serviceCalls"], "id")
    faces = indexed(topology["platformFaces"], "id")
    points = indexed(topology["boardingPoints"], "id")
    interfaces = indexed(topology["boardingInterfaces"], "id")
    for face in faces.values():
        locate(sites, face["siteId"], face["id"])
    for reference in references.values():
        if reference.get("physicalPlatformFaceId") is not None:
            face = locate(faces, reference["physicalPlatformFaceId"], reference["id"])
            require(face["siteId"] == reference["siteId"], f"PlatformReference {reference['id']} physical face contradicts its site")
    for point in points.values():
        face = locate(faces, point["platformFaceId"], point["id"])
        require(face["siteId"] == point["siteId"], f"BoardingPoint {point['id']} has a different site than its face")
    for call in calls.values():
        stop = locate(stops, call["stopId"], call["id"])
        reference = locate(references, call["platformReferenceId"], call["id"])
        require(reference["siteId"] in stop["siteIds"], f"ServiceCall {call['id']} reference outside its logical stop")
        if call["platformFaceId"] is not None:
            face = locate(faces, call["platformFaceId"], call["id"])
            require(face["siteId"] == reference["siteId"], f"ServiceCall {call['id']} physical face contradicts its reference site")
            mapped_face = reference.get("physicalPlatformFaceId")
            require(mapped_face in (None, face["id"]), f"ServiceCall {call['id']} conflicts with the mapped PlatformReference")

    seen = set()
    for interface in interfaces.values():
        call = locate(calls, interface["serviceCallId"], interface["id"])
        point = locate(points, interface["boardingPointId"], interface["id"])
        require(call["platformFaceId"] == point["platformFaceId"], f"BoardingInterface {interface['id']} crosses platform faces")
        kind = interface["kind"]
        require(kind in {"BOARD", "ALIGHT"}, f"Invalid boarding action {kind}")
        permitted = "pickupAllowed" if kind == "BOARD" else "dropoffAllowed"
        require(call[permitted], f"BoardingInterface {interface['id']} conflicts with the published stop policy")
        key = (call["id"], point["id"], kind, interface.get("vehicleCategory"))
        require(key not in seen, f"Duplicate boarding interface for {key}")
        seen.add(key)


def validate_provenance(topology, accessibility, provenance):
    sources = indexed(provenance["sources"], "id")
    evidence = indexed(provenance["evidence"], "id")
    needed_keys = {"publisher", "url", "version", "publishedAt", "retrievedAt", "redistribution", "attribution", "transformation"}
    for source in sources.values():
        require(needed_keys <= source.keys(), f"Incomplete source {source['id']}")
        require(source["url"].startswith("https://"), f"Invalid source URL for {source['id']}")
    records = [record for key in TOPOLOGY_COLLECTIONS for record in topology[key]]
    records.extend([*accessibility["locations"], *accessibility["pathways"], *accessibility["historicalEquipmentInventory"]["records"]])
    entities = indexed(records, "id")
    attached = set()
    for item in entities.values():
        require(item["evidenceIds"], f"Missing evidence for {item['id']}")
        for evidence_id in item["evidenceIds"]:
            fact = locate(evidence, evidence_id, item["id"])
            require(fact["targetId"] == item["id"] and fact["locator"].strip(), f"Invalid evidence {evidence_id}")
            locate(sources, fact["sourceId"], evidence_id)
            attached.add(evidence_id)
    require(attached == evidence.keys(), "Evidence includes unattached records")
    for finding in indexed(accessibility["documentedFindings"], "id").values():
        locate(sources, finding["sourceId"], finding["id"])
        require(finding["locator"].strip() and finding["scope"].strip(), f"Incomplete documented finding {finding['id']}")


def validate_network(topology, reference):
    lines = indexed(topology["lines"], "id")
    complexes = indexed(topology["complexes"], "id")
    sites = indexed(topology["sites"], "id")
    stops = indexed(topology["stationStops"], "id")
    calls = indexed(topology["serviceCalls"], "id")
    patterns = indexed(topology["servicePatterns"], "id")
    source_platforms = indexed(topology["platformReferences"], "sourceStopId")
    for site in sites.values():
        complex_record = locate(complexes, site["complexId"], site["id"])
        require(site["tpbiParentId"] in complex_record["tpbiParentIds"], f"TPBI parent mismatch for {site['id']}")
    for stop in stops.values():
        locate(lines, stop["lineId"], stop["id"])
        require(stop["siteIds"] and len(set(stop["siteIds"])) == len(stop["siteIds"]), f"Invalid site list on {stop['id']}")
        for site_id in stop["siteIds"]:
            site = locate(sites, site_id, stop["id"])
            require(site["complexId"] == stop["complexId"], f"Cross-complex stop {stop['id']}")
    for platform in source_platforms.values():
        site = locate(sites, platform["siteId"], platform["id"])
        require(platform["sourceStopId"] in site["tpbiCallRefs"], f"Registry contradicts reference {platform['id']}")

    routes = defaultdict(set)
    owned_calls = []
    segment_calls = defaultdict(set)
    for pattern in patterns.values():
        line_id = pattern["lineId"]
        line = locate(lines, line_id, pattern["id"])
        chain = [locate(calls, call_id, pattern["id"]) for call_id in pattern["callIds"]]
        require(len(chain) >= 2 and pattern["scheduledTripCount"] > 0, f"Empty service pattern {pattern['id']}")
        path = []
        owned_calls.extend(pattern["callIds"])
        for index, call in enumerate(chain):
            stop = locate(stops, call["stopId"], call["id"])
            require(call["patternId"] == pattern["id"] and call["sequence"] == index, f"Incorrect call ownership or sequence {call['id']}")
            require(stop["lineId"] == line_id, f"Incorrect service line on {call['id']}")
            following = chain[index + 1] if index + 1 < len(chain) else None
            require(call["nextCallId"] == (following["id"] if following else None), f"Invalid NEXT_CALL on {call['id']}")
            if following:
                segment_calls[(line_id, stop["id"], following["stopId"])].add(call["id"])
            path.append(station_name(stop["name"]))
        routes[line["code"]].add(tuple(path))
    require(Counter(owned_calls) == Counter(calls.keys()), "Each ServiceCall requires exactly one owning pattern")
    require(set(routes) == set(reference["expectedPatterns"]), "The set of published lines differs from the Metrorex reference")

    segments_by_line = Counter()
    for code, paths in reference["expectedPatterns"].items():
        expected = set()
        for path in paths:
            forward = tuple(station_name(name) for name in path)
            expected.update((forward, forward[::-1]))
        require(expected <= routes[code], f"Missing verified main patterns for {code}")
        require(links(expected) == links(routes[code]), f"Directed links differ from the reference for {code}")
        segments_by_line[code] = len(links(expected))

    materialized_segments = {}
    for row in topology["railSegments"]:
        key = (row["lineId"], row["fromStopId"], row["toStopId"])
        require(key not in materialized_segments, f"Duplicate rail segment {key}")
        require(len(row["fromCallIds"]) == len(set(row["fromCallIds"])), f"Duplicate call in segment {key}")
        materialized_segments[key] = set(row["fromCallIds"])
    require(materialized_segments == segment_calls, "Rail projection differs from the actual call chains")

    for option in topology["transferOptions"]:
        origin = locate(stops, option["fromStopId"], option["id"])
        destination = locate(stops, option["toStopId"], option["id"])
        require(origin["complexId"] == destination["complexId"], f"Transfer option crosses complexes {option['id']}")
        require(option["fromSiteId"] in origin["siteIds"] and option["toSiteId"] in destination["siteIds"],
                f"Invalid operational site pair on {option['id']}")
        require(option["fareReentry"] == (option["kind"] == "FARE_REENTRY"), f"Inconsistent fare control on {option['id']}")
        require(option["structuralStatus"] == option["operationalStatus"] == "UNKNOWN", f"Unverified physical transfer {option['id']}")
    platform_ids = {row["id"] for row in source_platforms.values()}
    for observation in topology["transferObservations"]:
        require({observation["fromPlatformReferenceId"], observation["toPlatformReferenceId"]} <= platform_ids,
                f"Unknown transfer reference on {observation['id']}")
        require(observation["transferType"] in range(6), f"Invalid GTFS transfer type on {observation['id']}")

    return dict(segments_by_line)


def validate_accessibility(topology, accessibility):
    locations = indexed([*topology["platformReferences"], *accessibility["locations"]], "id")
    sites = indexed(topology["sites"], "id")
    for location in locations.values():
        point = location["location"]
        require(isfinite(point["latitude"]) and -90 <= point["latitude"] <= 90, f"Invalid latitude on {location['id']}")
        require(isfinite(point["longitude"]) and -180 <= point["longitude"] <= 180, f"Invalid longitude on {location['id']}")
        if "candidateSiteIds" in location:
            require(location["candidateSiteIds"] and set(location["candidateSiteIds"]) <= sites.keys(), f"Invalid site candidates for {location['id']}")
    directions = defaultdict(dict)
    for row in accessibility["pathways"]:
        origin, destination = row["fromLocationId"], row["toLocationId"]
        require(origin in locations and destination in locations and origin != destination, f"Invalid endpoints on {row['id']}")
        require(row["reversed"] not in directions[row["sourcePathwayId"]], f"Duplicate direction on {row['id']}")
        directions[row["sourcePathwayId"]][row["reversed"]] = (origin, destination, row["mode"])
        require(row["physicalEquipmentId"] is None, f"Reported pathway {row['id']} cannot identify a physical asset")
    for source_id, by_direction in directions.items():
        require(False in by_direction, f"Missing source direction on {source_id}")
        if True in by_direction:
            origin, destination, mode = by_direction[False]
            require(by_direction[True] == (destination, origin, mode), f"Invalid inverse on {source_id}")
    for item in [*accessibility["locations"], *accessibility["pathways"]]:
        require(item["structuralStatus"] == item["operationalStatus"] == "UNKNOWN", f"Unverified current state on {item['id']}")
    require(not accessibility["operationalObservations"], "Review the release status and coverage when live observations are added")


def validate_historical_inventory(topology, accessibility):
    inventory = accessibility["historicalEquipmentInventory"]
    sites = indexed(topology["sites"], "id")
    rows_by_site = indexed(inventory["records"], "siteId")
    totals = inventory["printedTotals"]
    sums = dict.fromkeys(totals, 0)
    for row in rows_by_site.values():
        locate(sites, row["siteId"], row["id"])
        require(row["referenceYear"] == 2024 and row["operationalStatus"] == "UNKNOWN", f"Historical row promoted to current availability on {row['id']}")
        for field in sums:
            value = row[field]
            if value is not None:
                require(type(value) is int and value >= 0, f"Non-numeric inventory count on {row['id']}")
                sums[field] += value
    return {"sourceRows": len(rows_by_site), "missingSites": sorted(sites.keys() - rows_by_site.keys()),
            "publishedTotal": totals, "sumOfNumericCells": sums,
            "sumMinusPublishedTotal": {key: sums[key] - totals[key] for key in totals}}


def transfer_choices(topology, avoid_fare_reentry):
    calls = indexed(topology["serviceCalls"], "id")
    platforms = indexed(topology["platformReferences"], "id")
    forbidden = {(row["fromPlatformReferenceId"], row["toPlatformReferenceId"]) for row in topology["transferObservations"] if row["transferType"] == 3}
    by_stop_site = defaultdict(list)
    for call in calls.values():
        site_id = platforms[call["platformReferenceId"]]["siteId"]
        by_stop_site[(call["stopId"], site_id)].append(call)

    result = defaultdict(dict)
    for option in topology["transferOptions"]:
        if avoid_fare_reentry and option["fareReentry"]:
            continue
        origins = by_stop_site[(option["fromStopId"], option["fromSiteId"])]
        destinations = by_stop_site[(option["toStopId"], option["toSiteId"])]
        for origin, destination in product(origins, destinations):
            if origin["patternId"] == destination["patternId"] or not origin["dropoffAllowed"]:
                continue
            if not destination["pickupAllowed"] or not destination["nextCallId"]:
                continue
            pair = (origin["platformReferenceId"], destination["platformReferenceId"])
            if pair in forbidden and not option["fareReentry"]:
                continue
            result[origin["id"]][destination["id"]] = option
    return result


def network_itinerary(topology, start, end, avoid_fare_reentry=False):
    calls = indexed(topology["serviceCalls"], "id")
    stops = indexed(topology["stationStops"], "id")
    transfers = transfer_choices(topology, avoid_fare_reentry)
    queue = []
    best = {}
    for call in calls.values():
        if stops[call["stopId"]]["complexId"] == start and call["pickupAllowed"] and call["nextCallId"]:
            heappush(queue, (0, 0, call["id"], False))
            best[(call["id"], False)] = (0, 0)
    while queue:
        changes, segments, call_id, has_ridden = heappop(queue)
        if best[(call_id, has_ridden)] != (changes, segments):
            continue
        call = calls[call_id]
        if has_ridden and call["dropoffAllowed"] and stops[call["stopId"]]["complexId"] == end:
            return {"transferCount": changes, "segmentCount": segments, "coverage": "NETWORK_ONLY", "status": "UNVERIFIED"}
        transitions = []
        if call["nextCallId"]:
            transitions.append((changes, segments + 1, call["nextCallId"], True))
        if has_ridden:
            transitions.extend((changes + 1, segments, target, False) for target in transfers[call_id])
        for change_count, segment_count, target, ridden in transitions:
            state = (target, ridden)
            cost = (change_count, segment_count)
            if state not in best or cost < best[state]:
                best[state] = cost
                heappush(queue, (*cost, *state))
    return None


def validate_itineraries(topology):
    examples = [
        ("pipera", "tudor-arghezi", 0, 14),
        ("pantelimon", "republica", 0, 1),
        ("valea-ialomitei", "raul-doamnei", 1, 3),
        ("raul-doamnei", "valea-ialomitei", 1, 3),
        ("academia-militara", "politehnica", 1, 2),
    ]
    results = []
    for origin, destination, transfers, segments in examples:
        itinerary = network_itinerary(topology, origin, destination, avoid_fare_reentry=True)
        require(itinerary is not None and itinerary["transferCount"] == transfers and itinerary["segmentCount"] == segments,
                f"Unexpected itinerary {origin} → {destination}: {itinerary}")
        results.append({"origin": origin, "destination": destination, **itinerary})
    with_reentry = transfer_choices(topology, False)
    without_reentry = transfer_choices(topology, True)
    fare_edges = {(origin, destination) for origin, choices in with_reentry.items()
                  for destination, option in choices.items() if option["fareReentry"]}
    require(fare_edges and all(destination not in without_reentry[origin] for origin, destination in fare_edges),
            "Fare-reentry switch affects the wrong calls")
    return results, len(fare_edges)


def validate_all_complex_pairs(topology):
    calls = indexed(topology["serviceCalls"], "id")
    stops = indexed(topology["stationStops"], "id")
    complex_by_call = {call_id: stops[call["stopId"]]["complexId"] for call_id, call in calls.items()}
    starts = defaultdict(list)
    for call_id, call in calls.items():
        if call["pickupAllowed"] and call["nextCallId"]:
            starts[complex_by_call[call_id]].append((call_id, False))
    all_complexes = {row["id"] for row in topology["complexes"]}
    transfers = transfer_choices(topology, True)
    for origin in sorted(all_complexes):
        reachable = {origin}
        seen = set(starts[origin])
        queue = deque(seen)
        while queue:
            call_id, ridden = queue.popleft()
            call = calls[call_id]
            next_states = []
            if call["nextCallId"]:
                next_states.append((call["nextCallId"], True))
            if ridden:
                if call["dropoffAllowed"]:
                    reachable.add(complex_by_call[call_id])
                next_states.extend((target, False) for target in transfers.get(call_id, {}))
            for state in next_states:
                if state not in seen:
                    seen.add(state)
                    queue.append(state)
        require(reachable == all_complexes, f"No network-only connection from {origin} to {sorted(all_complexes - reachable)}")
    return len(all_complexes) * (len(all_complexes) - 1)


def capacity(topology, accessibility, provenance):
    # Rail API roll-ups are derived from NEXT_CALL. Provenance for the roll-ups stays in the artifact.
    rollups = {row["id"] for row in topology["railSegments"]}
    historical = accessibility["historicalEquipmentInventory"]["records"]
    observations = {row["id"] for row in [*accessibility["locations"], *accessibility["pathways"], *historical]}
    excluded = rollups | observations
    topology_evidence = sum(row["targetId"] not in excluded for row in provenance["evidence"])
    graph_keys = set(TOPOLOGY_COLLECTIONS) - {"railSegments"}
    topology_entities = sum(len(topology[key]) for key in graph_keys)
    source_count = len(provenance["sources"])
    owned = topology_entities + topology_evidence + source_count
    structural_relationships = (
        len(topology["sites"]) + 2 * len(topology["stationStops"]) + len(topology["servicePatterns"])
        + len(topology["platformReferences"]) + 3 * len(topology["serviceCalls"])
        + sum(call["nextCallId"] is not None for call in topology["serviceCalls"])
        + 2 * (len(topology["transferOptions"]) + len(topology["transferObservations"]))
    )
    topology_only = {"nodes": 2 + owned, "relationships": 1 + owned + 2 * topology_evidence + structural_relationships}
    added_observation_evidence = sum(row["targetId"] in observations for row in provenance["evidence"])
    assets_and_evidence = len(observations) + added_observation_evidence
    observation_relationships = (sum(len(location["candidateSiteIds"]) for location in accessibility["locations"])
                                 + 2 * len(accessibility["pathways"]) + len(historical))
    expanded = {"nodes": topology_only["nodes"] + assets_and_evidence,
                "relationships": topology_only["relationships"] + assets_and_evidence
                + 2 * added_observation_evidence + observation_relationships}
    published_limits = {"nodes": 200000, "relationships": 400000}
    conservative_limits = {"nodes": 50000, "relationships": 175000}
    two_revisions = {key: 2 * value for key, value in expanded.items()}
    require(all(two_revisions[key] < conservative_limits[key] for key in conservative_limits), "Graph estimate exceeds conservative Aura limits")
    return {"topologyOnly": topology_only, "withReportedInfrastructure": expanded, "twoExpandedRevisionsUpperEstimate": two_revisions,
            "publishedAuraDbFreeLimits": published_limits, "conservativeAuraFreeLimits": conservative_limits}


def validate(topology, accessibility, provenance, reference):
    validate_provenance(topology, accessibility, provenance)
    segment_counts = validate_network(topology, reference)
    validate_boarding_model(topology)
    validate_accessibility(topology, accessibility)
    inventory_summary = validate_historical_inventory(topology, accessibility)
    scenarios, fare_edges = validate_itineraries(topology)
    pairs = validate_all_complex_pairs(topology)
    counts = {key: len(topology[key]) for key in TOPOLOGY_COLLECTIONS}
    counts.update({"sources": len(provenance["sources"]), "evidence": len(provenance["evidence"]),
                   "entranceReferences": sum(row["kind"] == "ENTRANCE_REFERENCE" for row in accessibility["locations"]),
                   "boardingAreaReferences": sum(row["kind"] == "BOARDING_AREA_REFERENCE" for row in accessibility["locations"]),
                   "publishedPathwayRows": sum(not row["reversed"] for row in accessibility["pathways"]),
                   "directedPathwayObservations": len(accessibility["pathways"]),
                   "liveEquipmentObservations": len(accessibility["operationalObservations"])})
    return {
        "serviceDate": topology["serviceDate"], "revisionId": topology["revisionId"],
        "checksPassed": ["provenance", "identityAndTopology", "boardingCardinalities", "historicalInventoryReconciliation",
                         "pathwayDirectionsAndStatus", "networkOnlyItineraries", "fareReentryPolicy", "auraCapacityEstimate"],
        "counts": counts, "segmentsByLine": segment_counts,
        "transferOptionsByKind": dict(Counter(row["kind"] for row in topology["transferOptions"])),
        "fareReentryCallEdges": fare_edges, "sampleItineraries": scenarios,
        "reachableOrderedComplexPairsWithoutFareReentry": pairs, "historicalEquipmentInventory": inventory_summary,
        "auraDbFreeEstimate": capacity(topology, accessibility, provenance),
        "externalGaps": ["PHYSICAL_PLATFORM_MAPPING", "BOARDING_AND_ALIGHTING_MEASUREMENTS",
                         "CURRENT_INFRASTRUCTURE_AVAILABILITY", "GTFS_REDISTRIBUTION_TERMS"],
    }
