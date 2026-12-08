"""Hypothesis properties of the Terraform HCL reader's pure helpers (no python-hcl2 needed)."""

from __future__ import annotations

from hypothesis import given
from hypothesis import strategies as st

from rule_engine.iac import terraform_hcl as hcl
from rule_engine.iac.limits import Limits

_TEXT = st.text(
    alphabet=st.sampled_from(list('abc_.[]0"$${}() -*,:?\n')) | st.characters(codec="ascii"),
    max_size=60,
)
_VALUE = st.one_of(
    _TEXT,
    _TEXT.map(lambda t: f'"{t}"'),
    _TEXT.map(lambda t: "${" + t + "}"),
    st.integers(),
    st.booleans(),
)


@given(st.dictionaries(st.sampled_from(["a", "tags", "count", "dynamic"]), _VALUE, max_size=4))
def test_references_are_sorted_unique_and_never_a_non_resource_head(
    body: dict[str, object],
) -> None:
    refs = hcl.body_references(body)
    assert refs == sorted(set(refs))
    for ref in refs:
        head = ref.split(".", 1)[0]
        assert head == "module" or "_" in head
        assert head not in {"var", "local", "each", "count", "path", "terraform", "self", "data"}


@given(st.integers(min_value=1, max_value=40))
def test_literal_count_gives_that_many_distinct_indexed_addresses(n: int) -> None:
    decl = hcl._Decl("aws_s3_bucket", "b", {"count": n})
    suffixes, notes = hcl._suffixes(decl, "aws_s3_bucket.b", Limits())
    assert suffixes == [f"[{i}]" for i in range(n)]
    assert notes == []


@given(st.lists(st.text(alphabet="abcdef-_. ", min_size=1, max_size=8), unique=True, max_size=8))
def test_literal_for_each_keys_are_sorted_and_quoted(keys: list[str]) -> None:
    body = {"for_each": {f'"{k}"': 1 for k in keys}}
    suffixes, _ = hcl._suffixes(hcl._Decl("aws_s3_bucket", "b", body), "aws_s3_bucket.b", Limits())
    assert suffixes == [f'["{k}"]' for k in sorted(keys)]
