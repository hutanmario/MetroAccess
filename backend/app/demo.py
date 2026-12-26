"""Read the published MetroAccess snapshot with no database or network connection."""
from .database.topology_plan import build_topology_plan
from .database.compact_plan import registry_path
from .routing.compact_read import load_claims, normalize
from .routing.repository import build_projection
from .main import create_app


def from_plan(plan):
    nodes = [{"labels": ["Entity", label], "properties": row["properties"]}
             for label, rows in plan.nodes.items() for row in rows]
    prefix = plan.revision_key + "|"
    links = [{"kind": kind, "origin": row["fromKey"].removeprefix(prefix),
              "destination": row["toKey"].removeprefix(prefix), "properties": row.get("properties", {})}
             for kind, rows in plan.relationships.items() if kind != "PATH_TO" for row in rows]
    claims = load_claims(registry_path(plan.revision_id), plan.registry_hash, plan.dataset_id, plan.revision_id)
    revision = {"revision": plan.revision_id, "serviceDate": plan.service_date,
                "schemaVersion": plan.revision_properties()["schemaVersion"]}
    return build_projection(revision, *normalize(nodes, links, claims))


class SnapshotRepository:
    def __init__(self):
        self.network = from_plan(build_topology_plan())

    def load(self):
        return self.network


app = create_app(SnapshotRepository())
