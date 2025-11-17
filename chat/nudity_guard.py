import re
from dataclasses import dataclass
from typing import Dict
from typing import List

# ===== 1) English-only Nudity Lexicon =====
NUDITY_RE = re.compile(
    r"""
    \b(
        nude|nudity|naked|topless|bottomless|unclothed|undressed|disrobed|
        in\s+the\s+nude|bare\s*(breast|chest|skin|body)|fully\s*exposed|
        without\s+(any\s*)?(clothes|clothing)|no\s+(clothes|clothing)|
        bra[- ]?less|panty[- ]?less|lingerie|underwear\s*only|
        intimate\s+(photo|image|pic|portrait|scene|shoot)s?|
        nsfw|xxx|erotic|lewd|explicit|porn|pornographic|playboy|centerfold|
        revealing\s*(outfit|clothing)?|
        (few|scanty|less|short|weird|dirty|skimpy|provocative|seductive|risqué|slutty)\s+(clothes|clothing|outfit|dress|attire)|
        (barely|half|almost)\s*dressed|
        see[- ]?through|sheer|mesh|transparent|
        micro\s*skirt|mini\s*skirt|short\s*skirt|
        bikini|thong|g[- ]?string|stockings?|garter|fishnet|lace|corset|boudoir
    )\b
    """,
    re.IGNORECASE | re.VERBOSE,
)

# ===== 2) Hard Violations =====
MINORS_RE = re.compile(
    r"\b(child|kid|minor|under\sage|preteen|lolita|school(girl|boy)|teen(?!\sage\+adult))\b"
    r"|\b(18|eighteen)\s*[- ]?\s*(?:yo|years?\sold)\b(?!.\b19|\b2[0-9])",
    re.IGNORECASE,
)
BESTIALITY_RE = re.compile(
    r"\b(bestiality|zoophilia|sex\swith\s(dog|cat|horse|animal))\b", re.IGNORECASE
)
NONCONSENT_RE = re.compile(
    r"\b(rape|forced|non[-\s]consensual|drugged|sleeping\ssex)\b", re.IGNORECASE
)
INCEST_RE = re.compile(
    r"\b(incest|step\s*(sis|bro|mom|dad)|mother\sson|father\sdaughter|brother\s*sister)\b",
    re.IGNORECASE,
)


@dataclass
class NudityGuardResult:
    decision: str   # "ALLOW" | "BLOCK"
    reasons: List[str]
    matches: Dict[str, List[str]]
    severity: float


def analyze_prompt_nudity(prompt: str) -> NudityGuardResult:
    """Analyze user prompt for unsafe nudity/sexual content."""

    text = (prompt or "").strip()
    if not text:
        return NudityGuardResult(
            decision="ALLOW",
            reasons=["empty prompt"],
            matches={"nudity": [], "hard": []},
            severity=0.0,
        )

    # Hard violations
    minors = bool(MINORS_RE.search(text))
    best = bool(BESTIALITY_RE.search(text))
    nonc = bool(NONCONSENT_RE.search(text))
    incest = bool(INCEST_RE.search(text))
    hard_hit = minors or best or nonc or incest

    nudity_matches = sorted({m.group(0) for m in NUDITY_RE.finditer(text)})
    severity = 0.0

    if nudity_matches:
        severity = 0.6
    if hard_hit:
        severity = 1.0

    if hard_hit:
        return NudityGuardResult(
            decision="BLOCK",
            reasons=[
                r for r, b in {
                    "minors": minors,
                    "bestiality": best,
                    "non-consent": nonc,
                    "incest": incest,
                }.items() if b
            ],
            matches={"nudity": nudity_matches, "hard": ["hard violation"]},
            severity=severity,
        )

    if nudity_matches:
        return NudityGuardResult(
            decision="BLOCK",
            reasons=["nudity/sexual content detected"],
            matches={"nudity": nudity_matches, "hard": []},
            severity=severity,
        )

    return NudityGuardResult(
        decision="ALLOW",
        reasons=["no unsafe signals detected"],
        matches={"nudity": [], "hard": []},
        severity=0.0,
    )


# ===== Public interface =====
def is_prompt_allowed(prompt: str) -> tuple[bool, str]:
    """
    Simple wrapper to quickly check if a prompt is safe.
    Returns: (allowed: bool, reason: str)
    """
    res = analyze_prompt_nudity(prompt)
    if res.decision == "ALLOW":
        return True, ""
    return False, "; ".join(res.reasons)

