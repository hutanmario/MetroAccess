"""Compare the active v2 and staged v3 route order, transfers and alternatives."""

import argparse
import importlib
import json
import sys
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from hashlib import sha256
from itertools import permutations, product
from pathlib import Path
from time import perf_counter

from backend.app.database.connection import load_settings, open_driver
from backend.app.database.compact_plan import build_compact_plan, registry_path
from backend.app.database.topology_plan import build_topology_plan
from backend.app.routing.compact_read import load_claims, normalize
from backend.app.routing.repository import Neo4jNetworkRepository, build_projection
from backend.app.routing.search import find_paths


def setup(old, new, baseline):
    global networks, old_search, old_policy, old_profile
    networks = old, new
    old_search = old_policy = old_profile = None
    if baseline:
        sys.path.insert(0, str(baseline.parent))
        old_search = importlib.import_module(f"{baseline.name}.search").find_paths
        old_policy = importlib.import_module(f"{baseline.name}.accessibility").Policy
        old_profile = importlib.import_module(f"{baseline.name}.models").Profile


def compare(job):
    origin, target, objective, avoid_fare, max_transfers = job
    old, new = networks
    options = (objective, avoid_fare, max_transfers, 3)
    if old_search:
        policy = old_policy(old, old_profile(type="STANDARD", avoidFareReentry=avoid_fare, maxTransfers=max_transfers), None)
        reference = old_search(old.topology, old.topology.starts[origin], old.topology.ends[target],
                               policy, objective, False, False, 3)
        before = [(path.resources.segments, path.resources.transfers, [edge for edge, _ in path.steps()])
                  for path in reference.paths]
    else:
        reference = find_paths(old.topology, old.topology.starts[origin], old.topology.ends[target], *options)
        before = [(path.segments, path.transfers, path.steps()) for path in reference.paths]
    actual = find_paths(new.topology, new.topology.starts[origin], new.topology.ends[target], *options)
    after = [(path.segments, path.transfers, path.steps()) for path in actual.paths]
    if before != after or reference.complete != actual.complete:
        raise ValueError(f"An unexplained routing difference was observed for {job}.")
    if not after and max_transfers is None:
        raise ValueError(f"No itinerary for {job}.")
    paths = [[n, t, [list(vars(edge).values()) for edge in edges]] for n, t, edges in after]
    return len(after), actual.complete, sha256(json.dumps([job, paths], ensure_ascii=False).encode()).hexdigest()


def from_plan(plan):
    nodes = [{"labels": ["Entity", label], "properties": row["properties"]}
             for label, rows in plan.nodes.items() for row in rows]
    prefix = plan.revision_key + "|"
    links = [{"kind": kind, "origin": row["fromKey"].removeprefix(prefix),
              "destination": row["toKey"].removeprefix(prefix), "properties": row.get("properties", {})}
             for kind, rows in plan.relationships.items() if kind != "PATH_TO" for row in rows]
    claims = load_claims(registry_path(plan.revision_id), plan.registry_hash, plan.dataset_id, plan.revision_id)
    revision = {"revision": plan.revision_id, "serviceDate": plan.service_date,
                "schemaVersion": plan.revision_properties()["schemaVersion"]}
    return build_projection(revision, *normalize(nodes, links, claims))


def verify_projections(old, new, plan):
    if (old.complexes != new.complexes or old.site_complex != new.site_complex
            or old.topology != new.topology or len(new.complexes) != 57):
        raise ValueError("The complete projected routing graphs differ.")
    if old.revision_id == plan.revision_id or new.revision_id != plan.revision_id:
        raise ValueError("Expected the v2 and v3 revisions.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, help="Copy of the v2 routing modules from before migration.")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--from-plans", action="store_true", help="Use the content-addressed plans; live staging audit is still required before publication.")
    args = parser.parse_args()
    started = perf_counter()
    plan = build_topology_plan()
    if args.from_plans:
        old, new = from_plan(build_compact_plan()), from_plan(plan)
    else:
        settings = load_settings()
        with open_driver(settings) as driver:
            old = Neo4jNetworkRepository(driver, settings.database).load()
            new = Neo4jNetworkRepository(driver, settings.database, staging_key=plan.revision_key).load()
    verify_projections(old, new, plan)
    print(f"Equivalent routing projections: {sum(map(len, new.topology.adjacency.values()))} directed edges.", flush=True)
    pairs = list(permutations(sorted(new.complexes), 2))
    jobs = [(a, b, ("MIN_STOPS", "MIN_TRANSFERS")[index % 2], True, None) for index, (a, b) in enumerate(pairs)]
    controls = [("pipera", "tudor-arghezi"), ("eroilor", "piata-victoriei"),
                ("valea-ialomitei", "raul-doamnei"), ("academia-militara", "grivita"),
                ("site:gara-de-nord-1", "site:gara-de-nord-2"), ("site:dristor-2", "piata-muncii")]
    jobs += [(a, b, objective, fare, limit) for (a, b), objective, fare, limit in
             product(controls, ("MIN_STOPS", "MIN_TRANSFERS"), (True, False), (None, 0))]
    digest, histogram, incomplete = sha256(), Counter(), 0
    with ProcessPoolExecutor(max_workers=args.workers, initializer=setup, initargs=(old, new, args.baseline)) as pool:
        for index, (routes, complete, signature) in enumerate(pool.map(compare, jobs, chunksize=8), 1):
            digest.update(signature.encode())
            histogram[routes] += 1
            incomplete += not complete
            if index % 400 == 0:
                print(f"Compared {index}/{len(jobs)} requests.", flush=True)
    report = {"projectionHash": plan.projection_hash, "baselineRevision": old.revision_id,
              "candidateRevision": new.revision_id, "orderedPairs": len(pairs), "variants": len(jobs) - len(pairs),
              "alternativesRequested": 2, "originalV2Search": bool(args.baseline),
              "input": "hashed plans" if args.from_plans else "AuraDB active and staging",
              "routeCountHistogram": dict(histogram), "matchingIncompleteSearches": incomplete,
              "projectedEdges": sum(map(len, new.topology.adjacency.values())), "mismatches": 0,
              "routeSignatureHash": digest.hexdigest(), "seconds": round(perf_counter() - started, 3)}
    args.output.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
