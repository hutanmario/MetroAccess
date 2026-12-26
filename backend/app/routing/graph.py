"""Directed routing projections and their stable identities."""

from collections import defaultdict
from dataclasses import dataclass, field

from .models import AccessibilityStatus, Diagnostic, EvidenceDetail, StepKind


@dataclass(frozen=True)
class Edge:
    id: str
    origin: str
    destination: str
    kind: StepKind
    from_id: str
    to_id: str
    line_id: str | None = None
    evidence_refs: tuple[str, ...] = ()
    from_site: str | None = None
    to_site: str | None = None
    fare_reentry: bool = False
    transfer: bool = False
    pattern_id: str | None = None
    from_call: str | None = None
    to_call: str | None = None
    direction: str | None = None

    @property
    def identity(self) -> tuple:
        return (self.kind, self.from_id, self.to_id, self.line_id, self.from_site, self.to_site,
                self.fare_reentry)


@dataclass
class Projection:
    adjacency: dict[str, list[Edge]] = field(default_factory=lambda: defaultdict(list))
    starts: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    ends: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))

    def add(self, edge: Edge) -> None:
        self.adjacency[edge.origin].append(edge)

    def ordered(self) -> "Projection":
        for edges in self.adjacency.values():
            edges.sort(key=lambda edge: (edge.id, edge.destination))
        return self


@dataclass(frozen=True)
class Network:
    dataset_id: str
    revision_id: str
    service_date: str | None
    complexes: frozenset[str]
    topology: Projection | None
    evidence: dict[str, EvidenceDetail]
    site_complex: dict[str, str] = field(default_factory=dict)
    accessibility: dict[str, AccessibilityStatus] = field(default_factory=dict)


class RoutingError(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code = status, code


def diagnostic(code: str, message: str, entity: str | None = None, refs: tuple[str, ...] = ()) -> Diagnostic:
    return Diagnostic(code=code, message=message, entityId=entity, evidenceRefs=refs)
