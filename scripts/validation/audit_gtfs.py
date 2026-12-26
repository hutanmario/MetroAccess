"""Compare a local TPBI ZIP with the Metrorex topology reference and report coverage."""

import argparse
import csv
import hashlib
import io
import json
import unicodedata
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from zipfile import ZipFile


REFERENCE = Path(__file__).resolve().parents[2] / "data/metadata/network-reference.json"
PATHWAY_MODES = {
    "1": "walkway", "2": "stairs", "3": "movingWalkway", "4": "escalator",
    "5": "elevator", "6": "fareGate", "7": "exitGate",
}
WEEKDAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")


def rows(archive, table):
    with archive.open(f"{table}.txt") as entry:
        yield from csv.DictReader(io.TextIOWrapper(entry, encoding="utf-8-sig", newline=""))


def indexed(records, field):
    result = {}
    for record in records:
        key = record[field]
        if not key or key in result:
            raise ValueError(f"Invalid or duplicate {field} {key!r}")
        result[key] = record
    return result


def station_name(value):
    name = value.partition(" (")[0].casefold().strip()
    if name in {"nicolae grigorescu 1", "nicolae grigorescu 2"}:
        return "nicolae grigorescu"
    return unicodedata.normalize("NFC", name)


def active_services(archive, day):
    day_code = day.strftime("%Y%m%d")
    weekday = WEEKDAYS[day.weekday()]
    active = set()
    if "calendar.txt" in archive.namelist():
        active = {
            row["service_id"] for row in rows(archive, "calendar")
            if row["start_date"] <= day_code <= row["end_date"] and row[weekday] == "1"
        }
    if "calendar_dates.txt" in archive.namelist():
        for row in rows(archive, "calendar_dates"):
            if row["date"] == day_code:
                if row["exception_type"] == "1":
                    active.add(row["service_id"])
                elif row["exception_type"] == "2":
                    active.discard(row["service_id"])
    return active


def collect_calls(archive, trips):
    calls = defaultdict(dict)
    for row in rows(archive, "stop_times"):
        trip_id = row["trip_id"]
        if trip_id in trips:
            sequence = int(row["stop_sequence"])
            if sequence in calls[trip_id]:
                raise ValueError(f"Duplicate sequence {sequence} in trip {trip_id}")
            calls[trip_id][sequence] = row

    sequences = {}
    for trip_id in trips:
        trip_calls = calls[trip_id]
        if len(trip_calls) < 2:
            raise ValueError(f"Trip {trip_id} has fewer than two calls")
        sequences[trip_id] = tuple(trip_calls[index] for index in sorted(trip_calls))
    return sequences


def collect_sequences(archive, trips):
    return {
        trip_id: tuple(call["stop_id"] for call in calls)
        for trip_id, calls in collect_calls(archive, trips).items()
    }


def links(patterns):
    return {edge for path in patterns for edge in zip(path, path[1:])}


def topology_audit(routes, trips, sequences, stops, active, reference):
    all_patterns = defaultdict(Counter)
    active_patterns = defaultdict(Counter)
    for trip_id, sequence in sequences.items():
        trip = trips[trip_id]
        line = routes[trip["route_id"]]["route_short_name"]
        pattern = tuple(station_name(stops[stop_id]["stop_name"]) for stop_id in sequence)
        all_patterns[line][pattern] += 1
        if trip["service_id"] in active:
            active_patterns[line][pattern] += 1

    if set(all_patterns) != set(reference):
        raise ValueError(f"Expected lines {sorted(reference)}, found {sorted(all_patterns)}")

    result = {}
    for line in sorted(reference):
        observed = all_patterns[line]
        published_that_day = active_patterns[line]
        expected = set()
        for path in reference[line]:
            forward = tuple(station_name(name) for name in path)
            expected.update((forward, forward[::-1]))
        expected_links = links(expected)
        observed_links = links(observed)
        result[line] = {
            "logicalStops": len({stop for path in observed for stop in path}),
            "directedSegments": len(observed_links),
            "observedPatterns": len(observed),
            "scheduledTripsOnValidationDate": sum(published_that_day.values()),
            "missingMainPatternsOnValidationDate": sorted(expected - published_that_day.keys()),
            "missingDirectedSegments": sorted(expected_links - observed_links),
            "unexpectedDirectedSegments": sorted(observed_links - expected_links),
        }
    return result


def coordinates_missing(stops, stop_ids):
    missing = 0
    for stop_id in stop_ids:
        stop = stops[stop_id]
        if not stop["stop_lat"] or not stop["stop_lon"]:
            missing += 1
            continue
        if not (-90 <= float(stop["stop_lat"]) <= 90 and -180 <= float(stop["stop_lon"]) <= 180):
            raise ValueError(f"Invalid coordinates for stop {stop_id}")
    return missing


