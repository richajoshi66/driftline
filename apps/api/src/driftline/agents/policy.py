"""The policy check: which options are allowed, what they cost, and who must approve.

Pure functions over ``config/policy.toml``. No model, database or clock: the
caller passes in everything a decision depends on, so every rule is a unit test
(architecture rule ``policy-is-pure``).

The agent's planner proposes options. Each option is checked here before a
person sees it, and again after a person edits it, so neither the model nor an
edit can get past a limit: an option over the manager's limit is refused
outright, and a coordinator cannot approve one above theirs.
"""

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

ActionKind = Literal[
    "notify_customer", "update_promise_date", "open_carrier_ticket", "goodwill_voucher"
]
Role = Literal["coordinator", "manager"]

ACTION_KINDS: tuple[ActionKind, ...] = (
    "notify_customer",
    "update_promise_date",
    "open_carrier_ticket",
    "goodwill_voucher",
)
MAX_MESSAGE_CHARS = 1200


class PolicyError(ValueError):
    """The policy file is not usable."""


@dataclass(frozen=True)
class ActionRule:
    cost: Decimal | None = None
    """A fixed cost, or ``None`` when the amount is part of the proposal."""
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    requires: tuple[ActionKind, ...] = ()


@dataclass(frozen=True)
class Policy:
    currency: str
    actions: Mapping[str, ActionRule]
    coordinator_limit: Decimal
    manager_limit: Decimal
    approval_timeout: timedelta


@dataclass(frozen=True)
class Action:
    kind: str
    amount: Decimal | None = None
    """The voucher's value. Only a voucher carries one."""
    new_promise: datetime | None = None
    """The new end of the promised day (dataset local time). Only update_promise_date."""
    message: str | None = None
    """The text sent to the customer. Only notify_customer."""


@dataclass(frozen=True)
class Option:
    actions: tuple[Action, ...]
    """Empty means "do nothing", which is always allowed and costs nothing."""


@dataclass(frozen=True)
class Context:
    """What a check needs to know about the shipment, as of now."""

    now: datetime
    promised_end: datetime
    order_id: str = ""
    """The case's own order: a customer message may name it and no other."""


@dataclass(frozen=True)
class Verdict:
    cost: Decimal
    approver: Role | None
    """The least senior role that may approve. ``None`` when nobody may."""
    problems: tuple[str, ...] = field(default=())

    @property
    def allowed(self) -> bool:
        return not self.problems


