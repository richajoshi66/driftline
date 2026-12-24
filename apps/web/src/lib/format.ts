// Dataset times are Brazil local wall-clock times with no offset. They are read
// as plain numbers, never through the browser's time zone.
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

interface Parts {
  year: number;
  month: number;
  day: number;
  hour: number;
  minute: number;
}

export function parts(iso: string): Parts {
  const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(iso);
  if (!m) throw new Error(`not a dataset time: ${iso}`);
  const n = (i: number) => Number(m[i] ?? 0);
  return { year: n(1), month: n(2), day: n(3), hour: n(4), minute: n(5) };
}

const pad = (n: number) => String(n).padStart(2, "0");
const monthName = (month: number) => MONTHS[month - 1] ?? "";

function weekday(p: Parts): string {
  return DAYS[new Date(Date.UTC(p.year, p.month - 1, p.day)).getUTCDay()] ?? "";
}

/** "Mon 21 May 2018, 09:36" */
export function datasetTime(iso: string): string {
  const p = parts(iso);
  return `${weekday(p)} ${p.day} ${monthName(p.month)} ${p.year}, ${pad(p.hour)}:${pad(p.minute)}`;
}

/** The day a promise covers: its end is the midnight after the promised day. */
export function promisedDay(endIso: string): string {
  const p = parts(endIso);
  const day = new Date(Date.UTC(p.year, p.month - 1, p.day) - 86_400_000);
  return `${day.getUTCDate()} ${monthName(day.getUTCMonth() + 1)}`;
}

function duration(hours: number): string {
  const whole = Math.floor(hours);
  if (whole < 48) return `${whole} h`;
  const days = Math.floor(whole / 24);
  const rest = whole % 24;
  return rest ? `${days} d ${rest} h` : `${days} d`;
}

/** Time left before the promised day ends, or how long ago it ended. */
export function warning(hours: number): string {
  if (hours <= 0) {
    const ago = -hours;
    return ago < 1 ? "ended just now" : `ended ${duration(ago)} ago`;
  }
  return hours < 1 ? "under 1 h left" : `${duration(hours)} left`;
}

/** "98%", "4.2%", "<0.1%" */
export function percent(p: number): string {
  const v = p * 100;
  if (v < 0.1) return "<0.1%";
  if (v < 10) return `${v.toFixed(1)}%`;
  return `${Math.round(v)}%`;
}

export function count(n: number, noun: string, plural = `${noun}s`): string {
  return `${n.toLocaleString("en")} ${n === 1 ? noun : plural}`;
}

/** "1 May – 26 Jun 2018" for the replay window (end exclusive). */
export function windowRange(start: string, end: string): string {
  const s = parts(start);
  const e = parts(end);
  return `${s.day} ${monthName(s.month)} – ${e.day} ${monthName(e.month)} ${e.year}`;
}
