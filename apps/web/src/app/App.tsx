import { useClock, useLive } from "../api/hooks";
import { ModelBadge } from "../features/models";
import { QueuePage } from "../features/queue";
import { datasetTime, windowRange } from "../lib/format";
import type { Connection } from "../lib/live";

const CONNECTION: Record<Connection, string> = {
  connecting: "Connecting",
  live: "Live",
  reconnecting: "Reconnecting",
  offline: "Offline, retrying",
};

export function App() {
  const live = useLive();
  const clock = useClock(live.connection);
  const now = live.datasetTime ?? clock.data?.dataset_time ?? null;
  const month = now ? now.slice(0, 7) : null;

  return (
    <div className="app">
      <a className="skip" href="#queue-title">
        Skip to the queue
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
        <p className={`connection is-${live.connection}`}>
          <span className="connection-dot" aria-hidden="true" />
          {CONNECTION[live.connection]}
        </p>
      </header>

      <section className="models" aria-label="Models in service">
        {/* The model card: lead with the handover score; the purchase score is a weaker early signal. */}
        <ModelBadge moment="handed_to_carrier" month={month} />
        <ModelBadge moment="ordered" month={month} />
        <p className="notice">
          The scores rank orders for review and nothing more. On the holdout, as probabilities they
          were no better than a constant, and acting on them by expected value lost money. So
          nothing here triggers an action.
        </p>
      </section>

      <QueuePage live={live} />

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
