import { useCallback, useEffect, useMemo, useState } from "react";
import { api, openStream } from "./api";
import { IncidentTable } from "./components/IncidentTable";
import { SeriesChart } from "./components/SeriesChart";
import { SourceList } from "./components/SourceList";
import { WindowTable } from "./components/WindowTable";
import { errorRate, formatMs, formatMsTick, formatPercent, windowWidth } from "./format";
import { MAX_WINDOWS, useStore } from "./store";

const RANGES = [60, 180, MAX_WINDOWS] as const;
// Matches the server default. The dashed line is a guide, the server decides.
const OPEN_THRESHOLD = 3;

const CONNECTION = {
  connecting: { text: "Connecting", className: "text-muted" },
  live: { text: "Live", className: "text-good" },
  retrying: { text: "Connection lost, retrying", className: "text-critical" },
} as const;

function useTelemetry() {
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const selected = useStore((s) => s.selected);
  const connection = useStore((s) => s.connection);

  const refresh = useCallback(async () => {
    const { setSources, mergeIncidents } = useStore.getState();
    try {
      const [sources, incidents] = await Promise.all([api.sources(), api.incidents()]);
      setSources(sources);
      mergeIncidents(incidents);
      setError(null);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "request failed");
    }
    setLoaded(true);
  }, []);

  useEffect(() => {
    const { apply, setConnection } = useStore.getState();
    void refresh();
    return openStream({
      onEvent: apply,
      onOpen: () => {
        setConnection("live");
        void refresh();
      },
      onLost: () => setConnection("retrying"),
    });
  }, [refresh]);

  useEffect(() => {
    if (!selected) return;
    let stale = false;
    api
      .windows(selected, MAX_WINDOWS)
      .then((windows) => {
        if (!stale) useStore.getState().mergeWindows(selected, windows);
      })
      .catch((cause: Error) => {
        if (!stale) setError(cause.message);
      });
    return () => {
      stale = true;
    };
    // Reload after a reconnect as well, to fill the gap.
  }, [selected, connection]);

  return { error, loaded, refresh };
}

export function App() {
  const { error, loaded, refresh } = useTelemetry();
  const sources = useStore((s) => s.sources);
  const allWindows = useStore((s) => (s.selected ? s.windows[s.selected] : undefined));
  const incidentMap = useStore((s) => s.incidents);
  const selected = useStore((s) => s.selected);
  const connection = useStore((s) => s.connection);
  const select = useStore((s) => s.select);
  const [range, setRange] = useState<number>(180);
  const [asTable, setAsTable] = useState(false);

  const windows = useMemo(() => (allWindows ?? []).slice(-range), [allWindows, range]);
  const incidents = useMemo(
    () => Object.values(incidentMap).sort((a, b) => b.started - a.started || b.id - a.id),
    [incidentMap],
  );
  const here = useMemo(() => incidents.filter((i) => i.source === selected), [incidents, selected]);
  const latest = Object.values(sources).reduce((max, s) => Math.max(max, s.latest.start), 0);
  const now = latest + windowWidth(windows);

  const acknowledge = async (id: number) => {
    const user = window.prompt("Your name")?.trim();
    if (!user) return;
    useStore.getState().mergeIncidents([await api.acknowledge(id, user)]);
  };

  return (
    <div className="mx-auto max-w-7xl p-4">
      <header className="mb-4 flex flex-wrap items-baseline justify-between gap-2">
        <h1 className="m-0 text-lg font-semibold">Service telemetry</h1>
        <p role="status" className={`m-0 text-sm ${CONNECTION[connection].className}`}>
          {CONNECTION[connection].text}
        </p>
      </header>
      {error && (
        <div role="alert" className="mb-4 flex items-center gap-3 rounded border border-critical bg-surface px-3 py-2 text-sm">
          <span>Could not load data: {error}</span>
          <button type="button" className="cursor-pointer text-accent underline" onClick={() => void refresh()}>
            Try again
          </button>
        </div>
      )}
      {/* Held back until the first response, or the page jumps when sources come in. */}
      {!loaded && <p className="text-sm text-muted">Loading</p>}
      <div className={`${loaded ? "grid" : "hidden"} gap-4 lg:grid-cols-[17rem_minmax(0,1fr)]`}>
        <nav aria-label="Sources" className="self-start rounded border border-line bg-surface">
          <SourceList sources={Object.values(sources)} selected={selected} onSelect={select} />
        </nav>
        <main className="min-w-0">
          {selected && (
            <section aria-label={`Metrics for ${selected}`}>
              <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
                <h2 className="m-0 text-base font-medium">{selected}</h2>
                <div className="flex flex-wrap items-center gap-4 text-sm">
                  <label className="flex items-center gap-2">
                    Show last
                    <select
                      value={range}
                      onChange={(e) => setRange(Number(e.target.value))}
                      className="rounded border border-line bg-surface px-2 py-1"
                    >
                      {RANGES.map((r) => (
                        <option key={r} value={r}>
                          {r} windows
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="flex items-center gap-2">
                    <input type="checkbox" checked={asTable} onChange={(e) => setAsTable(e.target.checked)} />
                    Table view
                  </label>
                </div>
              </div>
              {asTable ? (
                <WindowTable windows={windows} />
              ) : (
                <div className="grid gap-3 xl:grid-cols-2">
                  <SeriesChart
                    title="Latency"
                    windows={windows}
                    incidents={here}
                    format={formatMs}
                    formatTick={formatMsTick}
                    series={[
                      { label: "p50", color: "var(--series-1)", value: (w) => w.p50 },
                      { label: "p95", color: "var(--series-2)", value: (w) => w.p95 },
                      { label: "p99", color: "var(--series-3)", value: (w) => w.p99 },
                    ]}
                  />
                  <SeriesChart
                    title="Anomaly score"
                    windows={windows}
                    incidents={here}
                    format={(v) => v.toFixed(1)}
                    threshold={{ value: OPEN_THRESHOLD, label: "opens an incident" }}
                    series={[{ label: "score", color: "var(--series-1)", value: (w) => w.score }]}
                  />
                  <SeriesChart
                    title="Requests per window"
                    windows={windows}
                    incidents={here}
                    format={(v) => String(Math.round(v))}
                    series={[{ label: "requests", color: "var(--series-1)", value: (w) => w.count }]}
                  />
                  <SeriesChart
                    title="Error rate"
                    windows={windows}
                    incidents={here}
                    format={(v) => formatPercent(v)}
                    series={[{ label: "error rate", color: "var(--series-1)", value: errorRate }]}
                  />
                </div>
              )}
            </section>
          )}
          <section aria-labelledby="incidents" className="mt-4 rounded border border-line bg-surface">
            <h2 id="incidents" className="m-0 px-3 pt-3 text-base font-medium">
              Incidents
            </h2>
            <IncidentTable incidents={incidents} now={now} onSelect={select} onAcknowledge={acknowledge} />
          </section>
        </main>
      </div>
    </div>
  );
}
