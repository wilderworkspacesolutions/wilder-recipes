'use strict';
// Plain Node example: count letters and words typed anywhere on the system, print totals every 5 seconds.
// Run: npm install && node example.js     (Ctrl+C in this terminal to stop)
//
// Only two numbers are kept. No key, character or window title is ever stored, logged or sent.
const { uIOhook, UiohookKey } = require('uiohook-napi');
const { Counter, buildKeyKinds } = require('./counter');

const counter = new Counter(buildKeyKinds(UiohookKey));
let paused = false; // wire this to a tray menu or hotkey in a real app
const totals = { letters: 0, words: 0 };

uIOhook.on('keydown', (e) => {
  if (paused) return;
  const { letters, words } = counter.onKeyDown(e);
  totals.letters += letters;
  totals.words += words;
});
uIOhook.start();

const timer = setInterval(() => console.log(`letters: ${totals.letters}  words: ${totals.words}`), 5000);
console.log('Counting. Type anywhere; totals print every 5 seconds.');

function stop() {
  clearInterval(timer);
  try { uIOhook.stop(); } catch (_) { /* already stopped */ }
  console.log(`final  letters: ${totals.letters}  words: ${totals.words}`);
  process.exit(0);
}
process.on('SIGINT', stop);
process.on('SIGTERM', stop);
