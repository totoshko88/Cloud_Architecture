"""``_orthogonalised`` rebuilds routes but must keep every other Edge field.

It used to construct a new ``Edge`` field by field and silently dropped
``unconfirmed`` (the dashed ``overlay=unconfirmed`` edge), so the edge came out
solid and the Legend line it requires no longer matched the canvas.
"""

from __future__ import annotations

import dataclasses

from hypothesis import given
from hypothesis import strategies as st

from rule_engine import diagram_layout as dl

_NODES = [dl.Node("a", "A", 100, 100), dl.Node("b", "B", 500, 300)]
# Fields _orthogonalised is allowed to change: it rewrites the route.
_ROUTE_FIELDS = {"exit", "entry", "points"}


def test_unconfirmed_survives_orthogonalised():
    e = dl.Edge("e1", "a", "b", "1", unconfirmed=True)
    (out,) = dl._orthogonalised([e], _NODES)
    assert out.unconfirmed is True


def test_unconfirmed_edge_is_dashed_in_built_diagram():
    e = dl.Edge("e1", "a", "b", "1", unconfirmed=True)
    (out,) = dl._orthogonalised([e], _NODES)
    cell = dl.edge_cell(out)
    assert "overlay=unconfirmed" in cell
    assert "dashPattern=8 8" in cell


@given(
    dashed=st.booleans(),
    peering=st.booleans(),
    unconfirmed=st.booleans(),
    label_pos=st.one_of(st.none(), st.floats(0.0, 1.0)),
    marker=st.sampled_from(["1", "2", "peering", ""]),
    pts=st.lists(
        st.tuples(
            st.integers(0, 80).map(lambda v: v * 10), st.integers(0, 60).map(lambda v: v * 10)
        ),
        max_size=3,
    ),
)
def test_rebuild_keeps_every_field_except_route(
    dashed, peering, unconfirmed, label_pos, marker, pts
):
    e = dl.Edge(
        "e1",
        "a",
        "b",
        marker,
        dashed=dashed,
        peering=peering,
        unconfirmed=unconfirmed,
        points=tuple(pts),
        label_pos=label_pos,
    )
    (out,) = dl._orthogonalised([e], _NODES)
    for f in dataclasses.fields(dl.Edge):
        if f.name in _ROUTE_FIELDS:
            continue
        assert getattr(out, f.name) == getattr(e, f.name), f.name
