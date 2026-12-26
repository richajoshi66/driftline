import type { MouseEvent } from "react";
import { useClock, useLive, useSession } from "../api/hooks";
import { CasePage, CasesPage } from "../features/cases";
import { ModelBadge, ModelPage } from "../features/models";
import { QueuePage } from "../features/queue";
import { ReplayPage, ReplaysPage } from "../features/replays";
import { count, datasetTime, windowRange } from "../lib/format";
import type { Connection } from "../lib/live";
import { href } from "../lib/route";
import { useRoute } from "./useRoute";

const CONNECTION: Record<Connection, string> = {
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting",
  offline: "Offline, retrying",
};

/** The hash holds the route, so the skip link moves focus instead of following a fragment. */
function skip(event: MouseEvent) {
  event.preventDefault();
  document.getElementById("main")?.focus();
}

export function App() {
  const route = useRoute();
  const live = useLive();
  const clock = useClock(live.connection);
  const session = useSession();
  const now = live.datasetTime ?? clock.data?.dataset_time ?? null;
  const month = now ? now.slice(0, 7) : null;

  return (
    <div className="app">
      <a className="skip" href="#main" onClick={skip}>
        Skip to the content
      </a>
      <header className="top">
        <div className="brand">
          <svg className="logo" viewBox="0 0 32 32" aria-hidden="true">
            <rect width="32" height="32" rx="8" />
            <path d="M6 21c4-6 8-6 10-3s6 3 10-3" />
            <circle cx="24" cy="10" r="2.5" />
          </svg>
          <div>
            <p className="brand-name">Driftline</p>
            <p className="brand-line">Late-delivery risk, replayed from real orders</p>
          </div>
        </div>
        <div className="clock" role="group" aria-label="Replay clock">
          <p className="clock-label">Dataset time</p>
          <p className="clock-time">{now ? datasetTime(now) : "–"}</p>
          {clock.data && (
            <p className="clock-note">
              Replaying {windowRange(clock.data.window_start, clock.data.window_end)} at{" "}
              {clock.data.speed}× · Brazil local time
            </p>
          )}
        </div>
        <div className="top-side">
          <p className={`connection is-${live.connection}`}>
            <span className="connection-dot" aria-hidden="true" />
            {CONNECTION[live.connection]}
          </p>
          {session.data && (
            <p className="guest">
              Guest <span className="mono">{session.data.visitor.slice(0, 4)}</span> ·{" "}
              {count(session.data.live_runs_left, "live run")} left
            </p>
          )}
        </div>
      </header>

      <nav className="sections" aria-label="Sections">
        <a
          href={href({ view: "queue" })}
          aria-current={route.view === "queue" ? "page" : undefined}
        >
          Review queue
        </a>
        <a
          href={href({ view: "cases", group: "waiting" })}
          aria-current={route.view === "cases" || route.view === "case" ? "page" : undefined}
        >
          Cases
        </a>
        <a
          href={href({ view: "model", moment: "handed_to_carrier" })}
          aria-current={route.view === "model" ? "page" : undefined}
        >
          Model
        </a>
        <a
          href={href({ view: "replays" })}
          aria-current={route.view === "replays" || route.view === "replay" ? "page" : undefined}
        >
          Replays
        </a>
      </nav>

      {route.view === "queue" && (
        <>
          <section className="models" aria-label="Models in service">
            {/* The model card: lead with the handover score; the purchase score is a weaker early signal. */}
            <ModelBadge moment="handed_to_carrier" month={month} />
            <ModelBadge moment="ordered" month={month} />
            <p className="notice">
              The scores rank orders for review and nothing more. On the holdout, as probabilities
              they were no better than a constant, and acting on them by expected value lost money.
              So nothing here triggers an action.
            </p>
          </section>

          <QueuePage live={live} />
        </>
      )}
      {route.view === "cases" && <CasesPage group={route.group} connection={live.connection} />}
      {route.view === "case" && <CasePage key={route.id} id={route.id} />}
      {route.view === "model" && <ModelPage moment={route.moment} connection={live.connection} />}
      {route.view === "replays" && <ReplaysPage />}
      {route.view === "replay" && <ReplayPage key={route.id} id={route.id} />}

      <footer className="foot">
        <p>
          Orders from the Brazilian E-Commerce Public Dataset by Olist, CC BY-NC-SA 4.0. Scores are
          computed by the API as the replay reaches each purchase and handover, with the model that
          was in service at that moment.
        </p>
      </footer>
    </div>
  );
}
