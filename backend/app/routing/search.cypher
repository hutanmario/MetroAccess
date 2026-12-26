CYPHER 25
MATCH (revision:DatasetRevision {key: $revisionKey})
CALL (revision) {
  MATCH (revision)-[:CONTAINS]->(service:Service)-[:ON_LINE]->(line:Line)
  CALL (service) {
    MATCH (service)-[:HAS_CALL]->(lastCall:Call)-[:AT_STOP]->(lastStop:Stop)
    RETURN lastStop.name AS terminal ORDER BY lastCall.sequence DESC LIMIT 1
  }
  MATCH (service)-[:HAS_CALL]->(call:Call)<-[:CONTAINS]-(revision)
  MATCH (call)-[:AT_STOP]->(stop:Stop)<-[:HAS_STOP]-(station:Station)
  RETURN {c IN collect({
    id: call.id, stop: stop.id, station: station.id, site: call.siteId,
    marker: station.accessibilityStatus,
    service: service.id, line: line.id,
    direction: CASE size(service.headsigns) WHEN 1 THEN service.headsigns[0] ELSE terminal END
  }) | c.id: c} AS calls
}
WITH revision, calls, COLLECT {
  MATCH (revision)-[:CONTAINS]->(call:Call {pickupAllowed: true})-[:NEXT_CALL]->(:Call)
  WHERE CASE $originKind WHEN 'SITE' THEN calls[call.id].site ELSE calls[call.id].station END = $origin
    AND (NOT $markedStationsOnly OR calls[call.id].marker = 'YES')
  RETURN DISTINCT call.id AS id ORDER BY id
} AS starts

// A transfer goes from an arrival to a boarding state. Only riding leaves the boarding state.
CALL (revision, calls) {
  MATCH (revision)-[:CONTAINS]->(first:Call)-[:NEXT_CALL]->(second:Call)<-[:CONTAINS]-(revision)
  WITH calls[first.id] AS a, calls[second.id] AS b
  UNWIND ['depart:', 'arrive:'] AS state
  RETURN {
    id: 'ride:' + a.id, origin: state + a.id, destination: 'arrive:' + b.id,
    kind: 'RIDE', from_id: a.stop, to_id: b.stop, line_id: a.line,
    from_site: a.site, to_site: b.site, fare_reentry: false, transfer: false,
    pattern_id: a.service, from_call: a.id, to_call: b.id, direction: a.direction,
    claims: [a.id, b.id]
  } AS edge
  UNION ALL
  MATCH (revision)-[:CONTAINS]->(first:Call {dropoffAllowed: true})-[:AT_STOP]->(s:Stop)
        -[t:TRANSFER_TO]->(d:Stop)<-[:AT_STOP]-(second:Call {pickupAllowed: true})<-[:CONTAINS]-(revision)
  WITH calls[first.id] AS a, calls[second.id] AS b, t, s, d, first, second
  WHERE a.service <> b.service AND a.site = t.fromSiteId AND b.site = t.toSiteId
    AND (second)-[:NEXT_CALL]->(:Call)
    AND (t.fareReentry OR NOT EXISTS { MATCH (first)-[:BLOCKS_TRANSFER]->(second) })
    AND (NOT $markedStationsOnly OR
         ((s)<-[:HAS_STOP]-(:Station {accessibilityStatus: 'YES'})
          AND (d)<-[:HAS_STOP]-(:Station {accessibilityStatus: 'YES'})))
  RETURN {
    id: t.id, origin: 'arrive:' + a.id, destination: 'depart:' + b.id,
    kind: 'TRANSFER', from_id: a.stop, to_id: b.stop, line_id: b.line,
    from_site: a.site, to_site: b.site, fare_reentry: t.fareReentry, transfer: true,
    pattern_id: b.service, from_call: a.id, to_call: b.id, direction: null, claims: [t.id]
  } AS edge
  UNION ALL
  MATCH (revision)-[:CONTAINS]->(call:Call {dropoffAllowed: true})
  WITH calls[call.id] AS a
  WHERE CASE $destinationKind WHEN 'SITE' THEN a.site ELSE a.station END = $destination
    AND (NOT $markedStationsOnly OR a.marker = 'YES')
  RETURN {
    id: CASE $destinationKind WHEN 'SITE' THEN 'alight-site:' ELSE 'alight:' END + a.id,
    origin: 'arrive:' + a.id, destination: 'end', kind: 'ALIGHT',
    from_id: a.stop, to_id: a.stop, line_id: a.line,
    from_site: CASE $destinationKind WHEN 'SITE' THEN a.site ELSE null END,
    to_site: CASE $destinationKind WHEN 'SITE' THEN a.site ELSE null END,
    fare_reentry: false, transfer: false, pattern_id: a.service, from_call: a.id,
    to_call: null, direction: null, claims: [a.id]
  } AS edge
}
WITH starts, calls, edge ORDER BY edge.id, edge.destination
WITH starts, calls, edge.origin AS state, collect(edge{.*,
  signature: [edge.kind, edge.from_id, edge.to_id, edge.line_id,
              coalesce(edge.from_site, ''), coalesce(edge.to_site, ''), edge.fare_reentry]
}) AS edges
WITH starts, calls, {pair IN collect([state, edges]) | pair[0]: pair[1]} AS neighbors,
     'MIN_TRANSFERS' = $objective AS transfersFirst