def pathways_audit(archive, stops, platform_refs, priority_complexes):
    parents = {stops[stop_id]["parent_station"] for stop_id in platform_refs}
    if not parents or any(stops[parent]["location_type"] != "1" for parent in parents):
        raise ValueError("Invalid or missing parent station in metro stop records")
    children = defaultdict(set)
    for stop_id, stop in stops.items():
        children[stop["parent_station"]].add(stop_id)

    def descendants(parent_ids, refs):
        related = parent_ids | refs
        for parent in parent_ids | refs:
            related |= children[parent]
        return related

    metro_locations = descendants(parents, platform_refs)
    pathways = indexed(rows(archive, "pathways"), "pathway_id").values()
    levels = indexed(rows(archive, "levels"), "level_id")
    for stop_id in metro_locations:
        level = stops[stop_id]["level_id"]
        if level and level not in levels:
            raise ValueError(f"Unknown GTFS level {level} for metro stop {stop_id}")
    metro_pathways = []
    pathway_fields = set()
    for row in pathways:
        pathway_fields.update(row.keys())
        endpoints = {row["from_stop_id"], row["to_stop_id"]}
        if not endpoints <= stops.keys():
            raise ValueError(f"Unknown endpoint in pathway {row['pathway_id']}")
        if endpoints <= metro_locations:
            if len(endpoints) != 2 or row["is_bidirectional"] not in {"0", "1"}:
                raise ValueError(f"Invalid endpoints or direction in pathway {row['pathway_id']}")
            metro_pathways.append(row)

    def coverage(locations, refs):
        records = [row for row in metro_pathways if {row["from_stop_id"], row["to_stop_id"]} <= locations]
        return {
            "entranceRecords": sum(stops[stop_id]["location_type"] == "2" for stop_id in locations),
            "platformReferences": len(refs),
            "boardingAreaRecords": sum(stops[stop_id]["location_type"] == "4" for stop_id in locations),
            "locationsWithoutCoordinates": coordinates_missing(stops, locations),
            "routingLocationsWithoutLevel": sum(not stops[stop_id]["level_id"] for stop_id in locations - parents),
            "pathwayRows": len(records),
            "bidirectionalPathwayRows": sum(row["is_bidirectional"] == "1" for row in records),
            "pathwaysByMode": dict(sorted(Counter(PATHWAY_MODES[row["pathway_mode"]] for row in records).items())),
        }

    priorities = {}
    for name in priority_complexes:
        matching_parents = {parent for parent in parents if station_name(stops[parent]["stop_name"]).startswith(station_name(name))}
        if not matching_parents:
            raise ValueError(f"No parent records for priority complex {name}")
        matching_refs = {stop_id for stop_id in platform_refs if stops[stop_id]["parent_station"] in matching_parents}
        priorities[name] = coverage(descendants(matching_parents, matching_refs), matching_refs)

    return {
        "gtfsParentStations": len(parents),
        "distinctPublishedStopNames": len({stops[stop_id]["stop_name"] for stop_id in platform_refs}),
        "gtfsLevelCount": len(levels),
        "pathwayFields": sorted(pathway_fields),
        "metroInfrastructure": coverage(metro_locations, platform_refs),
        "priorityComplexes": priorities,
    }


def audit(archive_path, reference_path, validation_date):
    reference = json.loads(reference_path.read_text(encoding="utf-8"))
    day = validation_date or date.fromisoformat(reference["validationDate"])
    with archive_path.open("rb") as raw_archive:
        sha256 = hashlib.file_digest(raw_archive, "sha256").hexdigest()
    with ZipFile(archive_path) as archive:
        agencies = {row["agency_id"] for row in rows(archive, "agency") if row["agency_name"].casefold() == "metrorex sa"}
        routes = indexed((row for row in rows(archive, "routes") if row["agency_id"] in agencies and row["route_type"] == "1"), "route_id")
        trips = indexed((row for row in rows(archive, "trips") if row["route_id"] in routes), "trip_id")
        stops = indexed(rows(archive, "stops"), "stop_id")
        sequences = collect_sequences(archive, trips)
        used_stop_ids = {stop_id for sequence in sequences.values() for stop_id in sequence}
        feed_info = next(rows(archive, "feed_info"))
        by_line = topology_audit(routes, trips, sequences, stops, active_services(archive, day), reference["expectedPatterns"])
        infrastructure = pathways_audit(archive, stops, used_stop_ids, reference["priorityComplexes"])

    return {
        "sourceId": f"tpbi-gtfs-{feed_info['feed_version']}",
        "feedVersion": feed_info["feed_version"],
        "sha256": sha256,
        "scheduleValidationDate": day.isoformat(),
        "lines": by_line,
        "lineStopTotal": sum(line["logicalStops"] for line in by_line.values()),
        "tripWheelchairTags": dict(sorted(Counter(trip.get("wheelchair_accessible") or "empty" for trip in trips.values()).items())),
        "stopWheelchairTags": dict(sorted(Counter(stops[stop_id].get("wheelchair_boarding") or "empty" for stop_id in used_stop_ids).items())),
        **infrastructure,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--reference", type=Path, default=REFERENCE)
    parser.add_argument("--date", type=date.fromisoformat)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    report = audit(args.archive, args.reference, args.date)
    output = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(output, encoding="utf-8")
    else:
        print(output, end="")
    topology_checks = ("missingMainPatternsOnValidationDate", "missingDirectedSegments", "unexpectedDirectedSegments")
    return int(any(line[check] for line in report["lines"].values() for check in topology_checks))


if __name__ == "__main__":
    raise SystemExit(main())
