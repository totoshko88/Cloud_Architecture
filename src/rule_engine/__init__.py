"""Diagram & Inventory Rule Engine.

Provider-neutral core package. Components (Diagram Generator, Icon Resolver,
Inventory Collector, Normalizer, Delta Engine, Linter, Rule Engine Contract)
are implemented in later tasks.
"""

from importlib import metadata as _metadata

#: Version of the source tree. ``scripts/release.py bump`` rewrites it through
#: ``rule_engine.version_pins``; it is only used when the package is not
#: installed (``__version__`` below prefers the installed metadata).
_SOURCE_VERSION = "1.20.0"

try:
    __version__ = _metadata.version("rule-engine")
except _metadata.PackageNotFoundError:  # running from a bare source tree
    __version__ = _SOURCE_VERSION
