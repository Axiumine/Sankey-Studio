// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Giovanni Manzoni
/**
 * The reading gate: `status.reading` of the editor store.
 *
 * The source reader (source/reading.js) sets it while it works out how to read a text source whose
 * header it has not read yet: it takes a sample, asks for the format and guesses the columns, and
 * the guess then changes the draft. A draft sent before that names no column, and the server
 * refuses a header without "source", "target" and "value" (422). So the live preview (preview.js)
 * and the entries table (entries/query.js) hold their request while the gate is closed and send it
 * when the reader is done.
 * A saved graph opens with the gate open: its columns were chosen when it was saved, so its first
 * preview goes at once.
 *
 * `isReading(store)`                 is the reader still at work
 * `setReading(store, pending)`       the reader closes (true) or opens (false) the gate
 * `onReadingDone(store, listener)`   `listener()` every time the gate opens; returns the unsubscribe
 */

/**
 * @param {object} store  from editor/store.js
 * @returns {boolean}
 */
export function isReading(store) {
  return store.get().status.reading === true;
}

/**
 * @param {object} store  from editor/store.js
 * @param {boolean} pending
 */
export function setReading(store, pending) {
  store.patch("status.reading", pending, { clean: true });
}

/**
 * @param {object} store  from editor/store.js
 * @param {() => void} listener
 * @returns {() => void} unsubscribe
 */
export function onReadingDone(store, listener) {
  const done = (reading) => {
    if (!reading) {
      listener();
    }
  };
  return store.subscribe(done, { select: (state) => state.status.reading === true });
}
