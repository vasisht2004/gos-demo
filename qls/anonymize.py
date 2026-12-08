"""Local pre-API anonymisation for sensitive transcripts and field notes.

Replaces identifying names, hospitals/clinics, emails, phone numbers, and custom
terms *before* text is stored in the project ledger or sent to any LLM/MCP client.
The reversible mapping stays on disk in ``.qls_anon/`` and is never exposed via MCP.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

_EMAIL = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{2,5}\)?[\s.-]?)?\d{3,5}[\s.-]?\d{4,5}(?!\w)")
_ORG_SUFFIX = re.compile(
    r"\b([A-Z][A-Za-z0-9&'.-]*(?:\s+[A-Z][A-Za-z0-9&'.-]*){0,3}\s+"
    r"(?:Hospital|Hospitals|Clinic|Medical\s+Cent(?:er|re)|Institute|Nursing\s+Home|College|University))\b"
)
_DR_NAME = re.compile(r"\b((?:Dr\.?|Doctor|Prof\.?)\s+[A-Z][a-zA-Z'.-]+(?:\s+[A-Z][a-zA-Z'.-]+)?)\b")


def load_anon_spec(path: str | Path | None) -> tuple[dict[str, str], list[str]]:
    """Load custom replacements and named hospitals/entities from YAML or JSON."""
    if not path:
        return {}, []
    p = Path(path)
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    if isinstance(raw, list):
        return {}, [str(x) for x in raw if str(x).strip()]
    replacements = {str(k): str(v) for k, v in (raw.get("replacements") or {}).items() if str(k).strip()}
    hospitals = [str(x) for x in (raw.get("hospitals") or []) if str(x).strip()]
    for person in raw.get("people") or []:
        s = str(person).strip()
        if s and s not in replacements:
            replacements[s] = ""
    if not replacements and not hospitals:
        # allow flat {term: placeholder} mapping files directly
        replacements = {
            str(k): str(v)
            for k, v in raw.items()
            if k not in ("people", "hospitals", "replacements") and isinstance(v, str)
        }
    return replacements, hospitals


class Anonymizer:
    """Deterministic local anonymiser shared across a batch of transcripts."""

    def __init__(self, replacements: dict[str, str] | None = None, hospitals: list[str] | None = None):
        self.map: dict[str, str] = {}
        self.counts: dict[str, int] = {}
        self.custom: dict[str, str] = {}
        for k, v in (replacements or {}).items():
            key = k.strip()
            if key:
                self.custom[key.lower()] = v.strip() or self._token("PERSON")
        for h in hospitals or []:
            key = h.strip()
            if key and key.lower() not in self.custom:
                self.custom[key.lower()] = self._token("HOSPITAL")

    def _token(self, kind: str) -> str:
        n = self.counts.get(kind, 0) + 1
        self.counts[kind] = n
        return f"[{kind}_{n}]"

    def _assign(self, original: str, kind: str) -> str:
        norm = " ".join(original.split()).lower()
        if norm in self.custom:
            tok = self.custom[norm]
        elif norm in self.map:
            tok = self.map[norm]
        else:
            tok = self._token(kind)
        self.map[norm] = tok
        return tok

    def anonymize(self, text: str) -> tuple[str, dict[str, str]]:
        """Return (anonymised_text, mapping_used_in_this_document)."""
        used: dict[str, str] = {}

        def record(orig: str, tok: str) -> str:
            used[orig] = tok
            return tok

        # 1. Explicit custom terms (longest first so multi-word names win over single words)
        if self.custom:
            terms = sorted(self.custom, key=len, reverse=True)
            pat = re.compile(r"\b(" + "|".join(re.escape(t) for t in terms) + r")\b", re.I)
            text = pat.sub(lambda m: record(m.group(0), self._assign(m.group(0), "ENTITY")), text)

        # 2. Named hospitals / clinics / universities
        text = _ORG_SUFFIX.sub(lambda m: record(m.group(1), self._assign(m.group(1), "HOSPITAL")), text)

        # 3. Dr. / Prof. names
        def sub_dr(m: re.Match) -> str:
            full = m.group(1)
            if full.startswith("["):
                return full
            return record(full, self._assign(full, "PERSON"))

        text = _DR_NAME.sub(sub_dr, text)

        # 4. Emails and phones
        text = _EMAIL.sub(lambda m: record(m.group(0), self._assign(m.group(0), "EMAIL")), text)

        def sub_phone(m: re.Match) -> str:
            s = m.group(0).strip()
            digits = re.sub(r"\D", "", s)
            if len(digits) < 7 or re.fullmatch(r"(19|20)\d{2}", digits):
                return m.group(0)
            return record(s, self._assign(s, "PHONE"))

        text = _PHONE.sub(sub_phone, text)
        return text, used


def anonymize_text(
    text: str,
    replacements: dict[str, str] | None = None,
    hospitals: list[str] | None = None,
) -> tuple[str, dict[str, str]]:
    """Convenience wrapper for single-document anonymisation."""
    return Anonymizer(replacements=replacements, hospitals=hospitals).anonymize(text)


def save_map(root: Path, source_id: str, mapping: dict[str, Any]) -> Path:
    out_dir = root / ".qls_anon"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{source_id}.json"
    path.write_text(json.dumps(mapping, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
