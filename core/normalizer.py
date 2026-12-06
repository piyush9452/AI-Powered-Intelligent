"""
Layer 2 — text normalisation and pack-size parsing.

Turns free-text product names into comparable token sets and extracts
structured size information ("0.25 kg", "950 - 1050 gm", "1 pc").
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from functools import lru_cache

from config import (
    ABBREVIATIONS,
    COLOR_TOKENS,
    DESCRIPTOR_STOPWORDS,
    MODIFIER_TOKENS,
    PHRASE_SYNONYMS,
    SYNONYMS,
    UNIT_TABLE,
)

_UNIT_PATTERN = r"(kgs?|gms?|grams?|g|ml|ltrs?|litres?|liters?|l|pcs?|pieces?|nos|bundles?|bunch|punnets?|dozen)"
_RANGE_RE = re.compile(rf"(\d+(?:\.\d+)?)\s*(?:-|–|to)\s*(\d+(?:\.\d+)?)\s*{_UNIT_PATTERN}\b", re.I)
_SINGLE_RE = re.compile(rf"(\d+(?:\.\d+)?)\s*{_UNIT_PATTERN}\b", re.I)
_PAREN_RE = re.compile(r"\(([^)]*)\)")


# --------------------------------------------------------------------------- #
# Units & sizes                                                               #
# --------------------------------------------------------------------------- #
def canonical_unit(unit: object) -> str | None:
    """Map a raw unit string to a key of UNIT_TABLE, or None if unknown/blank."""
    if unit is None:
        return None
    if re.search(r"\d", str(unit)):   # "250gm" is a size, not a unit -> invalid unit
        return None
    u = re.sub(r"[^a-z]", "", str(unit).strip().lower())
    if not u or u == "nan":
        return None
    u = ABBREVIATIONS.get(u, u)
    if u in UNIT_TABLE:
        return u
    if u.endswith("s") and u[:-1] in UNIT_TABLE:
        return u[:-1]
    return None


def unit_dimension(unit: object) -> str | None:
    cu = canonical_unit(unit)
    return UNIT_TABLE[cu][0] if cu else None


@dataclass(frozen=True)
class SizeSpec:
    """A pack size expressed in base units (gm / ml / count) as a closed range."""

    dimension: str
    low: float
    high: float
    source: str = ""

    @property
    def label(self) -> str:
        unit = {"weight": "g", "volume": "ml"}.get(self.dimension, self.dimension)
        fmt = lambda v: f"{v:g}"
        if self.dimension in ("weight", "volume") and self.low >= 1000 and self.low == self.high:
            big = "kg" if self.dimension == "weight" else "L"
            return f"{self.low / 1000:g} {big}"
        if self.low == self.high:
            return f"{fmt(self.low)} {unit}"
        return f"{fmt(self.low)}–{fmt(self.high)} {unit}"

    def contains(self, other: "SizeSpec", tolerance: float) -> bool:
        if self.dimension != other.dimension:
            return False
        lo, hi = self.low * (1 - tolerance), self.high * (1 + tolerance)
        return lo <= other.low and other.high <= hi


def make_size(quantity: object, unit: object, source: str = "") -> SizeSpec | None:
    try:
        q = float(quantity)
    except (TypeError, ValueError):
        return None
    if q != q or q <= 0:  # NaN or non-positive
        return None
    cu = canonical_unit(unit)
    if not cu:
        return None
    dim, factor = UNIT_TABLE[cu]
    return SizeSpec(dim, q * factor, q * factor, source)


def parse_sizes_from_text(text: object, source: str = "text") -> list[SizeSpec]:
    """Extract sizes such as '450-550 gm', '1 pc', '0.5kg' from free text."""
    if text is None:
        return []
    s = str(text)
    sizes: list[SizeSpec] = []
    consumed: list[tuple[int, int]] = []
    for m in _RANGE_RE.finditer(s):
        cu = canonical_unit(m.group(3))
        if cu:
            dim, f = UNIT_TABLE[cu]
            lo, hi = sorted((float(m.group(1)) * f, float(m.group(2)) * f))
            sizes.append(SizeSpec(dim, lo, hi, source))
            consumed.append(m.span())
    for m in _SINGLE_RE.finditer(s):
        if any(a <= m.start() < b for a, b in consumed):
            continue
        spec = make_size(m.group(1), m.group(2), source)
        if spec:
            sizes.append(spec)
    return sizes


def strip_size_tokens(text: str) -> str:
    text = _RANGE_RE.sub(" ", text)
    return _SINGLE_RE.sub(" ", text)


# --------------------------------------------------------------------------- #
# Text                                                                        #
# --------------------------------------------------------------------------- #
def ascii_fold(text: str) -> str:
    """Unicode-normalise and drop non-Latin script (e.g. Devanagari annotations)."""
    text = unicodedata.normalize("NFKD", text)
    return text.encode("ascii", "ignore").decode("ascii")


def basic_clean(text: object) -> str:
    """Layer 1 normalisation: case, whitespace and punctuation only."""
    if text is None:
        return ""
    s = ascii_fold(str(text)).lower()
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def singularize(token: str) -> str:
    if len(token) <= 3 or token.isdigit():
        return token
    if token.endswith("ves") and len(token) > 4:          # leaves -> leaf
        return token[:-3] + "f"
    if token.endswith("ies") and len(token) > 4:          # berries -> berry
        return token[:-3] + "y"
    if token.endswith("oes"):                             # tomatoes -> tomato
        return token[:-2]
    if token.endswith(("ches", "shes", "sses", "xes")):   # bunches -> bunch
        return token[:-2]
    if token.endswith("s") and not token.endswith(("ss", "us", "is")):
        return token[:-1]
    return token


@dataclass
class NormalizedName:
    raw: str
    clean: str                       # Layer-1 form
    tokens: list[str]                # Layer-2 tokens (synonyms, singular, no descriptors)
    core: frozenset[str] = field(default_factory=frozenset)       # identifying tokens
    modifiers: frozenset[str] = field(default_factory=frozenset)
    colors: frozenset[str] = field(default_factory=frozenset)

    @property
    def key(self) -> str:
        return " ".join(self.tokens)

    @property
    def sorted_key(self) -> str:
        return " ".join(sorted(self.tokens))


@lru_cache(maxsize=20000)
def normalize_name(text: object) -> NormalizedName:
    raw = "" if text is None else str(text)
    clean = basic_clean(raw)
    s = basic_clean(strip_size_tokens(ascii_fold(raw)))
    for phrase, repl in PHRASE_SYNONYMS.items():
        s = re.sub(rf"\b{re.escape(phrase)}\b", repl, s)
    tokens: list[str] = []
    for tok in s.split():
        tok = ABBREVIATIONS.get(tok, tok)
        tok = singularize(tok)
        tok = SYNONYMS.get(tok, tok)
        if tok in DESCRIPTOR_STOPWORDS or tok.isdigit() or len(tok) < 2:
            continue
        if tok not in tokens:
            tokens.append(tok)
    core = frozenset(t for t in tokens if t not in MODIFIER_TOKENS)
    return NormalizedName(
        raw=raw,
        clean=clean,
        tokens=tokens,
        core=core,
        modifiers=frozenset(t for t in tokens if t in MODIFIER_TOKENS),
        colors=frozenset(t for t in tokens if t in COLOR_TOKENS),
    )


def name_aliases(parent_name: object) -> list[NormalizedName]:
    """
    Alternative names under which a catalogue product may be referred to.

    "Rose Apple/Panneer - Natural"  -> ["rose apple panneer", "roseapple", "panneer"]
    "Raw Banana (For Curry) - Natural" -> ["raw banana curry", "raw banana"]
    """
    raw = "" if parent_name is None else str(parent_name)
    variants: list[str] = [raw]
    no_paren = _PAREN_RE.sub(" ", raw)
    variants.append(no_paren)
    # Main name before the first " - " descriptor.
    variants.append(re.split(r"\s[-–]\s", no_paren)[0])
    # Each "/"-separated alternate name.
    for part in re.split(r"/", no_paren):
        variants.append(re.split(r"\s[-–]\s", part)[0])
    # Parenthetical content that is itself a product name ("Kale (Leaf Cabbage)").
    for inner in _PAREN_RE.findall(raw):
        for part in inner.split("/"):
            if len(normalize_name(part).tokens) >= 2:
                variants.append(part)

    seen: set[tuple[str, str]] = set()
    out: list[NormalizedName] = []
    for v in variants:
        n = normalize_name(v)
        if n.tokens and (n.key, n.clean) not in seen:
            seen.add((n.key, n.clean))
            out.append(n)
    return out
