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
});
export type Note = z.infer<typeof Note>;

export const ClockFrame = z.object({ epoch: z.number().int(), dataset_time: z.string() });
export type ClockFrame = z.infer<typeof ClockFrame>;
