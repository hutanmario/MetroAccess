import {
  lazy,
  Suspense,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Icon, MetrorexLogo } from "./components/Icons";
import {
  lineInfo,
  normalize,
  serviceDate,
  stationById,
  stations,
  type LineId,
} from "./metro";

import { durationText, getRoutes, mapRoute, objectives, getStationMap,
  type DisplayRoute, type Objective, type RouteResult, type StationMapIndex } from "./api";

type Field = "origin" | "destination";
const NetworkMap = lazy(() => import("./components/NetworkMap"));
type ModalType = "station" | "settings" | "route" | "about" | null;
function LineBadge({ line }: { line: LineId }) {
  return (
    <span
      className="line-badge"
      style={{ background: lineInfo[line].color, color: lineInfo[line].text }}
    >
      {line}
    </span>
  );
}

function searchOutcome(result: RouteResult) {
  switch (result.outcome) {
    case "SEARCH_INCOMPLETE": return "Căutarea a fost parțială";
    case "NO_MARKED_ROUTE": return "Niciun traseu în modul «Doar stații marcate»";
    default: return "Nu am găsit o conexiune cu opțiunile alese";
  }
}

function goalsText(route: DisplayRoute | undefined, requested: Objective) {
  return route && route.source.objectiveApplied !== requested
    ? "Criteriul cerut nu este disponibil. Ordonare: " + objectives[route.source.objectiveApplied]
    : route ? objectives[route.source.objectiveApplied] : "";
}

function RouteEvidence({route, result}: {route: DisplayRoute; result: RouteResult}) {
  const warnings = route.source.warnings;
  const diagnostics = result.diagnostics.filter((item) => !warnings.some((warning) => warning.code === item.code && warning.entityId === item.entityId));
  const refs = [...new Set([...route.source.steps.flatMap((step) => step.evidenceRefs), ...warnings.flatMap((item) => item.evidenceRefs)])];
  return <>
    {warnings.map((item) => <p className="fine-print" key={item.code + item.entityId}>{item.message}</p>)}
    <details className="evidence-row"><summary>Explicații și surse</summary>
      {diagnostics.map((item) => <p key={item.code + item.entityId}>{item.message}</p>)}
      <ul>{refs.map((id) => {
        const evidence = result.evidence[id];
        return evidence && <li key={id}>{evidence.sourceUrl ? <a href={evidence.sourceUrl} target="_blank" rel="noreferrer">{evidence.sourceId}</a> : evidence.sourceId} · {evidence.locator}</li>;
      })}</ul>
    </details>
  </>;
}

