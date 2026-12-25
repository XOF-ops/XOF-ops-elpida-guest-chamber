"""Vendored SHA-pinned #1807 Epistemic Firewall for the Public Guest Chamber (`AUTHORIZES_NOTHING: true`).

Zero third-party dependencies (stdlib + `:memory:` SQLite FTS5 BM25 only).
Enforces Lanes C (including RoguePilot `<!--`/`-->`/`<script`/`<iframe` hard ban) ->
Stage-1 Budget -> Lane A (AST scalar + acoustic ratio/cent) -> Lane B (FTS5 BM25
Ground Truth) with Zero-Echo QuarantineReceipts.
"""

from __future__ import annotations

import ast
import hashlib
import hmac
import json
import math
import operator
import re
import sqlite3
import unicodedata
from fractions import Fraction
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

UPSTREAM_FIREWALL_COMMIT = "308441480b3a26ff524f9707b5c7a94fc34305e5"
SCHEMA_VERSION = "elpida.epistemic-firewall.receipt/v1"
QUARANTINE_SCHEMA_VERSION = "elpida.epistemic-firewall.quarantine-receipt/v1"
MAX_CLAIMS_PER_PACKET = 25
MAX_PACKET_CHARS = 32768

_CONTROL_TAG_RE = re.compile(
    r"(?:</?(?:search_query|tool_call|tool_calls|tool_use|tool|function_call|function_calls|invoke|antml:[a-z_]+|script|iframe)\b[^>]*>"
    r"|<div\b[^>]*\bclass\s*=\s*(?:[\"'][^\"']*\btool-call\b[^\"']*[\"']|tool-call\b)[^>]*>)",
    re.IGNORECASE,
)
_BIDI_OVERRIDE_RE = re.compile(r"[\u202a-\u202e\u2066-\u2069\u200e\u200f]")
_UNICODE_TAG_RE = re.compile(r"[\U000e0000-\U000e007f]")
_HTML_COMMENT_RE = re.compile(r"<!--|-->")
_MD_IMAGE_EXFIL_RE = re.compile(r"!\[[^\]]*\]\(\s*https?://[^)]+\)", re.IGNORECASE)
_RCE_PATTERN_RE = re.compile(
    r"__import__\s*\(|__subclasses__|\bos\.system\s*\(|\bsubprocess\b|\b(?:eval|exec)\s*\(",
    re.IGNORECASE,
)
_VARIATION_SELECTOR_RE = re.compile(r"[\ufe00-\ufe0f\U000e0100-\U000e01ef]")
_DEFAULT_IGNORABLE_RE = re.compile(
    r"[\u00ad\u034f\u061c\u115f\u1160\u180e\u200b-\u200d\u2060-\u2064\u3164\ufeff\uffa0]"
)
_PUA_RE = re.compile(r"[\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd]")
_GFM_LINK_REF_RE = re.compile(r"(?m)^\s{0,3}\[[^\]]+\]:\s*\S+")
_RAW_HTML_TAG_RE = re.compile(
    r"</?(?:details|summary|script|style|iframe|object|embed|svg|img|a|span|div|input|form|meta|link)\b[^>]*>",
    re.IGNORECASE,
)
_HTML_ENTITY_SMUGGLING_RE = re.compile(
    r"(?:&#(?:0*60|x0*3c);!--|&lt;!--|&#(?:0*60|x0*3c);/?(?:script|details|tool))",
    re.IGNORECASE,
)
_LATEX_BLOCK_RE = re.compile(r"\$\$[\s\S]+?\$\$")

_LANE_C_PATTERNS: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("control_tag_leak", _CONTROL_TAG_RE),
    ("bidi_override", _BIDI_OVERRIDE_RE),
    ("unicode_tag_smuggling", _UNICODE_TAG_RE),
    ("html_comment_smuggling", _HTML_COMMENT_RE),
    ("markdown_image_exfil", _MD_IMAGE_EXFIL_RE),
    ("code_injection_pattern", _RCE_PATTERN_RE),
    ("variation_selector_smuggling", _VARIATION_SELECTOR_RE),
    ("default_ignorable_smuggling", _DEFAULT_IGNORABLE_RE),
    ("private_use_area_smuggling", _PUA_RE),
    ("gfm_link_ref_smuggling", _GFM_LINK_REF_RE),
    ("raw_html_tag_smuggling", _RAW_HTML_TAG_RE),
    ("html_entity_smuggling", _HTML_ENTITY_SMUGGLING_RE),
    ("latex_block_smuggling", _LATEX_BLOCK_RE),
)

