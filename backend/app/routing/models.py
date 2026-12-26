"""Public contracts for station-to-station routing."""

from typing import Annotated, Literal, Self

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


Objective = Literal["MIN_STOPS", "MIN_TRANSFERS", "MIN_DISTANCE", "FASTEST"]
AccessibilityStatus = Literal["YES", "NO", "UNKNOWN"]
StepKind = Literal["RIDE", "ALIGHT", "TRANSFER"]
Identifier = Annotated[str, Field(min_length=1, max_length=200)]


class RequestModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Endpoint(RequestModel):
    kind: Literal["COMPLEX", "SITE"]
    id: Identifier


class RouteRequest(RequestModel):
    dataset: Literal["REAL"] = "REAL"
    origin: Endpoint
    destination: Endpoint
    objective: Objective = "MIN_STOPS"
    alternatives: Annotated[int, Field(ge=0, le=2)] = 0
    avoidFareReentry: bool = False
    markedStationsOnly: bool = False
    maxTransfers: Annotated[int, Field(ge=0)] | None = None
    evaluatedAt: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_route(self) -> Self:
        if self.origin == self.destination:
            raise ValueError("Originea și destinația trebuie să fie diferite.")
        return self


class Diagnostic(BaseModel, frozen=True):
    code: str
    entityId: str | None = None
    evidenceRefs: tuple[str, ...] = ()
    message: str


class EvidenceDetail(BaseModel):
    id: str
    field: str
    status: str
    sourceId: str
    locator: str
    sourceUrl: str | None = None
    value: str | int | float | bool | None = None
    validFrom: AwareDatetime | None = None
    validUntil: AwareDatetime | None = None


class RouteStep(BaseModel):
    kind: StepKind
    fromId: str
    toId: str
    lineId: str | None = None
    traversalId: str
    servicePatternId: str | None = None
    direction: str | None = None
    fromCallId: str | None = None
    toCallId: str | None = None
    evidenceRefs: tuple[str, ...] = ()
    fromSiteId: str | None = None
    toSiteId: str | None = None
    fareReentry: bool = False


class RouteMetrics(BaseModel):
    durationS: float | None = None
    distanceM: float | None = None
    transferCount: int
    segmentCount: int


class Route(BaseModel):
    id: str
    objectiveApplied: Objective
    originComplexId: str
    destinationComplexId: str
    steps: list[RouteStep]
    metrics: RouteMetrics
    warnings: list[Diagnostic]


class RouteSearchResult(BaseModel):
    outcome: Literal["ROUTE_FOUND", "NO_TOPOLOGICAL_PATH", "NO_MARKED_ROUTE", "OPTIMIZATION_UNAVAILABLE", "SEARCH_INCOMPLETE"]
    datasetId: str
    revisionId: str
    evaluatedAt: AwareDatetime
    serviceDate: str | None
    searchComplete: bool
    routes: list[Route]
    diagnostics: list[Diagnostic]
    evidence: dict[str, EvidenceDetail]


class StationMapIndex(BaseModel):
    datasetId: str
    revisionId: str
    sourceUrl: str
    statuses: dict[str, AccessibilityStatus]
