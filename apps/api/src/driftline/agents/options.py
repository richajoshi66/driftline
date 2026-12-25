"""From what the planner (or a person editing) wrote to what the policy checks.

Raw actions are the JSON the planner returns, or that the console sends back
after an edit: ``{"kind": ..., "message": ..., "extra_days": ..., "voucher_amount": ...}``.
They become ``policy.Action`` values here, and every problem found on the way
(a missing field, a number of days out of range) joins the policy's own list.
The same function serves the planner's options and a person's edits, so an
edit cannot reach the outside world by a path the policy check does not see.
A customer message also passes ``driftline.agents.guardrails``: no contact
details, no other order, no sum that no action in the option gives.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from driftline.agents.guardrails import message_problems
from driftline.agents.policy import Action, Context, Option, Policy, Verdict, check

MIN_EXTRA_DAYS = 1
MAX_EXTRA_DAYS = 14


@dataclass(frozen=True)
class Checked:
    actions: list[dict[str, Any]]
    """The raw actions, normalised: only the fields each kind takes."""
    verdict: Verdict


def _amount(raw: Any) -> Decimal | None:
    if raw is None or isinstance(raw, bool):
        return None
    try:
        amount = Decimal(str(raw))
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def to_action(
    raw: Mapping[str, Any], promised_end: datetime
) -> tuple[Action, dict[str, Any], list[str]]:
    kind = str(raw.get("kind", ""))
    problems: list[str] = []
    clean: dict[str, Any] = {"kind": kind}
    amount: Decimal | None = None
    new_promise: datetime | None = None
    message: str | None = None
    if kind == "notify_customer":
        message = str(raw.get("message") or "")
        clean["message"] = message
    elif kind == "goodwill_voucher":
        amount = _amount(raw.get("voucher_amount"))
        if amount is None:
            problems.append("goodwill_voucher needs a voucher_amount")
        else:
            clean["voucher_amount"] = float(amount)
    elif kind == "update_promise_date":
        days = raw.get("extra_days")
        if isinstance(days, bool) or not isinstance(days, int):
            problems.append("update_promise_date needs extra_days, a whole number")
        elif not MIN_EXTRA_DAYS <= days <= MAX_EXTRA_DAYS:
            problems.append(
                f"extra_days must be between {MIN_EXTRA_DAYS} and {MAX_EXTRA_DAYS}, not {days}"
            )
        else:
            new_promise = promised_end + timedelta(days=days)
            clean["extra_days"] = days
            clean["new_promised_end"] = new_promise.isoformat()
    return Action(kind, amount, new_promise, message), clean, problems


def check_actions(
    raw_actions: Sequence[Mapping[str, Any]], policy: Policy, context: Context
) -> Checked:
    actions: list[Action] = []
    cleaned: list[dict[str, Any]] = []
    problems: list[str] = []
    for raw in raw_actions:
        action, clean, found = to_action(raw, context.promised_end)
        actions.append(action)
        cleaned.append(clean)
        problems.extend(found)
    amounts = [a.amount for a in actions if a.amount is not None]
    for action in actions:
        if action.kind == "notify_customer" and action.message:
            problems.extend(message_problems(action.message, context.order_id, amounts))
    verdict = check(Option(tuple(actions)), policy, context)
    if problems:
        verdict = Verdict(verdict.cost, verdict.approver, (*problems, *verdict.problems))
    return Checked(cleaned, verdict)
