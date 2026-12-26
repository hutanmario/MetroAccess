<h1 align="center">MetroAccess</h1>

<p align="center">
  <strong>Plan a trip across Bucharest’s five metro lines and compare stops and transfers.</strong>
</p>

<p align="center">
  <img alt="React 19" src="https://img.shields.io/badge/React-19-20232A?style=flat-square&amp;logo=react&amp;logoColor=white">
  <img alt="TypeScript 5" src="https://img.shields.io/badge/TypeScript-5-3178C6?style=flat-square&amp;logo=typescript&amp;logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Python-009688?style=flat-square&amp;logo=fastapi&amp;logoColor=white">
  <img alt="Neo4j Cypher" src="https://img.shields.io/badge/Neo4j-Cypher-4581C3?style=flat-square&amp;logo=neo4j&amp;logoColor=white">
</p>

<p align="center">
  <a href="#route-comparison">Route comparison</a> ·
  <a href="#product-tour">Product tour</a> ·
  <a href="#routing-model">Routing model</a> ·
  <a href="#run-locally">Run locally</a> ·
  <a href="#verification">Verification</a>
</p>

![MetroAccess desktop planner with the five color-coded metro lines and origin and destination controls](docs/images/01-planificator.png)

## Route comparison

From **Eroilor** to **Piața Victoriei**, would you change trains to travel one fewer stop? These are the first results returned by the bundled network for the same two endpoints.

| Preference | Segments | Train changes |
| --- | ---: | ---: |
| Fewest stops | 5 | 1 |
| Fewest transfers | 6 | 0 |

The planner can show up to two more distinct routes. Riders can cap transfers, avoid fare re-entry and request stations marked on the Metrorex map. The Romanian interface uses the same station identifiers as the API.

> **Data scope** · This is an independent planning prototype based on a November 2026 network snapshot. Map symbols describe published information. Lift availability, accessible paths inside a station and current disruptions require separate verification.

## Product tour

<table>
<tr>
<td width="50%"><img alt="Route highlighted on the network diagram" src="docs/images/02-traseu-aura.png"></td>
<td width="50%"><img alt="Journey instructions with a change of service" src="docs/images/03-detalii-traseu.png"></td>
</tr>
<tr><td><strong>Compare routes</strong><br>Trace the selected itinerary across line colors.</td><td><strong>Follow a journey</strong><br>Read boarding, direction and interchange instructions in order.</td></tr>
</table>

<details>
<summary><strong>Station information and mobile screens</strong></summary>
<p align="center"><img src="docs/images/04-marcaj-statie.png" width="760" alt="Station information panel showing the source map marker"></p>
<p align="center"><img src="docs/images/05-planificator-mobil.png" width="265" alt="Mobile planner with station controls"> <img src="docs/images/06-detalii-mobil.png" width="265" alt="Mobile turn-by-turn metro itinerary"></p>
</details>

## Routing model

A station can serve multiple lines. A service can share track with another train and then branch off. The graph keeps **stations, sites, stops and individual train calls** separate so a path has to follow a real sequence of calls.

```mermaid
flowchart LR
  UI[React planner] --> API[FastAPI]
  API -->|Local demo| S[Verified snapshot]
  S --> P[Python search]
  API -->|Database mode| G[Neo4j]
  G --> Q[Cypher search]
  P --> R[Routes and evidence]
  Q --> R
```

- **Boarding and transfers.** Each `NEXT_CALL` edge preserves train direction. A change requires a permitted transfer and valid boarding and alighting calls. This matters at Romancierilor, where the M5 branches meet.
- **Map markers.** With `markedStationsOnly`, the origin, destination and both sides of each transfer need a positive marker. An unmarked intermediate station is allowed while the rider stays on the train.
- **Missing metrics.** When time or distance is unavailable, the response explains the fallback to segment count. Unknown durations remain empty.
- **Consistent revisions.** The client build checks the topology digest. The backend verifies the revision and the evidence registry before routing.

[Python search](backend/app/routing/search.py) · [Cypher traversal](backend/app/routing/search.cypher) · [Graph projection](backend/app/database/topology_plan.py) · [API models](backend/app/routing/models.py)

## Run locally

Use Python 3.12 or newer, Node.js 24 and pnpm 10.34.3. The included snapshot runs without a Neo4j account. From the repository root, create a Python environment, activate it, then build the client.

```sh
python -m venv .venv
# macOS or Linux
source .venv/bin/activate
# Windows PowerShell users can activate with .\.venv\Scripts\Activate.ps1 instead
python -m pip install -r backend/requirements-test.txt
cd frontend
pnpm install --frozen-lockfile
npm run build
cd ..
python -m uvicorn backend.app.demo:app --host 127.0.0.1 --port 8000
```

Open the [planner](http://127.0.0.1:8000/) or [interactive API](http://127.0.0.1:8000/docs). In `POST /api/routes`, try this request, then change the objective to `MIN_TRANSFERS`.

```json
{
  "origin": {"kind": "COMPLEX", "id": "eroilor"},
  "destination": {"kind": "COMPLEX", "id": "piata-victoriei"},
  "objective": "MIN_STOPS",
  "alternatives": 2
}
```

For an existing, provisioned v3 graph, use a TLS-verified neo4j+s endpoint, configure a local `.env` using [the example](.env.example) and run `python -m uvicorn backend.app.main:app`. The [migration tools](backend/app/database) assume earlier revisions and audit records. A fresh clone should use `backend.app.demo`.

## Verification

```sh
python -m unittest discover -s backend/tests
cd frontend
npm test
# With the demo server running in another terminal
npm run test:api
```

The local checks replay [five recorded route controls](docs/topology-v3-api.json). The original [migration comparison](docs/topology-v3-parity.json) covered all **3,192 ordered pairs** of the 57 station complexes plus 48 variants. It recorded zero mismatches between the two graph revisions. The screenshots come from the original database-backed application.

## Network sources

The derived network combines the [Metrorex map](https://www.metrorex.ro/storage/documents/1732693185harta_metrorex.pdf) and the [regional GTFS feed](https://gtfs.tpbi.ro/regional/) from ADTPBI, Metrorex and FlashWeb IT. The repository includes the project’s processed graph and provenance records. The original feed archive and Metrorex PDF remain with their publishers. The optional geographic view uses [OpenTopoMap](https://opentopomap.org/) tiles with data from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright) and SRTM. This optional layer needs internet access.
