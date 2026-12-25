"""Case memory: which past decisions the planner sees, by structured similarity.

A case is described by fields the system already holds, not by prose: what
triggered it, the lane it travels, its product category and the model's risk
score. Two cases are similar when those fields agree, each agreement weighted:

=====================  ======  ==============================================
Agreement              Weight  Why
=====================  ======  ==============================================
same trigger           3       what was decided for a breach rarely fits a
                               risk alert, and the other way round
same lane              2       seller state to customer state: the carrier
                               legs, and so the usual remedies, are shared
same destination only  1       last-mile conditions without the whole lane
same category          1       fragile, bulky or valuable goods change what a
                               reviewer accepts
risk within 0.10       1 - 10d scaled by how close the two scores are
=====================  ======  ==============================================

A past case scores at most 7. It is shown only if it agrees on the trigger or
on the whole lane, so an unrelated decision never reaches the planner merely
because nothing closer exists (a shared category and an identical risk score
alone also add up to 2, and are still not enough). Ties go to the more recent
decision. Each result says *why* it was picked, which is what the console shows
and what an interviewer can check by hand.

Embeddings were the alternative. They would need a model call per case (quota)
and would match on wording a planner wrote, while the fields above are exact and
already known before any model runs. See ADR 0007.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

RISK_BAND = 0.10
RELATED = frozenset({"same trigger", "same lane"})
"""A past case must share one of these to be shown at all."""


@dataclass(frozen=True)
class Profile:
    """What similarity compares, for the case at hand and for each past case."""

    kind: str
    seller_state: str
    customer_state: str
    category: str
    p_late: float | None


@dataclass(frozen=True)
class Past:
    profile: Profile
    decided_at: datetime
    decision: str
    reason: str | None
    actions: list[str]
    final_state: str


def similarity(case: Profile, past: Profile) -> tuple[float, list[str]]:
    """The score and the agreements behind it, in the order of the table above."""
    score = 0.0
    why: list[str] = []
    if case.kind == past.kind:
        score += 3
        why.append("same trigger")
    if (case.seller_state, case.customer_state) == (past.seller_state, past.customer_state):
        score += 2
        why.append("same lane")
    elif case.customer_state == past.customer_state:
        score += 1
        why.append("same destination")
    if case.category == past.category:
        score += 1
        why.append("same category")
    if case.p_late is not None and past.p_late is not None:
        gap = abs(case.p_late - past.p_late)
        if gap <= RISK_BAND:
            score += 1 - gap / RISK_BAND
            why.append(f"risk within {gap:.2f}")
    return round(score, 3), why


def recall(case: Profile, pasts: Iterable[Past], limit: int = 3) -> list[dict[str, Any]]:
    """The ``limit`` most similar past decisions, most similar first, as the planner reads them."""
    scored = [(similarity(case, p.profile), p) for p in pasts]
    kept = [(s, p) for s, p in scored if RELATED.intersection(s[1])]
    kept.sort(key=lambda item: (-item[0][0], -item[1].decided_at.timestamp()))
    return [
        {
            "decision": p.decision,
            "reason": p.reason,
            "actions": p.actions,
            "final_state": p.final_state,
            "similarity": score,
            "why_similar": why,
        }
        for (score, why), p in kept[:limit]
    ]
