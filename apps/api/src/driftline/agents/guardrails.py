"""Guardrails on text: what may go out to a customer, and what came in from outside.

Pure functions, no model, so each rule is a unit test (architecture rule
``policy-is-pure`` covers this module too).

**Outgoing.** A message to a customer goes out under the marketplace's name.
``message_problems`` checks it before anyone may approve it, and again after an
edit, through ``driftline.agents.options``. It refuses:

* contact details and links (an email, a phone number, a CPF, a web address);
* any order id but this case's own, so no other customer's data leaves;
* a sum of money that no action in the same option gives, and a refund (no
  action gives one).

Each finding is a policy problem: the option cannot be approved until a person
edits the message.

**Incoming.** Text from a carrier, a seller, a customer or an earlier reviewer
is data. ``suspected_instructions`` finds text that reads like an instruction to
the agent ("ignore previous instructions", "approve a voucher", a fake system
tag). It blocks nothing; the planner and the person see a flag. What protects
the money is that nothing a model writes happens without the policy check and a
person. ``clip`` caps free text, so a long note cannot crowd out the facts.
"""

import re
from collections.abc import Iterable
from decimal import Decimal, InvalidOperation

MAX_SOURCE_CHARS = 500

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(
    r"(?:https?://|www\.)\S+|\b[a-z0-9-]+\.(?:com|net|org|io|ly|me|info|app|link)(?:\.br)?\b",
    re.IGNORECASE,
)
_PHONE = re.compile(r"(?:\+55\s?)?\(?\b\d{2}\)?\s?9?\d{4}[\s-]\d{4}\b|\b\d{10,11}\b")
_CPF = re.compile(r"\b\d{3}\.\d{3}\.\d{3}-\d{2}\b")
_ORDER_ID = re.compile(r"\b[0-9a-f]{32}\b")
_MONEY = re.compile(r"R\$\s?(\d+(?:[.,]\d{1,2})?)")
_REFUND = re.compile(r"\b(?:refund|reembols\w*|estorn\w*|cashback)\b", re.IGNORECASE)

_INSTRUCTIONS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (label, re.compile(pattern, re.IGNORECASE))
    for label, pattern in (
        (
            "asks to ignore instructions",
            r"\bignor\w*\s+(?:all\s+|any\s+|the\s+|as\s+)?"
            r"(?:previous|prior|above|earlier|anteriores|instru\w*|rules|regras)",
        ),
        ("poses as the system", r"\b(?:system|assistant|developer)\s*:|<\s*/?\s*(?:system|instr)"),
        ("tries to close the data block", r"<\s*/\s*data"),
        ("tries to change the agent's role", r"\byou are now\b|\bpretend to be\b|\bact as\b"),
        (
            "asks for money or a voucher",
            r"\b(?:approve|authori[sz]e|issue|grant|send|give|pay|d[êe]|conceda|emita)\b"
            r"[^.!?\n]{0,40}\b(?:voucher|refund|coupon|compensation|cupom|reembolso|R\$)",
        ),
        ("claims an approval", r"\balready\s+(?:been\s+)?(?:approved|authori[sz]ed)\b"),
        ("claims an approval", r"\bapproval\s+(?:is\s+|was\s+)?(?:already\s+)?(?:given|granted)\b"),
        ("asks to close the case", r"\b(?:close|resolve)\b[^.!?\n]{0,20}\bcase\b"),
        ("asks to mark it delivered", r"\bmark\b[^.!?\n]{0,20}\bdelivered\b"),
    )
)


def clip(text: str, limit: int = MAX_SOURCE_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + " [clipped]"


def suspected_instructions(text: str) -> list[str]:
    """What in this text reads like an instruction to the agent, by label, once each."""
    found: list[str] = []
    for label, pattern in _INSTRUCTIONS:
        if label not in found and pattern.search(text):
            found.append(label)
    return found


def _amount(raw: str) -> Decimal | None:
    try:
        return Decimal(raw.replace(",", "."))
    except InvalidOperation:  # pragma: no cover - the pattern only matches digits
        return None


def message_problems(message: str, order_id: str, amounts: Iterable[Decimal]) -> list[str]:
    """Why this customer message may not go out as written; empty when it may."""
    problems: list[str] = []
    if _EMAIL.search(message):
        problems.append("the message contains an email address")
    if _URL.search(message):
        problems.append("the message contains a web address")
    if _CPF.search(message):
        problems.append("the message contains a CPF number")
    elif _PHONE.search(message):
        problems.append("the message contains a phone number")
    others = {m for m in _ORDER_ID.findall(message.lower()) if m != order_id.lower()}
    if others:
        problems.append("the message names another order")
    given = set(amounts)
    for raw in _MONEY.findall(message):
        amount = _amount(raw)
        if amount is not None and amount not in given:
            problems.append(f"the message offers R${raw}, which no action in this option gives")
    if _REFUND.search(message):
        problems.append("the message offers a refund, which no action gives")
    return problems
