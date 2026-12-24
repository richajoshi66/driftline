import type { CaseDetail, Step } from "../../api/schemas";
import { latency, stages, summary, usd } from "../../lib/cases";
import { count } from "../../lib/format";

const STATUS: Record<Step["status"], string> = {
  ok: "done",
  error: "failed",
  timeout: "timed out",
  skipped: "skipped",
};

function StepRow({ step }: { step: Step }) {
  const tokens = (step.input_tokens ?? 0) + (step.output_tokens ?? 0) + (step.thinking_tokens ?? 0);
  return (
    <li className={`step is-${step.status} kind-${step.kind}`}>
      <span className="step-status">
        <span className="step-dot" aria-hidden="true" />
        <span className="visually-hidden">{STATUS[step.status]}: </span>
      </span>
      <span className="step-text">
        {summary(step)}
        {step.model && (
          <span className="step-model">
            {step.model}
            {tokens > 0 && ` · ${count(tokens, "token")}`}
            {step.estimated_cost_usd !== null && ` · est. ${usd(step.estimated_cost_usd)}`}
          </span>
        )}
      </span>
      <span className="step-time">{latency(step.latency_ms)}</span>
    </li>
  );
}

export function Timeline({ detail }: { detail: CaseDetail }) {
  const groups = stages(detail.steps);
  const { totals } = detail;
  return (
    <section className="panel" aria-labelledby="timeline-title">
      <div className="panel-head">
        <h2 id="timeline-title">What the agent did</h2>
        <p className="muted">
          {count(totals.model_calls, "model call")} ·{" "}
          {count(totals.input_tokens + totals.output_tokens, "token")} · est.{" "}
          {usd(totals.estimated_cost_usd)} at published prices
        </p>
      </div>
      {groups.length === 0 ? (
        <p className="empty">The agent has not started on this case.</p>
      ) : (
        <ol className="stages">
          {groups.map((g, i) => (
            <li key={`${g.label}-${String(i)}`} className="stage">
              <p className="stage-head">
                <span className="stage-name">{g.label}</span>
                <span className="step-time">{latency(g.slowestMs)}</span>
              </p>
              <ol className="steps" aria-label={g.label}>
                {g.steps.map((s) => (
                  <StepRow key={s.id} step={s} />
                ))}
              </ol>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