// For alternatives, keep the prefixes of returned routes and the stops visited.
WITH neighbors, transfersFirst, [id IN starts | {
  node: 'depart:' + id, serial: 0, score: [0, 0, 0], segments: 0, transfers: 0, steps: [],
  prefixes: [prior IN $excluded | 0],
  visited: CASE size($excluded) WHEN 0 THEN [] ELSE [calls[id].stop] END
}] AS initial
WITH reduce(s = {queue: initial, labels: {l IN initial | l.node: [l]},
                 nextSerial: 1, diagnostics: [], found: null},
            iteration IN range(1, $limit) |
  CASE WHEN s.found IS NOT NULL OR size(s.queue) = 0 THEN s
  ELSE reduce(scan = s, current IN [reduce(first = head(s.queue), item IN s.queue |
    CASE WHEN item.score < first.score THEN item ELSE first END)] |
    reduce(state = scan, remaining IN [scan{.*, queue: [l IN scan.queue WHERE
           l.node <> current.node OR l.serial <> current.serial]}] |
      CASE WHEN current.node = 'end' THEN
        CASE WHEN any(i IN range(0, size($excluded) - 1)
                  WHERE current.prefixes[i] = size($excluded[i]))
             THEN remaining ELSE remaining{.*, found: current} END
      ELSE reduce(offer = remaining, e IN coalesce(neighbors[current.node], []) |
        CASE WHEN size($excluded) > 0 AND e.from_id <> e.to_id AND e.to_id IN current.visited
             THEN offer
        ELSE reduce(candidate = offer, blocked IN [CASE
          WHEN e.fare_reentry AND $avoidFareReentry THEN 'FARE_REENTRY_REQUIRED'
          WHEN e.transfer AND $maxTransfers IS NOT NULL AND current.transfers >= $maxTransfers
            THEN 'TRANSFER_LIMIT' ELSE null END] |
          CASE WHEN blocked IS NOT NULL THEN
            reduce(rejected = candidate, notice IN [{code: blocked, id: e.id, claims: e.claims}] |
              CASE WHEN size(rejected.diagnostics) >= 40 OR notice IN rejected.diagnostics
                   THEN rejected ELSE rejected{.*, diagnostics: rejected.diagnostics + [notice]} END)
          ELSE reduce(accepted = candidate, segments IN [
            current.segments + CASE e.kind WHEN 'RIDE' THEN 1 ELSE 0 END] |
            reduce(cost = accepted, transfers IN [current.transfers + CASE WHEN e.transfer THEN 1 ELSE 0 END] |
              reduce(queue = cost, child IN [{
                node: e.destination, serial: cost.nextSerial, segments: segments, transfers: transfers,
                score: [CASE WHEN transfersFirst THEN transfers ELSE segments END,
                        CASE WHEN transfersFirst THEN segments ELSE transfers END, size(current.steps) + 1],
                steps: current.steps + [e],
                prefixes: [i IN range(0, size($excluded) - 1) |
                  CASE WHEN current.prefixes[i] >= 0 AND current.prefixes[i] < size($excluded[i])
                            AND $excluded[i][current.prefixes[i]] = e.signature
                       THEN current.prefixes[i] + 1 ELSE -1 END],
                visited: CASE WHEN size($excluded) > 0 AND e.from_id <> e.to_id
                         THEN current.visited + [e.to_id] ELSE current.visited END
              }] |
                reduce(bucket = queue, peers IN [coalesce(queue.labels[child.node], [])] |
                  CASE WHEN any(peer IN peers
                    WHERE peer.prefixes = child.prefixes AND peer.score <= child.score
                      AND all(stop IN peer.visited WHERE stop IN child.visited)
                      AND ($maxTransfers IS NULL OR peer.transfers <= child.transfers))
                  THEN bucket
                  ELSE reduce(updated = bucket, dominated IN [[peer IN peers
                    WHERE peer.prefixes = child.prefixes AND child.score <= peer.score
                      AND all(stop IN child.visited WHERE stop IN peer.visited)
                      AND ($maxTransfers IS NULL OR child.transfers <= peer.transfers) | peer.serial]] |
                    {
                      queue: [l IN updated.queue WHERE l.node <> child.node OR NOT l.serial IN dominated] + [child],
                      labels: updated.labels + {key IN [child.node] | key:
                        [l IN peers WHERE NOT l.serial IN dominated] + [child]},
                      nextSerial: updated.nextSerial + 1,
                      diagnostics: updated.diagnostics, found: null
                    })
                  END
                )
              )
            )
          )
          END
        )
        END
      )
      END
    )
  )
  END
) AS result
RETURN result.found AS path, result.diagnostics AS diagnostics,
       result.found IS NOT NULL OR size(result.queue) = 0 AS complete
