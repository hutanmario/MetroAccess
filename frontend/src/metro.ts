import snapshot from "./generated/network.json";

export type LineId = "M1" | "M2" | "M3" | "M4" | "M5";
export type Station = {
  id: string;
  name: string;
  x: number;
  y: number;
  lat: number;
  lng: number;
  label: "above" | "below" | "left" | "right";
  lines: LineId[];
  complexId: string;
  siteId: string | null;
};

export const lineInfo: Record<LineId, { color: string; text: string; name: string }> = {
  M1: { color: "#EDC34A", text: "#172c40", name: "Dristor 2 – Pantelimon" },
  M2: { color: "#639EED", text: "#10273b", name: "Pipera – Tudor Arghezi" },
  M3: { color: "#F07778", text: "#172c40", name: "Preciziei – Anghel Saligny" },
  M4: { color: "#70BF9C", text: "#102c28", name: "Străulești – Gara de Nord 2" },
  M5: { color: "#F2A263", text: "#172c40", name: "Râul Doamnei / Valea Ialomiței – Eroilor" },
};
export const lineIds = Object.keys(lineInfo) as LineId[];

// Schematic coordinates are a layout, not geographic positions.
// Geographic points are station centres, never validated entrance locations.
const stationRows: [string, string, number, number, Station["label"]][] = [
  ["straulesti", "Străulești", 140, 70, "above"],
  ["laminorului", "Laminorului", 225, 70, "below"],
  ["bazilescu", "Parc Bazilescu", 310, 70, "above"],
  ["jiului", "Jiului", 355, 115, "right"],
  ["1mai", "1 Mai", 400, 160, "right"],
  ["grivita", "Grivița", 445, 205, "right"],
  ["basarab", "Basarab", 490, 250, "left"],
  ["gara", "Gara de Nord", 585, 250, "below"],
  ["pipera", "Pipera", 745, 55, "right"],
  ["vlaicu", "Aurel Vlaicu", 745, 115, "right"],
  ["aviatorilor", "Aviatorilor", 745, 175, "right"],
  ["victoriei", "Piața Victoriei", 745, 250, "above"],
  ["romana", "Piața Romană", 745, 335, "right"],
  ["universitate", "Universitate", 745, 410, "right"],
  ["unirii", "Piața Unirii", 745, 495, "below"],
  ["tineretului", "Tineretului", 745, 580, "right"],
  ["revolutiei", "Eroii Revoluției", 745, 640, "right"],
  ["brancoveanu", "Constantin Brâncoveanu", 745, 700, "right"],
  ["sudului", "Piața Sudului", 745, 760, "right"],
  ["aparatori", "Apărătorii Patriei", 745, 820, "right"],
  ["leonida", "Dimitrie Leonida", 745, 880, "right"],
  ["berceni", "Berceni", 745, 940, "right"],
  ["arghezi", "Tudor Arghezi", 745, 1000, "right"],
  ["stefan", "Ștefan cel Mare", 875, 250, "above"],
  ["obor", "Obor", 990, 250, "above"],
  ["iancului", "Piața Iancului", 1055, 315, "left"],
  ["muncii", "Piața Muncii", 1055, 385, "left"],
  ["dristor2", "Dristor 2", 1055, 445, "left"],
  ["crangasi", "Crângași", 410, 330, "left"],
  ["poenaru", "Petrache Poenaru", 410, 390, "left"],
  ["grozavesti", "Grozăvești", 465, 445, "left"],
  ["eroilor", "Eroilor", 515, 495, "above"],
  ["izvor", "Izvor", 630, 495, "above"],
  ["timpuri", "Timpuri Noi", 850, 495, "above"],
  ["bravu", "Mihai Bravu", 950, 495, "below"],
  ["dristor1", "Dristor 1", 1055, 495, "below"],
  ["grigorescu", "Nicolae Grigorescu", 1135, 575, "below"],
  ["titan", "Titan", 1195, 515, "right"],
  ["georgian", "Costin Georgian", 1195, 445, "right"],
  ["republica", "Republica", 1195, 375, "right"],
  ["pantelimon", "Pantelimon", 1260, 310, "above"],
  ["preciziei", "Preciziei", 60, 495, "above"],
  ["pacii", "Păcii", 150, 495, "below"],
  ["gorjului", "Gorjului", 240, 495, "above"],
  ["lujerului", "Lujerului", 330, 495, "below"],
  ["politehnica", "Politehnica", 420, 495, "below"],
  ["decembrie", "1 Decembrie 1918", 1200, 640, "above"],
  ["teclu", "Nicolae Teclu", 1270, 710, "right"],
  ["saligny", "Anghel Saligny", 1270, 775, "right"],
  ["raul", "Râul Doamnei", 75, 850, "below"],
  ["brancusi", "Constantin Brâncuși", 75, 770, "left"],
  ["romancierilor", "Romancierilor", 180, 770, "above"],
  ["ialomitei", "Valea Ialomiței", 75, 690, "left"],
  ["parc", "Parc Drumul Taberei", 255, 695, "left"],
  ["vladimirescu", "Tudor Vladimirescu", 320, 630, "left"],
  ["favorit", "Favorit", 385, 630, "below"],
  ["orizont", "Orizont", 450, 630, "above"],
  ["academia", "Academia Militară", 515, 565, "right"],
];

