// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Giovanni Manzoni
// Node scenarios of test_static_reading_gate.py: the reading gate and the two requests it holds.
// argv[2] is the js/ directory of the shipped files; the result is printed as JSON.
const dir = process.argv[2];
const work = [];
const media = { matches: false, addEventListener() {} };
globalThis.window = { matchMedia: () => media };
globalThis.document = {
  documentElement: { dataset: {} },
  getElementById: () => null,
  querySelector: () => null,
  addEventListener() {},
  removeEventListener() {},
  dispatchEvent: (event) => work.push(event.type === "sankey:work" ? event.detail.pending : null),
};
const { createStore } = await import(`${dir}/editor/store.js`);
const gate = await import(`${dir}/editor/reading-gate.js`);
const { createPreview } = await import(`${dir}/editor/preview.js`);
const { createLoader } = await import(`${dir}/editor/entries/query.js`);
const out = {};

const DRAFT = { source: { type: "text", origin: "paste", content: "from,to,amount\na,b,1" }, transform: {}, style: {} };
const settle = () => new Promise((resolve) => setImmediate(resolve)); // every pending promise ran
const newStore = () => {
  const store = createStore();
  store.patch("draft", DRAFT, { clean: true });
  return store;
};
/** An api that records the `source_column` of every draft it is sent. */
const recorder = (answer) => {
  const sent = [];
  const post = async (path, draft) => {
    sent.push([path, draft.source.source_column ?? null]);
    return answer;
  };
  return { sent, api: { post } };
};

{
  const store = createStore();
  const calls = [];
  const off = gate.onReadingDone(store, () => calls.push("done"));
  const initial = [store.get().status.reading, gate.isReading(store)];
  gate.setReading(store, true);
  const closed = [gate.isReading(store), store.get().status.dirty, calls.length];
  gate.setReading(store, true);
  gate.setReading(store, false);
  const opened = [gate.isReading(store), calls.length];
  off();
  gate.setReading(store, true);
  gate.setReading(store, false);
  out.gate = { initial, closed, opened, afterOff: calls.length };
}

{
  const store = newStore();
  const { sent, api } = recorder({ stats: {} });
  work.length = 0;
  const preview = createPreview(store, { api, theme: () => "light" });
  gate.setReading(store, true);
  await preview.refresh({ immediate: true });
  const held = { sent: sent.length, work: [...work], previewing: store.get().status.previewing };
  store.patch("draft.source.source_column", "from", { clean: true });
  gate.setReading(store, false);
  await settle();
  const released = { sent: [...sent], bundle: store.get().bundle, work: [...work] };
  gate.setReading(store, true);
  gate.setReading(store, false);
  await settle();
  const idle = sent.length; // nothing waited: an opening gate sends nothing
  gate.setReading(store, true);
  await preview.refresh({ immediate: true });
  preview.dispose();
  gate.setReading(store, false);
  await settle();
  out.preview = { held, released, idle, disposed: sent.length };
}

{
  const store = newStore();
  const { sent, api } = recorder({ rows: [{ source: "a" }], total: 1 });
  const phases = [];
  const loader = createLoader({ api, store, onState: (state) => phases.push(state.phase) });
  await loader.refresh({ immediate: true });
  const open = { sent: sent.length, phases: [...phases] };
  gate.setReading(store, true);
  const first = loader.refresh({ immediate: true });
  const second = loader.refresh({ immediate: true });
  await settle();
  const held = { sent: sent.length, same: first === second, phases: phases.length };
  store.patch("draft.source.source_column", "from", { clean: true });
  gate.setReading(store, false);
  await Promise.all([first, second]);
  const released = { sent: sent.slice(1), last: phases.at(-1) };
  gate.setReading(store, true);
  loader.refresh({ immediate: true });
  loader.dispose();
  gate.setReading(store, false);
  await settle();
  out.loader = { open, held, released, disposed: sent.length };
}

console.log(JSON.stringify(out));
