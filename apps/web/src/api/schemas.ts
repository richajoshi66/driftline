// What the API returns, checked at the boundary. Dataset times have no offset:
// they are Brazil local times as Olist recorded them, and stay strings here.
import { z } from "zod";

export const ErrorEnvelope = z.object({
  error: z.object({ code: z.string(), message: z.string() }),
});

export const Moment = z.enum(["ordered", "handed_to_carrier"]);
export type Moment = z.infer<typeof Moment>;

export const Clock = z.object({
  epoch: z.number().int(),
  dataset_time: z.string(),
  window_start: z.string(),
  window_end: z.string(),
  speed: z.number(),
  caught_up: z.boolean(),
});
export type Clock = z.infer<typeof Clock>;

export const Factor = z.object({
  feature: z.string(),
  value: z.union([z.number(), z.string(), z.null()]),
  contribution: z.number(),
});
export type Factor = z.infer<typeof Factor>;

export const QueueItem = z.object({
  order_id: z.string(),
  status: z.string(),
  p_late: z.number().nullable(),
  late_by_rule: z.boolean(),
  promise_passed: z.boolean(),
  moment: Moment.nullable(),
  model_version: z.string().nullable(),
  scored_at: z.string().nullable(),
  promised_end: z.string(),
  warning_hours: z.number(),
  customer_state: z.string(),
  seller_state: z.string(),
  category: z.string(),
  total_price: z.number().nullable(),
  top_factors: z.array(Factor),
});
export type QueueItem = z.infer<typeof QueueItem>;

export const Queue = z.object({
  epoch: z.number().int(),
  dataset_time: z.string(),
  total: z.number().int(),
  items: z.array(QueueItem),
  next_cursor: z.string().nullable(),
});
export type Queue = z.infer<typeof Queue>;

export const CurrentModel = z.object({
  version: z.string(),
  moment: Moment,
  configuration: z.string(),
  month: z.string(),
  in_service_from: z.string(),
  holdout: z.object({
    recall_at_budget: z.number(),
    recall_at_budget_low: z.number(),
    recall_at_budget_high: z.number(),
    lead_time_recall_at_budget: z.number(),
    difference: z.number(),
    difference_low: z.number(),
    difference_high: z.number(),
    passes_protocol_test: z.boolean(),
    brier: z.number(),
  }),
});
export type CurrentModel = z.infer<typeof CurrentModel>;

/** A stream frame from the outbox: what happened to one order, or a restart. */
export const Note = z.looseObject({
  epoch: z.number().int(),
  order_id: z.string().optional(),
  event: z.string().optional(),
  case_id: z.string().optional(),
});
export type Note = z.infer<typeof Note>;

export const ClockFrame = z.object({ epoch: z.number().int(), dataset_time: z.string() });
export type ClockFrame = z.infer<typeof ClockFrame>;

export const CaseState = z.enum([
  "opened",
  "investigating",
  "awaiting_approval",
  "escalated",
  "executing",
  "resolved",
  "rejected",
  "failed",
  "closed_no_action",
]);
export type CaseState = z.infer<typeof CaseState>;

export const Role = z.enum(["coordinator", "manager"]);
export type Role = z.infer<typeof Role>;

export const CaseSummary = z.object({
  id: z.string(),
  order_id: z.string(),
  kind: z.enum(["at_risk", "missed_promise", "late_handover"]),
  severity: z.enum(["low", "medium", "high"]),
  state: CaseState,
  opened_at: z.string(),
  review_day: z.string().nullable(),
  p_late: z.number().nullable(),
  model_version: z.string().nullable(),
  required_role: Role.nullable(),
  waiting_since: z.string().nullable(),
  blocked_reason: z.string().nullable(),
  note: z.string().nullable(),
});
export type CaseSummary = z.infer<typeof CaseSummary>;

export const CaseList = z.object({
  epoch: z.number().int(),
  dataset_time: z.string(),
  total: z.number().int(),
  items: z.array(CaseSummary),
});
export type CaseList = z.infer<typeof CaseList>;

export const Step = z.object({
  id: z.number().int(),
  node: z.string(),
  kind: z.enum(["node", "tool", "model", "policy", "decision"]),
  name: z.string(),
  status: z.enum(["ok", "error", "timeout", "skipped"]),
  started_at: z.string(),
  latency_ms: z.number(),
  detail: z.record(z.string(), z.unknown()),
  model: z.string().nullable(),
  input_tokens: z.number().int().nullable(),
  output_tokens: z.number().int().nullable(),
  thinking_tokens: z.number().int().nullable(),
  estimated_cost_usd: z.number().nullable(),
});
export type Step = z.infer<typeof Step>;

/** One action as the API stores it: only the fields its kind takes. */
export const Action = z.object({
  kind: z.string(),
  message: z.string().optional(),
  extra_days: z.number().int().optional(),
  new_promised_end: z.string().optional(),
  voucher_amount: z.number().optional(),
});
export type Action = z.infer<typeof Action>;

export const Proposal = z.object({
  position: z.number().int(),
  title: z.string(),
  rationale: z.string(),
  actions: z.array(Action),
  cost: z.string(),
  approver: Role.nullable(),
  problems: z.array(z.string()),
  recommended: z.boolean(),
});
export type Proposal = z.infer<typeof Proposal>;

export const CaseDetail = z.object({
  case: CaseSummary,
  promised_end: z.string(),
  customer_state: z.string(),
  seller_state: z.string(),
  category: z.string(),
  total_price: z.number().nullable(),
  steps: z.array(Step),
  proposals: z.array(Proposal),
  decisions: z.array(
    z.object({
      action: z.enum(["approve", "edit", "reject", "timeout"]),
      actor_role: Role.nullable(),
      proposal_position: z.number().int().nullable(),
      actions: z.array(Action).nullable(),
      reason: z.string().nullable(),
      decided_at: z.string(),
    }),
  ),
  actions: z.array(
    z.object({
      kind: z.string(),
      idempotency_key: z.string(),
      status: z.enum(["pending", "done", "failed"]),
      attempts: z.number().int(),
      error: z.string().nullable(),
    }),
  ),
  effects: z.array(
    z.object({ kind: z.string(), system: z.string(), idempotency_key: z.string(), at: z.string() }),
  ),
  totals: z.object({
    model_calls: z.number().int(),
    input_tokens: z.number().int(),
    output_tokens: z.number().int(),
    estimated_cost_usd: z.number(),
  }),
});
export type CaseDetail = z.infer<typeof CaseDetail>;

export interface DecisionBody {
  role: Role;
  action: "approve" | "edit" | "reject";
  position?: number;
  actions?: Action[];
  reason?: string;
}
