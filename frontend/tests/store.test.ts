import { MAX_WINDOWS, mergeByStart, useStore } from "../src/store";
import { incident, metric, source } from "./fixtures";

const initial = useStore.getState();
beforeEach(() => useStore.setState(initial, true));

describe("mergeByStart", () => {
  it("fills gaps from late history and keeps order", () => {
    const merged = mergeByStart([metric(1), metric(4)], [metric(2), metric(3), metric(4)]);
    expect(merged.map((w) => w.start)).toEqual([1, 2, 3, 4]);
  });

  it("never replaces a scored window with an unscored one", () => {
    const scored = metric(1, { score: 4 });
    expect(mergeByStart([scored], [metric(1), metric(2)])[0]?.score).toBe(4);
    expect(mergeByStart([metric(1)], [scored])[0]?.score).toBe(4);
  });

  it("drops the oldest windows past the limit", () => {
    const full = Array.from({ length: MAX_WINDOWS }, (_, i) => metric(i));
    const merged = mergeByStart(full, [metric(MAX_WINDOWS)]);
    expect(merged).toHaveLength(MAX_WINDOWS);
    expect(merged[0]?.start).toBe(1);
  });
});

describe("store", () => {
  it("selects a source with an open incident first and keeps a later choice", () => {
    const list = [source("api:a"), source("api:b", { open_incident: true })];
    useStore.getState().setSources(list);
    expect(useStore.getState().selected).toBe("api:b");
    useStore.getState().select("api:a");
    useStore.getState().setSources(list);
    expect(useStore.getState().selected).toBe("api:a");
  });

  it("falls back when the selected source disappears", () => {
    useStore.getState().setSources([source("api:a")]);
    useStore.getState().setSources([source("api:c")]);
    expect(useStore.getState().selected).toBe("api:c");
  });

  it("creates a source from its first streamed window", () => {
    useStore.getState().apply({ kind: "window", data: metric(5, { source: "pg:shop" }) });
    const state = useStore.getState();
    expect(state.sources["pg:shop"]).toMatchObject({ windows: 1, trained: false });
    expect(state.selected).toBe("pg:shop");
  });

  it("does not move the latest window backwards on a late event", () => {
    const { apply } = useStore.getState();
    apply({ kind: "window", data: metric(9) });
    apply({ kind: "window", data: metric(8) });
    const state = useStore.getState();
    expect(state.sources["api:shop"]?.latest.start).toBe(9);
    expect(state.sources["api:shop"]?.windows).toBe(1);
    expect(state.windows["api:shop"]?.map((w) => w.start)).toEqual([8, 9]);
  });

  it("tracks incident state on the source", () => {
    const { setSources, apply } = useStore.getState();
    setSources([source("api:shop")]);
    apply({ kind: "incident", data: incident() });
    expect(useStore.getState().sources["api:shop"]?.open_incident).toBe(true);
    apply({ kind: "incident", data: incident({ ended: 9 }) });
    expect(useStore.getState().sources["api:shop"]?.open_incident).toBe(false);
  });
});
