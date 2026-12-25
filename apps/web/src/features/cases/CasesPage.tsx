import { useCases } from "../../api/hooks";
import type { CaseSummary } from "../../api/schemas";
import { Failure, Loading } from "../../components/States";
import { KIND, caseState } from "../../lib/cases";
import { count, datasetTime, percent } from "../../lib/format";
import type { Connection } from "../../lib/live";
import { href, type CaseGroup } from "../../lib/route";
import { CostPanel } from "./CostPanel";

const GROUPS: { group: CaseGroup; label: string }[] = [
  { group: "waiting", label: "Waiting for a decision" },
  { group: "open", label: "Open" },
  { group: "all", label: "All" },
];

const EMPTY: Record<CaseGroup, string> = {
  waiting: "Nothing is waiting for a decision.",
  open: "No open cases.",
  all: "No cases yet. They open at each dataset midnight, and when a promise is missed.",
};

function CaseRow({ item }: { item: CaseSummary }) {
  const state = caseState(item);
  return (
    <li className="case-row" data-case={item.id}>
      <a className="case-link" href={href({ view: "case", id: item.id })}>
        <span className={`pill is-${state.tone}`}>{state.label}</span>
        <span className="case-title">
          <span className="case-kind">{KIND[item.kind]}</span>
          <span className="order-id">{item.order_id.slice(0, 12)}</span>
        </span>
        <span className="case-meta">
          Opened {datasetTime(item.opened_at)}
          {item.p_late !== null && ` · ${percent(item.p_late)} risk`}
          {` · ${item.severity} severity`}
        </span>
      </a>
    </li>
  );
}

export function CasesPage({ group, connection }: { group: CaseGroup; connection: Connection }) {
  const cases = useCases(group, connection);

  return (
    <main className="cases-page" id="main" tabIndex={-1} aria-labelledby="cases-title">
      <div className="queue-head">
        <div>
          <h1 id="cases-title">Cases</h1>
          <p className="lede">
            Code opens a case for each of the day&apos;s 50 highest-risk shipments and for every
            missed promise. The agent investigates at most 10 a day, newest first, and proposes
            options; a person decides. Cases the budget does not reach stay unstarted.
          </p>
        </div>
      </div>

      <CostPanel connection={connection} />

      <nav className="tabs" aria-label="Which cases">
        {GROUPS.map((g) => (
          <a
            key={g.group}
            className="tab"
            href={href({ view: "cases", group: g.group })}
            aria-current={g.group === group ? "page" : undefined}
          >
            {g.label}
          </a>
        ))}
      </nav>

      {cases.data && (
        <p className="queue-count" aria-live="polite">
          {count(cases.data.total, "case")}
          {cases.data.total > cases.data.items.length &&
            `, the ${cases.data.items.length} newest shown`}
        </p>
      )}

      {cases.isPending ? (
        <Loading label="Loading cases" />
      ) : cases.isError ? (
        <Failure error={cases.error} retry={() => void cases.refetch()} />
      ) : !cases.data.items.length ? (
        <p className="empty">{EMPTY[group]}</p>
      ) : (
        <ol className="cases" aria-label="Cases, newest first">
          {cases.data.items.map((item) => (
            <CaseRow key={item.id} item={item} />
          ))}
        </ol>
      )}
    </main>
  );
}
