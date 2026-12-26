// @query line_inventory
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(rev:DatasetRevision)
MATCH (rev)-[:CONTAINS]->(stop:StationStop)-[:SERVES_LINE]->(line:Line)
RETURN line.code AS line, count(stop) AS logicalStops ORDER BY line;

// @query neighbors
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(s:StationStop {id: $origin})
MATCH (s)<-[:CALLS_AT]-(:ServiceCall)-[:NEXT_CALL]->(:ServiceCall)-[:CALLS_AT]->(next:StationStop)
RETURN DISTINCT next.name AS nextStop, next.id AS stopId ORDER BY nextStop;

// @query direct_route
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(s:StationStop {id: $origin})
MATCH (s)<-[:CALLS_AT]-(board:ServiceCall {pickupAllowed: true})
MATCH path = (board)-[:NEXT_CALL*1..30]->(alight:ServiceCall {dropoffAllowed: true})
MATCH (alight)-[:CALLS_AT]->(:StationStop {id: $destination})
RETURN DISTINCT [c IN nodes(path) | c.stopId] AS stops, length(path) AS segments,
       0 AS transfers, 'UNVERIFIED' AS accessibility ORDER BY segments LIMIT 3;

// @query reachable_without_transfer
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(s:StationStop {id: $origin})
MATCH (s)<-[:CALLS_AT]-(board:ServiceCall {pickupAllowed: true})-[:NEXT_CALL*1..30]->(alight:ServiceCall {dropoffAllowed: true})
MATCH (alight)-[:CALLS_AT]->(destination:StationStop)
WHERE destination <> s
WITH DISTINCT destination ORDER BY destination.name
RETURN count(destination) AS reachable, collect(destination.name) AS stops, 'NETWORK_ONLY' AS coverage,
       'UNVERIFIED' AS accessibility;

// @query one_transfer
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(s:StationStop {id: $origin})
MATCH (s)<-[:CALLS_AT]-(board:ServiceCall {pickupAllowed: true})
MATCH first = (board)-[:NEXT_CALL*1..30]->(off:ServiceCall {dropoffAllowed: true})
MATCH (off)-[:CALLS_AT]->(:StationStop {id: $transferFrom})-[:HAS_TRANSFER]->(t:TransferOption {fareReentry: false})
      -[:TO_STOP]->(:StationStop {id: $transferTo})<-[:CALLS_AT]-(on:ServiceCall {pickupAllowed: true})
MATCH (off)-[:REPORTED_PLATFORM]->(a:PlatformReference), (on)-[:REPORTED_PLATFORM]->(b:PlatformReference)
WHERE a.siteId = t.fromSiteId AND b.siteId = t.toSiteId AND off.patternId <> on.patternId
  AND NOT EXISTS { MATCH (a)<-[:FROM_PLATFORM_REFERENCE]-(:TransferObservation {transferType: 3})-[:TO_PLATFORM_REFERENCE]->(b) }
MATCH last = (on)-[:NEXT_CALL*1..30]->(end:ServiceCall {dropoffAllowed: true})
MATCH (end)-[:CALLS_AT]->(:StationStop {id: $destination})
RETURN DISTINCT [n IN nodes(first) | n.stopId] AS firstLeg, [n IN nodes(last) | n.stopId] AS secondLeg,
       length(first) + length(last) AS segments, 1 AS transfers, 'UNVERIFIED' AS accessibility
ORDER BY segments LIMIT 3;

// @query two_transfers
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(s:StationStop {id: $origin})
MATCH (s)<-[:CALLS_AT]-(board:ServiceCall {pickupAllowed: true})
MATCH first = (board)-[:NEXT_CALL*1..30]->(off1:ServiceCall {dropoffAllowed: true})
MATCH (off1)-[:CALLS_AT]->(:StationStop {id: $firstFrom})-[:HAS_TRANSFER]->(t1:TransferOption {fareReentry: false})
      -[:TO_STOP]->(:StationStop {id: $firstTo})<-[:CALLS_AT]-(on1:ServiceCall {pickupAllowed: true})
