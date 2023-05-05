export type Driver = "p50" | "p95" | "tail" | "errors" | "traffic";

export interface MetricWindow {
  source: string;
  start: number;
  count: number;
  errors: number;
  p50: number | null;
  p95: number | null;
  p99: number | null;
  score: number | null;
  driver: Driver | null;
}

export interface Source {
  source: string;
  windows: number;
  trained: boolean;
  open_incident: boolean;
  latest: MetricWindow;
}

export interface Incident {
  id: number;
  source: string;
  started: number;
  ended: number | null;
  peak_score: number;
  driver: Driver;
  acknowledged_by: string | null;
  acknowledged_at: number | null;
}

export type StreamEvent =
  | { kind: "window"; data: MetricWindow }
  | { kind: "incident"; data: Incident };

export type Connection = "connecting" | "live" | "retrying";
