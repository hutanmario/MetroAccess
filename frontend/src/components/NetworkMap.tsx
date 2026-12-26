import { useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import L from "leaflet";
import {
  lineIds,
  lineInfo,
  linePaths,
  stationById,
  stations,
  type LineId,
  type Route,
} from "../metro";
import { Icon } from "./Icons";

type Props = {
  origin: string;
  destination: string;
  activeField: "origin" | "destination" | null;
  route?: Route;
  onStation: (id: string) => void;
};

const diagramBounds: L.LatLngBoundsExpression = [
  [-1040, -130],
  [20, 1430],
];
const diagramPoint = (id: string): L.LatLngTuple => [-stationById[id].y, stationById[id].x];
const cityPoint = (id: string): L.LatLngTuple => [stationById[id].lat, stationById[id].lng];
function mapFrame(host: HTMLElement) {
  const mobile = window.innerWidth <= 700;
  const panel = host.closest(".workspace")?.querySelector<HTMLElement>(".side-panel");
  const left =
    !mobile && panel
      ? Math.ceil(panel.getBoundingClientRect().right - host.getBoundingClientRect().left + 20)
      : 18;
  return {
    paddingTopLeft: L.point(left, mobile ? 130 : 96),
    paddingBottomRight: L.point(mobile ? 62 : 72, mobile ? 110 : 82),
  };
}
const shared = new Set([
  "eroilor",
  "izvor",
  "unirii",
  "timpuri",
  "bravu",
  "dristor1",
  "grigorescu",
]);

function Diagram({
  origin,
  destination,
  route,
  highlighted,
  onStation,
  svg,
}: Props & { svg: SVGSVGElement; highlighted: LineId | null }) {
  const activeStops = new Set(route?.legs.flatMap((l) => l.stops));
  const transfers = new Set(route?.legs.slice(1).map((l) => l.stops[0]));
  const isMuted = (line: LineId) => (highlighted ? highlighted !== line : Boolean(route));
  const segment = (a: string, b: string, line: LineId) => {
    if (line === "M5" && (a === "ialomitei" || b === "ialomitei")) return "M75,690H100L180,770";
    const first = stationById[a],
      last = stationById[b];
    const offset = line === "M3" && shared.has(a) && shared.has(b) ? 9 : 0;
    const m4offset = line === "M4" && a === "basarab" && b === "gara" ? 9 : 0;
    return `M${first.x},${first.y + offset + m4offset}L${last.x},${last.y + offset + m4offset}`;
  };
  return createPortal(
    <>
      <title>Schema rețelei Metrorex M1–M5</title>
      <g className="map-landmarks" aria-hidden="true">
        <path
          className="river"
          d="M285 315 365 395 455 485 555 515 635 555 735 555 835 585 1005 755 1120 790"
        />
        <text x="880" y="635" transform="rotate(32 880 635)">
          DÂMBOVIȚA
        </text>
        <path className="park-shape" d="M595 90h68l35 35v54h-80l-23-24z" />
        <text x="641" y="143" textAnchor="middle">
          HERĂSTRĂU
        </text>
        <path className="park-shape" d="M965 620h100l35 35v80h-135z" />
        <text x="1027" y="685" textAnchor="middle">
          IOR
        </text>
        <text className="district" x="230" y="900">
          DRUMUL TABEREI
        </text>
        <text className="district" x="1020" y="865">
          BUCUREȘTI
        </text>
      </g>
      <g className="network-lines" aria-hidden="true">
        {linePaths.map((p, n) => (
          <g key={`${p.line}-${n}`} opacity={isMuted(p.line) ? 0.2 : 1}>
            {p.stops.slice(1).map((id, i) => (
              <path key={id} d={segment(p.stops[i], id, p.line)} stroke={lineInfo[p.line].color} />
            ))}
          </g>
        ))}
        <path className="walking-connection" d="M1055 445V495" />
        {route?.legs.map((leg, i) => (
          <g key={i} data-route-line={leg.line}>
            {leg.stops.slice(1).map((id, j) => (
              <path
                key={id}
                className={leg.walking ? "walking-connection" : ""}
                data-from={leg.stops[j]}
                data-to={id}
                data-source-from={leg.sourceStops?.[j]}
                data-source-to={leg.sourceStops?.[j + 1]}
                d={segment(leg.stops[j], id, leg.line)}
                stroke={lineInfo[leg.line].color}
              />
            ))}
          </g>
        ))}
      </g>
      <g className="map-line-signs" aria-hidden="true">
        {(
          [
            ["M1", 1300, 265],
            ["M2", 745, 16],
            ["M3", 28, 495],
            ["M4", 92, 70],
            ["M5", 75, 904],
          ] as [LineId, number, number][]
        ).map(([line, x, y]) => (
          <g
            key={line}
            transform={`translate(${x},${y})`}
            opacity={highlighted && line !== highlighted ? 0.3 : 1}
          >
            <rect x="-22" y="-14" width="44" height="28" rx="3" fill={lineInfo[line].color} />
            <text textAnchor="middle" dominantBaseline="central" fill={lineInfo[line].text}>
              {line}
            </text>
          </g>
        ))}
      </g>
      {stations.map((s) => {
        const selected = s.id === origin || s.id === destination;
        const transfer = transfers.has(s.id);
        const hub = s.lines.length > 1 && s.id !== "gara";
        const faded = highlighted
          ? !s.lines.includes(highlighted)
          : route && !activeStops.has(s.id) && !selected;
        const labelAdjustments: Record<
          string,
          { dx: number; dy: number; anchor: "start" | "end" | "middle" }
        > = {
          victoriei: { dx: -16, dy: -23, anchor: "end" },
          politehnica: { dx: 0, dy: 48, anchor: "middle" },
          grigorescu: { dx: -18, dy: 9, anchor: "end" },
          ialomitei: { dx: 0, dy: -20, anchor: "middle" },
          parc: { dx: 18, dy: 21, anchor: "start" },
        };
        const adjusted = labelAdjustments[s.id];
        const dx = adjusted?.dx ?? (s.label === "left" ? -17 : s.label === "right" ? 17 : 0);
        const dy = adjusted?.dy ?? (s.label === "above" ? -20 : s.label === "below" ? 31 : 6);
        return (
          <g
            key={s.id}
            className={`map-station ${selected ? "is-selected" : ""} ${hub ? "is-hub" : ""} ${transfer ? "is-transfer" : ""}`}
            data-station={s.id}
            data-transfer={transfer || undefined}
            role="button"
            tabIndex={0}
            aria-label={`${s.name}, ${s.lines.join(", ")}${s.id === origin ? ", plecare" : s.id === destination ? ", destinație" : ""}${transfer ? ", schimb" : ""}`}
            onMouseDown={(e) => {
              // Prevent SVG focus scrolling between touch-generated mouse down/up.
              e.preventDefault();
            }}
            onClick={(e) => {
              e.stopPropagation();
              onStation(s.id);
            }}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                e.stopPropagation();
                onStation(s.id);
              }
            }}
            style={{ opacity: faded ? 0.35 : 1 }}
          >
            <circle className="station-hit" cx={s.x} cy={s.y} r="23" />
            {transfer && <circle className="transfer-ring" cx={s.x} cy={s.y} r="12" />}
            {selected && <circle className="selection-ring" cx={s.x} cy={s.y} r="17" />}
            <circle className="station-dot" cx={s.x} cy={s.y} r={selected ? 10 : hub ? 8 : 5.5} />
            {hub && !selected && <circle className="hub-inner" cx={s.x} cy={s.y} r="3" />}
            <text
              className="station-name"
              x={s.x + dx}
              y={s.y + dy}
              textAnchor={
                adjusted?.anchor ??
                (s.label === "left" ? "end" : s.label === "right" ? "start" : "middle")
              }
            >
              {s.name}
            </text>
            {selected && (
              <g className="endpoint-tag" transform={`translate(${s.x},${s.y - 43})`}>
                <rect x="-16" y="-14" width="32" height="28" rx="4" />
                <text textAnchor="middle" dominantBaseline="central">
                  {s.id === origin ? "A" : "B"}
                </text>
              </g>
            )}
          </g>
        );
      })}
    </>,
    svg,
  );
}

