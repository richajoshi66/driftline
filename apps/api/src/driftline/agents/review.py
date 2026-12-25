"""May this person make this decision on this case? A pure function.

The API (``driftline.features.cases``) asks it with the case row locked, and the
scenario suite asks it for its simulated reviewers, so both meet the same rules:

* only a case that is waiting, with no decision already on its way, may be decided;
* an escalated case needs a manager;
* a rejection needs a reason, short enough to show on similar cases;
* an approval or an edit names an option that exists, and the actions (edited or
  not) pass the policy check, the message guardrails, and the role's limit.

It returns the actions to carry out (``None`` for a rejection), or raises a
``Refusal`` that says which kind of no it is. The execute node checks the same
actions once more before anything happens.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from driftline.agents.options import check_actions
from driftline.agents.policy import Context, Policy, Role, may_approve

WAITING = ("awaiting_approval", "escalated")
MAX_REASON_CHARS = 500


@dataclass(frozen=True)
class Attempt:
    action: Literal["approve", "edit", "reject"]
    role: Role
    position: int | None = None
    actions: Sequence[Mapping[str, Any]] | None = None
    reason: str | None = None


RefusalKind = Literal["conflict", "forbidden", "invalid"]


class Refusal(Exception):  # noqa: N818 - a refusal is an answer, not a fault
    def __init__(
        self, kind: RefusalKind, message: str, details: Mapping[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.kind: RefusalKind = kind
        self.message = message
        self.details: Mapping[str, Any] = details or {}


def review(
    attempt: Attempt,
    *,
    state: str,
    pending: bool,
    proposals: Mapping[int, Sequence[Mapping[str, Any]]],
    policy: Policy,
    context: Context,
) -> list[dict[str, Any]] | None:
    """The actions to carry out if this decision stands, or a ``Refusal``.

    ``pending`` is true when a decision is already written and not yet delivered.
    ``proposals`` maps each option's position to its actions as the agent proposed them.
    """
    if state not in WAITING or pending:
        raise Refusal("conflict", "This case is not waiting for a decision.", {"state": state})
    if state == "escalated" and attempt.role != "manager":
        raise Refusal("forbidden", "This case has been escalated: a manager must decide.")
    if attempt.action == "reject":
        reason = (attempt.reason or "").strip()
        if not reason:
            raise Refusal("invalid", "Say why: the reason is shown on similar cases.")
        if len(reason) > MAX_REASON_CHARS:
            raise Refusal("invalid", f"Keep the reason under {MAX_REASON_CHARS} characters.")
        return None
    if attempt.position is None:
        raise Refusal("invalid", "Choose an option.")
    if attempt.position not in proposals:
        raise Refusal("invalid", "There is no such option.")
    if attempt.action == "edit":
        if attempt.actions is None:
            raise Refusal("invalid", "An edit needs the edited actions.")
        raw = attempt.actions
    else:
        raw = proposals[attempt.position]
    checked = check_actions(raw, policy, context)
    if not checked.verdict.allowed:
        raise Refusal(
            "invalid",
            "The policy does not allow this option.",
            {"problems": list(checked.verdict.problems)},
        )
    if not may_approve(attempt.role, checked.verdict):
        raise Refusal(
            "forbidden",
            f"This option costs {checked.verdict.cost} {policy.currency}: "
            f"a {checked.verdict.approver} must approve it.",
        )
    return checked.actions