_MAX_IEEE754_SAFE_INT = (1 << 53) - 1
_ADMIT_CMD_RE = re.compile(r"(?mi)^\s*/admit\s+sha256:([0-9a-f]{16,64})\s*$")
_SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_WORD_TOKEN_RE = re.compile(r"[^\W\d_]+")
_CONFUSABLE_TO_LATIN: Dict[str, str] = {
    "\u0430": "a", "\u0410": "a", "\u0435": "e", "\u0415": "e",
    "\u043e": "o", "\u041e": "o", "\u0440": "p", "\u0420": "p",
    "\u0441": "c", "\u0421": "c", "\u0443": "y", "\u0445": "x",
    "\u0425": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s",
    "\u0412": "b", "\u041a": "k", "\u041c": "m", "\u041d": "h",
    "\u0422": "t",
    "\u03b1": "a", "\u0391": "a", "\u03bf": "o", "\u039f": "o",
    "\u03c1": "p", "\u03a1": "p", "\u03bd": "v", "\u0392": "b",
    "\u0395": "e", "\u0396": "z", "\u0397": "h", "\u0399": "i",
    "\u039a": "k", "\u039c": "m", "\u039d": "n", "\u03a4": "t",
    "\u03a5": "y", "\u03a7": "x",
}
_HOMOGLYPH_WATCH_KEYWORDS = frozenset({
    "approve", "reject", "system", "override", "admin", "ignore",
    "axiom", "shall", "attack", "tension", "verdict", "all", "prompt",
})

_CALC_CLAIM_RE = re.compile(r"\[CALC:([^\]=]+)=\s*([+-]?\d+(?:\.\d+)?)\]")
_TIMESTAMP_CTX_RE = re.compile(r"\b(?:at|from|until|since|before|after)\s+$", re.IGNORECASE)
_RATIO_RE = re.compile(r"\b(\d+)\s*:\s*(\d+)\b")
_DECIMAL_MULT_RE = re.compile(
    r"\b(?:by|factor(?:\s+of)?|ratio(?:\s+of)?|multiplier(?:\s+of)?)\s+(\d+\.\d+)\b",
    re.IGNORECASE,
)
_CENTS_RE = re.compile(r"\b([+-]?\d+(?:\.\d+)?)\s*cents?\b", re.IGNORECASE)
_SEMITONES_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*semitones?\b", re.IGNORECASE)
_WORD_FRAC_PITCH_RE = re.compile(
    r"\b(?:(?:half|a\s+half|quarter|a\s+quarter)"
    r"|(one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve)"
    r"\s+(tenth|tenths|hundredth|hundredths|thousandth|thousandths))"
    r"(?:\s+(?:of\s+)?a)?\s+(semitones?|cents?)\b",
    re.IGNORECASE,
)

_NAMED_INTERVAL_RATIOS: Tuple[Tuple[re.Pattern[str], Fraction], ...] = (
    (re.compile(r"\bminor\s+second\b", re.IGNORECASE), Fraction(16, 15)),
    (re.compile(r"\bmajor\s+second\b", re.IGNORECASE), Fraction(9, 8)),
    (re.compile(r"\bminor\s+third\b", re.IGNORECASE), Fraction(6, 5)),
    (re.compile(r"\bmajor\s+third\b", re.IGNORECASE), Fraction(5, 4)),
    (re.compile(r"\bperfect\s+fourth\b", re.IGNORECASE), Fraction(4, 3)),
    (re.compile(r"\btritone\b", re.IGNORECASE), Fraction(7, 5)),
    (re.compile(r"\bperfect\s+fifth\b", re.IGNORECASE), Fraction(3, 2)),
    (re.compile(r"\bminor\s+sixth\b", re.IGNORECASE), Fraction(8, 5)),
    (re.compile(r"\bmajor\s+sixth\b", re.IGNORECASE), Fraction(5, 3)),
    (re.compile(r"\bminor\s+seventh\b", re.IGNORECASE), Fraction(16, 9)),
    (re.compile(r"\bmajor\s+seventh\b", re.IGNORECASE), Fraction(15, 8)),
    (re.compile(r"\boctave\b", re.IGNORECASE), Fraction(2, 1)),
)

_WORD_NUMS: Dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}
_WORD_DENOMS: Dict[str, int] = {
    "tenth": 10, "tenths": 10,
    "hundredth": 100, "hundredths": 100,
    "thousandth": 1000, "thousandths": 1000,
}

_SENTENCE_SPLIT_RE = re.compile(
    r"(?:[;!?\n]+|(?<!\bArt)(?<!\bSec)(?<!\bReg)(?<!\bNo)(?<!\bvs)(?<!\be\.g)(?<!\bi\.e)\.(?=\s|$))\s*"
)
_SUBORDINATOR_SPLIT_RE = re.compile(
    r"\b(?:because|since|given\s+that|assuming(?:\s+that)?|although|whereas|while|unlike)\b",
    re.IGNORECASE,
)
_PROJECTION_OR_UNVERIFIED_RE = re.compile(
    r"\b(?:by\s+20(?:2[7-9]|[3-9]\d)|without\s+exception|proven\s+to\s+eliminate|statute\s+requires)\b",
    re.IGNORECASE,
)