export const linePaths: { line: LineId; stops: string[] }[] = [
  {
    line: "M1",
    stops: [
      "dristor2",
      "muncii",
      "iancului",
      "obor",
      "stefan",
      "victoriei",
      "gara",
      "basarab",
      "crangasi",
      "poenaru",
      "grozavesti",
      "eroilor",
      "izvor",
      "unirii",
      "timpuri",
      "bravu",
      "dristor1",
      "grigorescu",
      "titan",
      "georgian",
      "republica",
      "pantelimon",
    ],
  },
  {
    line: "M2",
    stops: [
      "pipera",
      "vlaicu",
      "aviatorilor",
      "victoriei",
      "romana",
      "universitate",
      "unirii",
      "tineretului",
      "revolutiei",
      "brancoveanu",
      "sudului",
      "aparatori",
      "leonida",
      "berceni",
      "arghezi",
    ],
  },
  {
    line: "M3",
    stops: [
      "preciziei",
      "pacii",
      "gorjului",
      "lujerului",
      "politehnica",
      "eroilor",
      "izvor",
      "unirii",
      "timpuri",
      "bravu",
      "dristor1",
      "grigorescu",
      "decembrie",
      "teclu",
      "saligny",
    ],
  },
  {
    line: "M4",
    stops: [
      "straulesti",
      "laminorului",
      "bazilescu",
      "jiului",
      "1mai",
      "grivita",
      "basarab",
      "gara",
    ],
  },
  {
    line: "M5",
    stops: [
      "raul",
      "brancusi",
      "romancierilor",
      "parc",
      "vladimirescu",
      "favorit",
      "orizont",
      "academia",
      "eroilor",
    ],
  },
  { line: "M5", stops: ["ialomitei", "romancierilor"] },
];
export const networkRevision = snapshot.revisionId;
export const serviceDate = snapshot.serviceDate;
const canonicalName = (name: string) => name.normalize("NFD").replace(/\p{Diacritic}/gu, "").toLowerCase();
const complexes = new Map(snapshot.complexes.map((item) => [canonicalName(item.name), item]));
const siteById = new Map(snapshot.sites.map((item) => [item.id, item]));
export const stations: Station[] = stationRows.map(([id, name, x, y, label]) => {
  const siteId = id === "dristor1" ? "site:dristor-1" : id === "dristor2" ? "site:dristor-2" : null;
  const complex = complexes.get(siteId ? "dristor" : canonicalName(name));
  const position = (siteId ? siteById.get(siteId)?.location : complex?.location)
    ?? (id === "gara" ? siteById.get("site:gara-de-nord-1")?.location : null);
  if (!complex || !position) throw new Error("Unmapped station in MetroAccess layout: " + name);
  return { id, name, x, y, lat: position.latitude, lng: position.longitude, label,
    complexId: complex.id, siteId,
    lines: lineIds.filter((line) => linePaths.some((p) => p.line === line && p.stops.includes(id))) };
});
const byComplex = new Map(stations.filter((station) => !station.siteId).map((station) => [station.complexId, station.id]));
const bySite = new Map(stations.filter((station) => station.siteId).map((station) => [station.siteId, station.id]));
export const stopMap = new Map(snapshot.stops.map((stop) => [
  stop.id, stop.siteIds.map((id) => bySite.get(id)).find(Boolean) ?? byComplex.get(stop.complexId),
]));
export const validatedSegments = snapshot.segments;

export const stationById = Object.fromEntries(stations.map((s) => [s.id, s])) as Record<
  string,
  Station
>;
export const normalize = (s: string) =>
  s
    .normalize("NFD")
    .replace(/[\u0300-\u036f]/g, "")
    .toLowerCase()
    .trim();

export type RouteLeg = { line: LineId; stops: string[]; sourceStops?: string[]; direction: string; walking?: boolean; pattern?: string | null; transfer?: {from: string; to: string; fareReentry: boolean} };
export type Route = {
  legs: RouteLeg[];
  minutes?: number;
  transfers: number;
  stops: number;
  key: string;
};

