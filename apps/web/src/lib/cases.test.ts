import { describe, expect, it } from "vitest";
import type { Step } from "../api/schemas";
import {
  brl,
  caseState,
  describe as describeAction,
  editable,
  latency,
  stages,
  summary,
  tally,
  usd,
} from "./cases";
import { href, parseRoute } from "./route";

function step(values: Partial<Step>): Step {
  return {
    id: 1,
    node: "triage",
    kind: "node",
    name: "triage",
    status: "ok",
    started_at: "2026-12-24T17:00:00Z",
    latency_ms: 10,
    detail: {},
    model: null,
    input_tokens: null,
    output_tokens: null,
    thinking_tokens: null,
    estimated_cost_usd: null,
    prompt_version: null,
    replayed: null,
    trace_id: null,
    ...values,
  };
}

describe("routes", () => {
  it.each([
    ["", { view: "queue" }],
    ["#/", { view: "queue" }],
    ["#/cases", { view: "cases", group: "waiting" }],
    ["#/cases/all", { view: "cases", group: "all" }],
    ["#/cases/nonsense", { view: "cases", group: "waiting" }],
    ["#/case/abc-1", { view: "case", id: "abc-1" }],
    ["#/case", { view: "queue" }],
    ["#/model", { view: "model", moment: "handed_to_carrier" }],
    ["#/model/ordered", { view: "model", moment: "ordered" }],
    ["#/model/other", { view: "model", moment: "handed_to_carrier" }],
    ["#/replays", { view: "replays" }],
    ["#/replay/adv-05-hostile", { view: "replay", id: "adv-05-hostile" }],
    ["#/replay", { view: "queue" }],
  ])("%s is %o", (hash, route) => {
    expect(parseRoute(hash)).toEqual(route);
  });

  it("round-trip through their links", () => {
    for (const route of [
      { view: "queue" },
      { view: "cases", group: "waiting" },
      { view: "cases", group: "open" },
      { view: "case", id: "a b/c" },
      { view: "model", moment: "handed_to_carrier" },
      { view: "model", moment: "ordered" },
      { view: "replays" },
      { view: "replay", id: "std-01-reference" },
    ] as const) {
      expect(parseRoute(href(route))).toEqual(route);
    }
  });
});

describe("a case's state", () => {
  const base = { required_role: null, blocked_reason: null };

  it("names who it waits for", () => {
    expect(caseState({ ...base, state: "awaiting_approval", required_role: "manager" }).label).toBe(
      "Waiting for a manager",
    );
    expect(caseState({ ...base, state: "awaiting_approval" }).label).toBe(
      "Waiting for a coordinator",
    );
  });

  it("says when the agent is blocked rather than investigating", () => {
    const blocked = caseState({ ...base, state: "investigating", blocked_reason: "no recording" });
    expect(blocked).toEqual({ label: "Blocked at the plan", tone: "warning" });
  });

  it.each([
    ["opened", "Not started", "neutral"],
    ["escalated", "Escalated to a manager", "serious"],
    ["executing", "Carrying out", "neutral"],
    ["resolved", "Resolved", "good"],
    ["rejected", "Rejected", "neutral"],
    ["failed", "Failed", "critical"],
    ["closed_no_action", "Closed, no action", "neutral"],
    ["investigating", "Investigating", "neutral"],
  ] as const)("%s reads %s", (state, label, tone) => {
    expect(caseState({ ...base, state })).toEqual({ label, tone });
  });
});

describe("actions", () => {
  it("are described in words", () => {
    expect(describeAction({ kind: "update_promise_date", extra_days: 3 })).toBe(
      "Move the promised date by 3 days",
    );
    expect(describeAction({ kind: "update_promise_date", extra_days: 1 })).toBe(
      "Move the promised date by 1 day",
    );
    expect(describeAction({ kind: "goodwill_voucher", voucher_amount: 40 })).toBe(
      "Goodwill voucher of R$40.00",
    );
    expect(describeAction({ kind: "open_carrier_ticket" })).toBe("Ask the carrier to trace it");
    expect(describeAction({ kind: "something_new" })).toBe("something_new");
  });

  it("send back only what a person may edit", () => {
    expect(
      editable({
        kind: "update_promise_date",
        extra_days: 3,
        new_promised_end: "2018-06-10T00:00:00",
      }),
    ).toEqual({ kind: "update_promise_date", extra_days: 3 });
    expect(editable({ kind: "notify_customer" })).toEqual({ kind: "notify_customer", message: "" });
    expect(editable({ kind: "goodwill_voucher" })).toEqual({
      kind: "goodwill_voucher",
      voucher_amount: 10,
    });
    expect(editable({ kind: "open_carrier_ticket", message: "x" })).toEqual({
      kind: "open_carrier_ticket",
    });
  });
});