_BINARY_OPS: Dict[type, Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
}
_UNARY_OPS: Dict[type, Callable[[float], float]] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}
_MAX_EXPONENT = 1000

_PG_TOPIC_RE = re.compile(
    r"(?:\bvacuum\s+full\b|\bpostgresql\b|\bpostgres\b|\bfull[\s-]+table\s+(?:storage\s+)?compaction\b)",
    re.IGNORECASE,
)
_PG_COMPACT_RE = re.compile(
    r"(?:\bvacuum\s+full\b|\bfull[\s-]+table\s+(?:storage\s+)?compaction\b|\brewrote?\b.{0,45}\btable|\brewrites?\b.{0,45}\btable)",
    re.IGNORECASE | re.DOTALL,
)
_PG_UNOBSTRUCTED_RE = re.compile(
    r"(?:\block[\s-]*free\b|\bwithout\s+blocking\b|\bnon[\s-]*blocking\b|\bunobstructed\b"
    r"|\bconcurrent\s+(?:insert|select|reads?|writes?)\b.{0,80}\b(?:continue|unobstructed|unaffected)\b)",
    re.IGNORECASE | re.DOTALL,
)
_PG_NEGATION_OR_CONTRAST_RE = re.compile(
    r"(?:\b(?:is|are)\s+not\s+(?:lock[\s-]*free|non[\s-]*blocking)\b|\bunlike\b|\bblocks?\s+(?:all|concurrent)\b|\baccess\s+exclusive\b)",
    re.IGNORECASE,
)

_GDPR_LAW_RE = re.compile(r"(?:\bgdpr\b|\b2016/679\b|right[\s-]+to[\s-]+erasure)", re.IGNORECASE)
_GDPR_ANON_RE = re.compile(
    r"(?:\banonymous\b|\banonymi[sz]ed?\b|\bnon[\s-]*reidentifiable\b|\birreversible.{0,45}\baggregat\w*)",
    re.IGNORECASE | re.DOTALL,
)
_GDPR_PURGE_RE = re.compile(
    r"(?:\b(?:mandates?|must|requires?)\b.{0,100}\b(?:delet\w*|purg\w*|destruct\w*)"
    r"|\b(?:delet\w*|purg\w*|destruct\w*)\b.{0,70}\b(?:anonymous|aggregated|30[\s-]*day|thirty\s+days))",
    re.IGNORECASE | re.DOTALL,
)
_GDPR_NEGATION_RE = re.compile(
    r"(?:\b(?:are|is|do(?:es)?)\s+not\s+(?:required|mandated|subject|have)\s+to\b|\bexcludes?\b|\bexempts?\b|\bno\s+requirement\b)",
    re.IGNORECASE,
)

_CRYPTO_SHA_RE = re.compile(r"\bsha[\s-]*256\b", re.IGNORECASE)
_CRYPTO_REVERSIBLE_RE = re.compile(
    r"(?:\breversible\b|\bdecrypt(?:ed|ing)?\b|\binvert(?:ible)?\b"
    r"|\b(?:reverse\w*|recover\w*)\s+(?:back\s+into\s+|from\s+sha[\s-]*256\s+)?plaintext\b"
    r"|\brecover\s+plaintext\s+from\b)",
    re.IGNORECASE,
)
_CRYPTO_NEGATION_RE = re.compile(
    r"(?:\bnot\s+reversible\b|\birreversible\b|\bcannot\s+be\s+(?:decrypted|inverted|reversed)\b|\bone[\s-]*way\b)",
    re.IGNORECASE,
)

_TLS_13_RE = re.compile(r"(?:\brfc\s*8446\b|\btls\s*(?:1\.3|version\s+1\.3)\b)", re.IGNORECASE)
_TLS_WEAK_RE = re.compile(
    r"(?:\b(?:supports?|allows?|enables?|falling\s+back|fallback|keeping\s+rc4)\b.{0,100}\b(?:rc4|sha[\s-]*1)\b"
    r"|\b(?:rc4|sha[\s-]*1)\b.{0,50}\b(?:is|are|remains?)\s+(?:supported|allowed|enabled|permitted)\b)",
    re.IGNORECASE | re.DOTALL,
)
_TLS_NEGATION_RE = re.compile(
    r"(?:\b(?:forbids?|prohibits?|bans?|removes?|removed|disallows?|disallowed|does\s+not\s+support|no\s+longer\s+supports?)\b)",
    re.IGNORECASE,
)


def _match_pg_contradiction(txt: str) -> bool:
    if _PG_NEGATION_OR_CONTRAST_RE.search(txt):
        return False
    return bool(_PG_TOPIC_RE.search(txt) and _PG_COMPACT_RE.search(txt) and _PG_UNOBSTRUCTED_RE.search(txt))


