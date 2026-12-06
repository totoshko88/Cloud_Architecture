"""Input budgets shared by every IaC parser, and the one error type they raise."""

from __future__ import annotations

from dataclasses import dataclass

#: Largest input file read, in bytes (checked before the file is read).
DEFAULT_MAX_BYTES = 10 * 1024 * 1024
#: Most resources one run accepts.
DEFAULT_MAX_RESOURCES = 5000
#: Deepest nesting of a parsed document (YAML/JSON containers).
DEFAULT_MAX_DEPTH = 50
#: Most nodes a document may expand to, counting every visit of an aliased node.
#: This is what stops a YAML alias bomb ("billion laughs") before it is built.
DEFAULT_MAX_NODES = 200_000


class IngestError(ValueError):
    """The input cannot be ingested (budget exceeded, malformed, unsafe).

    The CLI maps it to exit code 2 with the message on stderr; no Snapshot is
    written.
    """


@dataclass(frozen=True)
class Limits:
    """The four budgets applied to one ingest run."""

    max_bytes: int = DEFAULT_MAX_BYTES
    max_resources: int = DEFAULT_MAX_RESOURCES
    max_depth: int = DEFAULT_MAX_DEPTH
    max_nodes: int = DEFAULT_MAX_NODES

    def __post_init__(self) -> None:
        for name in ("max_bytes", "max_resources", "max_depth", "max_nodes"):
            if getattr(self, name) < 1:
                raise IngestError(f"limit {name} must be a positive integer")
