// Small, pure helpers for the console's two charts: scales, ticks and paths.
// Kept out of the components so they can be tested without a DOM.

export interface Scale {
  (value: number): number;
  domain: readonly [number, number];
}

/** A linear map from a domain onto a pixel range; a flat domain maps to the range's start. */
export function linear(domain: readonly [number, number], range: readonly [number, number]): Scale {
  const [d0, d1] = domain;
  const [r0, r1] = range;
  const span = d1 - d0;
  const scale = (value: number) => (span === 0 ? r0 : r0 + ((value - d0) / span) * (r1 - r0));
  return Object.assign(scale, { domain });
}

/** Evenly spaced round ticks from 0 to at least ``max``: steps of 1, 2 or 5 times a power of ten. */
export function ticks(max: number, count = 4): number[] {
  if (max <= 0) return [0];
  const raw = max / count;
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw) ?? 10 * power;
  const out: number[] = [0];
  while ((out.at(-1) ?? 0) < max - 1e-12) out.push(Number((out.length * step).toPrecision(12)));
  return out;
}

/** An SVG path through the points in order. */
export function line(points: readonly (readonly [number, number])[]): string {
  return points
    .map(([x, y], i) => `${i === 0 ? "M" : "L"}${x.toFixed(1)} ${y.toFixed(1)}`)
    .join(" ");
}

/** Short week label, e.g. "4 Dec": the dataset's dates, in its own calendar. */
export function weekLabel(isoDay: string): string {
  const [, month, day] = isoDay.split("-").map(Number);
  const names = [
    "Jan",
    "Feb",
    "Mar",
    "Apr",
    "May",
    "Jun",
    "Jul",
    "Aug",
    "Sep",
    "Oct",
    "Nov",
    "Dec",
  ];
  return `${String(day)} ${names[(month ?? 1) - 1] ?? ""}`;
}

/** Nudge label positions apart so none sits closer than ``gap`` to the next,
 * keeping their order and moving each as little as possible from where it belongs. */
export function spread(positions: readonly number[], gap: number): number[] {
  const order = positions.map((p, i) => [p, i] as const).sort((a, b) => a[0] - b[0]);
  const placed = order.map(([p]) => p);
  for (let i = 1; i < placed.length; i++) {
    const previous = placed[i - 1] ?? 0;
    if ((placed[i] ?? 0) - previous < gap) placed[i] = previous + gap;
  }
  // Centre the block that moved on where it started, so no label drifts only one way.
  const shift =
    (order.reduce((sum, [p]) => sum + p, 0) - placed.reduce((s, p) => s + p, 0)) / placed.length;
  const out = new Array<number>(positions.length);
  order.forEach(([, index], i) => {
    out[index] = (placed[i] ?? 0) + shift;
  });
  return out;
}
