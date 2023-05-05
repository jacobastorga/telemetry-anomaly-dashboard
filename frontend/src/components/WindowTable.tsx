import { driverLabel, errorRate, formatMs, formatPercent, formatTime } from "../format";
import type { MetricWindow } from "../types";

/** The chart data as a table, for screen readers and for copying numbers. */
export function WindowTable({ windows }: { windows: MetricWindow[] }) {
  return (
    <div className="max-h-96 overflow-auto rounded border border-line bg-surface" tabIndex={0} role="region" aria-label="Window values">
      <table className="w-full border-collapse text-left text-sm tabular-nums">
        <thead className="sticky top-0 bg-surface text-xs text-muted">
          <tr>
            {["Window", "Requests", "Error rate", "p50", "p95", "p99", "Score", "Main signal"].map((h) => (
              <th key={h} scope="col" className="whitespace-nowrap px-3 py-2 font-medium">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {[...windows].reverse().map((w) => (
            <tr key={w.start} className="border-t border-line">
              <th scope="row" className="whitespace-nowrap px-3 py-1 font-normal">
                {formatTime(w.start, true)}
              </th>
              <td className="px-3 py-1">{w.count}</td>
              <td className="px-3 py-1">{formatPercent(errorRate(w))}</td>
              <td className="px-3 py-1">{formatMs(w.p50)}</td>
              <td className="px-3 py-1">{formatMs(w.p95)}</td>
              <td className="px-3 py-1">{formatMs(w.p99)}</td>
              <td className="px-3 py-1">{w.score?.toFixed(2) ?? "n/a"}</td>
              <td className="whitespace-nowrap px-3 py-1">{driverLabel(w.driver)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
