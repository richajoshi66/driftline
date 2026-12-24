import { useId, useState } from "react";
import { useDecide } from "../../api/hooks";
import type { Action, CaseDetail, Proposal, Role } from "../../api/schemas";
import { message } from "../../components/States";
import { ACTION, brl, describe, editable } from "../../lib/cases";

type Mode = "choose" | "edit" | "reject";
const KINDS = Object.keys(ACTION);
const MAX_REASON = 500;

function Actions({ actions }: { actions: Action[] }) {
  if (!actions.length) return <p className="muted">No actions: leave it as it is.</p>;
  return (
    <ul className="actions">
      {actions.map((a, i) => (
        <li key={`${a.kind}-${String(i)}`}>
          {describe(a)}
          {a.message && <q className="message">{a.message}</q>}
        </li>
      ))}
    </ul>
  );
}

/** One option. Given ``inputId``, its title labels that radio and the rest describes it. */
export function OptionCard({ proposal, inputId }: { proposal: Proposal; inputId?: string }) {
  const title = (
    <>
      <span>{proposal.title}</span>
      {proposal.recommended && <span className="pill is-good">Recommended</span>}
    </>
  );
  return (
    <div className="option-body">
      {inputId ? (
        <label className="option-title" htmlFor={inputId}>
          {title}
        </label>
      ) : (
        <p className="option-title">{title}</p>
      )}
      <div id={inputId ? `${inputId}-about` : undefined}>
        <p className="option-why">{proposal.rationale}</p>
        <Actions actions={proposal.actions} />
        <p className="option-cost">
          {brl(proposal.cost)}
          {proposal.approver ? ` · a ${proposal.approver} may approve` : " · nobody may approve"}
        </p>
        {proposal.problems.length > 0 && (
          <ul className="problems" aria-label="Refused by the policy">
            {proposal.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        )}
      </div>
    </div>
  );
}

function Editor({ draft, onChange }: { draft: Action[]; onChange: (draft: Action[]) => void }) {
  const base = useId();
  const missing = KINDS.filter((k) => !draft.some((a) => a.kind === k));
  const update = (i: number, next: Action) => {
    onChange(draft.map((a, j) => (j === i ? next : a)));
  };
  return (
    <div className="editor">
      {draft.map((a, i) => {
        const id = `${base}-${String(i)}`;
        return (
          <fieldset key={id} className="edit-action">
            <legend>{describe({ kind: a.kind })}</legend>
            {a.kind === "notify_customer" && (
              <>
                <label htmlFor={id}>Message to the customer</label>
                <textarea
                  id={id}
                  rows={4}
                  maxLength={1200}
                  value={a.message ?? ""}
                  onChange={(e) => {
                    update(i, { ...a, message: e.target.value });
                  }}
                />
              </>
            )}
            {a.kind === "update_promise_date" && (
              <>
                <label htmlFor={id}>Days later (1 to 14)</label>
                <input
                  id={id}
                  type="number"
                  min={1}
                  max={14}
                  value={a.extra_days ?? 1}
                  onChange={(e) => {
                    update(i, { ...a, extra_days: Number(e.target.value) });
                  }}
                />
              </>
            )}
            {a.kind === "goodwill_voucher" && (
              <>
                <label htmlFor={id}>Voucher, R$ (10 to 40)</label>
                <input
                  id={id}
                  type="number"
                  min={10}
                  max={40}
                  value={a.voucher_amount ?? 10}
                  onChange={(e) => {
                    update(i, { ...a, voucher_amount: Number(e.target.value) });
                  }}
                />
              </>
            )}
            <button
              type="button"
              className="button link"
              onClick={() => {
                onChange(draft.filter((_, j) => j !== i));
              }}
            >
              Remove {describe({ kind: a.kind }).toLowerCase()}
            </button>
          </fieldset>
        );
      })}
      {draft.length === 0 && <p className="muted">No actions left: approving does nothing.</p>}
      {missing.length > 0 && (
        <div className="add-action">
          <label htmlFor={`${base}-add`}>Add an action</label>
          <select
            id={`${base}-add`}
            value=""
            onChange={(e) => {
              if (e.target.value) onChange([...draft, editable({ kind: e.target.value })]);
            }}
          >
            <option value="">Choose…</option>
            {missing.map((kind) => (
              <option key={kind} value={kind}>
                {ACTION[kind]}
              </option>
            ))}
          </select>
        </div>
      )}
    </div>
  );
}

export function DecisionCard({ detail }: { detail: CaseDetail }) {
  const { case: c, proposals } = detail;
  const recommended = proposals.find((p) => p.recommended)?.position ?? 0;
  const [role, setRole] = useState<Role>(c.required_role ?? "coordinator");
  const [position, setPosition] = useState(recommended);
  const [mode, setMode] = useState<Mode>("choose");
  const [draft, setDraft] = useState<Action[]>([]);
  const [reason, setReason] = useState("");
  const decide = useDecide(c.id);
  const ids = useId();
  const chosen = proposals.find((p) => p.position === position);
  const overLimit = role === "coordinator" && chosen?.approver === "manager";

  const startEdit = () => {
    setDraft((chosen?.actions ?? []).map(editable));
    setMode("edit");
  };

  return (
    <section className="panel decision" aria-labelledby={`${ids}-title`}>
      <div className="panel-head">
        <h2 id={`${ids}-title`}>Your decision</h2>
        <p className="muted">
          {c.state === "escalated"
            ? "Escalated: only a manager may decide."
            : `Waiting for a ${c.required_role ?? "coordinator"}.`}
        </p>
      </div>

      <fieldset className="roles">
        <legend>Acting as</legend>
        {(["coordinator", "manager"] as const).map((r) => (
          <label key={r} className="choice">
            <input
              type="radio"
              name={`${ids}-role`}
              value={r}
              checked={role === r}
              onChange={() => {
                setRole(r);
              }}
            />
            {r === "coordinator" ? "Coordinator (up to R$30)" : "Manager (up to R$150)"}
          </label>
        ))}
        <p className="hint">
          Nobody signs in yet, so choose a role. The API checks the role&apos;s limit and the policy
          again, whatever this page shows.
        </p>
      </fieldset>

      <fieldset className="options">
        <legend>Options the agent proposed</legend>
        {proposals.map((p) => {
          const inputId = `${ids}-option-${String(p.position)}`;
          return (
            <div
              key={p.position}
              className={`option${p.position === position ? " is-chosen" : ""}`}
            >
              <input
                id={inputId}
                type="radio"
                name={`${ids}-option`}
                value={p.position}
                checked={p.position === position}
                disabled={mode !== "choose"}
                aria-describedby={`${inputId}-about`}
                onChange={() => {
                  setPosition(p.position);
                }}
              />
              <OptionCard proposal={p} inputId={inputId} />
            </div>
          );
        })}
      </fieldset>

      {overLimit && mode !== "reject" && (
        <p className="hint is-warning">
          This option costs more than a coordinator may approve. Switch to manager, or choose
          another.
        </p>
      )}

      {mode === "edit" && <Editor draft={draft} onChange={setDraft} />}

      {mode === "reject" && (
        <div className="reject">
          <label htmlFor={`${ids}-reason`}>Why reject it? Similar cases will show this.</label>
          <textarea
            id={`${ids}-reason`}
            rows={3}
            maxLength={MAX_REASON}
            required
            value={reason}
            onChange={(e) => {
              setReason(e.target.value);
            }}
          />
        </div>
      )}

      {decide.isError && (
        <p className="failure inline" role="alert">
          {message(decide.error)}
        </p>
      )}

      <div className="decision-buttons">
        {mode === "choose" && (
          <>
            <button
              type="button"
              className="button primary"
              disabled={decide.isPending}
              onClick={() => {
                decide.mutate({ role, action: "approve", position });
              }}
            >
              {decide.isPending ? "Carrying out…" : "Approve"}
            </button>
            <button type="button" className="button" onClick={startEdit}>
              Edit before approving
            </button>
            <button
              type="button"
              className="button"
              onClick={() => {
                setMode("reject");
              }}
            >
              Reject
            </button>
          </>
        )}
        {mode === "edit" && (
          <>
            <button
              type="button"
              className="button primary"
              disabled={decide.isPending}
              onClick={() => {
                decide.mutate({ role, action: "edit", position, actions: draft });
              }}
            >
              {decide.isPending ? "Carrying out…" : "Approve with these edits"}
            </button>
            <button
              type="button"
              className="button"
              onClick={() => {
                setMode("choose");
              }}
            >
              Cancel
            </button>
          </>
        )}
        {mode === "reject" && (
          <>
            <button
              type="button"
              className="button primary"
              disabled={decide.isPending || !reason.trim()}
              onClick={() => {
                decide.mutate({ role, action: "reject", reason: reason.trim() });
              }}
            >
              Reject the proposal
            </button>
            <button
              type="button"
              className="button"
              onClick={() => {
                setMode("choose");
              }}
            >
              Cancel
            </button>
          </>
        )}
      </div>
    </section>
  );
}
