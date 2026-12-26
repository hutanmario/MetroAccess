// @query stations
// Toate complexele selectabile din instanța MetroAccess.
MATCH (s:Station)
RETURN s.id AS id, s.name AS station, s.accessibilityStatus AS accessibilityStatus ORDER BY station, id;

// @query lines
// Inventarul magistralelor și numărul lor de opriri logice.
MATCH (line:Line)<-[:ON_LINE]-(stop:Stop)
RETURN line.code AS line, line.name AS name, count(stop) AS logicalStops ORDER BY line;

// @query line_stations
// Complexele deservite de o magistrală, grupate după identitatea stabilă.
MATCH (:Line {code: $lineCode})<-[:ON_LINE]-(:Stop)<-[:HAS_STOP]-(s:Station)
RETURN DISTINCT s.id AS id, s.name AS station ORDER BY station, id;

// @query neighbors
// Următorul apel dintr-un serviciu păstrează sensul și ramura.
MATCH (:Stop {id: $origin})
      <-[:AT_STOP]-(call:Call)-[:NEXT_CALL]->(:Call)-[:AT_STOP]->(next:Stop)
MATCH (service:Service)-[:HAS_CALL]->(call)
RETURN DISTINCT next.id AS id, next.name AS neighbor, service.directionCode AS direction
ORDER BY neighbor, direction;

// @query transfers
// Opțiunile de schimb între amplasamente, inclusiv revalidarea tarifului.
MATCH (from:Stop)-[transfer:TRANSFER_TO]->(to:Stop)
RETURN transfer.id AS id, from.name AS origin, to.name AS destination,
       transfer.fromSiteId AS fromSite, transfer.toSiteId AS toSite,
       transfer.kind AS kind, transfer.fareReentry AS fareReentry
ORDER BY origin, destination, id;

// @query direct_route
// Un singur serviciu. Respectă permisiunile de îmbarcare și debarcare.
MATCH (:Stop {id: $origin})<-[:AT_STOP]-(board:Call {pickupAllowed: true})
MATCH trip = (board)-[:NEXT_CALL*1..30]->(alight:Call {dropoffAllowed: true})
MATCH (alight)-[:AT_STOP]->(:Stop {id: $destination})
RETURN DISTINCT [call IN nodes(trip) | head([(call)-[:AT_STOP]->(stop:Stop) | stop.name])] AS stops,
       length(trip) AS segments, 0 AS transfers
ORDER BY segments, stops LIMIT 3;

// @query one_transfer
// Corespondență la opririle indicate, cu amplasament și interdicții între apeluri.
MATCH (:Stop {id: $origin})<-[:AT_STOP]-(board:Call {pickupAllowed: true})
MATCH first = (board)-[:NEXT_CALL*1..30]->(off:Call {dropoffAllowed: true})
MATCH (off)-[:AT_STOP]->(:Stop {id: $transferFrom})
      -[transfer:TRANSFER_TO {fareReentry: false}]->(:Stop {id: $transferTo})
      <-[:AT_STOP]-(on:Call {pickupAllowed: true})
MATCH (firstService:Service)-[:HAS_CALL]->(off), (secondService:Service)-[:HAS_CALL]->(on)
WHERE firstService <> secondService AND off.siteId = transfer.fromSiteId
  AND on.siteId = transfer.toSiteId
  AND NOT EXISTS { MATCH (off)-[:BLOCKS_TRANSFER]->(on) }
MATCH second = (on)-[:NEXT_CALL*1..30]->(end:Call {dropoffAllowed: true})
MATCH (end)-[:AT_STOP]->(:Stop {id: $destination})
RETURN DISTINCT [call IN nodes(first) | head([(call)-[:AT_STOP]->(stop:Stop) | stop.name])] AS firstLeg,
       [call IN nodes(second) | head([(call)-[:AT_STOP]->(stop:Stop) | stop.name])] AS secondLeg,
       length(first) + length(second) AS segments, 1 AS transfers
ORDER BY segments, firstLeg, secondLeg LIMIT 3;

// @query busiest_interchanges
// Numără magistralele deservite de fiecare complex de corespondență.
MATCH (s:Station)-[:HAS_STOP]->(:Stop)-[:ON_LINE]->(l:Line)
WITH DISTINCT s, l ORDER BY l.code
WITH s, collect(l.code) AS lines
WHERE size(lines) > 1
RETURN s.id AS id, s.name AS station, lines, size(lines) AS lineCount
ORDER BY lineCount DESC, id;

// @query two_transfers
MATCH (:Stop {id: $origin})<-[:AT_STOP]-(board:Call {pickupAllowed: true})
MATCH first = (board)-[:NEXT_CALL*1..30]->(off1:Call {dropoffAllowed: true})
MATCH (off1)-[:AT_STOP]->(:Stop {id: $firstFrom})-[t1:TRANSFER_TO {fareReentry: false}]
      ->(:Stop {id: $firstTo})<-[:AT_STOP]-(on1:Call {pickupAllowed: true})
MATCH (serviceA:Service)-[:HAS_CALL]->(off1), (serviceB:Service)-[:HAS_CALL]->(on1)
WHERE off1.siteId = t1.fromSiteId AND on1.siteId = t1.toSiteId AND serviceA <> serviceB
  AND NOT EXISTS { MATCH (off1)-[:BLOCKS_TRANSFER]->(on1) }
MATCH middle = (on1)-[:NEXT_CALL*1..30]->(off2:Call {dropoffAllowed: true})
MATCH (off2)-[:AT_STOP]->(:Stop {id: $secondFrom})-[t2:TRANSFER_TO {fareReentry: false}]
      ->(:Stop {id: $secondTo})<-[:AT_STOP]-(on2:Call {pickupAllowed: true})
MATCH (serviceB)-[:HAS_CALL]->(off2), (serviceC:Service)-[:HAS_CALL]->(on2)
WHERE off2.siteId = t2.fromSiteId AND on2.siteId = t2.toSiteId AND serviceB <> serviceC
  AND NOT EXISTS { MATCH (off2)-[:BLOCKS_TRANSFER]->(on2) }
MATCH last = (on2)-[:NEXT_CALL*1..30]->(end:Call {dropoffAllowed: true})
MATCH (end)-[:AT_STOP]->(:Stop {id: $destination})
RETURN DISTINCT [call IN nodes(first) | head([(call)-[:AT_STOP]->(stop:Stop) | stop.name])] AS firstLeg,
       [call IN nodes(middle) | head([(call)-[:AT_STOP]->(stop:Stop) | stop.name])] AS secondLeg,
       [call IN nodes(last) | head([(call)-[:AT_STOP]->(stop:Stop) | stop.name])] AS thirdLeg,
       length(first) + length(middle) + length(last) AS segments, 2 AS transfers
ORDER BY segments, firstLeg, secondLeg, thirdLeg LIMIT 3;

// @query branch_services
// Grupează tiparele M5 după sens și destinațiile publicate.
MATCH (service:Service)-[:ON_LINE]->(:Line {code: $lineCode})
MATCH (service)-[:HAS_CALL]->(call:Call)
RETURN service.directionCode AS direction, service.headsigns AS destinations,
       count(DISTINCT service) AS patterns, min(call.sequence) AS firstSequence,
       max(call.sequence) AS lastSequence
ORDER BY direction, destinations;
