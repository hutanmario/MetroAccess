// Requires a running instance with the bundled November 2026 network.
import test from "node:test";
import assert from "node:assert/strict";

const root = "http://127.0.0.1:8000";
test("compare two routes on the bundled network", async () => {
  const snapshot = await (await fetch(root + "/api/stations")).json();
  assert.equal(Object.keys(snapshot.statuses).length, 57);
  for (const [objective, segments, transfers] of [["MIN_STOPS", 5, 1], ["MIN_TRANSFERS", 6, 0]]) {
    const response = await fetch(root + "/api/routes", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({
        origin: {kind: "COMPLEX", id: "eroilor"},
        destination: {kind: "COMPLEX", id: "piata-victoriei"},
        objective, alternatives: 2,
      }),
    });
    assert.equal(response.status, 200);
    const result = await response.json();
    assert.equal(result.revisionId, snapshot.revisionId);
    assert.equal(result.routes[0].metrics.segmentCount, segments);
    assert.equal(result.routes[0].metrics.transferCount, transfers);
  }
});
