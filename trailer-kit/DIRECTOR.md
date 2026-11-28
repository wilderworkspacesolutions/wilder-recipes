# Trailer director brief

You are planning a trailer config for `make_trailer.py`. Produce one 60 s cut (16:9) and one 30 s cut (9:16) from the same footage. Watch or list the footage first; only use shots that exist.

## Arc

| Part | 60 s | 30 s | Job |
| --- | --- | --- | --- |
| Hook | 0 to 5 s | 0 to 3 s | The single most striking image plus one short line. Earn the next 5 seconds. |
| Setup | 5 to 20 s | 3 to 7 s | What this is and why it matters. Slow shots, `lore` titles. |
| Turn | about 20 s | about 4 s | One full white flash (peak 1.0) and the music lifts. |
| Montage | 20 to 50 s | 7 to 23 s | What you do in it. Fast shots, one verb per `hit` title. |
| Call to action | 50 to 54 s | in the end card | Price, platform, where to get it. |
| End card | last 6 to 8 s | last 6 to 7 s | Logo or wordmark, tagline, URL. Hold long enough to read. |

## Shot lengths

- Setup: 4 to 6 s per shot. Let it breathe.
- Montage: 2.5 to 2.7 s per shot (about one bar at 90 BPM). Faster than 1.5 s reads as noise.
- A 1.0 s shot right before the turn works as a sting.
- Never reuse the same in-point twice; reuse a source from a different moment.
- Total of clip durations is the video length. End card starts 6 to 8 s before that.

## Title cards

- `lore`: setup and call to action. 2 lines max, 3 to 6 words per line, on screen 3.5 to 4.5 s.
- `hit`: montage. 1 or 2 lines, 1 to 3 words per line, verbs first ("BUILD", "EXPLORE"). On screen 2.4 s for one line, about 5 s for two.
- Put numbers on `lore` lines; they render in the accent color and are the most believable claim you have.
- Leave 0.2 to 0.4 s of clean picture between titles. Never overlap two titles.
- A title starts 0.1 to 0.2 s after its flash and ends 0.1 to 0.2 s before the next one.
- Every claim must be true of the product today. No reviews or awards you do not have.
- 9:16 titles sit lower and larger; keep lines shorter for vertical.

## Flashes on the beat

- Find the beat: BPM from the track, or count. One bar at 4/4 is `240 / BPM` seconds.
- Turn flash: peak 1.0, on the downbeat where the music lifts.
- Montage: peak 0.35 on each title change, landing on a beat, 0.1 to 0.2 s before the title starts.
- Last flash before the end card: peak 0.5.
- Pick `music.start` (or `music_start`) so the lift lands on the turn flash. Shift the music, not the cut.

## Pacing tips

- Open on motion, not a logo.
- Alternate wide and close shots; alternate calm and busy.
- Strongest montage shot goes last, right before the call to action.
- 30 s cut: drop the setup to one line, show the name by second 5, keep the best montage beats.
- Vertical: prefer sources with the action in the center third; give a separate vertical file when it is not.
- Render, then check: every title readable at phone size, no title over a black or white frame, no shot that ends on a dead frame, end card fully faded in at least 2 s before the fade to black.

## Deliverable

A config with `sources`, `end_card`, and `outputs.wide` / `outputs.vertical` (clips, titles, flashes, end, music_start). Then run `python make_trailer.py <config>` and review the outputs.
