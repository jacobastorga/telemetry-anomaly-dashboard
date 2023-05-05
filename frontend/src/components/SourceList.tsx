import { errorRate, formatMs, formatPercent } from "../format";
import type { Source } from "../types";

interface Props {
  sources: Source[];
  selected: string | null;
  onSelect: (source: string) => void;
}

function status(source: Source): { text: string; className: string } {
  if (source.open_incident) return { text: "Incident open", className: "text-critical font-medium" };
  if (!source.trained) return { text: "Not trained", className: "text-muted" };
  return { text: "Normal", className: "text-good" };
}

export function SourceList({ sources, selected, onSelect }: Props) {
  if (sources.length === 0) {
    return (
      <p className="p-3 text-sm text-muted">
        No sources yet. Send data to <code>/api/ingest/requests</code> to get started.
      </p>
    );
  }
  // Open incidents first, then by name, so the list does not jump around.
  const ordered = [...sources].sort(
    (a, b) => Number(b.open_incident) - Number(a.open_incident) || a.source.localeCompare(b.source),
  );
  return (
    <ul className="m-0 list-none p-0">
      {ordered.map((s) => {
        const state = status(s);
        return (
          <li key={s.source}>
            <button
              type="button"
              aria-current={s.source === selected}
              onClick={() => onSelect(s.source)}
              className={`w-full cursor-pointer border-b border-line px-3 py-2.5 text-left hover:bg-raised ${
                s.source === selected ? "bg-raised" : ""
              }`}
            >
              <span className="flex items-baseline justify-between gap-2">
                <span className="truncate text-sm font-medium">{s.source}</span>
                <span className={`shrink-0 text-xs ${state.className}`}>{state.text}</span>
              </span>
              <span className="mt-1 flex gap-3 text-xs tabular-nums text-muted">
                <span>p95 {formatMs(s.latest.p95)}</span>
                <span>errors {formatPercent(errorRate(s.latest))}</span>
              </span>
            </button>
          </li>
        );
      })}
    </ul>
  );
}
