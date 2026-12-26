"""Application-owned Neo4j driver configuration."""

import os
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import dotenv_values
from neo4j import Driver, GraphDatabase


DEFAULT_ENV_FILE = Path(__file__).resolve().parents[3] / ".env"


@dataclass(frozen=True, repr=False)
class Neo4jSettings:
    uri: str
    username: str
    password: str
    database: str | None


def load_settings(env_file: Path = DEFAULT_ENV_FILE) -> Neo4jSettings:
    values = dotenv_values(env_file, interpolate=False)
    names = ("NEO4J_URI", "NEO4J_USERNAME", "NEO4J_PASSWORD")
    required = {name: os.environ.get(name, values.get(name)) for name in names}
    for name, value in required.items():
        if not value:
            raise ValueError(f"Missing Neo4j configuration variable: {name}")
    uri, username, password = required.values()
    database = os.environ.get("NEO4J_DATABASE", values.get("NEO4J_DATABASE"))

    try:
        parsed = urlsplit(uri)
        valid_uri = (
            parsed.scheme == "neo4j+s" and parsed.hostname and parsed.username is None
            and parsed.password is None and parsed.path in ("", "/")
            and not parsed.query and not parsed.fragment
        )
        _ = parsed.port
    except ValueError:
        valid_uri = False
    if not valid_uri:
        raise ValueError("NEO4J_URI must be a TLS-verified neo4j+s URI without embedded credentials.")

    return Neo4jSettings(uri, username, password, database or None)


def open_driver(settings: Neo4jSettings) -> Driver:
    """Create a thread-safe driver. The application owns and closes it on shutdown."""
    return GraphDatabase.driver(
        settings.uri,
        auth=(settings.username, settings.password),
        connection_timeout=15,
        connection_acquisition_timeout=30,
        max_transaction_retry_time=20,
    )