function StationField({
  kind,
  value,
  active,
  onActive,
  onSelect,
  onEdit,
}: {
  kind: Field;
  value: string;
  active: boolean;
  onActive: () => void;
  onSelect: (id: string) => void;
  onEdit: () => void;
}) {
  const [query, setQuery] = useState(value ? stationById[value].name : "");
  const [open, setOpen] = useState(false);
  const [cursor, setCursor] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const editing = useRef(false);
  useEffect(() => {
    if (value) setQuery(stationById[value].name);
    else if (!editing.current) setQuery("");
    editing.current = false;
  }, [value]);
  useEffect(() => {
    if (!active) setOpen(false);
  }, [active]);
  const matches = stations
    .filter((s) => normalize(s.name).includes(normalize(query)))
    .sort(
      (a, b) =>
        Number(normalize(b.name).startsWith(normalize(query))) -
        Number(normalize(a.name).startsWith(normalize(query))),
    )
    .slice(0, 6);
  const show =
    open && active && Boolean(query.trim()) && (!value || query !== stationById[value]?.name);
  const choose = (id: string) => {
    setQuery(stationById[id].name);
    setOpen(false);
    onSelect(id);
    input.current?.blur();
  };
  return (
    <div
      className="station-field"
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node)) setOpen(false);
      }}
    >
      <label htmlFor={kind}>{kind === "origin" ? "Plecare" : "Destinație"}</label>
      <div className={`input-wrap ${active ? "active" : ""}`}>
        <span className={`point-symbol ${kind === "destination" ? "square" : ""}`} />
        <input
          id={kind}
          ref={input}
          placeholder={kind === "origin" ? "De unde pleci?" : "Unde vrei să ajungi?"}
          autoComplete="off"
          role="combobox"
          aria-autocomplete="list"
          aria-expanded={show}
          aria-controls={`${kind}-suggestions`}
          aria-activedescendant={
            show && matches[cursor] ? `${kind}-option-${matches[cursor].id}` : undefined
          }
          value={query}
          onFocus={() => {
            onActive();
            setOpen(true);
          }}
          onChange={(e) => {
            editing.current = true;
            setQuery(e.target.value);
            onEdit();
            setOpen(true);
            setCursor(0);
          }}
          onKeyDown={(e) => {
            if (e.key === "Escape") {
              setOpen(false);
              e.stopPropagation();
            }
            if (e.key === "ArrowDown") {
              e.preventDefault();
              setOpen(true);
              setCursor((i) => Math.min(i + 1, matches.length - 1));
            }
            if (e.key === "ArrowUp") {
              e.preventDefault();
              setCursor((i) => Math.max(0, i - 1));
            }
            if (e.key === "Enter" && show && matches[cursor]) {
              e.preventDefault();
              choose(matches[cursor].id);
            }
          }}
        />
        {query ? (
          <button
            className="clear-input"
            aria-label={`Șterge ${kind === "origin" ? "plecarea" : "destinația"}`}
            onClick={() => {
              editing.current = true;
              setQuery("");
              onEdit();
              input.current?.focus();
            }}
          >
            <Icon name="close" size={16} />
          </button>
        ) : (
          <Icon name="search" size={18} />
        )}
      </div>
      {show && (
        <div className="suggestions" id={`${kind}-suggestions`} role="listbox" aria-label="Stații">
          {matches.length ? (
            matches.map((s, i) => (
              <button
                type="button"
                role="option"
                aria-selected={cursor === i}
                id={`${kind}-option-${s.id}`}
                key={s.id}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setCursor(i)}
                onClick={() => choose(s.id)}
              >
                <Icon name="train" size={17} />
                <span>{s.name}</span>
                <span className="suggestion-lines">
                  {s.lines.map((l) => (
                    <LineBadge key={l} line={l} />
                  ))}
                </span>
              </button>
            ))
          ) : (
            <p className="no-matches">
              Nu am găsit stația. Încearcă alt nume, cu sau fără diacritice.
            </p>
          )}
        </div>
      )}
    </div>
  );
}

function RouteTimeline({ route, detailed = false }: { route: DisplayRoute; detailed?: boolean }) {
  return (
    <div className={`route-timeline ${detailed ? "detailed" : ""}`}>
      {route.legs.map((leg, i) => (
        <div
          className={`route-leg ${leg.walking ? "walking-leg" : ""}`}
          key={`${leg.line}-${i}`}
          style={{ "--line-color": lineInfo[leg.line].color } as React.CSSProperties}
        >
          {leg.transfer && !leg.walking && (
            <div className="transfer-note">
              <Icon name="swap" size={17} />
              <div>
                <strong>{route.legs[i - 1]?.line === leg.line ? "Schimbă trenul la" : "Schimbă la"} {stationById[leg.stops[0]].name}</strong>
                {leg.transfer.fareReentry && <span>Ieșire și revalidare necesare</span>}
              </div>
            </div>
          )}
          <div className="leg-start">
            <span className="rail-node" />
            <strong>{stationById[leg.stops[0]].name}</strong>
          </div>
          <div className="leg-ride">
            <div className="leg-direction">
              {leg.walking ? <Icon name="walk" size={19} /> : <LineBadge line={leg.line} />}
              <strong>
                {leg.walking ? "Schimb între amplasamente" : leg.direction ? `Direcția ${leg.direction}` : "Direcție indisponibilă"}
              </strong>
            </div>
            <p>
              {leg.walking
                ? leg.transfer?.fareReentry ? "Ieșire și revalidare necesare" : "Parcurs interior neverificat"
                : (leg.stops.length - 1) + (leg.stops.length === 2 ? " segment" : " segmente")}
            </p>
            {detailed && leg.stops.length > 2 && (
              <details>
                <summary>Vezi stațiile intermediare</summary>
                <ul>
                  {leg.stops.slice(1, -1).map((id) => (
                    <li key={id}>{stationById[id].name}</li>
                  ))}
                </ul>
              </details>
            )}
          </div>
          <div className="leg-end">
            <span className="rail-node" />
            <strong>{stationById[leg.stops[leg.stops.length - 1]].name}</strong>
          </div>
        </div>
      ))}
    </div>
  );
}

