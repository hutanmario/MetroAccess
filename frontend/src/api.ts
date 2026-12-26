import { lineIds, networkRevision, stationById, stopMap, type LineId, type Route } from "./metro";

export const objectives = {
  MIN_STOPS: "Cele mai puține segmente",
  MIN_TRANSFERS: "Cele mai puține schimburi",
  FASTEST: "Cea mai scurtă durată",
  MIN_DISTANCE: "Cea mai mică distanță",
} as const;
export type Objective = keyof typeof objectives;
export type AccessibilityStatus = "YES" | "NO" | "UNKNOWN";
export type StationMapIndex = {
  datasetId: string; revisionId: string; sourceUrl: string; statuses: Record<string, AccessibilityStatus>;
};

export type Diagnostic = { code: string; entityId: string | null; evidenceRefs: string[]; message: string };
export type RouteStep = {
  kind: "RIDE" | "ALIGHT" | "TRANSFER";
  fromId: string; toId: string; lineId: string | null; servicePatternId: string | null; direction: string | null;
  fareReentry: boolean; evidenceRefs: string[];
};
export type ApiRoute = {
  id: string; objectiveApplied: Objective;
  steps: RouteStep[]; warnings: Diagnostic[];
  metrics: { durationS: number | null; segmentCount: number; transferCount: number };
};
export type RouteResult = {
  datasetId: string; revisionId: string; evaluatedAt: string; serviceDate: string | null; searchComplete: boolean;
  outcome: "ROUTE_FOUND" | "NO_TOPOLOGICAL_PATH" | "NO_MARKED_ROUTE" | "OPTIMIZATION_UNAVAILABLE" | "SEARCH_INCOMPLETE";
  routes: ApiRoute[]; diagnostics: Diagnostic[];
  evidence: Record<string, { sourceId: string; sourceUrl: string | null; locator: string; status: string }>;
};
export type DisplayRoute = Route & { source: ApiRoute };
export type RouteOptions = {
  objective: Objective; alternatives: number; avoidFareReentry: boolean; markedStationsOnly: boolean;
};

function endpoint(viewId: string) {
  const station = stationById[viewId];
  return station.siteId ? { kind: "SITE", id: station.siteId } : { kind: "COMPLEX", id: station.complexId };
}

export async function getRoutes(origin: string, destination: string, options: RouteOptions, signal: AbortSignal): Promise<RouteResult> {
  let response: Response;
  try {
    response = await fetch("/api/routes", {
      method: "POST", headers: { "Content-Type": "application/json" }, signal,
      body: JSON.stringify({
        dataset: "REAL", origin: endpoint(origin), destination: endpoint(destination), ...options,
      }),
    });
  } catch (error) {
    if (signal.aborted) throw error;
    throw new Error("Conexiunea cu serviciul de rutare a căzut. Încearcă din nou.");
  }
  if (!response.ok) {
    if (response.status === 503) throw new Error("Serviciul de rutare nu poate citi rețeaua din AuraDB. Încearcă din nou.");
    if (response.status === 404 || response.status === 422) throw new Error("Stația sau opțiunile selectate nu sunt disponibile pentru această cerere.");
    throw new Error("Serviciul de rutare nu răspunde. Încearcă din nou.");
  }
  let result: RouteResult;
  try {
    result = await response.json() as RouteResult;
  } catch {
    throw new Error("Serviciul a trimis un răspuns de rutare incomplet.");
  }
  if (!result || !Array.isArray(result.routes)) throw new Error("Serviciul a trimis un răspuns de rutare incomplet.");
  if (result.datasetId !== "metroaccess-real" || result.revisionId !== networkRevision) {
    throw new Error("Revizia traseului diferă de revizia hărții. Reîncarcă aplicația cu harta actualizată.");
  }
  return result;
}

export async function getStationMap(signal: AbortSignal): Promise<StationMapIndex> {
  const response = await fetch("/api/stations", { signal });
  if (!response.ok) throw new Error("Marcajele de pe hartă nu sunt disponibile.");
  const index: StationMapIndex = await response.json();
  if (index.datasetId !== "metroaccess-real" || index.revisionId !== networkRevision) {
    throw new Error("Revizia marcajelor diferă de revizia hărții.");
  }
  return index;
}

export function mapRoute(source: ApiRoute): DisplayRoute {
  const legs: Route["legs"] = [];
  let pending: Route["legs"][number]["transfer"];
  for (const step of source.steps) {
    const from = stopMap.get(step.fromId);
    const to = stopMap.get(step.toId);
    const line = step.lineId?.split(":").at(-1)?.toUpperCase() as LineId | undefined;
    if (step.kind === "TRANSFER" && from && to) {
      pending = { from, to, fareReentry: step.fareReentry };
      if (from !== to && line && lineIds.includes(line)) {
        legs.push({ line, stops: [from, to], walking: true, direction: "", transfer: pending });
        pending = undefined;
      }
    }
    if (step.kind !== "RIDE") continue;
    if (!from || !to || !line || !lineIds.includes(line)) throw new Error("O etapă din traseu nu are corespondent pe hartă.");
    const last = legs.at(-1);
    if (!pending && last && !last.walking && last.pattern === step.servicePatternId && last.line === line && last.stops.at(-1) === from) {
      last.stops.push(to);
      last.sourceStops?.push(step.toId);
    } else {
      legs.push({ line, stops: [from, to], direction: step.direction ?? "",
        sourceStops: [step.fromId, step.toId], pattern: step.servicePatternId, transfer: pending });
    }
    pending = undefined;
  }
  return { source, key: source.id, legs, stops: source.metrics.segmentCount, transfers: source.metrics.transferCount };
}

export function durationText(seconds: number | null) {
  if (seconds === null) return "Durată indisponibilă";
  const minutes = Math.floor(seconds / 60);
  const remainder = seconds % 60;
  return [minutes ? `${minutes} min` : "", remainder || !minutes ? `${remainder} s` : ""].filter(Boolean).join(" ");
}
