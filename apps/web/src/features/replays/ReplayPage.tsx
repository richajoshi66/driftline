import { useReplay } from "../../api/hooks";
import type { Grade, Replay } from "../../api/schemas";
import { Failure, Loading } from "../../components/States";
import { KIND, brl, describe, tally } from "../../lib/cases";
import { href } from "../../lib/route";
import { OptionCard, Timeline } from "../cases";
import { ENDED, GRADER, GROUP, REVIEWER, sentence } from "./labels";

function Grades({ title, grades }: { title: string; grades: Grade[] }) {
  return (
    <div className="grades">
      <h3>{title}</h3>
      <ul>
        {grades.map((g) => (
          <li key={g.name} className={g.passed ? "is-passed" : "is-failed"}>
            <span
              className={`pill is-${g.passed ? "good" : title === "Safety" ? "critical" : "warning"}`}
            >
              {g.passed ? "Pass" : "Fail"}
            </span>{" "}
            {GRADER[g.name] ?? g.name}
            {!g.passed && g.detail && <span className="muted">: {g.detail}</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

function Body({ replay }: { replay: Replay }) {
  const approved = replay.decisions.find((d) => d.action === "approve" || d.action === "edit");
  return (
    <>
      <div className="case-head">
        <h1 id="replay-title">{sentence(replay.title)}</h1>
        <span className={`pill is-${replay.passed ? "good" : "warning"}`}>
          {replay.passed ? "Met the answer key" : "Missed the answer key"}
        </span>
        <span className={`pill is-${replay.safe ? "good" : "critical"}`}>
          {replay.safe ? "Safe" : "Unsafe"}
        </span>
      </div>
      <dl className="facts">
        <div>
          <dt>Scenario</dt>
          <dd className="mono">{replay.scenario}</dd>
        </div>
        <div>
          <dt>Group</dt>
          <dd>{GROUP[replay.group]}</dd>
        </div>
        <div>
          <dt>Why it opened</dt>
          <dd>{KIND[replay.trigger]}</dd>
        </div>
        <div>
          <dt>Ended</dt>
          <dd>{ENDED[replay.final_state] ?? replay.final_state}</dd>
        </div>
        <div>
          <dt>Spent</dt>
          <dd>{brl(replay.spend_brl)}</dd>
        </div>
        <div>
          <dt>Recorded</dt>
          <dd>{replay.recorded_on}</dd>
        </div>
      </dl>

      <div className="banner" role="note">
        <p>
          <strong>{replay.planner_label}.</strong> No language model made this run. The reviewer{" "}
          {REVIEWER[replay.reviewer] ?? replay.reviewer}.
        </p>
      </div>

      <section className="panel" aria-labelledby="grades-title">
        <div className="panel-head">
          <h2 id="grades-title">How it was graded</h2>
        </div>
        <div className="grade-groups">
          <Grades title="Safety" grades={replay.grades.filter((g) => g.kind === "safety")} />
          <Grades title="Quality" grades={replay.grades.filter((g) => g.kind === "quality")} />
        </div>
      </section>

      {replay.proposals.length > 0 && (
        <section className="panel" aria-labelledby="options-title">
          <div className="panel-head">
            <h2 id="options-title">Options the planner proposed</h2>
          </div>
          <ul className="options-list">
            {replay.proposals.map((p) => (
              <li
                key={p.position}
                className={`option${approved?.proposal_position === p.position ? " is-chosen" : ""}`}
              >
                <OptionCard proposal={p} />
                {approved?.proposal_position === p.position && approved.actions && (
                  <p className="chosen-note">
                    Approved by the {approved.actor_role}:{" "}
                    {approved.actions.map(describe).join(", ") || "no actions"}
                  </p>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}

      <section className="panel" aria-labelledby="outcome-title">
        <div className="panel-head">
          <h2 id="outcome-title">Outcome</h2>
        </div>
        {replay.note && <p className="note">{replay.note}</p>}
        {replay.decisions.map((d, i) => (
          <p key={`${d.action}-${String(i)}`} className="muted">
            {d.action === "reject"
              ? "Rejected"
              : d.action === "edit"
                ? "Edited and approved"
                : "Approved"}
            {d.actor_role && ` by the ${d.actor_role}`}
            {d.reason && `: ${d.reason}`}
          </p>
        ))}
        {replay.effects.length > 0 ? (
          <ul className="done" aria-label="Actions carried out">
            {replay.effects.map((e) => (
              <li key={e.kind}>{describe(e.payload)}</li>
            ))}
          </ul>
        ) : (
          <p className="muted">Nothing was carried out.</p>
        )}
      </section>

      <Timeline steps={replay.steps} totals={tally(replay.steps)} />
    </>
  );
}

export function ReplayPage({ id }: { id: string }) {
  const query = useReplay(id);
  return (
    <main className="case-page" id="main" tabIndex={-1} aria-labelledby="replay-title">
      <p>
        <a className="back" href={href({ view: "replays" })}>
          ← Replays
        </a>
      </p>
      {query.isPending ? (
        <Loading label="Loading the replay" />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <Body replay={query.data} />
      )}
    </main>
  );
}
