"""Format-neutral records an IaC parser returns and the emitter consumes."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Diagnostic:
    """One thing the ingest did not draw, or wants the reader to know.

    ``reason`` for a resource that is not drawn is one of ``unmapped``,
    ``ignored``, ``plumbing``, ``container``, ``opaque-nested-stack``. Notes
    about a drawn resource or the template use other reasons (``conditional``,
    ``unresolved-reference`` ...).
    """

    address: str
    native_type: str
    reason: str
    detail: str = ""


@dataclass(frozen=True)
class IacResource:
    """One declared resource. ``address`` is the logical id (stable, unique)."""

    address: str
    native_type: str
    tags: tuple[tuple[str, str], ...]
    config_digest: str
    conditional: bool
    #: Logical ids this resource references (``Ref``, ``Fn::GetAtt``, ``Fn::Sub``),
    #: sorted and de-duplicated. ``DependsOn`` is ordering only and is not here.
    refs: tuple[str, ...]
    #: Logical ids whose edge runs *into* this resource: a SAM event source (an API,
    #: queue, topic, bucket or stream that triggers a function). Not in ``refs``,
    #: so the edge keeps its real direction (source -> this resource).
    fed_by: tuple[str, ...] = ()


@dataclass(frozen=True)
class IacEdge:
    """A drawn relationship between two drawn resources (by ``address``)."""

    source: str
    target: str
    kind: str


@dataclass(frozen=True)
class IacGraph:
    """What a parser returns: resources sorted by address plus parse notes."""

    resources: tuple[IacResource, ...]
    notes: tuple[Diagnostic, ...] = ()
