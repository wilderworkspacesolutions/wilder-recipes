'use strict';
// Run with: node --test   (or npm test)
const test = require('node:test');
const assert = require('node:assert');
const { UiohookKey } = require('uiohook-napi');
const { Counter, buildKeyKinds } = require('../counter');

// Simulate typing a string the way a keyboard would send it.
const KEY = { ' ': 'Space', '\n': 'Enter', '\t': 'Tab', "'": 'Quote', '-': 'Minus', '.': 'Period', ',': 'Comma', '1': '1', '2': '2' };
function type(counter, text, mods = {}) {
  let letters = 0, words = 0;
  for (const ch of text) {
    const name = /[a-z]/i.test(ch) ? ch.toUpperCase() : KEY[ch];
    const r = counter.onKeyDown({ keycode: UiohookKey[name], ...mods });
    letters += r.letters; words += r.words;
  }
  return { letters, words };
}

const kinds = buildKeyKinds(UiohookKey);

test('whitespace ends a word that has a letter', () => {
  const c = new Counter(kinds);
  assert.deepStrictEqual(type(c, 'Sing, O goddess, the anger of Achilles '), { letters: 30, words: 7 });
});

test('numbers alone are not words; apostrophes and hyphens stay inside a word', () => {
  const c = new Counter(kinds);
  assert.deepStrictEqual(type(c, "don't well-known 12 21. a\n"), { letters: 14, words: 3 });
});

test('blank breaks do not count', () => {
  const c = new Counter(kinds);
  assert.deepStrictEqual(type(c, '   \n\t'), { letters: 0, words: 0 });
});

test('a word counts when it ends', () => {
  const c = new Counter(kinds);
  assert.deepStrictEqual(type(c, 'word'), { letters: 4, words: 0 });
  assert.deepStrictEqual(type(c, ' '), { letters: 0, words: 1 });
});

test('Ctrl, Alt and Meta shortcuts are ignored', () => {
  for (const mod of ['ctrlKey', 'altKey', 'metaKey']) {
    const c = new Counter(kinds);
    assert.deepStrictEqual(type(c, 'cv ', { [mod]: true }), { letters: 0, words: 0 }, mod);
  }
});

test('the counter keeps no record of keys: only one boolean of state', () => {
  const c = new Counter(kinds);
  type(c, 'secret password ');
  assert.deepStrictEqual(Object.keys(c).sort(), ['keyKinds', 'wordHasLetter']);
  assert.strictEqual(typeof c.wordHasLetter, 'boolean');
});
