"""Build and validate the local MetroAccess Phase 1 datasets from the pinned GTFS feed."""

import argparse
import hashlib
import json
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from audit_gtfs import PATHWAY_MODES, active_services, collect_calls, indexed, rows
from phase1_checks import validate


ROOT = Path(__file__).resolve().parents[2]
METADATA = ROOT / "data" / "metadata"
FEED_ID = "tpbi-gtfs-6.41.1"
TOPOLOGY = "VERIFIED_REAL"
REPORTED = "UNVERIFIED_REAL"


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def digest(value):
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def serialize(value):
    return (json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")


def file_hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_ref(table, key, source_id=FEED_ID):
    return {"sourceId": source_id, "locator": f"{table} · {key}"}


class Evidence:
    def __init__(self):
        self.records = {}

    def attach(self, item, field, status, references):
        ids = []
        for reference in references:
            record = {"targetId": item["id"], "field": field, "status": status, **reference}
            identifier = f"ev:{digest(record)}"
            self.records[identifier] = {"id": identifier, **record}
            ids.append(identifier)
        item["evidenceIds"] = sorted(set(item.get("evidenceIds", []) + ids))
        return item


def location(row):
    return {"latitude": float(row["stop_lat"]), "longitude": float(row["stop_lon"])}


def published_entities(registry, stops, routes, evidence):
    lines = sorted((
        evidence.attach({
            "id": f"line:{row['route_short_name'].lower()}", "code": row["route_short_name"],
            "name": row["route_long_name"], "displayColor": f"#{row['route_color']}",
            "sourceRouteId": row["route_id"],
        }, "publishedService", TOPOLOGY, [source_ref("routes.txt", row["route_id"])])
        for row in routes.values()
    ), key=lambda line: line["id"])
    complexes = []
    for entry in registry["complexes"]:
        parents = entry["tpbiParentIds"]
        complex_record = {
            **entry, "location": location(stops[parents[0]]) if len(parents) == 1 else None,
        }
        complexes.append(evidence.attach(complex_record, "publishedStationGroup", TOPOLOGY, [
            source_ref("stops.txt", parent) for parent in parents
        ] + [source_ref("p. 1, harta rețelei", entry["name"], "metrorex-map")]))

    sites = []
    platforms = []
    for entry in registry["sites"]:
        ref_ids = entry["tpbiCallRefs"]
        site = {**entry, "location": location(stops[ref_ids[0]]), "locationSourceStopId": ref_ids[0]}
        sites.append(evidence.attach(site, "stationSiteAndReportedLocation", TOPOLOGY, [
            source_ref("stops.txt", ref) for ref in ref_ids
        ] + [source_ref("p. 1, harta rețelei", entry["name"], "metrorex-map")]))
        for ref in ref_ids:
            row = stops[ref]
            if row["parent_station"] != entry["tpbiParentId"]:
                raise ValueError(f"Unexpected TPBI parent for {ref}")
            platforms.append(evidence.attach({
                "id": f"platform-ref:tpbi:{ref}", "sourceStopId": ref, "siteId": entry["id"],
                "name": row["stop_name"], "platformCode": row["platform_code"] or None,
                "location": location(row), "sourceLevelId": row["level_id"],
                "physicalPlatformFaceId": None,
            }, "reportedPlatformReference", TOPOLOGY, [source_ref("stops.txt", ref)]))
    return lines, complexes, sites, platforms


def service_entities(archive, registry, lines, sites, platforms, trips, all_calls, day, evidence):
    line_by_route = indexed(lines, "sourceRouteId")
    site_by_id = indexed(sites, "id")
    platform_by_ref = indexed(platforms, "sourceStopId")
    published_refs = {call["stop_id"] for calls in all_calls.values() for call in calls}
    if set(platform_by_ref) != published_refs:
        missing = sorted(published_refs - platform_by_ref.keys())
        stale = sorted(platform_by_ref.keys() - published_refs)
        raise ValueError(f"Review stable registry. Unmapped GTFS refs: {missing}. Unused refs: {stale}")

    day_services = active_services(archive, day)
    scheduled_trips = {trip_id: trip for trip_id, trip in trips.items() if trip["service_id"] in day_services}
    if not scheduled_trips:
        raise ValueError(f"No published Metrorex service in the registered archive for {day.isoformat()}")
    patterns_by_signature = defaultdict(list)
    by_stop = {}
    aliases = registry["sharedLogicalStopIds"]
    for trip_id, trip in sorted(scheduled_trips.items()):
        line = line_by_route[trip["route_id"]]
        signature = []
        for call in all_calls[trip_id]:
            platform = platform_by_ref[call["stop_id"]]
            site = site_by_id[platform["siteId"]]
            local_id = aliases.get(site["id"], site["id"].removeprefix("site:"))
            logical_id = f"stop:{line['code'].lower()}:{local_id}"
            stop = by_stop.setdefault(logical_id, {
                "id": logical_id, "lineId": line["id"], "complexId": site["complexId"],
                "name": "Nicolae Grigorescu" if site["id"] in aliases else site["name"],
                "siteIds": set(), "sourceStopIds": set(),
            })
            if stop["complexId"] != site["complexId"]:
                raise ValueError(f"Logical stop {logical_id} crosses complexes")
            stop["siteIds"].add(site["id"])
            stop["sourceStopIds"].add(platform["sourceStopId"])
            signature.append((logical_id, platform["id"], call["pickup_type"] or "0", call["drop_off_type"] or "0"))
        patterns_by_signature[(line["id"], trip["direction_id"], tuple(signature))].append(trip_id)

    patterns = []
    service_calls = []
    segments = defaultdict(list)
    for signature, trip_ids in sorted(patterns_by_signature.items()):
        line_id, direction, call_signature = signature
        pattern_id = f"pattern:{line_id.removeprefix('line:')}:{digest(signature)}"
        witness = trip_ids[0]
        witness_calls = all_calls[witness]
        call_ids = [f"call:{pattern_id.removeprefix('pattern:')}:{index}" for index in range(len(call_signature))]
        pattern = {
            "id": pattern_id, "lineId": line_id, "directionCode": direction,
            "headsigns": sorted({trips[trip]["trip_headsign"] for trip in trip_ids if trips[trip]["trip_headsign"]}),
            "callIds": call_ids, "scheduledTripCount": len(trip_ids), "witnessTripId": witness,
        }
        patterns.append(evidence.attach(pattern, "directionalServicePattern", TOPOLOGY, [source_ref("trips.txt", witness)]))
        for index, (stop_id, platform_id, pickup, dropoff) in enumerate(call_signature):
            ordinal = witness_calls[index]["stop_sequence"]
            call = {
                "id": call_ids[index], "patternId": pattern_id, "stopId": stop_id,
                "sequence": index, "platformReferenceId": platform_id, "platformFaceId": None,
                "pickupType": int(pickup), "dropoffType": int(dropoff),
                "pickupAllowed": pickup == "0", "dropoffAllowed": dropoff == "0",
                "nextCallId": call_ids[index + 1] if index + 1 < len(call_ids) else None,
            }
            service_calls.append(evidence.attach(call, "callAndPublishedPlatform", TOPOLOGY, [
                source_ref("stop_times.txt", f"trip_id={witness}, stop_sequence={ordinal}")
            ]))
            if call["nextCallId"]:
                neighbor_ordinal = witness_calls[index + 1]["stop_sequence"]
                key = (line_id, stop_id, call_signature[index + 1][0])
                segments[key].append((call["id"], witness, ordinal, neighbor_ordinal))

    stops = []
    for stop in sorted(by_stop.values(), key=lambda record: record["id"]):
        stop["siteIds"] = sorted(stop["siteIds"])
        stop["sourceStopIds"] = sorted(stop["sourceStopIds"])
        stops.append(evidence.attach(stop, "logicalStopAndMappedSites", TOPOLOGY, [
            source_ref("stops.txt", ref) for ref in stop["sourceStopIds"]
        ] + [source_ref("Programul de transport", stop["name"], "metrorex-service-contract")]))

    rails = []
    for (line_id, origin, destination), witnesses in sorted(segments.items()):
        _, trip, first, second = witnesses[0]
        rail = {"id": f"segment:{digest((line_id, origin, destination))}", "lineId": line_id,
                "fromStopId": origin, "toStopId": destination, "fromCallIds": sorted(row[0] for row in witnesses)}
        rails.append(evidence.attach(rail, "directedAdjacency", TOPOLOGY, [
            source_ref("stop_times.txt", f"trip_id={trip}, stop_sequence={first} → {second}")
        ]))
    return stops, patterns, service_calls, rails


def transfer_entities(archive, registry, stops, sites, platforms, evidence):
    stops_by_site = defaultdict(list)
    for stop in stops:
        for site_id in stop["siteIds"]:
            stops_by_site[site_id].append(stop["id"])
    platform_by_ref = indexed(platforms, "sourceStopId")
    site_by_id = indexed(sites, "id")
    observations = []
    by_site_pair = defaultdict(list)
    for number, row in enumerate(rows(archive, "transfers"), start=2):
        origin, destination = row["from_stop_id"], row["to_stop_id"]
        if origin not in platform_by_ref or destination not in platform_by_ref:
            continue
        first, second = platform_by_ref[origin], platform_by_ref[destination]
        pairs = (first["siteId"], second["siteId"])
        same_complex = site_by_id[pairs[0]]["complexId"] == site_by_id[pairs[1]]["complexId"]
        observation = {
            "id": f"transfer-ref:tpbi:{origin}:{destination}",
            "fromPlatformReferenceId": first["id"], "toPlatformReferenceId": second["id"],
            "transferType": int(row["transfer_type"] or "0"), "sameComplex": same_complex,
        }
        locator = source_ref("transfers.txt", f"rândul {number}, {origin} → {destination}")
        observations.append(evidence.attach(observation, "publishedTransferRule", TOPOLOGY, [locator]))
        by_site_pair[pairs].append(locator)

    def make_option(origin, destination, from_site, to_site, kind, fare_reentry, references):
        option = {
            "id": f"transfer:{digest((origin, destination, from_site, to_site, kind))}",
            "fromStopId": origin, "toStopId": destination, "fromSiteId": from_site, "toSiteId": to_site,
            "kind": kind, "fareReentry": fare_reentry, "structuralStatus": "UNKNOWN",
            "operationalStatus": "UNKNOWN",
        }
        status = REPORTED if kind == "SAME_STOP_REBOARDING" else TOPOLOGY
        return evidence.attach(option, "networkTransferOption", status, references)

    options = []
    for site in sites:
        site_id = site["id"]
        for origin in stops_by_site[site_id]:
            for destination in stops_by_site[site_id]:
                if origin != destination:
                    options.append(make_option(origin, destination, site_id, site_id, "SHARED_SITE", False, [
                        source_ref("p. 1, tronson comun M1 și M3", site["name"], "metrorex-map"),
                    ]))

    for interchange in registry["siteInterchanges"]:
        first, second = interchange["sites"]
        fare_reentry = interchange["fareReentry"]
        if site_by_id[first]["complexId"] != site_by_id[second]["complexId"]:
            raise ValueError(f"Interchange {first} → {second} crosses complexes")
        kind = "FARE_REENTRY" if fare_reentry else "INTERCHANGE"
        for from_site, to_site in ((first, second), (second, first)):
            references = [source_ref("p. 1, corespondențe și legendă", f"{from_site} → {to_site}", "metrorex-map")]
            for origin in stops_by_site[from_site]:
                for destination in stops_by_site[to_site]:
                    option = make_option(origin, destination, from_site, to_site, kind, fare_reentry, references)
                    if by_site_pair[from_site, to_site]:
                        evidence.attach(option, "publishedTransferRulesForSites", TOPOLOGY, by_site_pair[from_site, to_site])
                    options.append(option)

    for reboarding in registry["sameStopReboarding"]:
        stop_id = reboarding["stopId"]
        sites_for_stop = [site for site, site_stops in stops_by_site.items() if stop_id in site_stops]
        if len(sites_for_stop) != 1:
            raise ValueError(f"Ambiguous site for same-stop reboarding at {stop_id}")
        site = sites_for_stop[0]
        options.append(make_option(stop_id, stop_id, site, site, "SAME_STOP_REBOARDING", False, [
            {"sourceId": reboarding["sourceId"], "locator": reboarding["locator"]},
        ]))
    return sorted(options, key=lambda item: item["id"]), sorted(observations, key=lambda item: item["id"])


def historical_inventory(inventory, sites, evidence):
    entries = indexed(sites, "id")
    records = []
    for values in inventory["rows"]:
        row = dict(zip(inventory["columns"], values, strict=True))
        site = entries[row["siteId"]]
        page = row.pop("printedPage")
        published_name = inventory["publishedNameOverrides"].get(site["id"], site["name"])
        item = {"id": f"inventory:metrorex-2024:{site['id']}", **row, "referenceYear": 2024, "sourceStationName": published_name,
                "structuralStatus": "UNKNOWN", "operationalStatus": "UNKNOWN"}
        locator = f"p. {page} (PDF {page + 85}), rândul pentru {published_name}"
        records.append(evidence.attach(item, "equipmentInventoryCounts", TOPOLOGY, [
            source_ref("Raport de durabilitate", locator, inventory["sourceId"])
        ]))
    return {"records": records, "scope": inventory["scope"], "printedTotals": inventory["printedTotals"]}


def accessibility_entities(archive, sites, platforms, stops, evidence):
    platform_by_ref = indexed(platforms, "sourceStopId")
    sites_by_parent = defaultdict(list)
    for site in sites:
        sites_by_parent[site["tpbiParentId"]].append(site["id"])
    locations = []
    for stop in sorted(stops.values(), key=lambda row: row["stop_id"]):
        parent = stop["parent_station"]
        kind = stop["location_type"]
        if kind == "2" and parent in sites_by_parent:
            candidates = sorted(sites_by_parent[parent])
        elif kind == "4" and parent in platform_by_ref:
            candidates = [platform_by_ref[parent]["siteId"]]
        else:
            continue
        item = {
            "id": f"location-ref:tpbi:{stop['stop_id']}", "name": stop["stop_name"],
            "sourceStopId": stop["stop_id"], "sourceParentId": parent,
            "kind": "ENTRANCE_REFERENCE" if kind == "2" else "BOARDING_AREA_REFERENCE",
            "candidateSiteIds": candidates, "location": location(stop), "sourceLevelId": stop["level_id"],
            "structuralStatus": "UNKNOWN", "operationalStatus": "UNKNOWN",
        }
        locations.append(evidence.attach(item, "publishedLocationReference", REPORTED, [
            source_ref("stops.txt", stop["stop_id"])
        ]))

    location_by_ref = {item["sourceStopId"]: item for item in [*platforms, *locations]}
    pathway_rows = indexed(rows(archive, "pathways"), "pathway_id")
    pathways = []
    for source_id, row in sorted(pathway_rows.items()):
        origin, destination = row["from_stop_id"], row["to_stop_id"]
        if origin not in location_by_ref or destination not in location_by_ref:
            if origin in location_by_ref or destination in location_by_ref:
                raise ValueError(f"Unmapped metro pathway endpoint in {source_id}")
            continue
        directions = [(origin, destination, False)]
        if row["is_bidirectional"] == "1":
            directions.append((destination, origin, True))
        elif row["is_bidirectional"] != "0":
            raise ValueError(f"Invalid direction in {source_id}")
        for start, end, reverse in directions:
            pathway = {
                "id": f"pathway-ref:tpbi:{source_id}:{'reverse' if reverse else 'forward'}",
                "sourcePathwayId": source_id, "fromLocationId": location_by_ref[start]["id"],
                "toLocationId": location_by_ref[end]["id"], "mode": PATHWAY_MODES[row["pathway_mode"]],
                "reversed": reverse, "physicalEquipmentId": None,
                "structuralStatus": "UNKNOWN", "operationalStatus": "UNKNOWN",
            }
            pathways.append(evidence.attach(pathway, "reportedPathwayAndDirection", REPORTED, [
                source_ref("pathways.txt", source_id)
            ]))
    findings = read_json(METADATA / "accessibility-findings.json")
    inventory = historical_inventory(read_json(METADATA / "metrorex-equipment-inventory-2024.json"), sites, evidence)
    return {"locations": locations, "pathways": pathways, "documentedFindings": findings["documentedFindings"],
            "unknowns": findings["unknowns"], "historicalEquipmentInventory": inventory, "operationalObservations": []}


def build(archive_path, day):
    registry = read_json(METADATA / "identity-registry.json")
    source_registry = read_json(METADATA / "source-registry.json")["sources"]
    sources = indexed(source_registry, "id")
    archive_sha = file_hash(archive_path)
    if archive_sha != sources[FEED_ID]["sha256"]:
        raise ValueError("GTFS checksum differs from the registered archive. Register and validate the new version first.")
    for source in source_registry:
        local_path = source.get("localFile")
        if local_path and source["id"] != FEED_ID and file_hash(ROOT / local_path) != source["sha256"]:
            raise ValueError(f"Checksum differs for {source['id']}")

    evidence = Evidence()
    with ZipFile(archive_path) as archive:
        agencies = {row["agency_id"] for row in rows(archive, "agency") if row["agency_name"] == "METROREX SA"}
        routes = indexed((row for row in rows(archive, "routes") if row["agency_id"] in agencies and row["route_type"] == "1"), "route_id")
        trips = indexed((row for row in rows(archive, "trips") if row["route_id"] in routes), "trip_id")
        stops = indexed(rows(archive, "stops"), "stop_id")
        all_calls = collect_calls(archive, trips)
        lines, complexes, sites, platforms = published_entities(registry, stops, routes, evidence)
        service_stops, patterns, calls, rails = service_entities(archive, registry, lines, sites, platforms, trips, all_calls, day, evidence)
        options, transfer_observations = transfer_entities(archive, registry, service_stops, sites, platforms, evidence)
        accessibility = accessibility_entities(archive, sites, platforms, stops, evidence)

    common = {"schemaVersion": 1, "datasetId": "metroaccess-real", "serviceDate": day.isoformat(),
              "timezone": "Europe/Bucharest", "sourceId": FEED_ID, "sourceSha256": archive_sha}
    topology = {
        **common, "lines": lines, "complexes": complexes, "sites": sites, "stationStops": service_stops,
        "platformReferences": platforms, "servicePatterns": patterns, "serviceCalls": calls,
        "railSegments": rails, "transferOptions": options, "transferObservations": transfer_observations,
        "platformFaces": [], "boardingPoints": [], "boardingInterfaces": [],
    }
    accessibility = {**common, **accessibility}
    provenance = {**common, "sources": source_registry, "evidence": sorted(evidence.records.values(), key=lambda item: item["id"])}
    revision_id = digest((topology, accessibility, provenance))
    for artifact in (topology, accessibility, provenance):
        artifact["revisionId"] = revision_id
    report = validate(topology, accessibility, provenance, read_json(METADATA / "network-reference.json"))
    return topology, accessibility, provenance, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=ROOT / "data/raw/tpbi-6.41.1.zip")
    parser.add_argument("--date", type=date.fromisoformat, default=date(2026, 11, 18))
    parser.add_argument("--output-dir", type=Path, default=ROOT / "data/processed" / "phase1")
    args = parser.parse_args()
    try:
        topology, accessibility, provenance, report = build(args.archive, args.date)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    outputs = {"topology.json": topology, "accessibility-observations.json": accessibility, "provenance.json": provenance}
    encoded = {name: serialize(value) for name, value in outputs.items()}
    report["artifactSha256"] = {name: hashlib.sha256(content).hexdigest() for name, content in encoded.items()}
    report["sourceSha256"] = topology["sourceSha256"]
    encoded["validation-report.json"] = serialize(report)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=args.output_dir) as staging:
        for name, content in encoded.items():
            (Path(staging) / name).write_bytes(content)
        for name in encoded:
            (Path(staging) / name).replace(args.output_dir / name)
    print(json.dumps(report, ensure_ascii=True, indent=2))


if __name__ == "__main__":
    main()
