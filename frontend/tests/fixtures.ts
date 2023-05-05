import type { Incident, MetricWindow, Source } from "../src/types";

export const metric = (start: number, extra: Partial<MetricWindow> = {}): MetricWindow => ({
  source: "api:shop",
  start,
  count: 100,
  errors: 1,
  p50: 10,
  p95: 25,
  p99: 40,
  score: null,
  driver: null,
  ...extra,
});

export const source = (name: string, extra: Partial<Source> = {}): Source => ({
  source: name,
  windows: 10,
  trained: true,
  open_incident: false,
  latest: metric(0, { source: name }),
  ...extra,
});

export const incident = (extra: Partial<Incident> = {}): Incident => ({
  id: 1,
  source: "api:shop",
  started: 0,
  ended: null,
  peak_score: 5.2,
  driver: "errors",
  acknowledged_by: null,
  acknowledged_at: null,
  ...extra,
});

export class FakeEventSource {
  static instances: FakeEventSource[] = [];
  readyState = 0;
  onopen: (() => void) | null = null;
  onerror: (() => void) | null = null;
  closed = false;
  private listeners = new Map<string, (event: { data: string }) => void>();

  constructor() {
    FakeEventSource.instances.push(this);
  }
  addEventListener(kind: string, listener: (event: { data: string }) => void) {
    this.listeners.set(kind, listener);
  }
  emit(kind: string, data: unknown) {
    this.listeners.get(kind)?.({ data: JSON.stringify(data) });
  }
  fail(readyState: number) {
    this.readyState = readyState;
    this.onerror?.();
  }
  close() {
    this.closed = true;
    this.readyState = 2;
  }
}
