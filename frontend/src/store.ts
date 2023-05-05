import { create } from "zustand";
import type { Connection, Incident, MetricWindow, Source, StreamEvent } from "./types";

export const MAX_WINDOWS = 720;

interface State {
  sources: Record<string, Source>;
  windows: Record<string, MetricWindow[]>;
  incidents: Record<number, Incident>;
  selected: string | null;
  connection: Connection;
  setSources: (sources: Source[]) => void;
  mergeWindows: (source: string, incoming: MetricWindow[]) => void;
  mergeIncidents: (incoming: Incident[]) => void;
  apply: (event: StreamEvent) => void;
  select: (source: string) => void;
  setConnection: (connection: Connection) => void;
}

/**
 * Merge two runs of windows by start time. The history request and the live
 * stream race each other, so either may hold windows the other lacks. When both
 * have a window, the scored version wins.
 */
export function mergeByStart(current: MetricWindow[], incoming: MetricWindow[]): MetricWindow[] {
  const tail = current.at(-1);
  if (incoming.length === 1 && incoming[0] && (!tail || incoming[0].start > tail.start)) {
    return [...current, incoming[0]].slice(-MAX_WINDOWS);
  }
  const byStart = new Map(current.map((w) => [w.start, w]));
  for (const w of incoming) {
    const known = byStart.get(w.start);
    if (!known || w.score !== null || known.score === null) byStart.set(w.start, w);
  }
  return [...byStart.values()].sort((a, b) => a.start - b.start).slice(-MAX_WINDOWS);
}

export const useStore = create<State>()((set) => ({
  sources: {},
  windows: {},
  incidents: {},
  selected: null,
  connection: "connecting",

  setSources: (list) =>
    set((state) => ({
      sources: Object.fromEntries(list.map((s) => [s.source, s])),
      selected:
        state.selected && list.some((s) => s.source === state.selected)
          ? state.selected
          : (list.find((s) => s.open_incident)?.source ?? list[0]?.source ?? null),
    })),

  mergeWindows: (source, incoming) =>
    set((state) => ({
      windows: { ...state.windows, [source]: mergeByStart(state.windows[source] ?? [], incoming) },
    })),

  mergeIncidents: (incoming) =>
    set((state) => ({
      incidents: { ...state.incidents, ...Object.fromEntries(incoming.map((i) => [i.id, i])) },
    })),

  apply: (event) =>
    set((state) => {
      if (event.kind === "incident") {
        const incident = event.data;
        const source = state.sources[incident.source];
        return {
          incidents: { ...state.incidents, [incident.id]: incident },
          sources: source
            ? { ...state.sources, [incident.source]: { ...source, open_incident: incident.ended === null } }
            : state.sources,
        };
      }
      const w = event.data;
      const known = state.sources[w.source];
      const newer = !known || w.start > known.latest.start;
      return {
        sources: {
          ...state.sources,
          [w.source]: {
            source: w.source,
            windows: (known?.windows ?? 0) + (newer ? 1 : 0),
            trained: known?.trained || w.score !== null,
            open_incident: known?.open_incident ?? false,
            latest: newer ? w : known.latest,
          },
        },
        windows: {
          ...state.windows,
          [w.source]: mergeByStart(state.windows[w.source] ?? [], [w]),
        },
        selected: state.selected ?? w.source,
      };
    }),

  select: (selected) => set({ selected }),
  setConnection: (connection) => set({ connection }),
}));