function StationContent({
  station,
  index,
  onChoose,
}: {
  station: string;
  index: StationMapIndex | null;
  onChoose: (field: Field) => void;
}) {
  const s = stationById[station];
  const marker = index?.statuses[s.complexId];
  const labels = { YES: "Marcată pe hartă", NO: "Fără marcaj pe hartă", UNKNOWN: "Marcaj nedeterminabil" };
  return (
    <div className="dialog-body station-detail">
      <div className="station-lines">
        {s.lines.map((line) => (
          <LineBadge key={line} line={line} />
        ))}
        <span>Magistrale în această stație</span>
      </div>
      <div className="station-actions">
        <button className="secondary-button" onClick={() => onChoose("origin")}>
          <span className="point-symbol" />
          Plecare de aici
        </button>
        <button className="secondary-button" onClick={() => onChoose("destination")}>
          <span className="point-symbol square" />
          Destinație aici
        </button>
      </div>
      {station === "gara" && (
        <p className="station-interchange-note">
          <Icon name="info" size={17} />
          Pentru schimbul M1–M4 în interiorul zonei de acces, folosește stația Basarab.
        </p>
      )}
      <section className="station-section">
        <div className="section-heading">
          <Icon name="accessibility" />
          <h3>Marcaj de accesibilitate</h3>
        </div>
        <p className="station-marker-label">{marker ? labels[marker] : "Marcajul nu este disponibil momentan"}</p>
        <p>Indicatorul preia simbolul de pe harta Metrorex la nivelul stației. Absența simbolului nu confirmă că stația este inaccesibilă.</p>
        {index && (
          <a className="text-link external-link" href={index.sourceUrl} target="_blank" rel="noreferrer">
            Harta oficială Metrorex <Icon name="arrow" size={16} />
          </a>
        )}
      </section>
    </div>
  );
}

function Modal({
  title,
  eyebrow,
  onClose,
  children,
  actions,
}: {
  title: string;
  eyebrow: string;
  onClose: () => void;
  children: ReactNode;
  actions?: ReactNode;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = dialog.current;
    const opener = document.activeElement;
    if (el && !el.open) el.showModal();
    return () => {
      if (el?.open) el.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);
  return (
    <dialog
      ref={dialog}
      className="dialog"
      aria-labelledby="dialog-title"
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget) {
          const r = e.currentTarget.getBoundingClientRect();
          if (
            e.clientX < r.left ||
            e.clientX > r.right ||
            e.clientY < r.top ||
            e.clientY > r.bottom
          )
            onClose();
        }
      }}
    >
      <header className="dialog-header">
        <div>
          <p className="eyebrow">{eyebrow}</p>
          <h2 id="dialog-title">{title}</h2>
        </div>
        <button className="icon-button" aria-label="Închide dialogul" onClick={onClose}>
          <Icon name="close" />
        </button>
      </header>
      {children}
      {actions && <footer className="dialog-actions">{actions}</footer>}
    </dialog>
  );
}

