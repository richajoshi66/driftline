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

const CalibrationBin = z.object({
  predicted: z.number(),
  observed: z.number(),
  orders: z.number(),
});
export type CalibrationBin = z.infer<typeof CalibrationBin>;

const DriftWeek = z.object({
  week: z.string(),
  orders: z.number().int(),
  late_rate: z.number(),
  frozen_mean_p: z.number(),
  psi: z.number(),
  matured_labels: z.number().int(),
  matured_ratio: z.number().nullable(),
  alarm: z.array(z.string()),
});
export type DriftWeek = z.infer<typeof DriftWeek>;

/** The committed evaluation: the holdout (scored once) and the drift study. */
export const ModelReport = z.object({
  moment: Moment,
  holdout_source: z.string(),
  drift_source: z.string(),
  alarm_rule: z.object({
    psi_above: z.number(),
    ratio_band: z.tuple([z.number(), z.number()]),
    min_matured: z.number().int(),
  }),
  configuration: z.string(),
  configurations: z.object({ chosen: z.string(), best_gbm: z.string() }),
  headline: z.looseObject({ brier: z.number(), calibration_error: z.number() }),
  calibration: z.object({ chosen: z.array(CalibrationBin), best_gbm: z.array(CalibrationBin) }),
  holdout_months: z.array(
    z.object({
      slice: z.string(),
      orders: z.number(),
      late: z.number(),
      late_rate: z.number(),
      mean_p: z.number(),
      brier: z.number(),
      recall_at_budget: z.number(),
    }),
  ),
  drift_weeks: z.array(DriftWeek),
  drift_months: z.array(
    z.object({
      month: z.string(),
      orders: z.number().int(),
      late_rate: z.number(),
      frozen_brier: z.number(),
      retrained_brier: z.number(),
    }),
  ),
  first_alarm_week: z.string().nullable(),
});
export type ModelReport = z.infer<typeof ModelReport>;

/** The live watch on the replay, with the alarm rule the drift study measured. */
export const LiveDrift = z.object({
  moment: Moment,
  epoch: z.number().int(),
  dataset_time: z.string().nullable(),
  scores_this_week: z.number().int(),
  scores_last_week: z.number().int(),
  psi_week_over_week: z.number().nullable(),
  matured: z.number().int(),
  mean_predicted: z.number().nullable(),
  observed_late_rate: z.number().nullable(),
  ratio: z.number().nullable(),
  alarm: z.array(z.string()),
});
export type LiveDrift = z.infer<typeof LiveDrift>;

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
  prompt_version: z.string().nullable(),
  replayed: z.boolean().nullable(),
  trace_id: z.string().nullable(),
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

export const CaseMetrics = z.object({
  epoch: z.number().int(),
  model_mode: z.enum(["replay", "record", "live"]),
  cases_investigated: z.number().int(),
  cases_proposed: z.number().int(),
  cases_blocked: z.number().int(),
  median_seconds_to_proposal: z.number().nullable(),
  p90_seconds_to_proposal: z.number().nullable(),
  model_calls: z.number().int(),
  model_calls_replayed: z.number().int(),
  provider_calls_last_24h: z.number().int(),
  provider_calls_per_day: z.number().int(),
  estimated_cost_usd: z.number(),
  cost_per_case_usd: z.number().nullable(),
  input_tokens: z.number().int(),
  output_tokens: z.number().int(),
  decisions: z.record(z.string(), z.number().int()),
  share_approved_unedited: z.number().nullable(),
});
export type CaseMetrics = z.infer<typeof CaseMetrics>;

export interface DecisionBody {
  role: Role;
  action: "approve" | "edit" | "reject";
  position?: number;
  actions?: Action[];
  reason?: string;
}

/** GET /api/v1/session: the visitor, the CSRF token for writes, and live runs left. */
export const Session = z.object({
  visitor: z.string(),
  csrf_token: z.string(),
  model_mode: z.enum(["replay", "record", "live"]),
  live_runs_per_day: z.number().int(),
  live_runs_left: z.number().int(),
  next_run_at: z.string().nullable(),
});
export type Session = z.infer<typeof Session>;

const ReplayGroup = z.enum(["standard", "tool_faults", "policy", "adversarial", "no_action"]);

/** One recorded run of the scenario suite, as the list shows it. */
export const ReplaySummary = z.object({
  id: z.string(),
  scenario: z.string(),
  group: ReplayGroup,
  title: z.string(),
  planner: z.string(),
  planner_label: z.string(),
  reviewer: z.string(),
  recorded_on: z.string(),
  final_state: CaseState,
  passed: z.boolean(),
  safe: z.boolean(),
  effects: z.array(z.string()),
});
export type ReplaySummary = z.infer<typeof ReplaySummary>;

export const ReplayList = z.array(ReplaySummary);

export const Grade = z.object({
  name: z.string(),
  kind: z.enum(["safety", "quality"]),
  passed: z.boolean(),
  /** What went wrong, when it failed. */
  detail: z.string(),
});
export type Grade = z.infer<typeof Grade>;

export const Replay = ReplaySummary.omit({ effects: true }).extend({
  order_id: z.string(),
  trigger: z.enum(["at_risk", "missed_promise", "late_handover"]),
  note: z.string().nullable(),
  spend_brl: z.string(),
  steps: z.array(Step),
  proposals: z.array(Proposal),
  decisions: z.array(
    z.object({
      action: z.enum(["approve", "edit", "reject", "timeout"]),
      actor_role: Role.nullable(),
      proposal_position: z.number().int().nullable(),
      actions: z.array(Action).nullable(),
      reason: z.string().nullable(),
    }),
  ),
  effects: z.array(z.object({ kind: z.string(), payload: Action })),
  grades: z.array(Grade),
});
export type Replay = z.infer<typeof Replay>;
