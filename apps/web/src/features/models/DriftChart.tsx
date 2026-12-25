import { useState } from "react";
import type { DriftWeek } from "../../api/schemas";
import { linear, line, spread, ticks, weekLabel } from "../../lib/charts";
import { count, percent } from "../../lib/format";

const PLOT = { width: 560, height: 220 };
const PAD = { left: 44, right: 92, top: 12, bottom: 56 };

/** Week by week on the development months: what the frozen model predicted, what happened,
 * and the weeks the pre-set rule alarmed. */
export function DriftChart({ weeks, caption }: { weeks: DriftWeek[]; caption: string }) {
  const [hover, setHover] = useState<number>();
  const max = Math.max(...weeks.flatMap((w) => [w.late_rate, w.frozen_mean_p]));
  const axis = ticks(max);
  const top = axis.at(-1) ?? 1;
  const x = linear([0, Math.max(1, weeks.length - 1)], [PAD.left, PAD.left + PLOT.width]);
  const y = linear([0, top], [PAD.top + PLOT.height, PAD.top]);
  const width = PAD.left + PLOT.width + PAD.right;
  const height = PAD.top + PLOT.height + PAD.bottom;
  const predicted = weeks.map((w, i) => [x(i), y(w.frozen_mean_p)] as const);
  const observed = weeks.map((w, i) => [x(i), y(w.late_rate)] as const);
  const alarmRow = PAD.top + PLOT.height + 34;
  const shown = hover === undefined ? undefined : weeks[hover];
  const [predictedLabel, observedLabel] = spread(
    [predicted.at(-1)?.[1] ?? 0, observed.at(-1)?.[1] ?? 0],
    14,
  );
  const band = (PLOT.width / Math.max(1, weeks.length - 1)) * 0.9;

  return (
    <figure className="chart">
      <ul className="legend" aria-label="Series">
        <li>
          <svg className="legend-mark s-chosen" viewBox="0 0 12 12" aria-hidden="true">
            <circle cx="6" cy="6" r="4" />
          </svg>
          Predicted by the frozen model (mean)
        </li>
        <li>
          <svg className="legend-mark is-observed" viewBox="0 0 16 12" aria-hidden="true">
            <line x1="1" y1="6" x2="15" y2="6" />
          </svg>
          Observed late rate
        </li>
        <li>
          <svg className="legend-mark is-alarm" viewBox="0 0 12 12" aria-hidden="true">
            <path d="M6 1 L11 11 L1 11 Z" />
          </svg>
          Rule alarmed that week
        </li>
      </ul>
      <div className="chart-frame">
        <svg
          viewBox={`0 0 ${String(width)} ${String(height)}`}
          role="img"
          aria-label={`${caption}. The table below lists every week.`}
          onMouseLeave={() => {
            setHover(undefined);
          }}
        >
          {axis.map((t) => (
            <g key={t}>
              <line className="grid" x1={x(0)} x2={PAD.left + PLOT.width} y1={y(t)} y2={y(t)} />
              <text className="tick" x={x(0) - 6} y={y(t) + 4} textAnchor="end">
                {percent(t).replace("<0.1%", "0%")}
              </text>
            </g>
          ))}
          {weeks.map((w, i) =>
            i % 4 === 0 ? (
              <text key={w.week} className="tick" x={x(i)} y={y(0) + 16} textAnchor="middle">
                {weekLabel(w.week)}
              </text>
            ) : null,
          )}
          {hover !== undefined && (
            <line className="crosshair" x1={x(hover)} x2={x(hover)} y1={y(top)} y2={y(0)} />
          )}
          <path className="series-line is-observed" d={line(observed)} />
          <g className="s-chosen">
            <path className="series-line" d={line(predicted)} />
            {predicted.map(([px, py], i) => (
              <circle key={i} className="mark" cx={px} cy={py} r="4" />
            ))}
          </g>
          {weeks.map((w, i) =>
            w.alarm.length > 0 ? (
              <path
                key={w.week}
                className="alarm-mark"
                d={`M${String(x(i))} ${String(alarmRow - 5)} l5 9 h-10 Z`}
              />
            ) : null,
          )}
          <text
            className="direct-label"
            x={PAD.left + PLOT.width + 10}
            y={(predictedLabel ?? 0) + 4}
          >
            Predicted
          </text>
          <text
            className="direct-label"
            x={PAD.left + PLOT.width + 10}
            y={(observedLabel ?? 0) + 4}
          >
            Observed
          </text>
          <text className="tick" x={PAD.left + PLOT.width + 10} y={alarmRow + 4}>
            Alarms
          </text>
          {weeks.map((w, i) => (
            <rect
              key={`hit-${w.week}`}
              className="hit"
              x={x(i) - band / 2}
              y={PAD.top}
              width={band}
              height={PLOT.height + 44}
              onMouseEnter={() => {
                setHover(i);
              }}
            />
          ))}
        </svg>
        {shown && hover !== undefined && (
          <div
            className="tooltip is-inside"
            style={{
              left: `${String((x(hover) / width) * 100)}%`,
              top: `${String((PAD.top / height) * 100)}%`,
            }}
            aria-hidden="true"
          >
            <strong>Week of {weekLabel(shown.week)}</strong>
            <span>Predicted {percent(shown.frozen_mean_p)}</span>
            <span>Observed {percent(shown.late_rate)}</span>
            <span>{count(shown.orders, "order")}</span>
            <span>{shown.alarm.length ? shown.alarm.join("; ") : "No alarm"}</span>
          </div>
        )}
      </div>
      <figcaption>{caption}</figcaption>
      <details className="table-view">
        <summary>Show the weeks as a table</summary>
        <table>
          <thead>
            <tr>
              <th scope="col">Week of</th>
              <th scope="col">Orders</th>
              <th scope="col">Predicted</th>
              <th scope="col">Observed</th>
              <th scope="col">Score PSI</th>
              <th scope="col">Alarm</th>
            </tr>
          </thead>
          <tbody>
            {weeks.map((w) => (
              <tr key={w.week}>
                <th scope="row">{w.week}</th>
                <td>{w.orders.toLocaleString("en")}</td>
                <td>{percent(w.frozen_mean_p)}</td>
                <td>{percent(w.late_rate)}</td>
                <td>{w.psi.toFixed(2)}</td>
                <td>{w.alarm.length ? w.alarm.join("; ") : "None"}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}
