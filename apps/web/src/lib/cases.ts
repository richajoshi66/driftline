// Words for what the agent did. Pure, so every label and summary has a test.
import type { Action, CaseSummary, Step } from "../api/schemas";

export type Tone = "good" | "warning" | "serious" | "critical" | "neutral";

export const KIND: Record<CaseSummary["kind"], string> = {
  at_risk: "On the review list",
  missed_promise: "Promise missed",
  late_handover: "Handed over late",
};

/** What a case is doing now, in words, with a tone for its pill. */
export function caseState(c: Pick<CaseSummary, "state" | "required_role" | "blocked_reason">): {
  label: string;
  tone: Tone;
} {
  if (c.blocked_reason && (c.state === "investigating" || c.state === "opened")) {
    return { label: "Blocked at the plan", tone: "warning" };
  }
  switch (c.state) {
    case "opened":
      return { label: "Not started", tone: "neutral" };
    case "investigating":
      return { label: "Investigating", tone: "neutral" };
    case "awaiting_approval":
      return { label: `Waiting for a ${c.required_role ?? "coordinator"}`, tone: "warning" };
    case "escalated":
      return { label: "Escalated to a manager", tone: "serious" };
    case "executing":
      return { label: "Carrying out", tone: "neutral" };
    case "resolved":
      return { label: "Resolved", tone: "good" };
    case "rejected":
      return { label: "Rejected", tone: "neutral" };
    case "failed":
      return { label: "Failed", tone: "critical" };
    case "closed_no_action":
      return { label: "Closed, no action", tone: "neutral" };
  }
}

export function isWaiting(state: CaseSummary["state"]): boolean {
  return state === "awaiting_approval" || state === "escalated";
}

export const ACTION: Record<string, string> = {
  notify_customer: "Message the customer",
  update_promise_date: "Move the promised date",
  open_carrier_ticket: "Ask the carrier to trace it",
  goodwill_voucher: "Goodwill voucher",
};

export function brl(amount: number | string): string {
  return `R$${Number(amount).toFixed(2)}`;
}

/** "Move the promised date by 3 days", "Goodwill voucher of R$40.00" */
export function describe(action: Action): string {
  const name = ACTION[action.kind] ?? action.kind;
  if (action.kind === "update_promise_date" && action.extra_days !== undefined) {
    return `${name} by ${action.extra_days} ${action.extra_days === 1 ? "day" : "days"}`;
  }
  if (action.kind === "goodwill_voucher" && action.voucher_amount !== undefined) {
    return `${name} of ${brl(action.voucher_amount)}`;
  }
  return name;
}

/** The fields an edit may send back: the API recomputes everything else. */
export function editable(action: Action): Action {
  const { kind, message, extra_days, voucher_amount } = action;
  if (kind === "notify_customer") return { kind, message: message ?? "" };
  if (kind === "update_promise_date") return { kind, extra_days: extra_days ?? 1 };
  if (kind === "goodwill_voucher") return { kind, voucher_amount: voucher_amount ?? 10 };
  return { kind };
}

const STAGE: Record<string, string> = {
  triage: "Triage",
  carrier: "Investigate",
  seller: "Investigate",
  route: "Investigate",
  similar: "Investigate",
  plan: "Plan",
  policy_check: "Policy check",
  await_human: "Decision",
  escalate: "Decision",
  reject: "Decision",
  execute: "Carry out",
  verify: "Verify",
  close: "Close",
};

const BRANCH: Record<string, string> = {
  carrier: "carrier and order",
  seller: "seller history",
  route: "route conditions",
  similar: "similar cases",
};

const TOOL: Record<string, string> = {
  get_order: "Order record",
  get_carrier_status: "Carrier status",
  get_seller_history: "Seller history",
  get_route_conditions: "Route conditions",
  find_similar_cases: "Similar cases",
};

export interface Stage {
  label: string;
  steps: Step[];
  /** The longest step: parallel branches overlap, so they do not add up. */
  slowestMs: number;
}

