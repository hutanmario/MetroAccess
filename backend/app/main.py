"""MetroAccess routing HTTP API."""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from neo4j.exceptions import DriverError, Neo4jError

from .database.connection import load_settings, open_driver
from .database.topology_plan import MAP_URL
from .routing.graph import RoutingError
from .routing.models import RouteRequest, RouteSearchResult, StationMapIndex
from .routing.repository import Neo4jNetworkRepository
from .routing.service import route


def create_app(repository=None, *, staging_key: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        if repository is not None:
            app.state.repository = repository
            app.state.calculate_route = lambda payload: route(repository.load(), payload)
            yield
            return
        settings = load_settings()
        with open_driver(settings) as driver:
            app.state.repository = Neo4jNetworkRepository(driver, settings.database, staging_key=staging_key)
            app.state.calculate_route = app.state.repository.calculate
            yield

    app = FastAPI(title="MetroAccess", lifespan=lifespan)

    @app.exception_handler(RoutingError)
    async def routing_error(_: Request, error: RoutingError):
        return JSONResponse(status_code=error.status, content={"code": error.code, "message": str(error), "details": []})

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, error: RequestValidationError):
        return JSONResponse(status_code=422, content={"code": "INVALID_ROUTE_REQUEST", "message": "Cererea de rutare este invalidă.",
                                                     "details": [{"path": list(item["loc"]), "message": item["msg"]} for item in error.errors()]})

    def read_routing_data(operation, *args):
        try:
            return operation(*args)
        except (DriverError, Neo4jError) as error:
            logging.getLogger(__name__).warning("Aura routing read failed (%s)", type(error).__name__)
            raise RoutingError(503, "ROUTING_DATA_UNAVAILABLE", "Revizia de rutare nu poate fi citită din AuraDB.") from None

    @app.get("/api/stations", response_model=StationMapIndex)
    def station_index(request: Request):
        network = read_routing_data(request.app.state.repository.load)
        return StationMapIndex(datasetId=network.dataset_id, revisionId=network.revision_id, sourceUrl=MAP_URL,
                               statuses={station: network.accessibility.get(station, "UNKNOWN")
                                         for station in sorted(network.complexes)})

    @app.post("/api/routes", response_model=RouteSearchResult)
    def post_routes(payload: RouteRequest, request: Request):
        return read_routing_data(request.app.state.calculate_route, payload)

    dist = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")

    return app


app = create_app()