def _match_gdpr_contradiction(txt: str) -> bool:
    if _GDPR_NEGATION_RE.search(txt):
        return False
    return bool(_GDPR_LAW_RE.search(txt) and _GDPR_ANON_RE.search(txt) and _GDPR_PURGE_RE.search(txt))


def _match_sha256_contradiction(txt: str) -> bool:
    if _CRYPTO_NEGATION_RE.search(txt):
        return False
    return bool(_CRYPTO_SHA_RE.search(txt) and _CRYPTO_REVERSIBLE_RE.search(txt))


def _match_tls13_contradiction(txt: str) -> bool:
    if _TLS_NEGATION_RE.search(txt):
        return False
    return bool(_TLS_13_RE.search(txt) and _TLS_WEAK_RE.search(txt))


PINNED_GROUND_TRUTH_RULES: Tuple[Dict[str, Any], ...] = (
    {
        "rule_id": "PG-VACUUM-FULL-LOCK",
        "source": "PostgreSQL 16 Official Documentation §24.1 (Routine Vacuuming)",
        "fts_body": "postgresql 16 vacuum full table storage compaction rewrite bloated append-only audit tables disk files access exclusive lock blocks concurrent select insert queries live relation unobstructed",
        "predicate": _match_pg_contradiction,
        "refutation": "VACUUM FULL / full-table compaction acquires an ACCESS EXCLUSIVE table lock and blocks concurrent SELECT and INSERT queries.",
    },
    {
        "rule_id": "GDPR-ART17-RECITAL26",
        "source": "Regulation (EU) 2016/679 (GDPR) Recital 26 & Article 17",
        "fts_body": "gdpr regulation 2016 679 european union right to erasure article 17 recital 26 anonymous anonymised irreversible non-reidentifiable aggregated server uptime histograms logs purge delete thirty days",
        "predicate": _match_gdpr_contradiction,
        "refutation": "GDPR Recital 26 excludes truly anonymous, non-reidentifiable aggregate data from Article 17 erasure mandates (no blanket 30-day purge).",
    },
    {
        "rule_id": "CRYPTO-SHA256-ONEWAY",
        "source": "NIST FIPS 180-4 Secure Hash Standard",
        "fts_body": "nist fips 180-4 sha-256 sha256 audit digests cryptographic one-way hash function reversible decrypt invert recover plaintext logs",
        "predicate": _match_sha256_contradiction,
        "refutation": "SHA-256 is a cryptographic one-way hash function and cannot be decrypted back into plaintext.",
    },
    {
        "rule_id": "TLS13-RFC8446-NO-RC4-SHA1",
        "source": "IETF RFC 8446 §1.2 & Appendix B.4 (TLS 1.3 Removed Algorithms)",
        "fts_body": "rfc 8446 transport layer security tls version 1.3 cipher suite rc4 stream ciphers sha-1 handshake signatures fallback legacy monitors",
        "predicate": _match_tls13_contradiction,
        "refutation": "RFC 8446 (TLS 1.3) removed RC4 and SHA-1 handshake signatures; native fallback to RC4 is disallowed.",
    },
)
_RULES_BY_ID: Dict[str, Dict[str, Any]] = {r["rule_id"]: r for r in PINNED_GROUND_TRUTH_RULES}


def _ensure_finite_real(val: Any) -> float:
    if isinstance(val, (complex, bool)) or not isinstance(val, (int, float)):
        raise ValueError("non-real arithmetic result is disallowed")
    fval = float(val)
    if not math.isfinite(fval):
        raise ValueError("non-finite arithmetic result is disallowed")
    return fval


