"""Colour-vision-deficiency helpers for the ``colour-blind`` lint rule (1.16.0).

Pure functions, no I/O. Semantic colours (edge strokes, overlay rings, overlay
boxes) must not carry meaning by hue alone (diagram-standards, Accessibility &
Contrast: never encode meaning by color alone). The rule simulates protanopia,
deuteranopia and tritanopia with the Machado, Oliveira and Fernandes (2009)
matrices at severity 1.0 on linear RGB and measures CIE76 colour difference.

Two colour classes *collapse* when they are distinct to normal vision
(``DISTINCT_DELTA_E``) but closer than ``COLLAPSE_DELTA_E`` under a simulated
deficiency. A collapsing pair is accepted when no cell of one class shares a
redundant channel signature with a cell of the other: the signature is the dash
style, stroke width, arrowheads and a non-numeric label. A numbered flow marker
is not a label channel: every edge has a different number.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from rule_engine.contrast import parse_color

RGB = tuple[int, int, int]

#: CIE76 difference above which two colours read as different to normal vision.
DISTINCT_DELTA_E = 25.0
#: CIE76 difference below which a simulated deficiency merges two colours.
COLLAPSE_DELTA_E = 10.0

#: Machado 2009, severity 1.0, applied to linear RGB.
MATRICES: dict[str, tuple[tuple[float, float, float], ...]] = {
    "protanopia": (
        (0.152286, 1.052583, -0.204868),
        (0.114503, 0.786281, 0.099216),
        (-0.003882, -0.048116, 1.051998),
    ),
    "deuteranopia": (
        (0.367322, 0.860646, -0.227968),
        (0.280085, 0.672501, 0.047413),
        (-0.011820, 0.042940, 0.968881),
    ),
    "tritanopia": (
        (1.255528, -0.076749, -0.178779),
        (-0.078411, 0.930809, 0.147602),
        (0.004733, 0.691367, 0.303900),
    ),
}

_D65 = (0.95047, 1.0, 1.08883)


def _to_linear(c: int) -> float:
    s = c / 255.0
    return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4


def _from_linear(v: float) -> int:
    v = min(1.0, max(0.0, v))
    s = v * 12.92 if v <= 0.0031308 else 1.055 * v ** (1 / 2.4) - 0.055
    return round(min(1.0, max(0.0, s)) * 255)


def simulate(rgb: RGB, deficiency: str) -> RGB:
    """The colour as seen with ``deficiency`` (a key of :data:`MATRICES`)."""
    m = MATRICES[deficiency]
    lin = [_to_linear(c) for c in rgb]
    out = [sum(m[i][j] * lin[j] for j in range(3)) for i in range(3)]
    return (_from_linear(out[0]), _from_linear(out[1]), _from_linear(out[2]))


def to_lab(rgb: RGB) -> tuple[float, float, float]:
    r, g, b = (_to_linear(c) for c in rgb)
    x = 0.4124564 * r + 0.3575761 * g + 0.1804375 * b
    y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b
    z = 0.0193339 * r + 0.1191920 * g + 0.9503041 * b

    def f(t: float) -> float:
        return t ** (1 / 3) if t > 216 / 24389 else (24389 / 27 * t + 16) / 116

    fx, fy, fz = f(x / _D65[0]), f(y / _D65[1]), f(z / _D65[2])
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def delta_e(a: RGB, b: RGB) -> float:
    """CIE76 colour difference; symmetric, 0 for identical colours."""
    la, lb = to_lab(a), to_lab(b)
    return float(sum((p - q) ** 2 for p, q in zip(la, lb, strict=True)) ** 0.5)


def collapsing_deficiencies(a: RGB, b: RGB) -> list[str]:
    """Deficiencies under which two colours distinct to normal vision merge."""
    if delta_e(a, b) < DISTINCT_DELTA_E:
        return []
    return [
        name
        for name in sorted(MATRICES)
        if delta_e(simulate(a, name), simulate(b, name)) < COLLAPSE_DELTA_E
    ]


def _signature(cell: Mapping[str, Any]) -> tuple[str, ...]:
    style = cell.get("style") or {}
    label = str(cell.get("label") or "").strip().casefold()
    if label.isdigit():
        label = ""
    return (
        str(cell.get("kind", "")),
        "dashed" if style.get("dashed") == "1" else "solid",
        str(style.get("dashPattern", "")),
        str(style.get("strokeWidth", "")),
        str(style.get("endArrow", "")),
        str(style.get("startArrow", "")),
        label,
    )


def colour_blind_findings(cells: Sequence[Mapping[str, Any]]) -> list[tuple[list[str], str]]:
    """``(offender ids, reason)`` per colour pair that collapses and is not
    separated by a redundant channel.

    ``cells`` are ``{"id", "kind", "label", "style"}`` mappings; ``style`` holds
    ``strokeColor`` and the channel tokens. A colour that does not resolve (or
    ``none``) is skipped. Output is sorted, so it is deterministic."""
    classes: dict[RGB, list[Mapping[str, Any]]] = {}
    for cell in cells:
        raw = (cell.get("style") or {}).get("strokeColor")
        rgb = parse_color(raw) if raw else (0, 0, 0) if cell.get("kind") == "edge" else None
        if rgb is not None:
            classes.setdefault(rgb, []).append(cell)
    out: list[tuple[list[str], str]] = []
    keys = sorted(classes)
    for i, ca in enumerate(keys):
        for cb in keys[i + 1 :]:
            bad = collapsing_deficiencies(ca, cb)
            if not bad:
                continue
            sig_a = {_signature(c) for c in classes[ca]}
            sig_b = {_signature(c) for c in classes[cb]}
            if not sig_a & sig_b:
                continue
            ids = sorted({str(c["id"]) for c in (*classes[ca], *classes[cb])})
            hexes = "~".join("#{:02X}{:02X}{:02X}".format(*c) for c in (ca, cb))
            out.append((ids, f"colour-blind:{'+'.join(bad)}:{hexes}"))
    return out
