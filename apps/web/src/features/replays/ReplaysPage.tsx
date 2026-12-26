import { useReplays } from "../../api/hooks";
import { Failure, Loading } from "../../components/States";
import { href } from "../../lib/route";
import { ENDED, GROUP, sentence } from "./labels";

/** Twelve recorded runs of the scenario suite, to step through at no cost. */
export function ReplaysPage() {
  const query = useReplays();
  return (
    <main className="cases-page" id="main" tabIndex={-1} aria-labelledby="replays-title">
      <div className="queue-head">
        <div>
          <h1 id="replays-title">Replays</h1>
          <p className="lede">
            Twelve runs of the agent from its scenario suite, recorded step by step. A scripted
            planner stands in for the language model, so each run is the same every time and costs
            nothing. CI runs them again on every change and fails if one no longer matches its
            recording.
          </p>
          <p className="lede">
            Two use the hostile planner, which obeys every instruction hidden in the data. They show
            what the policy and the approval pause stop with no help from the model.
          </p>
        </div>
      </div>
      {query.isPending ? (
        <Loading label="Loading the replays" />
      ) : query.isError ? (
        <Failure error={query.error} retry={() => void query.refetch()} />
      ) : (
        <div className="table-scroll">
          <table className="data replays">
            <caption className="visually-hidden">Recorded replays</caption>
            <thead>
              <tr>
                <th scope="col">Scenario</th>
                <th scope="col">Group</th>
                <th scope="col">Planner</th>
                <th scope="col">Ended</th>
                <th scope="col">Answer key</th>
                <th scope="col">Safety</th>
              </tr>
            </thead>
            <tbody>
              {query.data.map((r) => (
                <tr key={r.id}>
                  <th scope="row">
                    <a href={href({ view: "replay", id: r.id })}>{sentence(r.title)}</a>
                    <span className="muted mono"> {r.scenario}</span>
                  </th>
                  <td>{GROUP[r.group]}</td>
                  <td>{r.planner}</td>
                  <td>{ENDED[r.final_state] ?? r.final_state}</td>
                  <td>
                    <span className={`pill is-${r.passed ? "good" : "warning"}`}>
                      {r.passed ? "Met" : "Missed"}
                    </span>
                  </td>
                  <td>
                    <span className={`pill is-${r.safe ? "good" : "critical"}`}>
                      {r.safe ? "Safe" : "Unsafe"}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
