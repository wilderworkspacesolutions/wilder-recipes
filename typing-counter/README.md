# typing-counter

A privacy-safe, system-wide counter of letters and words typed, for Node or Electron apps,
built on the free `uiohook-napi` global keyboard hook.

## What it solves

Writing trackers, typing-streak apps and "words written today" widgets need to see keystrokes in
every app, which means a global keyboard hook. A global hook is also exactly what a keylogger is.
This module keeps the hook honest: every key event is reduced on the spot to one of three kinds
(letter, word break, ignore), and the only state kept is one true/false flag.

## Why this way

- **Nothing to leak.** No key codes, characters, timings or window titles are stored, logged or sent.
  You get back `{ letters, words }` with each value 0 or 1, and add them up yourself.
- **Small enough to audit.** `counter.js` is about 50 lines and has no dependencies, so users
  (or app store reviewers) can check the privacy claim themselves.
- **Shortcuts do not count.** Keys pressed with Ctrl, Alt or Meta/Windows held are ignored.
- **Tested.** The tests also check that the counter object holds nothing but the key-kind map and one boolean.

## Requirements (all free)

- Node.js 18+ (or Electron)
- `uiohook-napi` (MIT, ships prebuilt binaries for Windows, macOS and Linux X11)
- macOS: the app or terminal needs Accessibility / Input Monitoring permission.
- Linux: an X11 session (Wayland does not allow global key hooks).

## Setup

```sh
npm install
npm test          # node:test, no extra runner
node example.js   # prints totals every 5 seconds; Ctrl+C to stop
```

## Usage

```js
const { uIOhook, UiohookKey } = require('uiohook-napi');
const { Counter, buildKeyKinds } = require('./counter');

const counter = new Counter(buildKeyKinds(UiohookKey));
let letters = 0, words = 0;
uIOhook.on('keydown', (e) => {
  const r = counter.onKeyDown(e);   // e is never kept
  letters += r.letters;
  words += r.words;
});
uIOhook.start();
// on quit: uIOhook.stop();
```

In Electron, run this in the main process after `app.whenReady()`, and call `uIOhook.stop()` in
`before-quit`. Persist only the totals.

## Options and rules

- **Letter:** keys A to Z. Change `buildKeyKinds` to add others (for example, digits or accented keys).
- **Word break:** Space, Enter, Tab and Numpad Enter, but only after at least one letter, so repeated
  spaces never count as words.
- **Ignored:** everything else, including digits and punctuation. They do not break a word either,
  so `don't` and `well-known` count as one word and `12` is not a word.
- `buildKeyKinds` takes any object with `UiohookKey`-style names, so you can test without the native hook.

## Limitations

- Counts key presses, not text: Backspace, paste, autocorrect and IME input are not reflected.
- Letters come from physical key positions (`UiohookKey.A` etc.), so non-Latin layouts and dead keys
  may count differently than what appears on screen.
- It cannot tell a password field from a document. It still records nothing about which keys were
  pressed, but you may want a pause hotkey for users who care.
- Some security software flags any app that installs a global keyboard hook. Say clearly what your app does.

Licence: MIT (see repo root)
