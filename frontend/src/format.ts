import type { Driver, MetricWindow } from "./types";

export function formatMs(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return "n/a";
  if (value >= 10_000) return `${(value / 1000).toFixed(1)} s`;
  if (value >= 100) return `${Math.round(value)} ms`;
  return `${value.toFixed(value >= 10 ? 1 : 2)} ms`;
}

/** Shorter form for axis ticks, which wrap when they get long. */
export function formatMsTick(value: number): string {
  if (value === 0) return "0";
  return value >= 1000 ? `${Number((value / 1000).toFixed(1))}s` : `${Number(value.toPrecision(3))}ms`;
}

export function errorRate(w: Pick<MetricWindow, "count" | "errors">): number | null {
  return w.count === 0 ? null : w.errors / w.count;
}

export function formatPercent(value: number | null): string {
  if (value === null) return "n/a";
  return `${(value * 100).toFixed(value !== 0 && value < 0.1 ? 2 : 1)}%`;
}

export function formatTime(ms: number, withDate = false): string {
  return new Date(ms).toLocaleString(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    ...(withDate ? { month: "short", day: "numeric" } : {}),
  });
}

export function formatDuration(ms: number): string {
  const minutes = Math.round(ms / 60_000);
  if (minutes < 1) return `${Math.round(ms / 1000)} s`;
  if (minutes < 60) return `${minutes} min`;
  const rest = minutes % 60;
  return rest === 0 ? `${Math.floor(minutes / 60)} h` : `${Math.floor(minutes / 60)} h ${rest} min`;
}

const DRIVERS: Record<Driver, string> = {
  p50: "Median latency",
  p95: "p95 latency",
  tail: "Tail latency",
  errors: "Error rate",
  traffic: "Traffic volume",
};

export const driverLabel = (driver: Driver | null): string => (driver ? DRIVERS[driver] : "n/a");

/** Most common spacing between windows. Gaps in the data do not skew it. */
export function windowWidth(windows: readonly { start: number }[]): number {
  const counts = new Map<number, number>();
  for (let i = 1; i < windows.length; i++) {
    const gap = windows[i]!.start - windows[i - 1]!.start;
    counts.set(gap, (counts.get(gap) ?? 0) + 1);
  }
  let best = 60_000;
  let votes = 0;
  for (const [gap, n] of counts) {
    if (n > votes) [best, votes] = [gap, n];
  }
  return best;
}