export default function App() {
  const [origin, setOrigin] = useState("");
  const [destination, setDestination] = useState("");
  const [activeField, setActiveField] = useState<Field | null>(null);
  const [status, setStatus] = useState<"planning" | "loading" | "results">("planning");
  const [alternative, setAlternative] = useState(0);
  const [error, setError] = useState("");
  const [modal, setModal] = useState<ModalType>(null);
  const [selectedStation, setSelectedStation] = useState("eroilor");
  const [panelOpen, setPanelOpen] = useState(true);
  const [objective, setObjective] = useState<Objective>("MIN_STOPS");
  const [alternativeCount, setAlternativeCount] = useState(2);
  const [avoidFareReentry, setAvoidFareReentry] = useState(true);
  const [markedStationsOnly, setMarkedStationsOnly] = useState(false);
  const [routes, setRoutes] = useState<DisplayRoute[]>([]);
  const [result, setResult] = useState<RouteResult | null>(null);
  const [serviceError, setServiceError] = useState(false);
  const request = useRef<AbortController | null>(null);
  const [stationIndex, setStationIndex] = useState<StationMapIndex | null>(null);
  useEffect(() => {
    const controller = new AbortController();
    getStationMap(controller.signal).then(setStationIndex).catch(() => {});
    return () => controller.abort();
  }, []);
  useEffect(() => () => request.current?.abort(), []);
  const route = routes[alternative];
  const chooseStation = (id: string, field: Field) => {
    request.current?.abort();
    if (field === "origin") {
      setOrigin(id);
    } else {
      setDestination(id);
    }
    setStatus("planning");
    setAlternative(0);
    setError("");
    setActiveField(field === "origin" && !destination ? "destination" : null);
  };
  const onStation = (id: string) => {
    if (activeField && status === "planning") {
      const finishing = activeField === "destination";
      chooseStation(id, activeField);
      if (finishing) setPanelOpen(true);
    } else {
      setSelectedStation(id);
      setModal("station");
    }
  };
  const calculate = async () => {
    setServiceError(false);
    if (!origin || !destination) {
      setError("Alege stația de plecare și destinația, din căutare sau de pe hartă.");
      return;
    }
    if (origin === destination) {
      setError("Pleci și ajungi în aceeași stație. Alege o destinație diferită.");
      return;
    }
    request.current?.abort();
    const controller = new AbortController();
    request.current = controller;
    const timeout = setTimeout(() => controller.abort("timeout"), 45_000);
    setError("");
    setRoutes([]);
    setResult(null);
    setActiveField(null);
    setStatus("loading");
    setAlternative(0);
    try {
      const response = await getRoutes(origin, destination, {
        objective, alternatives: alternativeCount, avoidFareReentry, markedStationsOnly,
      }, controller.signal);
      const mapped = response.routes.map(mapRoute);
      if (request.current !== controller || controller.signal.aborted) return;
      setResult(response);
      setRoutes(mapped);
      setStatus("results");
    } catch (error) {
      if (request.current !== controller || (controller.signal.aborted && controller.signal.reason !== "timeout")) return;
      setError(controller.signal.reason === "timeout"
        ? "Serviciul nu a răspuns la timp. Încearcă din nou."
        : error instanceof Error ? error.message : "Serviciul de rutare nu este disponibil.");
      setServiceError(true);
      setStatus("planning");
    } finally {
      clearTimeout(timeout);
    }
  };
  const reset = () => {
    setStatus("planning");
    setActiveField(null);
    setPanelOpen(true);
    setError("");
  };

  return (
    <main className="app-shell glass-shell">
      <header className="topbar">
        <div className="brand">
          <MetrorexLogo />
        </div>
        <div className="top-actions">
          <button
            className="icon-button header-info"
            aria-label="Despre aplicație și date"
            title="Despre aplicație și date"
            onClick={() => setModal("about")}
          >
            <Icon name="info" size={18} />
          </button>
          <button
              className="routing-options-button"
              onClick={() => setModal("settings")}
              aria-label="Opțiuni de rutare"
              title="Opțiuni de rutare"
            >
              <Icon name="details" size={20} />
          </button>
        </div>
      </header>
      <div className="workspace">
          <aside
            className={`side-panel ${panelOpen ? "open" : ""}`}
            aria-label="Planificarea călătoriei"
          >
            <div className="mobile-sheet-handle" />
            {status === "planning" && (
              <div className="planner panel-content">
                <div className="panel-heading">
                  <div>
                    <h1>Unde mergem?</h1>
                  </div>
                  <button
                    className="icon-button mobile-only"
                    aria-label="Restrânge panoul pentru a vedea harta"
                    onClick={() => setPanelOpen(false)}
                  >
                    <Icon name="chevron" />
                  </button>
                </div>
                <div className="planner-form">
                  <div className="journey-fields">
                    <StationField
                      kind="origin"
                      value={origin}
                      active={activeField === "origin"}
                      onActive={() => setActiveField("origin")}
                      onSelect={(id) => chooseStation(id, "origin")}
                      onEdit={() => {
                        setOrigin("");
                        setActiveField("origin");
                        setError("");
                      }}
                    />
                    <button
                      className="swap-button"
                      aria-label="Inversează plecarea și destinația"
                      title="Inversează stațiile"
                      onClick={() => {
                        setOrigin(destination);
                        setDestination(origin);
                        setActiveField(null);
                        setError("");
                      }}
                    >
                      <Icon name="swap" size={18} />
                    </button>
                    <StationField
                      kind="destination"
                      value={destination}
                      active={activeField === "destination"}
                      onActive={() => setActiveField("destination")}
                      onSelect={(id) => chooseStation(id, "destination")}
                      onEdit={() => {
                        setDestination("");
                        setActiveField("destination");
                        setError("");
                      }}
                    />
                  </div>
                  <button
                    className="map-selection-tip"
                    aria-label="Alege stațiile direct pe hartă"
                    onClick={() => {
                      setActiveField(activeField ?? (!origin ? "origin" : "destination"));
                      setPanelOpen(false);
                    }}
                  >
                    <Icon name="map" size={15} />
                    Alege pe hartă
                  </button>
                  {error && (
                    <div className="error-note" role="alert">
                      <Icon name="error" size={18} />
                      <span>{error}</span>
                    </div>
                  )}
                  <button className="routing-options-trigger" onClick={() => setModal("settings")}>
                    <span className="routing-options-icon">
                      <Icon name={markedStationsOnly ? "accessibility" : "details"} size={21} />
                    </span>
                    <span>
                      <strong>{objectives[objective]}</strong>
                      {markedStationsOnly && <small>Doar stații marcate</small>}
                    </span>
                    <Icon name="chevron" size={17} />
                  </button>
                </div>
              </div>
            )}
            {status === "loading" && (
              <div className="loading-state panel-content" role="status">
                <span className="loader" />
                <p className="eyebrow">UN MOMENT</p>
                <h2>Căutăm legăturile.</h2>
                <p>
                  Comparăm traseele din rețeaua de referință. Nu verificăm echipamente în timp real.
                </p>
                <div className="skeleton" />
                <div className="skeleton short" />
                <div className="skeleton tall" />
              </div>
            )}
            {status === "results" && (
              <div className="results panel-content">
                <div className="results-topline">
                  <button className="back-link" onClick={reset}>
                    <Icon name="back" size={16} />
                    Modifică stațiile
                  </button>
                  <button
                    className="icon-button mobile-only"
                    aria-label="Restrânge rezultatele pentru a vedea harta"
                    onClick={() => setPanelOpen(false)}
                  >
                    <Icon name="chevron" />
                  </button>
                </div>
                <div className="results-heading">
                  <p className="eyebrow">CĂLĂTORIA TA</p>
                  <h1>
                    {stationById[origin].name}
                    <span className="destination-heading">
                      <Icon name="arrow" size={22} />
                      {stationById[destination].name}
                    </span>
                  </h1>
                </div>
                <div className="estimate-note" role="status">
                  {markedStationsOnly && <p>Doar stații marcate</p>}
                  {result && routes.length > 0 && goalsText(route, objective)}
                  {result && !result.searchComplete && <p>Căutarea a fost parțială.</p>}
                </div>
                {route ? (
                  <>
                    {routes.length > 1 && (
                      <div
                        className="route-options"
                        role="group"
                        aria-label="Alternative de traseu"
                      >
                        {routes.map((r, i) => (
                          <button
                            key={r.key}
                            aria-pressed={alternative === i}
                            onClick={() => setAlternative(i)}
                          >
                            <strong>
                              {r.stops} <small>seg.</small>
                            </strong>
                            <span>
                              {r.transfers === 0
                                ? "Fără schimbări"
                                : `${r.transfers} ${r.transfers === 1 ? "schimbare" : "schimbări"}`}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                    <div className="route-total">
                      <strong>
                        {durationText(route.source.metrics.durationS)}
                      </strong>
                      <span>
                        {route.stops} segmente ·{" "}
                        {route.transfers
                          ? `${route.transfers} ${route.transfers === 1 ? "schimbare" : "schimbări"}`
                          : "direct"}
                      </span>
                    </div>
                    {result?.serviceDate && <p className="estimate-note">Rețea publicată · {result.serviceDate}</p>}
                    <RouteTimeline route={route} />
                  </>
                ) : (
                  <div className="empty-state">
                    <Icon name="error" size={30} />
                    <h2>{result ? searchOutcome(result) : "Nu am găsit o legătură."}</h2>
                    {result?.diagnostics.slice(0, 3).map((item) => <p key={item.code + item.entityId}>{item.message}</p>)}
                    <button className="primary-button" onClick={reset}>
                      Modifică stațiile
                    </button>
                  </div>
                )}
              </div>
            )}
            {(status === "planning" || (status === "results" && route)) && (
              <div className="planner-actions">
                {status === "planning" ? <button className="primary-button" onClick={calculate}>
                  {serviceError ? "Încearcă din nou" : "Găsește traseul"} <Icon name="arrow" size={19} />
                </button> : <button className="primary-button route-details-button" onClick={() => setModal("route")}>
                  Detalii traseu <Icon name="details" size={19} />
                </button>}
              </div>
            )}
            <footer className="panel-footer">
              <Icon name="info" size={15} />
              <span>Rețea publicată · {serviceDate}</span>
              <button aria-label="Despre datele din prototip" onClick={() => setModal("about")}>
                <Icon name="arrow" size={15} />
              </button>
            </footer>
          </aside>
        <div className="map-area">
          <Suspense
            fallback={
              <div className="map-loading" role="status">
                <span className="loader" />
                <p>Pregătim harta rețelei…</p>
              </div>
            }
          >
            <NetworkMap
              origin={origin}
              destination={destination}
              activeField={status === "planning" ? activeField : null}
              route={status === "results" ? route : undefined}
              onStation={onStation}
            />
          </Suspense>
          <button className="mobile-plan-button" onClick={() => setPanelOpen(true)}>
              <Icon name="search" size={18} />
              <span>
                {origin && destination
                  ? `${stationById[origin].name} → ${stationById[destination].name}`
                  : "Planifică o călătorie"}
              </span>
              <Icon name="chevron" size={17} />
          </button>
        </div>
      </div>
      {modal && (
        <Modal
          onClose={() => setModal(null)}
          actions={modal === "settings" || modal === "route" ? (
            <button className="primary-button" onClick={() => setModal(null)}>
              {modal === "settings" ? "Aplică opțiunile" : "Înapoi la hartă"}
              <Icon name={modal === "settings" ? "check" : "map"} size={18} />
            </button>
          ) : undefined}
          eyebrow={
            modal === "station"
              ? "INFORMAȚII STAȚIE"
              : modal === "settings"
                ? "PLANIFICAREA CĂLĂTORIEI"
                : modal === "route"
                  ? "CĂLĂTORIA TA"
                  : "TRANSPARENȚĂ ȘI ACCESIBILITATE"
          }
          title={
            modal === "station"
              ? stationById[selectedStation].name
              : modal === "settings"
                ? "Opțiuni de rutare"
                : modal === "route"
                  ? "Traseul, pas cu pas."
                  : "E bine să știi."
          }
        >
          {modal === "station" && (
            <StationContent
              station={selectedStation}
              index={stationIndex}
              onChoose={(field) => {
                chooseStation(selectedStation, field);
                setModal(null);
                setPanelOpen(true);
              }}
            />
          )}
          {modal === "settings" && (
            <div className="dialog-body">
              <div className="routing-settings">
                <label>Criteriu de ordonare
                  <select value={objective} onChange={(e) => { setObjective(e.target.value as Objective); request.current?.abort(); setStatus("planning"); }}>
                    {Object.entries(objectives).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                </label>
                <label>Alternative
                  <select value={alternativeCount} onChange={(e) => { setAlternativeCount(Number(e.target.value)); request.current?.abort(); setStatus("planning"); }}>
                    {[0, 1, 2].map((value) => <option key={value} value={value}>{value}</option>)}
                  </select>
                </label>
                <label><input type="checkbox" checked={avoidFareReentry} onChange={(e) => { setAvoidFareReentry(e.target.checked); request.current?.abort(); setStatus("planning"); }} /> Evită ieșirea și retaxarea</label>
                <div>
                  <label>
                    <input type="checkbox" checked={markedStationsOnly} aria-describedby="marked-stations-help"
                      onChange={(e) => { setMarkedStationsOnly(e.target.checked); request.current?.abort(); setStatus("planning"); }} />
                    Doar stații marcate
                  </label>
                  <p className="fine-print" id="marked-stations-help">Folosește simbolul scaunului rulant de pe harta Metrorex pentru urcare, coborâre și schimb. Accesul în timpul călătoriei rămâne neverificat.</p>
                </div>
              </div>
            </div>
          )}
          {modal === "route" && route && result && (
            <div className="dialog-body">
              <div className="detail-summary">
                <Icon name="clock" size={22} />
                <strong>{durationText(route.source.metrics.durationS)}</strong>
                <span>{route.stops} segmente</span>
              </div>
              <RouteTimeline route={route} detailed />
              <RouteEvidence route={route} result={result} />
            </div>
          )}
          {modal === "about" && (
            <div className="dialog-body about-content">
              <p className="dialog-intro">
                Un prototip pentru explorarea rețelei M1–M5, nu un serviciu de informare în timp
                real.
              </p>
              <h3>O rețea, două perspective</h3>
              <p>
                „Schemă” arată legăturile dintre stații. „Oraș” folosește o hartă OpenStreetMap /
                OpenTopoMap, cu poziții orientative ale centrelor de stație, nu intrări sau trasee
                pietonale validate. Selecțiile rămân aceleași în ambele moduri.
              </p>
              <h3>Simbolul de pe harta Metrorex</h3>
              <p>Fișa fiecărei stații arată dacă Metrorex o marchează cu simbolul scaunului rulant. Marcajul descrie harta și nu garantează un traseu accesibil.</p>
              <h3>Surse și limite</h3>
              <p>
                Rețeaua statică este bazată pe listele publice ale magistralelor M1–M5.
                Corespondențele sunt grupate pe schemă; Dristor 1 și 2 sunt distincte. Schimbul
                M1–M4 este modelat la Basarab. Datele nu sunt validate pentru utilizare
                operațională.
              </p>
              <div className="source-links">
                <a href={stationIndex?.sourceUrl ?? "https://www.metrorex.ro/"} target="_blank" rel="noreferrer">
                  Metrorex · informații oficiale
                  <Icon name="arrow" size={16} />
                </a>
                <a
                  href="https://en.wikipedia.org/wiki/Bucharest_Metro"
                  target="_blank"
                  rel="noreferrer"
                >
                  Rețeaua de referință
                  <Icon name="arrow" size={16} />
                </a>
              </div>
            </div>
          )}
        </Modal>
      )}
    </main>
  );
}
