import type { Incident, MetricWindow, Source, StreamEvent } from "./types";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, init);
  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    const detail =
      body && typeof body === "object" && "detail" in body && typeof body.detail === "string"
        ? body.detail
        : `request failed with status ${response.status}`;
    throw new ApiError(response.status, detail);
  }
  return (await response.json()) as T;
}

const post = (body?: unknown): RequestInit => ({
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export const api = {
  sources: () => request<Source[]>("/api/sources"),
  windows: (source: string, limit: number) =>
    request<MetricWindow[]>(`/api/windows?source=${encodeURIComponent(source)}&limit=${limit}`),
  incidents: () => request<Incident[]>("/api/incidents?limit=100"),
  acknowledge: (id: number, user: string) =>
    request<Incident>(`/api/incidents/${id}/ack`, post({ user })),
};

interface StreamHandlers {
  onEvent: (event: StreamEvent) => void;
  /** Called on every successful connect. Events sent while offline are gone, so refetch here. */
  onOpen: () => void;
  onLost: () => void;
}

const MAX_DELAY_MS = 30_000;

/**
 * EventSource reconnects by itself after a dropped connection, but gives up for
 * good when the server answers with an error status, for example a 502 from a
 * proxy during a deploy. That case is retried here with backoff.
 */
export function openStream(
  handlers: StreamHandlers,
  create: () => EventSource = () => new EventSource("/api/stream"),
): () => void {
  let source: EventSource | null = null;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let attempt = 0;
  let closed = false;

  const connect = () => {
    source = create();
    source.onopen = () => {
      attempt = 0;
      handlers.onOpen();
    };
    source.onerror = () => {
      if (closed) return;
      handlers.onLost();
      if (source?.readyState !== 2 /* CLOSED */) return;
      source.close();
      const delay = Math.min(MAX_DELAY_MS, 1000 * 2 ** attempt);
      attempt += 1;
      timer = setTimeout(connect, delay);
    };
    for (const kind of ["window", "incident"] as const) {
      source.addEventListener(kind, (event) => {
        handlers.onEvent({ kind, data: JSON.parse((event as MessageEvent<string>).data) } as StreamEvent);
      });
    }
  };

  connect();
  return () => {
    closed = true;
    clearTimeout(timer);
    source?.close();
  };
}
