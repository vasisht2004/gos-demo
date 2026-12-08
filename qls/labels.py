"""Shared display-label resolution for hierarchy levels (e.g. Gioia vs paper terms)."""

from __future__ import annotations

DEFAULT_TYPE_NAMES: dict[str, tuple[str, str]] = {
    "concept": ("1st-order concept", "1st-order concepts"),
    "theme": ("2nd-order theme", "2nd-order themes"),
    "dimension": ("aggregate dimension", "aggregate dimensions"),
    "segment": ("coded segment", "coded segments"),
    "content-category": ("category", "categories"),
}

PAPER_TERM_MAP: dict[str, tuple[str, str]] = {
    "concept": ("code", "codes"),
    "theme": ("category", "categories"),
    "dimension": ("theme", "themes"),
}


def _pluralize(singular: str) -> str:
    s = singular.strip()
    if s.endswith(("s", "x", "z", "ch", "sh")):
        return s + "es"
    if len(s) >= 2 and s.endswith("y") and s[-2].lower() not in "aeiou":
        return s[:-1] + "ies"
    return s + "s"


def parse_level_names(spec: str | list[str] | dict[str, str] | None, levels: list[str],
                      paper_terms: bool = False) -> dict[str, tuple[str, str]]:
    """Return {internal_type: (singular, plural)} applying paper_terms and/or user overrides."""
    out = dict(DEFAULT_TYPE_NAMES)
    if paper_terms:
        out.update(PAPER_TERM_MAP)
    if not spec:
        return out
    if isinstance(spec, str):
        parts = [p.strip() for p in spec.split(",") if p.strip()]
        if all("=" in p for p in parts):
            spec = dict(p.split("=", 1) for p in parts)
        else:
            spec = {lvl: name for lvl, name in zip(levels, parts)}
    elif isinstance(spec, list):
        spec = {lvl: str(name).strip() for lvl, name in zip(levels, spec) if str(name).strip()}
    if isinstance(spec, dict):
        for k, v in spec.items():
            key, val = str(k).strip(), str(v).strip()
            if not val:
                continue
            if "/" in val:
                sg, pl = (x.strip() for x in val.split("/", 1))
            else:
                sg, pl = val, _pluralize(val)
            out[key] = (sg, pl)
    return out
