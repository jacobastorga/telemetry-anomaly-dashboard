import { useState } from "react";
import { driverLabel, formatDuration, formatTime } from "../format";
import type { Incident } from "../types";

interface Props {
  incidents: Incident[];
  now: number;
  onSelect: (source: string) => void;
  onAcknowledge: (id: number) => Promise<void>;
}

export function IncidentTable({ incidents, now, onSelect, onAcknowledge }: Props) {
  const [busy, setBusy] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  const acknowledge = async (id: number) => {
    setBusy(id);
    setError(null);
    try {
      await onAcknowledge(id);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "could not acknowledge");
    } finally {
      setBusy(null);
    }
  };

  if (incidents.length === 0) return <p className="p-3 text-sm text-muted">No incidents recorded.</p>;

  return (
    <>
      {error && (
        <p role="alert" className="px-3 pt-2 text-sm text-critical">
          Acknowledge failed: {error}
        </p>
      )}
      <div className="overflow-x-auto" tabIndex={0} role="region" aria-label="Incidents">
        <table className="w-full border-collapse text-left text-sm">
          <thead className="text-xs text-muted">
            <tr>
              {["Source", "Started", "Duration", "Cause", "Peak score", "Acknowledged"].map((h) => (
                <th key={h} scope="col" className="whitespace-nowrap px-3 py-2 font-medium">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="tabular-nums">
            {incidents.map((i) => (
              <tr key={i.id} className="border-t border-line">
                <td className="px-3 py-2">
                  <button type="button" className="cursor-pointer text-accent underline" onClick={() => onSelect(i.source)}>
                    {i.source}
                  </button>
                </td>
                <td className="whitespace-nowrap px-3 py-2">{formatTime(i.started, true)}</td>
                <td className="whitespace-nowrap px-3 py-2">
                  {i.ended === null ? (
                    <span className="font-medium text-critical">Open, {formatDuration(now - i.started)}</span>
                  ) : (
                    formatDuration(i.ended - i.started)
                  )}
                </td>
                <td className="whitespace-nowrap px-3 py-2">{driverLabel(i.driver)}</td>
                <td className="px-3 py-2">{i.peak_score.toFixed(1)}</td>
                <td className="whitespace-nowrap px-3 py-2">
                  {i.acknowledged_by ?? (
                    <button
                      type="button"
                      disabled={busy === i.id}
                      onClick={() => void acknowledge(i.id)}
                      aria-label={`Acknowledge incident on ${i.source} from ${formatTime(i.started, true)}`}
                      className="cursor-pointer rounded border border-line px-2 py-0.5 hover:bg-raised disabled:opacity-60"
                    >
                      {busy === i.id ? "Saving" : "Acknowledge"}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
