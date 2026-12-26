"""Build the public passenger-plan audit from the frozen Phase 1 artifacts and reviewed sources."""

import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "data" / "processed" / "phase1"
METADATA = ROOT / "data" / "metadata"


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def checked_input(name, manifest):
    raw = (INPUT / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != manifest["artifactSha256"][name]:
        raise ValueError(f"Phase 1 checksum mismatch: {name}")
    value = json.loads(raw)
    if value["revisionId"] != manifest["revisionId"]:
        raise ValueError(f"Phase 1 revision mismatch: {name}")
    return value


def index(rows, field="id"):
    result = {row[field]: row for row in rows}
    if len(result) != len(rows):
        raise ValueError(f"Duplicate keys for {field}")
    return result


def create_audit():
    manifest = read(INPUT / "validation-report.json")
    topology = checked_input("topology.json", manifest)
    access = checked_input("accessibility-observations.json", manifest)
    provenance = checked_input("provenance.json", manifest)
    catalogue = read(METADATA / "station-plan-sources.json")
    sites = index(topology["sites"])
    complexes = index(topology["complexes"])
    sources = index([*provenance["sources"], *catalogue["sources"]])
    platforms = index(topology["platformReferences"])
    evidence = index(provenance["evidence"])
    figures = defaultdict(list)
    for record in catalogue["findings"]:
        source = sources[record["sourceId"]]
        if source.get("pdfPages") and any(not 1 <= page <= source["pdfPages"] for page in record.get("pages", [])):
            raise ValueError(f"Missing page in {record['sourceId']}")
        for site in record["siteIds"]:
            if site not in sites:
                raise ValueError(f"Unknown site {site}")
            figures[site].append(record)

    equipment_by_site = defaultdict(list)
    equipment_rows = catalogue["equipmentInventory"]
    index(equipment_rows, "row")
    for entry in equipment_rows:
        if not 1 <= entry["page"] <= sources[entry["sourceId"]]["pdfPages"]:
            raise ValueError("Invalid equipment page locator")
        for site in entry["candidateSiteIds"]:
            if site not in sites:
                raise ValueError(f"Unknown equipment site {site}")
            equipment_by_site[site].append(entry)
    community_pins = catalogue["communityMarkerCountsByComplex"]
    if not set(community_pins) <= complexes.keys():
        raise ValueError("Unknown complex in the community map")

    inventory = index(access["historicalEquipmentInventory"]["records"], "siteId")
    entrance_ids, boarding_ids, platform_ids = defaultdict(list), defaultdict(list), defaultdict(list)
    site_candidates = {key: {item["siteId"]} for key, item in platforms.items()}
    for key, item in platforms.items():
        platform_ids[item["siteId"]].append(key)
    for item in access["locations"]:
        site_candidates[item["id"]] = set(item["candidateSiteIds"])
        location_index = entrance_ids if item["kind"] == "ENTRANCE_REFERENCE" else boarding_ids
        for site in item["candidateSiteIds"]:
            location_index[site].append(item["id"])

    paths, transfers, lines = defaultdict(list), defaultdict(list), defaultdict(set)
    ambiguous_paths, cross_site_paths = 0, 0
    for item in access["pathways"]:
        origin = site_candidates[item["fromLocationId"]]
        destination = site_candidates[item["toLocationId"]]
        if len(origin) == len(destination) == 1 and origin != destination:
            cross_site_paths += 1
            classification = "BETWEEN_REPORTED_SITES"
        elif len(origin) != 1 or len(destination) != 1:
            ambiguous_paths += 1
            classification = "AMBIGUOUS_ENDPOINT_SITE"
        else:
            classification = "BOTH_ENDPOINTS_ASSIGNED_TO_SITE"
        for site in origin | destination:
            paths[site].append((item, classification))
    for option in topology["transferOptions"]:
        for site in {option["fromSiteId"], option["toSiteId"]}:
            transfers[site].append(option["id"])
    for stop in topology["stationStops"]:
        for site in stop["siteIds"]:
            lines[site].add(stop["lineId"].rsplit(":", 1)[-1].upper())

    rows = []
    for site, meta in sites.items():
        assigned = [item for item, category in paths[site] if category == "BOTH_ENDPOINTS_ASSIGNED_TO_SITE"]
        separate = [item for item, category in paths[site] if category != "BOTH_ENDPOINTS_ASSIGNED_TO_SITE"]
        entrances = entrance_ids[site]
        confirmed_inventory = inventory.get(site)
        if confirmed_inventory and not all(key in evidence for key in confirmed_inventory["evidenceIds"]):
            raise ValueError(f"Unresolved inventory evidence: {site}")
        reviewed = figures[site]
        rows.append({
            "siteId": site, "name": meta["name"], "complexId": meta["complexId"],
            "lines": sorted(lines[site]),
            "publicPlanStatus": "DESIGN_LOCATED" if any(item["kind"] == "DESIGN_PLAN" for item in reviewed) else "NOT_LOCATED",
            "asBuiltPassengerPlan": None,
            "operationalStatus": "UNKNOWN",
            "phase1": {
                "entranceReferencesAssignedToSite": sorted(key for key in entrances if len(site_candidates[key]) == 1),
                "entranceReferencesWithUnresolvedSite": sorted(key for key in entrances if len(site_candidates[key]) > 1),
                "platformReferences": sorted(platform_ids[site]),
                "boardingAreaReferences": sorted(boarding_ids[site]),
                "assignedDirectedPathsByMode": dict(sorted(Counter(item["mode"] for item in assigned).items())),
                "otherDirectedPathReferences": sorted(item["id"] for item in separate),
                "verifiedPhysicalPlatformFaces": 0,
                "verifiedBoardingInterfaces": 0,
                "topologicalTransferOptionReferences": sorted(transfers[site]),
                "historicalInventory": confirmed_inventory,
            },
            "publicFindings": [{key: value for key, value in item.items() if key != "siteIds"} for item in reviewed],
            "publicEquipmentRecords": equipment_by_site[site],
            "communityMapMarkersInComplex": community_pins.get(meta["complexId"], 0),
        })

    reviewed_complexes = set(catalogue["complexSearchIds"])
    if reviewed_complexes != complexes.keys() or len(rows) != manifest["counts"]["sites"]:
        raise ValueError("The public search or site audit does not cover the complete revision")
    if topology["platformFaces"] or topology["boardingInterfaces"] or access["operationalObservations"]:
        raise ValueError("The audit method requires updating for the new verified observations")
    verified_plan_count = sum(row["publicPlanStatus"] == "DESIGN_LOCATED" for row in rows)
    return {
        "reviewedOn": catalogue["reviewedOn"], "revisionId": manifest["revisionId"], "serviceDate": manifest["serviceDate"],
        "summary": {
            "complexes": len(complexes), "sites": len(rows), "sitesWithDesignPlan": verified_plan_count,
            "sitesWithoutDesignPlanLocated": len(rows) - verified_plan_count, "sitesWithVerifiedAsBuiltPlanLocated": 0,
            "entranceReferences": sum(item["kind"] == "ENTRANCE_REFERENCE" for item in access["locations"]),
            "ambiguousEntranceReferences": len({key for values in entrance_ids.values() for key in values if len(site_candidates[key]) > 1}),
            "platformReferences": len(platforms), "boardingAreaReferences": len({key for values in boarding_ids.values() for key in values}),
            "directedPathReferences": len(access["pathways"]), "ambiguousDirectedPathReferences": ambiguous_paths,
            "crossSiteDirectedPathReferences": cross_site_paths,
            "liftPathReferences": sum(item["mode"] == "elevator" for item in access["pathways"]),
            "sitesWith2024InventoryRecords": len(inventory), "verifiedPhysicalPlatformFaces": 0,
            "publicEquipmentRows": len(equipment_rows),
            "sitesWithUnambiguousPublicEquipmentRow": sum(any(entry["scope"] == "NAMED_SITE" for entry in row["publicEquipmentRecords"]) for row in rows),
            "publicEquipmentRowSums": {key: sum(row[key] or 0 for row in equipment_rows)
                                        for key in ("lifts", "escalators", "movingWalkways", "inclinedPlatforms")},
            "communityMapMarkers": sum(community_pins.values()), "complexesWithCommunityMapMarkers": len(community_pins),
            "verifiedBoardingInterfaces": 0, "applicableVerifiedEquipmentStates": 0,
        },
        "missingForPassengerRouting": catalogue["missingForPassengerRouting"],
        "sites": rows,
    }


def render_matrix(audit):
    lines = [
        "# Planurile stațiilor · matrice pe amplasamente", "",
        f"Audit de surse publice din {audit['reviewedOn']}, pentru revizia de referință din {audit['serviceDate']}.",
        "Rândurile din această matrice pot fi reproduse din [registrul JSON](../data/metadata/station-plans-audit.json). "
        "Cifrele GTFS exprimă referințe raportate. Accesele ambigue pot apărea la mai multe amplasamente. "
        "Coloana de legături include numai legăturile direcționale ale căror două capete sunt atribuite aceluiași amplasament. "
        "Liniuța din inventar indică o valoare necunoscută. [Metodă și concluzii](station-plans-research.md)", "",
        "| Amplasament | Magistrale | Planșă interioară de proiect examinată | Accese atribuite / ambigue | Ref. peron | Legături locale / prin lift | Lifturi în inventarul 2024 | Alte dovezi |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | --- |",
    ]
    catalogue = index(read(METADATA / "station-plan-sources.json")["sources"])
    for row in audit["sites"]:
        plan, other = [], []
        for finding in row["publicFindings"]:
            source = catalogue[finding["sourceId"]]
            url = source["url"] + (f"#page={finding['pages'][0]}" if finding.get("pages") else "")
            label = finding["shortLabel"]
            (plan if finding["kind"] == "DESIGN_PLAN" else other).append(f"[{label}]({url})")
        for entry in row["publicEquipmentRecords"]:
            source = catalogue[entry["sourceId"]]
            count = entry["lifts"] if entry["lifts"] is not None else "–"
            scope = {"COMBINED_TOTAL": " · cumulat", "SITE_NOT_SPECIFIED": " · amplasament ambiguu"}.get(entry["scope"], "")
            other.append(f"[{count} lifturi în fișa operatorului{scope}, r. {entry['row']}]({source['url']}#page={entry['page']})")
        info = row["phase1"]
        paths = info["assignedDirectedPathsByMode"]
        lift_count = (info["historicalInventory"] or {}).get("liftCount")
        lines.append(f"| {row['name']} | {', '.join(row['lines'])} | {', '.join(plan) or 'Neverificată'} | "
                     f"{len(info['entranceReferencesAssignedToSite'])} / {len(info['entranceReferencesWithUnresolvedSite'])} | "
                     f"{len(info['platformReferences'])} | {sum(paths.values())} / {paths.get('elevator', 0)} | "
                     f"{lift_count if lift_count is not None else '—'} | {', '.join(other) or '—'} |")
    return "\n".join(lines) + "\n"


def main():
    audit = create_audit()
    (METADATA / "station-plans-audit.json").write_text(json.dumps(audit, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (ROOT / "docs" / "station-plans-matrix.md").write_text(render_matrix(audit), encoding="utf-8")
    print(json.dumps(audit["summary"]))


if __name__ == "__main__":
    main()
