'use strict';
// Turns raw key-down events into two numbers: letters and words.
//
// PRIVACY: this is the only code that sees key events. It never stores, logs
// or sends which key was pressed. Each event is reduced on the spot to
// "letter", "word break" or "ignore", and the only state kept is one
// true/false flag ("has the current word got a letter yet"). The caller adds
// up the returned counts.
//
// Rules:
// - letter: A to Z keys (typed without Ctrl, Alt or Meta/Windows held, so
//   shortcuts like Ctrl+C do not count).
// - word: ends when Space, Enter or Tab is pressed after at least one letter.
//   Digits and punctuation neither count nor break a word, so "don't" and
//   "well-known" are one word each and "12" is not a word.

const KIND_IGNORE = 0;
const KIND_LETTER = 1;
const KIND_BREAK = 2;

// Build a keycode -> kind map from uiohook-napi's UiohookKey table (or any
// object with the same A..Z, Space, Enter, Tab, NumpadEnter names).
function buildKeyKinds(UiohookKey) {
  const kinds = new Map();
  for (const ch of 'ABCDEFGHIJKLMNOPQRSTUVWXYZ') kinds.set(UiohookKey[ch], KIND_LETTER);
  for (const name of ['Space', 'Enter', 'Tab', 'NumpadEnter']) {
    if (UiohookKey[name] !== undefined) kinds.set(UiohookKey[name], KIND_BREAK);
  }
  return kinds;
}

class Counter {
  constructor(keyKinds) {
    this.keyKinds = keyKinds;
    this.wordHasLetter = false;
  }

  // Returns { letters, words } added by this key event (each 0 or 1).
  onKeyDown(e) {
    if (e.ctrlKey || e.altKey || e.metaKey) return { letters: 0, words: 0 };
    const kind = this.keyKinds.get(e.keycode) || KIND_IGNORE;
    if (kind === KIND_LETTER) {
      this.wordHasLetter = true;
      return { letters: 1, words: 0 };
    }
    if (kind === KIND_BREAK && this.wordHasLetter) {
      this.wordHasLetter = false;
      return { letters: 0, words: 1 };
    }
    if (kind === KIND_BREAK) this.wordHasLetter = false;
    return { letters: 0, words: 0 };
  }
}

module.exports = { Counter, buildKeyKinds, KIND_LETTER, KIND_BREAK, KIND_IGNORE };
