"""Deterministic search over train calls, boarding permissions and transfers."""

from collections import defaultdict
from dataclasses import dataclass
from heapq import heappop, heappush
from itertools import count
from typing import Literal

from .graph import Edge, Projection, diagnostic
from .models import Diagnostic


SEARCH_LIMIT = 30_000
Order = Literal["MIN_STOPS", "MIN_TRANSFERS"]


@dataclass(frozen=True, eq=False)
class Label:
    node: str
    segments: int = 0
    transfers: int = 0
    parent: "Label | None" = None
    edge: Edge | None = None
    prefix: tuple[int, ...] = ()
    visited: frozenset[str] = frozenset()
    length: int = 0

    def steps(self) -> list[Edge]:
        chain = []
        current = self
        while current.edge is not None:
            chain.append(current.edge)
            current = current.parent
        return list(reversed(chain))

    def score(self, objective: Order) -> tuple[int, int, int, int]:
        return (self.segments if objective == "MIN_STOPS" else self.transfers, self.transfers,
                self.segments, self.length)


@dataclass
class SelectedPath:
    edges: list[Edge]
    segments: int
    transfers: int

    def steps(self) -> list[Edge]:
        return self.edges


@dataclass
class SearchResult:
    paths: list[Label | SelectedPath]
    diagnostics: list[Diagnostic]
    complete: bool = True


def shortest(projection: Projection, starts: set[str], goals: set[str], objective: Order,
             avoid_fare: bool, max_transfers: int | None, excluded: list[tuple], limit: int,
             allowed_transfer_sites: frozenset[str] | None) -> SearchResult:
    result = SearchResult([], [])
    if not starts or not goals:
        return result
    counter = count()
    queue = []
    labels = defaultdict(list)
    seen_diagnostics = set()

    def dominates(first: Label, second: Label) -> bool:
        return (first.score(objective) <= second.score(objective) and first.visited <= second.visited
                and (max_transfers is None or first.transfers <= second.transfers))

    def offer(label: Label) -> None:
        key = label.node, label.prefix
        peers = labels[key]
        if any(dominates(peer, label) for peer in peers):
            return
        labels[key] = [peer for peer in peers if not dominates(label, peer)] + [label]
        heappush(queue, (label.score(objective), next(counter), label))

    def explain(code: str, message: str, edge: Edge):
        item = diagnostic(code, message, edge.id, edge.evidence_refs)
        if item not in seen_diagnostics and len(seen_diagnostics) < 40:
            seen_diagnostics.add(item)
            result.diagnostics.append(item)

    for start in sorted(starts):
        first_edges = projection.adjacency.get(start, ())
        entry = first_edges[0].from_id if first_edges else start
        offer(Label(start, prefix=(0,) * len(excluded), visited=frozenset({entry}) if excluded else frozenset()))

    expanded = 0
    while queue:
        _, _, label = heappop(queue)
        if label not in labels[label.node, label.prefix]:
            continue
        expanded += 1
        if expanded > limit:
            result.complete = False
            return result
        if label.node in goals and label.edge is not None:
            if not any(position == len(signature) for position, signature in zip(label.prefix, excluded, strict=True)):
                result.paths.append(label)
                return result
            continue
        for edge in projection.adjacency.get(label.node, ()):
            if edge.transfer and allowed_transfer_sites is not None and (
                edge.from_site not in allowed_transfer_sites or edge.to_site not in allowed_transfer_sites
            ):
                continue
            adds_visit = bool(excluded) and edge.from_id != edge.to_id
            if adds_visit and edge.to_id in label.visited:
                continue
            if avoid_fare and edge.fare_reentry:
                explain("FARE_REENTRY_REQUIRED", "Schimbarea de tren cere ieșire și revalidare.", edge)
                continue
            transfers = label.transfers + edge.transfer
            if max_transfers is not None and transfers > max_transfers:
                explain("TRANSFER_LIMIT", "Limita cumulată de transferuri este depășită.", edge)
                continue
            prefix = tuple(position + 1 if 0 <= position < len(signature) and signature[position] == edge.identity else -1
                           for position, signature in zip(label.prefix, excluded, strict=True))
            offer(Label(edge.destination, label.segments + (edge.kind == "RIDE"), transfers, label, edge, prefix,
                        label.visited | {edge.to_id} if adds_visit else label.visited, label.length + 1))
    return result


def find_paths(projection: Projection, starts: set[str], goals: set[str], objective: Order,
               avoid_fare: bool, max_transfers: int | None, number: int, limit: int = SEARCH_LIMIT, *,
               allowed_transfer_sites: frozenset[str] | None = None) -> SearchResult:
    found = SearchResult([], [])
    excluded = []
    for _ in range(number):
        current = shortest(projection, starts, goals, objective, avoid_fare, max_transfers, excluded, limit,
                           allowed_transfer_sites)
        found.diagnostics.extend(current.diagnostics)
        found.complete &= current.complete
        if not current.paths:
            break
        path = current.paths[0]
        found.paths.append(path)
        excluded.append(tuple(edge.identity for edge in path.steps()))
    return found
