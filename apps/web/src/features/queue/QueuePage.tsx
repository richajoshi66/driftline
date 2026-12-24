import { useId, useState } from "react";
import { useQueue } from "../../api/hooks";
import { Failure, Loading } from "../../components/States";
import { count, percent } from "../../lib/format";
import type { Live } from "../../lib/live";
import { QueueRow } from "./QueueRow";

const THRESHOLDS = [null, 0.1, 0.2, 0.3, 0.5] as const;

export function QueuePage({ live }: { live: Live }) {
  const [minRisk, setMinRisk] = useState<number | null>(null);
  const queue = useQueue(minRisk, live.connection);
  const filterId = useId();
  const pages = queue.data?.pages ?? [];
  const items = pages.flatMap((p) => p.items);
  const total = pages[0]?.total;

  return (
    <main className="queue-page" id="main" tabIndex={-1} aria-labelledby="queue-title">
      <div className="queue-head">
        <div>
          <h1 id="queue-title">Review queue</h1>
          <p className="lede">
            Open shipments, most likely to be late first. Those handed to the carrier after their
            promised day are late by rule and come before any score.
          </p>
        </div>
        <div className="queue-tools">
          <label htmlFor={filterId}>Minimum risk</label>
          <select
            id={filterId}
            value={minRisk ?? ""}
            onChange={(e) => {
              setMinRisk(e.target.value === "" ? null : Number(e.target.value));
            }}
          >
            {THRESHOLDS.map((t) => (
              <option key={t ?? "any"} value={t ?? ""}>
                {t === null ? "Any" : `${percent(t)} or more`}
              </option>
            ))}
          </select>
        </div>
      </div>

      {total !== undefined && (
        <p className="queue-count" aria-live="polite">
          {count(total, "open shipment")}
          {minRisk !== null && ` at ${percent(minRisk)} risk or more, or late by rule`}
        </p>
      )}

      {queue.isPending ? (
        <Loading label="Loading the queue" />
      ) : queue.isError && !items.length ? (
        <Failure error={queue.error} retry={() => void queue.refetch()} />
      ) : !items.length ? (
        <p className="empty">
          No open shipments{minRisk !== null ? " at this risk" : ""} yet. The replay adds orders as
          its clock runs.
        </p>
      ) : (
        <>
          <div className="queue-columns" aria-hidden="true">
            <span>Risk</span>
            <span>Order</span>
            <span>Promise</span>
            <span>Route</span>
            <span>Why</span>
          </div>
          <ol className="queue" aria-label="Shipments, highest risk first">
            {items.map((item) => (
              <QueueRow key={item.order_id} item={item} updated={item.order_id in live.recent} />
            ))}
          </ol>
          {queue.hasNextPage && (
            <button
              type="button"
              className="button more"
              disabled={queue.isFetchingNextPage}
              onClick={() => void queue.fetchNextPage()}
            >
              {queue.isFetchingNextPage ? "Loading…" : "Show 50 more"}
            </button>
          )}
        </>
      )}
    </main>
  );
}
