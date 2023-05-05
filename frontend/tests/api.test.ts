import { ApiError, api, openStream } from "../src/api";
import { FakeEventSource, metric } from "./fixtures";

const create = () => new FakeEventSource() as unknown as EventSource;
const latest = () => FakeEventSource.instances.at(-1)!;

beforeEach(() => {
  FakeEventSource.instances = [];
  jest.useFakeTimers();
});
afterEach(() => jest.useRealTimers());

function handlers() {
  return { onEvent: jest.fn(), onOpen: jest.fn(), onLost: jest.fn() };
}

describe("openStream", () => {
  it("forwards typed events", () => {
    const h = handlers();
    openStream(h, create);
    latest().emit("window", metric(1));
    expect(h.onEvent).toHaveBeenCalledWith({ kind: "window", data: metric(1) });
  });

  it("leaves transient drops to the browser", () => {
    const h = handlers();
    openStream(h, create);
    latest().fail(0);
    jest.advanceTimersByTime(60_000);
    expect(h.onLost).toHaveBeenCalledTimes(1);
    expect(FakeEventSource.instances).toHaveLength(1);
  });

  it("backs off after fatal errors and resets once connected", () => {
    openStream(handlers(), create);
    latest().fail(2);
    jest.advanceTimersByTime(1000);
    expect(FakeEventSource.instances).toHaveLength(2);
    latest().fail(2);
    jest.advanceTimersByTime(1999);
    expect(FakeEventSource.instances).toHaveLength(2);
    jest.advanceTimersByTime(1);
    expect(FakeEventSource.instances).toHaveLength(3);
    latest().onopen?.();
    latest().fail(2);
    jest.advanceTimersByTime(1000);
    expect(FakeEventSource.instances).toHaveLength(4);
  });

  it("does not reconnect after being closed", () => {
    const close = openStream(handlers(), create);
    latest().fail(2);
    close();
    jest.advanceTimersByTime(60_000);
    expect(FakeEventSource.instances).toHaveLength(1);
  });
});

describe("api", () => {
  it("surfaces the server's error message", async () => {
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 409,
      json: () => Promise.resolve({ detail: "not enough windows" }),
    });
    await expect(api.sources()).rejects.toEqual(new ApiError(409, "not enough windows"));
  });

  it("copes with an error page that is not JSON", async () => {
    globalThis.fetch = jest.fn().mockResolvedValue({
      ok: false,
      status: 502,
      json: () => Promise.reject(new SyntaxError("<")),
    });
    await expect(api.sources()).rejects.toThrow("status 502");
  });

  it("escapes source names", async () => {
    const fetch = jest.fn().mockResolvedValue({ ok: true, json: () => Promise.resolve([]) });
    globalThis.fetch = fetch;
    await api.windows("pg:a&b", 5);
    expect(fetch.mock.calls[0][0]).toBe("/api/windows?source=pg%3Aa%26b&limit=5");
  });
});
