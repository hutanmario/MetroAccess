import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import ts from "typescript";

function moduleUrl(source) {
  const { outputText } = ts.transpileModule(source, {
    compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.ESNext },
  });
  return "data:text/javascript;base64," + Buffer.from(outputText).toString("base64");
}

const read = (path) => readFileSync(new URL(path, import.meta.url), "utf8");
const snapshot = read("../src/generated/network.json");
const metroUrl = moduleUrl(read("../src/metro.ts").replace(
  'import snapshot from "./generated/network.json";', "const snapshot = " + snapshot + ";",
));
const { stations, stationById, linePaths, lineIds, normalize, networkRevision } = await import(metroUrl);
const { getRoutes, mapRoute, durationText } = await import(moduleUrl(
  read("../src/api.ts").replace('from "./metro"', "from " + JSON.stringify(metroUrl)),
));

const ride = (from, to, pattern, direction, line = "m5") => ({
  kind: "RIDE", lineId: "line:" + line, fromId: "stop:" + line + ":" + from, toId: "stop:" + line + ":" + to,
  servicePatternId: pattern, direction, fareReentry: false,
});
const requestOptions = {
  objective: "MIN_TRANSFERS", alternatives: 2, avoidFareReentry: true, markedStationsOnly: true,
};
const example = {
  id: "route:example", objectiveApplied: "MIN_TRANSFERS",
  metrics: { segmentCount: 2, transferCount: 1, durationS: null },
  steps: [
    ride("valea-ialomitei", "romancierilor", "toward-centre", "Eroilor"),
    { ...ride("romancierilor", "romancierilor", null, null), kind: "TRANSFER" },
    ride("romancierilor", "raul-doamnei", "toward-branch", "Râul Doamnei"),
  ],
};

test("the production map has five lines and 57 complexes across 58 selectable points", () => {
  assert.equal(lineIds.length, 5);
  assert.equal(new Set(stations.map((s) => s.id)).size, 58);
  assert.equal(new Set(stations.map((s) => s.complexId)).size, 57);
  for (const { line, stops } of linePaths) {
    for (const id of stops) {
      assert.ok(stationById[id], id);
      assert.ok(stationById[id].lines.includes(line));
    }
  }
  assert.ok(linePaths.some((p) => p.line === "M5" && p.stops.includes("ialomitei")));
  assert.equal(linePaths.find((p) => p.line === "M2").stops.at(-1), "arghezi");
});

test("station search ignores Romanian diacritics", () => {
  assert.equal(normalize("Piața Victoriei"), normalize("piata victoriei"));
  assert.equal(normalize("Străulești"), normalize("straulesti"));
});

test("Dristor keeps its separate sites within a single complex", () => {
  assert.equal(stationById.dristor1.complexId, stationById.dristor2.complexId);
  assert.equal(stationById.dristor1.siteId, "site:dristor-1");
  assert.equal(stationById.dristor2.siteId, "site:dristor-2");
});

test("same-line reboarding keeps distinct M5 legs, directions and stop identities", () => {
  const mapped = mapRoute(example);
  assert.equal(mapped.transfers, 1);
  assert.deepEqual(mapped.legs.map((leg) => leg.direction), ["Eroilor", "Râul Doamnei"]);
  assert.deepEqual(mapped.legs.map((leg) => leg.stops), [["ialomitei", "romancierilor"], ["romancierilor", "raul"]]);
  assert.equal(mapped.legs[1].transfer.from, "romancierilor");
  assert.equal(mapped.legs[1].sourceStops[1], "stop:m5:raul-doamnei");
  assert.equal(durationText(mapped.source.metrics.durationS), "Durată indisponibilă");
});

test("planner sends stable endpoints and routing options", async (t) => {
  t.mock.method(globalThis, "fetch", async (url, init) => {
    assert.equal(url, "/api/routes");
    assert.equal(init.method, "POST");
    assert.deepEqual(JSON.parse(init.body), {
      dataset: "REAL", origin: { kind: "SITE", id: "site:dristor-2" },
      destination: { kind: "COMPLEX", id: "piata-unirii" },
      objective: "MIN_TRANSFERS", alternatives: 2, avoidFareReentry: true, markedStationsOnly: true,
    });
    return Response.json({ datasetId: "metroaccess-real", revisionId: networkRevision, routes: [example] });
  });
  const result = await getRoutes("dristor2", "unirii", requestOptions, new AbortController().signal);
  assert.deepEqual(result.routes, [example]);
});

test("planner rejects routes from a different graph revision", async (t) => {
  t.mock.method(globalThis, "fetch", async () => Response.json({
    datasetId: "metroaccess-real", revisionId: "different", routes: [example],
  }));
  await assert.rejects(getRoutes("pipera", "arghezi", requestOptions, new AbortController().signal), /Revizia traseului/);
});
