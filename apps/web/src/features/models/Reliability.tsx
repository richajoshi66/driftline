import { useState } from "react";
import type { CalibrationBin } from "../../api/schemas";
import { linear, line, spread, ticks } from "../../lib/charts";
import { count, percent } from "../../lib/format";

export interface Series {
  key: "chosen" | "best_gbm";
  label: string;
  /** The direct label at the series' end. */
  short: string;
  bins: CalibrationBin[];
}

const SIZE = 260;
const PAD = { left: 48, right: 70, top: 12, bottom: 40 };

/** Predicted against observed late rate in equal-count bins; on the diagonal is calibrated. */
export function Reliability({ series, caption }: { series: Series[]; caption: string }) {
  const [hover, setHover] = useState<{ s: Series; b: CalibrationBin; x: number; y: number }>();
  const max = Math.max(...series.flatMap((s) => s.bins.flatMap((b) => [b.predicted, b.observed])));
  const axis = ticks(max);
  const top = axis.at(-1) ?? 1;
  const x = linear([0, top], [PAD.left, PAD.left + SIZE]);
  const y = linear([0, top], [PAD.top + SIZE, PAD.top]);
  const width = PAD.left + SIZE + PAD.right;
  const height = PAD.top + SIZE + PAD.bottom;
  // Direct labels sit in the right margin at each series' last point, nudged apart.
  const labelY = spread(
    series.map((s) => y(s.bins.at(-1)?.observed ?? 0)),
    14,
  );

  return (
    <figure className="chart">
      <ul className="legend" aria-label="Series">
        {series.map((s) => (
          <li key={s.key}>
            <svg className={`legend-mark s-${s.key}`} viewBox="0 0 12 12" aria-hidden="true">
              {s.key === "chosen" ? (
                <circle cx="6" cy="6" r="4" />
              ) : (
                <rect x="2" y="2" width="8" height="8" />
              )}
            </svg>
            {s.label}
          </li>
        ))}
        <li>
          <svg className="legend-mark is-reference" viewBox="0 0 16 12" aria-hidden="true">
            <line x1="1" y1="11" x2="15" y2="1" />
          </svg>
          Calibrated (predicted = observed)
        </li>
      </ul>
      <div className="chart-frame is-square">
        <svg
          viewBox={`0 0 ${String(width)} ${String(height)}`}
          role="img"
          aria-label={`${caption}. The table below lists every bin.`}
          onMouseLeave={() => {
            setHover(undefined);
          }}
        >
          {axis.map((t) => (
            <g key={t}>
              <line className="grid" x1={x(0)} x2={x(top)} y1={y(t)} y2={y(t)} />
              <text className="tick" x={x(0) - 6} y={y(t) + 4} textAnchor="end">
                {percent(t).replace("<0.1%", "0%")}
              </text>
              <text className="tick" x={x(t)} y={y(0) + 16} textAnchor="middle">
                {percent(t).replace("<0.1%", "0%")}
              </text>
            </g>
          ))}
          <text className="axis-title" x={x(top / 2)} y={height - 4} textAnchor="middle">
            Predicted late rate
          </text>
          <text
            className="axis-title"
            transform={`translate(12 ${String(y(top / 2))}) rotate(-90)`}
            textAnchor="middle"
          >
            Observed late rate
          </text>
          <line className="reference" x1={x(0)} y1={y(0)} x2={x(top)} y2={y(top)} />
          {series.map((s, si) => {
            const points = s.bins.map((b) => [x(b.predicted), y(b.observed)] as const);
            const last = points.at(-1);
            return (
              <g key={s.key} className={`s-${s.key}`}>
                <path className="series-line" d={line(points)} />
                {points.map(([px, py], i) =>
                  s.key === "chosen" ? (
                    <circle key={i} className="mark" cx={px} cy={py} r="4.5" />
                  ) : (
                    <rect key={i} className="mark" x={px - 4} y={py - 4} width="8" height="8" />
                  ),
                )}
                {points.map(([px, py], i) => (
                  <circle
                    key={`hit-${String(i)}`}
                    className="hit"
                    cx={px}
                    cy={py}
                    r="10"
                    onMouseEnter={() => {
                      const b = s.bins[i];
                      if (b) setHover({ s, b, x: px, y: py });
                    }}
                  />
                ))}
                {last && (
                  <text
                    className="direct-label"
                    x={PAD.left + SIZE + 8}
                    y={(labelY[si] ?? last[1]) + 4}
                  >
                    {s.short}
                  </text>
                )}
              </g>
            );
          })}
        </svg>
        {hover && (
          <div
            className="tooltip"
            style={{
              left: `${String((hover.x / width) * 100)}%`,
              top: `${String((hover.y / height) * 100)}%`,
            }}
            aria-hidden="true"
          >
            <strong>{hover.s.label}</strong>
            <span>Predicted {percent(hover.b.predicted)}</span>
            <span>Observed {percent(hover.b.observed)}</span>
            <span>{count(hover.b.orders, "order")}</span>
          </div>
        )}
      </div>
      <figcaption>{caption}</figcaption>
      <details className="table-view">
        <summary>Show the bins as a table</summary>
        <table>
          <thead>
            <tr>
              <th scope="col">Bin</th>
              {series.map((s) => (
                <th key={s.key} scope="col" colSpan={2}>
                  {s.label}: predicted, observed
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(series[0]?.bins ?? []).map((_, i) => (
              <tr key={i}>
                <th scope="row">{i + 1}</th>
                {series.map((s) => (
                  <BinCells key={s.key} bin={s.bins[i]} />
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </details>
    </figure>
  );
}

function BinCells({ bin }: { bin: CalibrationBin | undefined }) {
  return (
    <>
      <td>{bin ? percent(bin.predicted) : "–"}</td>
      <td>{bin ? percent(bin.observed) : "–"}</td>
    </>
  );
}