/** Steps grouped by stage, in the order each stage began. */
export function stages(steps: Step[]): Stage[] {
  const out: Stage[] = [];
  for (const step of steps) {
    const label = STAGE[step.node] ?? step.node;
    // A stage met again later (a second decision after an escalation) starts a new group.
    const last = out[out.length - 1];
    if (last?.label === label) {
      last.steps.push(step);
      last.slowestMs = Math.max(last.slowestMs, step.latency_ms);
    } else {
      out.push({ label, steps: [step], slowestMs: step.latency_ms });
    }
  }
  return out;
}

function text(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/** One line on what a step did. */
export function summary(step: Step): string {
  const d = step.detail;
  switch (step.kind) {
    case "tool": {
      const name = TOOL[step.name] ?? ACTION[step.name] ?? step.name;
      const attempt =
        typeof d.attempt === "number" && d.attempt > 1 ? ` (attempt ${d.attempt})` : "";
      if (step.status === "timeout") return `${name}: timed out${attempt}`;
      if (step.status === "error") return `${name}: ${text(d.error) || "failed"}${attempt}`;
      if (step.status === "skipped") return `${name}: already done, not repeated`;
      return `${name}${attempt}`;
    }
    case "model":
      if (step.status === "error") return `${step.name}: ${text(d.error)}`;
      if (step.name === "plan.strong") {
        return `${step.name} proposed ${String(d.options)} options, recommended option ${String(d.recommended)}`;
      }
      return `${step.name} wrote the note`;
    case "policy": {
      const problems = Array.isArray(d.problems) ? (d.problems as unknown[]) : [];
      const cost = brl(text(d.cost) || 0);
      if (problems.length)
        return `${step.name}: ${cost}, refused (${problems.map(text).join("; ")})`;
      return `${step.name}: ${cost}, a ${text(d.approver)} may approve`;
    }
    case "decision": {
      const by = d.role ? ` by the ${text(d.role)}` : "";
      if (step.name === "timeout") return "No decision in time: escalated";
      return `${step.name === "edit" ? "Edited and approved" : step.name === "reject" ? "Rejected" : "Approved"}${by}`;
    }
    case "node": {
      const flags = Array.isArray(d.flags) ? (d.flags as unknown[]).map(text) : [];
      if (step.node in BRANCH) {
        return flags.length
          ? `Checked ${BRANCH[step.node] ?? step.node}: ${flags.join("; ")}`
          : `Checked ${BRANCH[step.node] ?? step.node}`;
      }
      if (step.node === "triage") return `Routed to ${text(d.route)}`;
      if (step.node === "verify") return `Verified: ${text(d.state)}`;
      if (step.node === "execute") return `Carried out ${String(d.actions)} actions`;
      if (step.node === "escalate") return "Escalated to a manager";
      if (step.node === "reject") return `Reason: ${text(d.reason)}`;
      return step.name;
    }
  }
}

/** "245 ms", "1.2 s" */
export function latency(ms: number): string {
  return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** Estimated cost at published prices: "$0.0012", "under $0.0001", "none". */
export function usd(amount: number): string {
  if (amount === 0) return "$0";
  if (amount < 0.0001) return "under $0.0001";
  return `$${amount.toFixed(4)}`;
}

/** Model calls, tokens and estimated cost over some steps, as the API totals a case. */
export function tally(steps: Step[]): {
  model_calls: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
} {
  const models = steps.filter((s) => s.kind === "model");
  return {
    model_calls: models.length,
    input_tokens: models.reduce((n, s) => n + (s.input_tokens ?? 0), 0),
    // Thinking is billed as output, as the API counts it.
    output_tokens: models.reduce(
      (n, s) => n + (s.output_tokens ?? 0) + (s.thinking_tokens ?? 0),
      0,
    ),
    estimated_cost_usd: models.reduce((n, s) => n + (s.estimated_cost_usd ?? 0), 0),
  };
}
