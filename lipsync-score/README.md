# lipsync-score

A quick, objective number for "does the mouth actually follow the speech?" in a talking-head or AI lip-sync video.

## What it solves

Lip-sync models (and dubbing or avatar pipelines) sometimes produce clips where the mouth barely moves, moves at
random, or runs a few frames early or late. Watching every clip does not scale. This script prints a JSON score you
can threshold in a pipeline.

## Why this approach

- Mouth opening per frame = MediaPipe Face Landmarker inner-lip distance (landmarks 13 and 14) divided by face
  height (landmarks 10 and 152), so it does not depend on how big the face is in frame.
- Speech loudness per frame = RMS envelope of the audio at 16 kHz with one hop per video frame.
- Pearson correlation between the two at lags from `-max-lag` to `+max-lag` frames. A synced clip shows a clear
  positive correlation peaking near lag 0. A mouth that ignores the audio stays near 0. A peak at a non-zero lag
  means an offset.

No reference model or training is needed, and it runs on CPU.

## Requirements (all free)

- Python 3.9+
- `numpy`, `opencv-python`, `mediapipe`, `librosa` (`pip install -r requirements.txt`)
- `ffmpeg` on PATH, unless you pass `--audio`
- The MediaPipe Face Landmarker model file `face_landmarker.task`, available free from Google's MediaPipe
  Face Landmarker documentation page

## Setup

```
pip install -r requirements.txt
```

Download `face_landmarker.task` and pass its path with `--landmarker`, or set `FACE_LANDMARKER_TASK`.

## Usage

```
python sync_check.py --video clip.mp4 --landmarker face_landmarker.task
python sync_check.py --video clip.mp4 --audio speech.wav --landmarker face_landmarker.task --max-lag 8
```

Example output (one line):

```
{"fps": 25.0, "frames": 250, "corr_at_0": 0.41, "best_lag_frames": 1, "best_corr": 0.44, "mouth_open_std": 0.0213, "by_lag": {...}}
```

| Field | Meaning |
|---|---|
| `frames` | frames with a detected face (frames without one are dropped) |
| `corr_at_0` | correlation with no offset |
| `best_lag_frames`, `best_corr` | lag with the highest correlation; positive means the mouth trails the audio |
| `mouth_open_std` | how much the mouth moves at all; near 0 means a frozen mouth |
| `by_lag` | correlation for every lag tested |

## Options

| Option | Default | Meaning |
|---|---|---|
| `--video` | required | video to check |
| `--audio` | extracted from video | speech track (any format librosa reads) |
| `--landmarker` | env `FACE_LANDMARKER_TASK` | path to `face_landmarker.task` |
| `--max-lag` | 6 | frames tested each way |

## Limitations

- There is no universal pass mark. Score a few clips you judge good and bad by eye, then pick a threshold.
- Loudness is a rough proxy: closed-mouth sounds (m, b, p) and loud music under the speech lower the score.
- One face only; with several faces MediaPipe tracks one of them.
- Frames without a detected face are dropped before correlating, which can shift lags slightly if many are missing.

Licence: MIT (see repo root)