MATCH (off1)-[:REPORTED_PLATFORM]->(a1:PlatformReference), (on1)-[:REPORTED_PLATFORM]->(b1:PlatformReference)
WHERE a1.siteId = t1.fromSiteId AND b1.siteId = t1.toSiteId AND off1.patternId <> on1.patternId
  AND NOT EXISTS { MATCH (a1)<-[:FROM_PLATFORM_REFERENCE]-(:TransferObservation {transferType: 3})-[:TO_PLATFORM_REFERENCE]->(b1) }
MATCH middle = (on1)-[:NEXT_CALL*1..30]->(off2:ServiceCall {dropoffAllowed: true})
MATCH (off2)-[:CALLS_AT]->(:StationStop {id: $secondFrom})-[:HAS_TRANSFER]->(t2:TransferOption {fareReentry: false})
      -[:TO_STOP]->(:StationStop {id: $secondTo})<-[:CALLS_AT]-(on2:ServiceCall {pickupAllowed: true})
MATCH (off2)-[:REPORTED_PLATFORM]->(a2:PlatformReference), (on2)-[:REPORTED_PLATFORM]->(b2:PlatformReference)
WHERE a2.siteId = t2.fromSiteId AND b2.siteId = t2.toSiteId AND off2.patternId <> on2.patternId
  AND NOT EXISTS { MATCH (a2)<-[:FROM_PLATFORM_REFERENCE]-(:TransferObservation {transferType: 3})-[:TO_PLATFORM_REFERENCE]->(b2) }
MATCH last = (on2)-[:NEXT_CALL*1..30]->(end:ServiceCall {dropoffAllowed: true})
MATCH (end)-[:CALLS_AT]->(:StationStop {id: $destination})
RETURN DISTINCT [n IN nodes(first) | n.stopId] AS firstLeg, [n IN nodes(middle) | n.stopId] AS secondLeg,
       [n IN nodes(last) | n.stopId] AS thirdLeg, length(first) + length(middle) + length(last) AS segments,
       2 AS transfers, 'UNVERIFIED' AS accessibility ORDER BY segments LIMIT 3;

// @query reported_platform_connections
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(left:StationSite {id: $firstSite})
MATCH (left)<-[:LOCATED_AT]-(a:PlatformReference)<-[:FROM_PLATFORM_REFERENCE]-(t:TransferObservation)
      -[:TO_PLATFORM_REFERENCE]->(b:PlatformReference)-[:LOCATED_AT]->(:StationSite {id: $secondSite})
RETURN a.sourceStopId AS fromReference, b.sourceStopId AS toReference, t.transferType AS gtfsType,
       'UNVERIFIED' AS physicalConnection ORDER BY fromReference, toReference;

// @query reported_entrance_to_platform
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(e:LocationObservation {kind: 'ENTRANCE_REFERENCE'})
MATCH (e)<-[:FROM_LOCATION]-(p:PathwayObservation)-[:TO_LOCATION]->(f:PlatformReference)-[:LOCATED_AT]->(:StationSite {id: $siteId})
RETURN e.sourceStopId AS entranceReference, p.mode AS mode, f.sourceStopId AS platformReference,
       p.operationalStatus AS operationalStatus, 'UNVERIFIED' AS accessibility
ORDER BY entranceReference, mode, platformReference LIMIT 5;

// @query equipment_provenance
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(:DatasetRevision)-[:CONTAINS]->(i:EquipmentInventoryObservation)
MATCH (i)-[:ABOUT_SITE]->(s:StationSite {id: $siteId})
MATCH (i)-[:HAS_EVIDENCE]->(e:Evidence)-[:FROM_SOURCE]->(source:DataSource)
RETURN s.name AS site, i.referenceYear AS referenceYear, i.liftCount AS lifts, i.escalatorCount AS escalators,
       i.operationalStatus AS operationalStatus, source.id AS source, e.locator AS locator;

// @query verified_coverage
MATCH (:Dataset {id: $datasetId})-[:ACTIVE_REVISION]->(rev:DatasetRevision)
OPTIONAL MATCH (rev)-[:CONTAINS]->(face:PlatformFace)
WITH rev, count(face) AS verifiedPlatformFaces
OPTIONAL MATCH (rev)-[:CONTAINS]->(board:BoardingInterface)
RETURN verifiedPlatformFaces, count(board) AS verifiedBoardingInterfaces, 'UNKNOWN' AS accessibleNetworkCoverage;
