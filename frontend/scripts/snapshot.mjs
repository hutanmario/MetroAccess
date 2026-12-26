import { createHash } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";

const directory = new URL("../../data/processed/phase1/", import.meta.url);
const manifest = JSON.parse(readFileSync(new URL("validation-report.json", directory), "utf8"));
const read = (name) => {
  const content = readFileSync(new URL(name, directory));
  if (createHash("sha256").update(content).digest("hex") !== manifest.artifactSha256[name]) {
    throw new Error(`Phase 1 checksum mismatch: ${name}`);
  }
  const data = JSON.parse(content);
  if (data.revisionId !== manifest.revisionId) throw new Error(`Phase 1 revision mismatch: ${name}`);
  return data;
};
const topology = read("topology.json");
const markers = readFileSync(new URL("../../data/metadata/metrorex-map-markers.json", import.meta.url));
const markerHash = createHash("sha256").update(markers).digest("hex");
const revisionId = createHash("sha256").update([topology.revisionId, markerHash, "topology-v3"].join(":")).digest("hex");

const data = {
  revisionId,
  serviceDate: topology.serviceDate,
  complexes: topology.complexes.map(({id, name, location}) => ({id, name, location: location ?? null})),
  sites: topology.sites.map(({id, complexId, name, location}) => ({id, complexId, name, location: location ?? null})),
  stops: topology.stationStops.map(({id, complexId, siteIds}) => ({id, complexId, siteIds})),
  segments: topology.railSegments.map(({lineId, fromStopId, toStopId}) => ({lineId, fromStopId, toStopId})),
};
const output = new URL("../src/generated/", import.meta.url);
mkdirSync(output, { recursive: true });
writeFileSync(new URL("network.json", output), `${JSON.stringify(data)}\n`);
