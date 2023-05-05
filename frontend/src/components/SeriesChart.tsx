import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { formatTime } from "../format";
import type { Incident, MetricWindow } from "../types";

export interface Series {
  label: string;
  color: string;
  value: (w: MetricWindow) => number | null;
}

interface Props {
  title: string;
  windows: MetricWindow[];
  series: Series[];
  format: (value: number) => string;
  formatTick?: (value: number) => string;
  incidents?: Incident[];
  threshold?: { value: number; label: string };
}

export function SeriesChart({ title, windows, series, format, formatTick = format, incidents = [], threshold }: Props) {
  const data = windows.map((w) => ({ start: w.start, ...Object.fromEntries(series.map((s) => [s.label, s.value(w)])) }));
  const first = windows[0]?.start ?? 0;
  const last = windows.at(-1)?.start ?? 0;
  const visible = incidents.filter((i) => i.started <= last && (i.ended ?? last) >= first);

  return (
    <figure className="m-0 rounded border border-line bg-surface p-3">
      <figcaption className="mb-2 flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
        <span className="text-sm font-medium">{title}</span>
        {series.length > 1 && (
          <ul className="m-0 flex list-none gap-3 p-0 text-xs text-muted">
            {series.map((s) => (
              <li key={s.label} className="flex items-center gap-1.5">
                <span aria-hidden="true" className="inline-block h-0.5 w-4" style={{ background: s.color }} />
                {s.label}
              </li>
            ))}
          </ul>
        )}
      </figcaption>
      <div className="h-44">
        <ResponsiveContainer width="100%" height="100%">
          <LineChart data={data} margin={{ top: 4, right: 8, bottom: 0, left: 0 }}>
            <CartesianGrid stroke="var(--line)" vertical={false} />
            <XAxis
              dataKey="start"
              type="number"
              domain={["dataMin", "dataMax"]}
              tickFormatter={(value: number) => formatTime(value)}
              tick={{ fill: "var(--muted)", fontSize: 11 }}
              stroke="var(--line)"
              minTickGap={48}
            />
            <YAxis
              width={58}
              tickFormatter={formatTick}
              tick={{ fill: "var(--muted)", fontSize: 11 }}
              stroke="var(--line)"
              tickCount={4}
              domain={[0, (max: number) => Math.max(max, (threshold?.value ?? 0) * 1.2)]}
            />
            {visible.map((i) => (
              <ReferenceArea
                key={i.id}
                x1={Math.max(first, i.started)}
                x2={Math.min(last, i.ended ?? last)}
                fill="var(--critical)"
                fillOpacity={0.14}
              />
            ))}
            {threshold && (
              <ReferenceLine
                y={threshold.value}
                stroke="var(--muted)"
                strokeDasharray="4 3"
                label={{ value: threshold.label, position: "insideTopLeft", fill: "var(--muted)", fontSize: 11 }}
              />
            )}
            <Tooltip
              isAnimationActive={false}
              contentStyle={{ background: "var(--surface)", border: "1px solid var(--line)", fontSize: 12 }}
              itemStyle={{ color: "var(--ink)" }}
              labelFormatter={(value) => formatTime(Number(value), true)}
              formatter={(value) => format(Number(value))}
            />
            {series.map((s) => (
              <Line
                key={s.label}
                dataKey={s.label}
                stroke={s.color}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
                connectNulls={false}
              />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </figure>
  );
}
