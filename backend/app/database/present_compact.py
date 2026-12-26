"""Run and document the ten compact presentation queries on AuraDB."""

import argparse
import json
import logging
import re
from collections import Counter
from pathlib import Path

from neo4j import RoutingControl

from .check_aura import inspect_graph
from .connection import load_settings, open_driver
from .import_compact import ACTIVE
from .topology_plan import build_topology_plan
from .presentation import REAL_CASES as LEGACY_CASES, ROOT, ensure, read_queries, run_crud


REAL_CASES = {
    "stations": {},
    "lines": {},
    "line_stations": {"lineCode": "M2"},
    "neighbors": {"origin": "stop:m5:romancierilor"},
    "transfers": {},
    "direct_route": {"origin": "stop:m2:pipera", "destination": "stop:m2:tudor-arghezi"},
    "one_transfer": {"origin": "stop:m5:valea-ialomitei", "destination": "stop:m5:raul-doamnei",
                     "transferFrom": "stop:m5:romancierilor", "transferTo": "stop:m5:romancierilor"},
    "busiest_interchanges": {},
    "two_transfers": LEGACY_CASES["two_transfers"],
    "branch_services": {"lineCode": "M5"},
}
TITLES = {
    "stations": ("Stațiile rețelei", "Listează complexele pe care le poate selecta un călător. Rezultatul include marcajul preluat de pe harta oficială."),
    "lines": ("Magistralele și opririle logice", "Numără opririle `Stop` pe fiecare magistrală. O corespondență poate apărea pe mai multe magistrale."),
    "line_stations": ("Stațiile de pe M2", "Traversează de la `Line` prin `Stop` la `Station` și elimină eventualele dubluri."),
    "neighbors": ("Vecinii după Romancierilor", "Un pas `NEXT_CALL` păstrează sensul trenului și evidențiază cele două ramuri M5."),
    "transfers": ("Transferurile și retaxarea", "Listează opțiunile direcționale, inclusiv deplasarea între amplasamente și reîmbarcările pe aceeași linie."),
    "direct_route": ("Pipera → Tudor Arghezi", "Parcurge apelurile aceluiași serviciu, cu îmbarcare permisă la prima oprire și debarcare permisă la ultima."),
    "one_transfer": ("Valea Ialomiței → Râul Doamnei", "Schimbă trenul la Romancierilor pe M5. Verifică amplasamentele apelurilor și interdicția de transfer între ele."),
    "busiest_interchanges": ("Complexe cu mai multe magistrale", "Grupează opririle după complex și numără magistralele distincte care îl deservesc."),
    "two_transfers": ("Academia Militară → Grivița", "Verifică parcursul M5, M1 și M4, cu schimburi la Eroilor și Basarab, fără retaxare."),
    "branch_services": ("Sensurile și ramurile M5", "Grupează serviciile după sens și destinație afișată. Valorile sequence arată prima și ultima poziție observată în grup."),
}
EXAM_FIXTURE = "metroaccess-examen-statie-01"


def presentation_state(tx, plan) -> tuple[str, str]:
    active = tx.run(ACTIVE, dataset=plan.dataset_id).data()
    ensure(active == [{"key": plan.revision_key, "state": "PUBLISHED", "schemaVersion": 3}],
           "The catalog requires the final active v3 revision.")
    ensure(tx.run("MATCH (:DatasetRevision) RETURN count(*) AS total").single()["total"] == 1,
           "The unscoped catalog requires one revision.")
    return plan.revision_key, "PUBLISHED"


