// @query create_fixture
WITH $fixtureId AS fixture
WHERE NOT EXISTS { MATCH (:ExamRecord {fixtureId: fixture}) }
CREATE (s:ExamRecord:ExamStation {fixtureId: fixture, id: 'station', name: 'Stația exemplu', accessibilityStatus: 'UNKNOWN'}),
       (l:ExamRecord:ExamLine {fixtureId: fixture, id: 'line', code: 'EX'}),
       (s)-[r:EXAM_SERVES {fixtureId: fixture}]->(l)
RETURN s.name AS station, l.code AS line, s.accessibilityStatus AS accessibilityStatus, r.fixtureId AS fixtureId;

// @query read_fixture
MATCH (s:ExamRecord:ExamStation {fixtureId: $fixtureId})-[:EXAM_SERVES {fixtureId: $fixtureId}]->
      (l:ExamRecord:ExamLine {fixtureId: $fixtureId})
RETURN s.name AS station, l.code AS line, s.accessibilityStatus AS accessibilityStatus;

// @query update_fixture
MATCH (s:ExamRecord:ExamStation {fixtureId: $fixtureId, id: 'station'})
SET s.name = 'Stația exemplu redenumită'
RETURN s.name AS station;

// @query delete_fixture
MATCH (s:ExamRecord:ExamStation {fixtureId: $fixtureId, id: 'station'})
      -[r:EXAM_SERVES {fixtureId: $fixtureId}]->
      (l:ExamRecord:ExamLine {fixtureId: $fixtureId, id: 'line'})
DELETE r, s, l
RETURN count(*) * 2 AS deletedNodes, count(*) AS deletedRelationships;

// @query fixture_count
MATCH (n:ExamRecord {fixtureId: $fixtureId})
RETURN count(n) AS remainingNodes;