export default function NetworkMap(props: Props) {
  const {
    origin,
    destination,
    route,
    onStation,
    activeField,
  } = props;
  const [mode, setMode] = useState<"diagram" | "city">("diagram");
  const [highlighted, setHighlighted] = useState<LineId | null>(null);
  const [svg, setSvg] = useState<SVGSVGElement | null>(null);
  const [tileError, setTileError] = useState(false);
  const [tileAttempt, setTileAttempt] = useState(0);
  const [zoom, setZoom] = useState(0);
  const host = useRef<HTMLDivElement>(null);
  const map = useRef<L.Map | null>(null);
  const markers = useRef<L.LayerGroup | null>(null);
  const onStationRef = useRef(onStation);
  onStationRef.current = onStation;

  useEffect(() => {
    if (!host.current) return;
    setSvg(null);
    setTileError(false);
    const instance = L.map(host.current, {
      crs: mode === "diagram" ? L.CRS.Simple : L.CRS.EPSG3857,
      zoomControl: false,
      // Leaflet's delayed CSS zoom completion can outlive a screen or map-mode change.
      zoomAnimation: false,
      attributionControl: mode === "city",
      minZoom: mode === "diagram" ? -2 : 10,
      maxZoom: mode === "diagram" ? 1.5 : 17,
      zoomSnap: mode === "diagram" ? 0.1 : 1,
      zoomDelta: mode === "diagram" ? 0.35 : 1,
      scrollWheelZoom: true,
    });
    map.current = instance;
    const frame = mapFrame(host.current);
    const usableWidth =
      host.current.clientWidth - frame.paddingTopLeft.x - frame.paddingBottomRight.x;
    instance.on("zoomend", () => setZoom(instance.getZoom()));
    if (mode === "diagram") {
      const node = document.createElementNS("http://www.w3.org/2000/svg", "svg");
      node.setAttribute("viewBox", "-130 -20 1560 1060");
      node.setAttribute("class", "network-svg");
      L.svgOverlay(node, diagramBounds, { interactive: true }).addTo(instance);
      instance.fitBounds(
        window.innerWidth <= 700
          ? [
              [-690, 420],
              [-160, 1020],
            ]
          : usableWidth < 760
            ? [
                [-800, 310],
                [-130, 1230],
              ]
            : diagramBounds,
        frame,
      );
      setSvg(node);
    } else {
      instance.attributionControl.setPrefix(false);
      const tiles = L.tileLayer("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png", {
        attribution:
          'Date: &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noreferrer">OpenStreetMap</a>, SRTM · Stil: &copy; <a href="https://opentopomap.org" target="_blank" rel="noreferrer">OpenTopoMap</a> (<a href="https://creativecommons.org/licenses/by-sa/3.0/" target="_blank" rel="noreferrer">CC-BY-SA</a>)',
        subdomains: "abc",
        maxZoom: 17,
      }).addTo(instance);
      tiles.on("tileerror", () => setTileError(true));
      instance.fitBounds(L.latLngBounds(stations.map((s) => [s.lat, s.lng] as L.LatLngTuple)), {
        ...frame,
      });
      markers.current = L.layerGroup().addTo(instance);
    }
    const resize = new ResizeObserver(() => instance.invalidateSize());
    resize.observe(host.current);
    setZoom(instance.getZoom());
    return () => {
      resize.disconnect();
      instance.remove();
      map.current = null;
      markers.current = null;
    };
  }, [mode, tileAttempt]);

  useEffect(() => {
    if (mode !== "city" || !map.current || !markers.current) return;
    const layer = markers.current;
    layer.clearLayers();
    for (const { line, stops } of linePaths) {
      const dim = highlighted ? highlighted !== line : Boolean(route);
      L.polyline(stops.map(cityPoint), {
        color: lineInfo[line].color,
        weight: line === "M1" ? 7 : line === "M3" ? 3 : 4,
        opacity: dim ? 0.2 : 0.9,
        interactive: false,
      } as L.PolylineOptions).addTo(layer);
    }
    for (const leg of route?.legs ?? [])
      L.polyline(leg.stops.map(cityPoint), {
        color: lineInfo[leg.line].color,
        weight: 6,
        opacity: 1,
        dashArray: leg.walking ? "4 6" : undefined,
        interactive: false,
      }).addTo(layer);
    const activeStops = new Set(route?.legs.flatMap((l) => l.stops));
    const transferStations = new Set(route?.legs.slice(1).map((l) => l.stops[0]));
    for (const station of stations) {
      const selected = station.id === origin || station.id === destination;
      const transfer = transferStations.has(station.id);
      const dim = highlighted
        ? !station.lines.includes(highlighted)
        : Boolean(route && !activeStops.has(station.id) && !selected);
      const marker = L.marker([station.lat, station.lng], {
        icon: L.divIcon({
          className: `geo-station ${selected ? "selected" : ""} ${transfer ? "is-transfer" : ""}`,
          html: `<span class="geo-dot" style="border-color:${lineInfo[station.lines[0]].color}">${selected ? (station.id === origin ? "A" : "B") : ""}</span>`,
          iconSize: [44, 44],
          iconAnchor: [22, 22],
        }),
        title: station.name,
        alt: station.name,
        keyboard: true,
        opacity: dim ? 0.3 : 1,
      }).addTo(layer);
      marker
        .getElement()
        ?.setAttribute(
          "aria-label",
          `${station.name}, ${station.lines.join(", ")}${transfer ? ", schimb" : ""}`,
        );
      if (transfer) marker.getElement()?.setAttribute("data-transfer", "true");
      marker.on("click", () => onStationRef.current(station.id));
      const priorityLabel =
        ["victoriei", "basarab", "gara", "eroilor", "unirii", "dristor1", "grigorescu"].includes(
          station.id,
        ) ||
        [
          "straulesti",
          "gara",
          "pipera",
          "arghezi",
          "pantelimon",
          "dristor2",
          "preciziei",
          "saligny",
          "raul",
          "ialomitei",
        ].includes(station.id);
      const leftLabel =
        station.id === "basarab" || station.id === "dristor2" || station.id === "ialomitei";
      marker.bindTooltip(station.name, {
        permanent: selected || (!dim && (zoom >= 15 || priorityLabel)),
        direction: leftLabel ? "left" : "right",
        offset: [leftLabel ? -12 : 12, 0],
        className: "city-tooltip",
      });
    }
  }, [
    mode,
    origin,
    destination,
    highlighted,
    route,
    zoom,
    tileAttempt,
  ]);

  const fit = () => {
    const instance = map.current;
    if (!instance || !host.current) return;
    const frame = mapFrame(host.current);
    const ids = route
      ? [...new Set(route.legs.flatMap((l) => l.stops))]
      : highlighted
        ? stations.filter((s) => s.lines.includes(highlighted)).map((s) => s.id)
        : [origin, destination].filter(Boolean);
    if (!ids.length) {
      instance.fitBounds(
        mode === "diagram"
          ? diagramBounds
          : L.latLngBounds(stations.map((s) => [s.lat, s.lng] as L.LatLngTuple)),
        frame,
      );
    } else {
      const points = ids.map(mode === "diagram" ? diagramPoint : cityPoint);
      instance.fitBounds(L.latLngBounds(points).pad(0.3), {
        ...frame,
        maxZoom: mode === "diagram" ? 0.4 : 15,
      });
    }
  };

  return (
    <section
      className="map-panel"
      data-mode={mode}
      aria-label="Hartă interactivă"
    >
      <div className="map-mode" role="group" aria-label="Tipul hărții">
        <button aria-pressed={mode === "diagram"} onClick={() => setMode("diagram")}>
          <Icon name="layers" size={17} />
          Schemă
        </button>
        <button aria-pressed={mode === "city"} onClick={() => setMode("city")}>
          <Icon name="map" size={17} />
          Oraș
        </button>
      </div>
      <div className="map-canvas">
        <div
          className="leaflet-host"
          ref={host}
          aria-label={
            mode === "diagram"
              ? "Schema M1–M5. Deplasează și mărește harta."
              : "Harta geografică a stațiilor Metrorex."
          }
        />
        {svg && mode === "diagram" && <Diagram {...props} highlighted={highlighted} svg={svg} />}
        {highlighted && (
          <div className="map-caption">
            <>
              <strong>{highlighted}</strong> {lineInfo[highlighted].name}
              <button onClick={() => setHighlighted(null)} aria-label="Arată toate magistralele">
                <Icon name="close" size={16} />
              </button>
            </>
          </div>
        )}
        <div className="map-controls">
          <button
            aria-label="Mărește harta"
            title="Mărește harta"
            onClick={() => map.current?.zoomIn()}
            disabled={zoom >= (mode === "diagram" ? 1.5 : 17)}
          >
            +
          </button>
          <button
            aria-label="Micșorează harta"
            title="Micșorează harta"
            onClick={() => map.current?.zoomOut()}
            disabled={zoom <= (mode === "diagram" ? -2 : 10)}
          >
            −
          </button>
          <button
            aria-label={route ? "Arată tot traseul" : "Încadrează harta"}
            title={route ? "Arată tot traseul" : "Încadrează harta"}
            onClick={fit}
          >
            <Icon name="expand" size={18} />
          </button>
        </div>
        {tileError && mode === "city" && (
          <div className="tile-error" role="status">
            <Icon name="info" size={18} />
            <span>Fundalul hărții nu este disponibil. Stațiile rămân vizibile.</span>
            <button onClick={() => setTileAttempt((v) => v + 1)}>Reîncearcă</button>
          </div>
        )}
        <div className="map-bottom-note">
          {activeField && (
            <span className="map-hint">
              <span className={`point-symbol ${activeField === "destination" ? "square" : ""}`} />
              {activeField === "origin" ? "Alege plecarea" : "Alege destinația"}
            </span>
          )}
          {mode === "city" && (
            <span className="map-type-note">Legături orientative între stații</span>
          )}
        </div>
      </div>
      <footer className="map-footer">
        <div className="line-legend" role="group" aria-label="Evidențiază o magistrală">
          {lineIds.map((line) => (
            <button
              key={line}
              aria-pressed={highlighted === line}
              title={lineInfo[line].name}
              onClick={() => setHighlighted(highlighted === line ? null : line)}
            >
              <span style={{ background: lineInfo[line].color }} />
              {line}
            </button>
          ))}
        </div>
      </footer>
    </section>
  );
}