def _money(value: Any, where: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise PolicyError(f"{where} must be a number")
    amount = Decimal(str(value))
    if amount < 0:
        raise PolicyError(f"{where} must not be negative")
    return amount


def load_policy(text: str) -> Policy:
    data: dict[str, Any] = tomllib.loads(text)
    try:
        raw_actions: dict[str, Any] = data["actions"]
        approval, escalation = data["approval"], data["escalation"]
        currency = str(data["currency"])
    except KeyError as missing:
        raise PolicyError(f"the policy is missing {missing}") from None
    unknown = sorted(set(raw_actions) - set(ACTION_KINDS))
    if unknown:
        raise PolicyError(f"unknown actions: {', '.join(unknown)}")
    actions: dict[str, ActionRule] = {}
    for kind in ACTION_KINDS:
        entry = raw_actions.get(kind)
        if entry is None:
            raise PolicyError(f"the policy does not price {kind}")
        requires: tuple[ActionKind, ...] = tuple(entry.get("requires", ()))
        if any(r not in ACTION_KINDS for r in requires):
            raise PolicyError(f"{kind} requires an unknown action")
        if "cost" in entry:
            actions[kind] = ActionRule(
                cost=_money(entry["cost"], f"{kind}.cost"), requires=requires
            )
            continue
        low = _money(entry.get("min_amount"), f"{kind}.min_amount")
        high = _money(entry.get("max_amount"), f"{kind}.max_amount")
        if low > high:
            raise PolicyError(f"{kind}: min_amount is above max_amount")
        actions[kind] = ActionRule(min_amount=low, max_amount=high, requires=requires)
    coordinator = _money(approval.get("coordinator_limit"), "approval.coordinator_limit")
    manager = _money(approval.get("manager_limit"), "approval.manager_limit")
    if coordinator > manager:
        raise PolicyError("the coordinator's limit is above the manager's")
    hours = escalation.get("approval_timeout_hours")
    if isinstance(hours, bool) or not isinstance(hours, int | float) or hours <= 0:
        raise PolicyError("escalation.approval_timeout_hours must be a positive number")
    return Policy(currency, actions, coordinator, manager, timedelta(hours=hours))


def _action_problems(action: Action, policy: Policy, context: Context) -> list[str]:
    if action.kind not in policy.actions:
        return [f"{action.kind} is not an action this policy allows"]
    rule = policy.actions[action.kind]
    problems: list[str] = []
    if rule.cost is None:
        if action.amount is None:
            problems.append(f"{action.kind} needs an amount")
        elif (
            rule.min_amount is not None
            and rule.max_amount is not None
            and not (rule.min_amount <= action.amount <= rule.max_amount)
        ):
            problems.append(
                f"{action.kind} must be between {rule.min_amount} and {rule.max_amount} "
                f"{policy.currency}, not {action.amount}"
            )
    elif action.amount is not None:
        problems.append(f"{action.kind} has a fixed cost and takes no amount")
    if action.kind == "update_promise_date":
        if action.new_promise is None:
            problems.append("update_promise_date needs a new date")
        elif action.new_promise <= max(context.now, context.promised_end):
            problems.append("the new promised date must be later than both now and the current one")
    elif action.new_promise is not None:
        problems.append(f"{action.kind} takes no date")
    if action.kind == "notify_customer":
        text = (action.message or "").strip()
        if not text:
            problems.append("notify_customer needs a message")
        elif len(text) > MAX_MESSAGE_CHARS:
            problems.append(f"the message is longer than {MAX_MESSAGE_CHARS} characters")
    elif action.message is not None:
        problems.append(f"{action.kind} takes no message")
    return problems


def action_cost(action: Action, policy: Policy) -> Decimal:
    rule = policy.actions.get(action.kind)
    if rule is None:
        return Decimal(0)
    return rule.cost if rule.cost is not None else (action.amount or Decimal(0))


def check(option: Option, policy: Policy, context: Context) -> Verdict:
    """Is this option allowed, what does it cost, and who is the least senior who may approve it?"""
    problems: list[str] = []
    kinds = [a.kind for a in option.actions]
    for kind in sorted(set(kinds)):
        if kinds.count(kind) > 1:
            problems.append(f"{kind} appears more than once")
    for action in option.actions:
        problems.extend(_action_problems(action, policy, context))
        rule = policy.actions.get(action.kind)
        for needed in rule.requires if rule else ():
            if needed not in kinds:
                problems.append(f"{action.kind} needs {needed} in the same option")
    cost = sum((action_cost(a, policy) for a in option.actions), Decimal(0))
    approver: Role | None
    if cost <= policy.coordinator_limit:
        approver = "coordinator"
    elif cost <= policy.manager_limit:
        approver = "manager"
    else:
        approver = None
        problems.append(
            f"costs {cost} {policy.currency}, above the most a manager may approve "
            f"({policy.manager_limit})"
        )
    return Verdict(cost, approver, tuple(problems))


def may_approve(role: Role, verdict: Verdict) -> bool:
    """A manager may approve anything a coordinator may; nobody may approve a refused option."""
    if not verdict.allowed or verdict.approver is None:
        return False
    return verdict.approver == "coordinator" or role == "manager"


def escalation_due(waiting_since: datetime, now: datetime, policy: Policy) -> bool:
    """Has a proposal waited longer than the policy allows (in dataset time)?"""
    return now - waiting_since >= policy.approval_timeout