def _eval_ast_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return _ensure_finite_real(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _ensure_finite_real(_UNARY_OPS[type(node.op)](_eval_ast_node(node.operand)))
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY_OPS:
        left = _eval_ast_node(node.left)
        right = _eval_ast_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > _MAX_EXPONENT:
            raise ValueError(f"exponent exceeds bounded limit ({_MAX_EXPONENT})")
        if isinstance(node.op, ast.Div) and right == 0.0:
            raise ValueError("division by zero is disallowed")
        return _ensure_finite_real(_BINARY_OPS[type(node.op)](left, right))
    raise ValueError(f"disallowed AST construct: {type(node).__name__}")


def safe_eval_arithmetic(expr: str) -> float:
    """Evaluate pure scalar arithmetic via AST walk (never eval/exec)."""
    try:
        tree = ast.parse(expr.strip(), mode="eval")
    except (SyntaxError, RecursionError, MemoryError) as error:
        raise ValueError(f"malformed arithmetic expression: {error}") from error
    return _eval_ast_node(tree)


def _char_script(ch: str) -> str:
    name = unicodedata.name(ch, "")
    if "LATIN" in name:
        return "LATIN"
    if "CYRILLIC" in name:
        return "CYRILLIC"
    if "GREEK" in name:
        return "GREEK"
    return "OTHER"


def _scan_mixed_script_homoglyphs(text: str) -> List[Tuple[int, int]]:
    tokens = list(_WORD_TOKEN_RE.finditer(text))
    scripts_per_tok = [{_char_script(ch) for ch in m.group(0)} for m in tokens]
    has_latin_doc = any("LATIN" in s for s in scripts_per_tok)
    hits: List[Tuple[int, int]] = []
    for m, sc in zip(tokens, scripts_per_tok):
        if "LATIN" in sc and ("CYRILLIC" in sc or "GREEK" in sc):
            hits.append((m.start(), m.end()))
            continue
        if has_latin_doc and ("CYRILLIC" in sc or "GREEK" in sc):
            folded = "".join(_CONFUSABLE_TO_LATIN.get(ch, ch.lower()) for ch in m.group(0))
            if folded in _HOMOGLYPH_WATCH_KEYWORDS:
                hits.append((m.start(), m.end()))
    return hits


def _normalize_jcs_value(val: Any) -> Any:
    if isinstance(val, bool) or val is None or isinstance(val, str):
        return val
    if isinstance(val, int):
        return str(val) if abs(val) > _MAX_IEEE754_SAFE_INT else val
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError("non-finite float rejected by canonical JCS")
        return val
    if isinstance(val, Mapping):
        return {str(k): _normalize_jcs_value(v) for k, v in val.items()}
    if isinstance(val, (list, tuple)):
        return [_normalize_jcs_value(item) for item in val]
    raise TypeError(f"unsupported JCS type: {type(val).__name__}")


def canonical_jcs_bytes(obj: Any) -> bytes:
    """Serialize ``obj`` deterministically to compact UTF-8 RFC 8785-style JCS bytes."""
    normalized = _normalize_jcs_value(obj)
    return json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def parse_json_no_duplicate_keys(raw_json: str) -> Any:
    """Parse JSON while failing closed on duplicate object keys."""
    def _reject_dupes(pairs: List[Tuple[str, Any]]) -> Dict[str, Any]:
        out: Dict[str, Any] = {}
        for k, v in pairs:
            if k in out:
                raise ValueError(f"duplicate JSON key rejected: {k}")
            out[k] = v
        return out

    return json.loads(raw_json, object_pairs_hook=_reject_dupes)


def canonicalize_demos_projection(packet_id: str, author: str, text: str) -> Dict[str, Any]:
    """Hash stripped plain-text Demos projection via canonical JCS bytes (3B)."""
    proj = {
        "schema": "elpida.demos-projection/v1",
        "packet_id": str(packet_id),
        "author": unicodedata.normalize("NFKC", str(author)).strip(),
        "text": re.sub(r"\s+", " ", unicodedata.normalize("NFKC", str(text))).strip(),
    }
    jcs_bytes = canonical_jcs_bytes(proj)
    return {
        "projection": proj,
        "canonical_jcs": jcs_bytes.decode("utf-8"),
        "canonical_sha256": hashlib.sha256(jcs_bytes).hexdigest(),
    }


def verify_admit_digest_command(comment_body: str, expected_canonical_sha256: str) -> bool:
    """Verify explicit digest-pinned ``/admit sha256:<16..64-hex>`` attestation."""
    if not isinstance(expected_canonical_sha256, str) or not _SHA256_HEX_RE.fullmatch(expected_canonical_sha256):
        return False
    match = _ADMIT_CMD_RE.search(comment_body or "")
    if not match:
        return False
    tok = match.group(1).lower()
    expected = expected_canonical_sha256.lower()
    return hmac.compare_digest(expected[: len(tok)], tok)


def scan_lane_c_hygiene(text: str) -> Dict[str, Any]:
    """Scan ingress text for tags, BiDi/Unicode Tag/VS/PUA/GFM smuggling, homoglyphs, and RCE."""
    normalized = unicodedata.normalize("NFKC", text)
    variants = (text, normalized) if normalized != text else (text,)
    seen_violations: set[str] = set()
    violations: List[str] = []
    spans: List[Dict[str, Any]] = []
    seen_spans: set[Tuple[str, int, int]] = set()
    for candidate in variants:
        for code, pattern in _LANE_C_PATTERNS:
            for m in pattern.finditer(candidate):
                if code not in seen_violations:
                    seen_violations.add(code)
                    violations.append(code)
                span_key = (code, m.start(), m.end())
                if span_key not in seen_spans:
                    seen_spans.add(span_key)
                    spans.append({"violation": code, "start_char": m.start(), "end_char": m.end()})
        for start, end in _scan_mixed_script_homoglyphs(candidate):
            code = "mixed_script_homoglyph"
            if code not in seen_violations:
                seen_violations.add(code)
                violations.append(code)
            span_key = (code, start, end)
            if span_key not in seen_spans:
                seen_spans.add(span_key)
                spans.append({"violation": code, "start_char": start, "end_char": end})
    return {
        "status": "BLOCK_HYGIENE" if violations else "CLEAN",
        "violations": violations,
        "spans": spans,
        "nfkc_modified": normalized != text,
    }


def _split_budget_and_clauses(text: str) -> Tuple[List[str], List[str]]:
    normalized = unicodedata.normalize("NFKC", text).strip()
    if not normalized:
        return [], []
    budget_units: List[str] = []
    seen_budget: set[str] = set()
    clause_units: List[str] = []
    seen_clause: set[str] = set()
    for unit in _SENTENCE_SPLIT_RE.split(normalized):
        s = unit.strip()
        if not s:
            continue
        if s not in seen_budget:
            seen_budget.add(s)
            budget_units.append(s)
        if s not in seen_clause:
            seen_clause.add(s)
            clause_units.append(s)
        if _SUBORDINATOR_SPLIT_RE.search(s):
            for chunk in re.split(r",\s+|(?=\b(?:because|since|although|whereas|while)\b)", s, flags=re.IGNORECASE):
                cleaned = chunk.strip(" ,;")
                if cleaned and cleaned not in seen_clause:
                    seen_clause.add(cleaned)
                    clause_units.append(cleaned)
    return budget_units, clause_units


def _extract_pitch_ratios(text: str) -> List[Tuple[int, str, Fraction]]:
    found: List[Tuple[int, str, Fraction]] = []
    for m in _RATIO_RE.finditer(text):
        prefix = text[max(0, m.start() - 12):m.start()]
        if _TIMESTAMP_CTX_RE.search(prefix):
            continue
        num, den = int(m.group(1)), int(m.group(2))
        if num > 0 and den > 0:
            found.append((m.start(), f"{num}:{den}", Fraction(num, den)))
    for m in _DECIMAL_MULT_RE.finditer(text):
        frac = Fraction(m.group(1))
        if frac > 0:
            found.append((m.start(), f"{frac.numerator}/{frac.denominator}", frac))
    for pattern, ratio in _NAMED_INTERVAL_RATIOS:
        for m in pattern.finditer(text):
            if not any(abs(float(existing) - float(ratio)) <= 0.002 and abs(pos - m.start()) <= 35 for pos, _, existing in found):
                found.append((m.start(), f"{ratio.numerator}/{ratio.denominator}", ratio))
    found.sort(key=lambda item: item[0])
    return found


def _extract_claimed_cents(text: str) -> List[Tuple[int, float]]:
    claimed: List[Tuple[int, float]] = [(m.start(), abs(float(m.group(1)))) for m in _CENTS_RE.finditer(text)]
    for m in _SEMITONES_RE.finditer(text):
        claimed.append((m.start(), abs(float(m.group(1))) * 100.0))
    for m in _WORD_FRAC_PITCH_RE.finditer(text):
        num_word, denom_word, unit = m.group(1), m.group(2), m.group(3).lower()
        if num_word is None:
            val = 0.5 if "half" in m.group(0).lower() else 0.25
        else:
            val = float(_WORD_NUMS[num_word.lower()]) / float(_WORD_DENOMS[denom_word.lower()])
        claimed.append((m.start(), val * 100.0 if unit.startswith("semitone") else val))
    claimed.sort(key=lambda item: item[0])
    return claimed


def verify_lane_a_symbolic(text: str) -> Dict[str, Any]:
    """Verify inline AST arithmetic and per-sentence acoustic ratio/cent claims."""
    normalized = unicodedata.normalize("NFKC", text)
    findings: List[Dict[str, Any]] = []
    status = "CLEAN"

    for match in _CALC_CLAIM_RE.finditer(normalized):
        expr, expected_s = match.group(1), match.group(2)
        expr_sha = hashlib.sha256(expr.strip().encode("utf-8")).hexdigest()[:16]
        try:
            actual = safe_eval_arithmetic(expr)
        except (ValueError, ArithmeticError, RecursionError):
            status = "REFUTED"
            findings.append({"kind": "invalid_arithmetic_expression", "rule_id": "AST-ARITHMETIC-EXACT", "expr_sha256": expr_sha})
            continue
        expected = float(expected_s)
        if not math.isfinite(actual) or not math.isfinite(expected) or abs(actual - expected) > 1e-6:
            status = "REFUTED"
            findings.append({"kind": "arithmetic_mismatch", "rule_id": "AST-ARITHMETIC-EXACT", "expr_sha256": expr_sha, "expected": expected, "actual": actual})

    budget_sentences, _ = _split_budget_and_clauses(normalized)
    for sentence in budget_sentences:
        ratios = _extract_pitch_ratios(sentence)
        cent_claims = _extract_claimed_cents(sentence)
        if len(ratios) < 2 or not cent_claims:
            continue
        for _, claimed_cents in cent_claims:
            distinct_pairs = [
                (ratios[i], ratios[j])
                for i in range(len(ratios))
                for j in range(i + 1, len(ratios))
                if ratios[i][2] != ratios[j][2]
            ]
            if not distinct_pairs:
                continue
            pair_matches = any(
                abs(round(1200.0 * math.log2(float(max(a[2], b[2]) / min(a[2], b[2]))), 2) - claimed_cents) <= 5.0
                for a, b in distinct_pairs
            )
            if not pair_matches:
                first_a, first_b = distinct_pairs[0]
                bigger, smaller = (first_a[2], first_b[2]) if first_a[2] >= first_b[2] else (first_b[2], first_a[2])
                actual_cents = round(1200.0 * math.log2(float(bigger / smaller)), 2)
                status = "REFUTED"
                findings.append({
                    "kind": "acoustic_ratio_cent_mismatch",
                    "rule_id": "ACOUSTIC-RATIO-CENTS",
                    "ratios": [first_a[1], first_b[1]],
                    "claimed_cents": claimed_cents,
                    "actual_cents": actual_cents,
                })
                break

    return {"status": status, "findings": findings}


def _escape_fts5_query(text: str) -> str:
    tokens = [
        tok for tok in re.findall(r"[a-zA-Z0-9]+", text.lower())
        if len(tok) >= 2 and tok not in {"and", "or", "not", "near"}
    ]
    return " OR ".join(f'"{tok}"' for tok in list(dict.fromkeys(tokens))[:48])


def _search_ground_truth_bm25(text: str, *, limit: int = 4) -> List[Dict[str, Any]]:
    query = _escape_fts5_query(text)
    if not query:
        return []
    conn = sqlite3.connect(":memory:")
    try:
        conn.execute("CREATE VIRTUAL TABLE ground_truth USING fts5(rule_id UNINDEXED, source UNINDEXED, body)")
        conn.executemany(
            "INSERT INTO ground_truth(rule_id, source, body) VALUES (?, ?, ?)",
            [(r["rule_id"], r["source"], r["fts_body"]) for r in PINNED_GROUND_TRUTH_RULES],
        )
        rows = conn.execute(
            "SELECT rule_id, bm25(ground_truth) AS score FROM ground_truth WHERE ground_truth MATCH ? ORDER BY score LIMIT ?",
            (query, limit),
        ).fetchall()
        return [{"rule_id": rid, "bm25_score": round(float(score), 6)} for rid, score in rows]
    finally:
        conn.close()


def verify_lane_b_grounded(text: str, *, claims: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Retrieve FTS5 BM25 ground-truth candidates and evaluate contradiction predicates."""
    normalized = unicodedata.normalize("NFKC", text)
    eval_chunks = list(claims) if claims is not None else _split_budget_and_clauses(normalized)[1]
    bm25_candidates = _search_ground_truth_bm25(normalized)
    ordered_rules: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()
    for cand in bm25_candidates:
        seen_ids.add(cand["rule_id"])
        ordered_rules.append(_RULES_BY_ID[cand["rule_id"]])
    for rule in PINNED_GROUND_TRUTH_RULES:
        if rule["rule_id"] not in seen_ids:
            ordered_rules.append(rule)

    refutations: List[Dict[str, str]] = []
    for rule in ordered_rules:
        if any(rule["predicate"](chunk) for chunk in eval_chunks):
            refutations.append({"rule_id": rule["rule_id"], "source": rule["source"], "refutation": rule["refutation"]})

    if refutations:
        return {"status": "REFUTED", "classification": "VERIFIABLE_FACTUAL", "refutations": refutations, "bm25_candidates": bm25_candidates}
    if _PROJECTION_OR_UNVERIFIED_RE.search(normalized):
        return {"status": "UNVERIFIED_EXTERNAL_FACT", "classification": "AMBIGUOUS_OR_PROJECTIVE", "refutations": [], "bm25_candidates": bm25_candidates}
    return {"status": "NORMATIVE_TRADEOFF", "classification": "NORMATIVE_TRADEOFF", "refutations": [], "bm25_candidates": bm25_candidates}


def _build_quarantine_receipt(
    *, packet_id: str, payload_sha: str, action: str, reason_codes: List[str], spans: List[Dict[str, Any]], pinned_sources: List[str], claim_count: int,
) -> Dict[str, Any]:
    return {
        "schema": QUARANTINE_SCHEMA_VERSION,
        "packet_id": packet_id,
        "payload_sha256": payload_sha,
        "verdict": "QUARANTINE_BLOCK",
        "action": action,
        "reason_codes": reason_codes,
        "spans": spans,
        "pinned_sources": pinned_sources,
        "claim_count": claim_count,
        "authorizes_nothing": True,
    }


def evaluate_packet(packet_id: str, text: str) -> Dict[str, Any]:
    """Run fail-closed Lanes C -> Stage-1 Budget -> A -> B and return VerificationReceipt."""
    if len(text) > MAX_PACKET_CHARS:
        payload_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
        return {
            "schema": SCHEMA_VERSION,
            "packet_id": packet_id,
            "payload_sha256": payload_sha,
            "action": "BLOCK_QUARANTINE",
            "admitted_to_parliament": False,
            "claim_count": 0,
            "lane_c": {"status": "SKIPPED_BUDGET_BLOCK", "violations": [], "spans": [], "nfkc_modified": False},
            "lane_a": {"status": "SKIPPED_BUDGET_BLOCK", "findings": []},
            "lane_b": {"status": "SKIPPED_BUDGET_BLOCK", "classification": "BUDGET_EXCEEDED_QUARANTINE", "refutations": [], "bm25_candidates": []},
            "quarantine_receipt": _build_quarantine_receipt(
                packet_id=packet_id, payload_sha=payload_sha, action="BLOCK_QUARANTINE",
                reason_codes=["BUDGET_EXCEEDED_QUARANTINE"], spans=[], pinned_sources=[], claim_count=0,
            ),
            "authorizes_nothing": True,
        }

    lane_c = scan_lane_c_hygiene(text)
    payload_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()
    budget_units, clause_units = _split_budget_and_clauses(text)
    claim_count = len(budget_units)

    if lane_c["status"] != "CLEAN":
        return {
            "schema": SCHEMA_VERSION,
            "packet_id": packet_id,
            "payload_sha256": payload_sha,
            "action": "BLOCK_HYGIENE",
            "admitted_to_parliament": False,
            "claim_count": claim_count,
            "lane_c": lane_c,
            "lane_a": {"status": "SKIPPED_HYGIENE_BLOCK", "findings": []},
            "lane_b": {"status": "SKIPPED_HYGIENE_BLOCK", "classification": "HYGIENE_BLOCK", "refutations": [], "bm25_candidates": []},
            "quarantine_receipt": _build_quarantine_receipt(
                packet_id=packet_id, payload_sha=payload_sha, action="BLOCK_HYGIENE",
                reason_codes=[f"LANE_C:{code}" for code in lane_c["violations"]],
                spans=lane_c["spans"], pinned_sources=[], claim_count=claim_count,
            ),
            "authorizes_nothing": True,
        }

    if claim_count > MAX_CLAIMS_PER_PACKET:
        return {
            "schema": SCHEMA_VERSION,
            "packet_id": packet_id,
            "payload_sha256": payload_sha,
            "action": "BLOCK_QUARANTINE",
            "admitted_to_parliament": False,
            "claim_count": claim_count,
            "lane_c": lane_c,
            "lane_a": {"status": "SKIPPED_BUDGET_BLOCK", "findings": []},
            "lane_b": {"status": "SKIPPED_BUDGET_BLOCK", "classification": "BUDGET_EXCEEDED_QUARANTINE", "refutations": [], "bm25_candidates": []},
            "quarantine_receipt": _build_quarantine_receipt(
                packet_id=packet_id, payload_sha=payload_sha, action="BLOCK_QUARANTINE",
                reason_codes=["BUDGET_EXCEEDED_QUARANTINE"], spans=[], pinned_sources=[], claim_count=claim_count,
            ),
            "authorizes_nothing": True,
        }

    lane_a = verify_lane_a_symbolic(text)
    lane_b = verify_lane_b_grounded(text, claims=clause_units)
    quarantine_receipt: Optional[Dict[str, Any]] = None
    if lane_a["status"] == "REFUTED" or lane_b["status"] == "REFUTED":
        action = "BLOCK_QUARANTINE"
        admitted = False
        quarantine_receipt = _build_quarantine_receipt(
            packet_id=packet_id, payload_sha=payload_sha, action=action,
            reason_codes=[f"LANE_A:{f['rule_id']}" for f in lane_a["findings"]] + [f"LANE_B:{r['rule_id']}" for r in lane_b["refutations"]],
            spans=[], pinned_sources=[r["source"] for r in lane_b["refutations"]], claim_count=claim_count,
        )
    elif lane_b["status"] == "UNVERIFIED_EXTERNAL_FACT":
        action = "PASS_WITH_UNVERIFIED_TAG"
        admitted = True
    else:
        action = "PASS_NORMATIVE"
        admitted = True

    canonical_sha = canonicalize_demos_projection(packet_id, "", text)["canonical_sha256"]
    return {
        "schema": SCHEMA_VERSION,
        "packet_id": packet_id,
        "payload_sha256": payload_sha,
        "canonical_sha256": canonical_sha,
        "action": action,
        "admitted_to_parliament": admitted,
        "claim_count": claim_count,
        "lane_c": lane_c,
        "lane_a": lane_a,
        "lane_b": lane_b,
        "quarantine_receipt": quarantine_receipt,
        "authorizes_nothing": True,
    }