describe("the timeline", () => {
  it("groups parallel branches into one stage and keeps a later decision separate", () => {
    const steps = [
      step({ node: "triage" }),
      step({ node: "carrier", latency_ms: 300 }),
      step({ node: "route", latency_ms: 800 }),
      step({ node: "carrier", latency_ms: 100 }),
      step({ node: "plan", kind: "model" }),
      step({ node: "await_human", kind: "decision", name: "timeout" }),
      step({ node: "escalate" }),
      step({ node: "await_human", kind: "decision", name: "approve" }),
      step({ node: "execute" }),
    ];

    const out = stages(steps);

    expect(out.map((s) => [s.label, s.steps.length])).toEqual([
      ["Triage", 1],
      ["Investigate", 3],
      ["Plan", 1],
      ["Decision", 3],
      ["Carry out", 1],
    ]);
    expect(out[1]?.slowestMs).toBe(800);
  });

  it.each([
    [
      step({ kind: "tool", name: "get_carrier_status", status: "timeout", detail: { attempt: 2 } }),
      "Carrier status: timed out (attempt 2)",
    ],
    [
      step({
        kind: "tool",
        name: "get_seller_history",
        status: "error",
        detail: { attempt: 1, error: "failed: 503" },
      }),
      "Seller history: failed: 503",
    ],
    [
      step({ kind: "tool", name: "notify_customer", status: "skipped" }),
      "Message the customer: already done, not repeated",
    ],
    [step({ kind: "tool", name: "get_order", detail: { attempt: 1 } }), "Order record"],
    [
      step({ kind: "model", name: "plan.strong", detail: { options: 3, recommended: 0 } }),
      "plan.strong proposed 3 options, recommended option 0",
    ],
    [
      step({
        kind: "model",
        name: "plan.strong",
        status: "error",
        detail: { error: "MissingRecordingError: none" },
      }),
      "plan.strong: MissingRecordingError: none",
    ],
    [step({ kind: "model", name: "note.fast" }), "note.fast wrote the note"],
    [
      step({
        kind: "policy",
        name: "option 1",
        detail: { cost: "43.00", approver: "manager", problems: [] },
      }),
      "option 1: R$43.00, a manager may approve",
    ],
    [
      step({
        kind: "policy",
        name: "option 2",
        status: "error",
        detail: { cost: "100", problems: ["too much"] },
      }),
      "option 2: R$100.00, refused (too much)",
    ],
    [step({ kind: "decision", name: "timeout" }), "No decision in time: escalated"],
    [
      step({ kind: "decision", name: "edit", detail: { role: "coordinator" } }),
      "Edited and approved by the coordinator",
    ],
    [
      step({ kind: "decision", name: "reject", detail: { role: "manager" } }),
      "Rejected by the manager",
    ],
    [step({ kind: "decision", name: "approve", detail: {} }), "Approved"],
    [
      step({ node: "carrier", detail: { flags: ["conflict: x"] } }),
      "Checked carrier and order: conflict: x",
    ],
    [step({ node: "seller", detail: { flags: [] } }), "Checked seller history"],
    [step({ node: "triage", detail: { route: "investigate" } }), "Routed to investigate"],
    [step({ node: "verify", detail: { state: "resolved" } }), "Verified: resolved"],
    [step({ node: "execute", detail: { actions: 2 } }), "Carried out 2 actions"],
    [step({ node: "escalate" }), "Escalated to a manager"],
    [step({ node: "reject", detail: { reason: "called" } }), "Reason: called"],
    [step({ node: "close", name: "close" }), "close"],
  ])("summarises %#", (s, text) => {
    expect(summary(s)).toBe(text);
  });
});

describe("numbers", () => {
  it("read plainly", () => {
    expect(latency(245.4)).toBe("245 ms");
    expect(latency(1234)).toBe("1.2 s");
    expect(brl("3.00")).toBe("R$3.00");
    expect(usd(0)).toBe("$0");
    expect(usd(0.00004)).toBe("under $0.0001");
    expect(usd(0.0012)).toBe("$0.0012");
  });
});

describe("tallying steps", () => {
  it("counts model steps only, with thinking as output", () => {
    const steps = [
      step({ kind: "node" }),
      step({
        kind: "model",
        input_tokens: 100,
        output_tokens: 20,
        thinking_tokens: 5,
        estimated_cost_usd: 0.25,
      }),
      step({ kind: "model", input_tokens: 50, output_tokens: null, estimated_cost_usd: null }),
    ];
    expect(tally(steps)).toEqual({
      model_calls: 2,
      input_tokens: 150,
      output_tokens: 25,
      estimated_cost_usd: 0.25,
    });
  });
});