def run_queries(driver, database: str | None, plan) -> dict:
    queries = read_queries(ROOT / "traversals" / "compact-presentation.cypher")
    ensure(set(queries) == set(REAL_CASES) == set(TITLES) and len(queries) == 10, "The query catalog must have ten cases.")
    with driver.session(database=database) as session:
        snapshot = session.execute_read(inspect_graph)
        active, state = session.execute_read(presentation_state, plan)
        results = {}
        for name, params in REAL_CASES.items():
            records, summary, _ = driver.execute_query(
                queries[name], parameters_=params, database_=database,
                routing_=RoutingControl.READ,
            )
            ensure(not summary.counters.contains_updates and bool(records), f"Unexpected result for {name}.")
            results[name] = [record.data() for record in records]

        crud = run_crud(session)
        ensure(session.execute_read(inspect_graph) == snapshot
               and session.execute_read(presentation_state, plan) == (active, state),
               "The demonstration changed persistent counts or the active pointer.")

    ensure(len(results["stations"]) == 57 and len(results["line_stations"]) == 15, "Unexpected station coverage.")
    ensure([row["logicalStops"] for row in results["lines"]] == [22, 15, 15, 8, 10], "Unexpected number of stops.")
    ensure(len({row["id"] for row in results["neighbors"]}) == 3, "Unexpected M5 branch neighbors.")
    ensure(len(results["transfers"]) == 38 and sum(row["fareReentry"] for row in results["transfers"]) == 2,
           "Unexpected transfer or fare rule count.")
    ensure((results["direct_route"][0]["segments"], results["direct_route"][0]["transfers"]) == (14, 0),
           "The direct route differs.")
    ensure((results["one_transfer"][0]["segments"], results["one_transfer"][0]["transfers"]) == (3, 1),
           "The M5 branch change differs.")
    ensure(results["busiest_interchanges"][0]["lineCount"] == 3
           and any(row["id"] == "piata-unirii" for row in results["busiest_interchanges"]),
           "Unexpected interchange inventory.")
    ensure(any((row["segments"], row["transfers"]) == (6, 2) for row in results["two_transfers"]),
           "The two-transfer route differs.")
    ensure({name for row in results["branch_services"] for name in row["destinations"]}
           >= {"Eroilor", "Râul Doamnei", "Valea Ialomiței"}, "Unexpected M5 directions.")
    distribution = Counter(row["accessibilityStatus"] for row in results["stations"])
    ensure(distribution == {"YES": 51, "NO": 6}, "Unexpected map marker distribution.")
    return {"markerDistribution": {**distribution, "UNKNOWN": 0}, "revisionKey": plan.revision_key, "state": state, "activeKey": active, "queries": results,
            "crud": crud, "persistentCountsUnchanged": True}


def executable(query: str, params: dict) -> str:
    body = re.sub(r"\$([A-Za-z][A-Za-z0-9_]*)", lambda match: json.dumps(params[match[1]], ensure_ascii=False), query)
    return body.strip() + ";"


def preview(name: str, rows: list) -> list:
    if name == "transfers":
        return [row for row in rows if row["fareReentry"]] + [next(row for row in rows if not row["fareReentry"])]
    return rows[:5] if name in {"stations", "line_stations"} else rows


def render_catalog(report: dict, queries: dict, crud: dict) -> str:
    blocks = ["# MetroAccess · 10 interogări Cypher pentru examen", "",
              f"Toate cele zece interogări citesc nodurile și relațiile rețelei. Pe AuraDB au rulat cu o singură revizie v3, în starea `{report['state']}`.",
              "Copiază câte un bloc în Neo4j Query. Parametrii folosiți la test sunt deja incluși.",
              "[Rezultatele integrale ale execuției](neo4j-v3-cypher.json)", ""]
    for index, (name, (title, purpose)) in enumerate(TITLES.items(), 1):
        rows = report["queries"][name]
        params = REAL_CASES[name]
        sample = preview(name, rows)
        kind = "Exemplu din rezultat" if len(sample) < len(rows) else "Rezultat"
        blocks.extend([f"## {index}. {title}", "", purpose, "", "```cypher", executable(queries[name], params), "```", "",
                       f"{kind} · {len(rows)} rânduri returnate", "", "```json",
                       json.dumps(sample, ensure_ascii=False, indent=2), "```", ""])
    blocks.extend(["## CRUD pe o stație de exemplu", "",
                   "Blocurile folosesc același ID și etichete dedicate exercițiului. La o demonstrație concurentă, alege un ID nou în toate blocurile.",
                   "Rulează blocurile în ordine. După `UPDATE` poți repeta `READ` pentru a vedea numele nou. În verificarea automată, toate operațiile au fost executate într-o tranzacție anulată la final.", ""])
    for key, title, result in (
        ("create_fixture", "CREATE", "create"),
        ("read_fixture", "READ", "read"),
        ("update_fixture", "UPDATE", "update"),
        ("delete_fixture", "DELETE", "delete"),
        ("fixture_count", "Verificare", "remaining"),
    ):
        outcome = json.dumps(report["crud"]["results"][result], ensure_ascii=False, indent=2)
        blocks.extend([f"### {title}", "", "```cypher", executable(crud[key], {"fixtureId": EXAM_FIXTURE}), "```", "",
                       "```json", outcome, "```", ""])
    return "\n".join(blocks)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    logging.getLogger("neo4j").setLevel(logging.CRITICAL)
    settings = load_settings()
    with open_driver(settings) as driver:
        report = run_queries(driver, settings.database, build_topology_plan())
    queries = read_queries(ROOT / "traversals" / "compact-presentation.cypher")
    crud = read_queries(ROOT / "crud" / "presentation.cypher")
    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "neo4j-v3-cypher.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output_dir / "neo4j-v3-cypher.md").write_text(render_catalog(report, queries, crud), encoding="utf-8")
    print(json.dumps({"queries": len(report["queries"]), "crud": report["crud"]["transaction"], "state": report["state"]}))


if __name__ == "__main__":
    main()
