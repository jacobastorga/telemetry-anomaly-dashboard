import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { App } from "../src/App";
import { errorRate, formatDuration, formatMs, formatMsTick, formatPercent, windowWidth } from "../src/format";
import { useStore } from "../src/store";
import type { Incident, MetricWindow, Source } from "../src/types";
import { FakeEventSource, incident, metric, source } from "./fixtures";

const T0 = 1_760_000_040_000;
const initial = useStore.getState();

function serve(data: { sources?: Source[]; windows?: MetricWindow[]; incidents?: Incident[] }) {
  const fetch = jest.fn(async (url: string, init?: RequestInit) => {
    let body: unknown = [];
    if (url.startsWith("/api/sources")) body = data.sources ?? [];
    if (url.startsWith("/api/windows")) body = data.windows ?? [];
    if (url.startsWith("/api/incidents")) body = data.incidents ?? [];
    if (init?.method === "POST") {
      body = { ...data.incidents![0], acknowledged_by: JSON.parse(String(init.body)).user };
    }
    return { ok: true, json: async () => body };
  });
  globalThis.fetch = fetch as unknown as typeof globalThis.fetch;
  return fetch;
}

beforeEach(() => {
  useStore.setState(initial, true);
  FakeEventSource.instances = [];
  globalThis.EventSource = FakeEventSource as unknown as typeof EventSource;
});

const windows = Array.from({ length: 5 }, (_, i) => metric(T0 + i * 60_000, { score: i / 2, driver: "p95" }));

it("shows charts, then the same data as a table", async () => {
  serve({ sources: [source("api:shop", { latest: windows[4] })], windows });
  render(<App />);
  expect(await screen.findByText("Anomaly score")).toBeInTheDocument();
  await userEvent.click(screen.getByLabelText("Table view"));
  const table = screen.getByRole("region", { name: "Window values" });
  expect(within(table).getAllByRole("row")).toHaveLength(6);
  expect(within(table).getAllByRole("row")[1]).toHaveTextContent("2.00");
});

it("explains what to do when there is no data", async () => {
  serve({});
  render(<App />);
  expect(await screen.findByText(/No sources yet/)).toBeInTheDocument();
  expect(screen.getByText("No incidents recorded.")).toBeInTheDocument();
});

it("reacts to a streamed incident and connection loss", async () => {
  serve({ sources: [source("api:shop")] });
  render(<App />);
  expect(await screen.findByText("Normal")).toBeInTheDocument();
  const stream = FakeEventSource.instances[0]!;
  act(() => stream.emit("incident", incident()));
  expect(screen.getByText("Incident open")).toBeInTheDocument();
  act(() => stream.fail(0));
  expect(screen.getByRole("status")).toHaveTextContent("Connection lost");
});

it("acknowledges an incident", async () => {
  const fetch = serve({ sources: [source("api:shop")], incidents: [incident()] });
  jest.spyOn(window, "prompt").mockReturnValue(" Ana ");
  render(<App />);
  await userEvent.click(await screen.findByRole("button", { name: /Acknowledge incident/ }));
  expect(await screen.findByText("Ana")).toBeInTheDocument();
  expect(fetch).toHaveBeenCalledWith("/api/incidents/1/ack", expect.objectContaining({ method: "POST" }));
});

it("reports a failed load and retries", async () => {
  globalThis.fetch = jest.fn().mockRejectedValue(new Error("offline"));
  render(<App />);
  expect(await screen.findByRole("alert")).toHaveTextContent("offline");
  serve({ sources: [source("api:shop")] });
  await userEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(await screen.findByText("Normal")).toBeInTheDocument();
  expect(screen.queryByRole("alert")).not.toBeInTheDocument();
});

it("formats values", () => {
  expect([formatMs(null), formatMs(3.456), formatMs(245.6), formatMs(12_300)]).toEqual([
    "n/a", "3.46 ms", "246 ms", "12.3 s",
  ]);
  expect([formatMsTick(0), formatMsTick(37.53), formatMsTick(3434)]).toEqual(["0", "37.5ms", "3.4s"]);
  expect(formatPercent(errorRate({ count: 0, errors: 0 }))).toBe("n/a");
  expect(formatPercent(0.0125)).toBe("1.25%");
  expect([formatDuration(20_000), formatDuration(300_000), formatDuration(5_400_000)]).toEqual([
    "20 s", "5 min", "1 h 30 min",
  ]);
  expect(windowWidth([0, 10, 20, 500, 510].map((start) => ({ start })))).toBe(10);
});
