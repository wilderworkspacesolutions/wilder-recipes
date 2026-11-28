"""Objective lip-sync score for a talking-head video.

    python sync_check.py --video clip.mp4 --landmarker face_landmarker.task [--audio speech.wav] [--max-lag 6]

Measures the mouth opening on every frame (MediaPipe inner-lip distance / face height) and correlates it with the
speech loudness envelope at a range of frame lags. A lip-synced clip shows a clear positive correlation that peaks
near zero lag; a clip whose mouth does not follow the audio stays near 0. Prints JSON.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

import numpy as np


def mouth_series(video, task):
    """Per-frame mouth opening (inner lips 13/14 over face height 10/152), NaN where no face is found."""
    import cv2
    import mediapipe as mp
    from mediapipe.tasks import python as mpp
    from mediapipe.tasks.python import vision as mpv
    lm = mpv.FaceLandmarker.create_from_options(mpv.FaceLandmarkerOptions(
        base_options=mpp.BaseOptions(model_asset_path=task), running_mode=mpv.RunningMode.VIDEO, num_faces=1))
    cap = cv2.VideoCapture(video)
    fps = cap.get(cv2.CAP_PROP_FPS) or 25
    vals, i = [], 0
    while True:
        ok, f = cap.read()
        if not ok:
            break
        res = lm.detect_for_video(mp.Image(image_format=mp.ImageFormat.SRGB,
                                           data=cv2.cvtColor(f, cv2.COLOR_BGR2RGB)), int(i * 1000 / fps))
        if res.face_landmarks:
            p = res.face_landmarks[0]
            face_h = abs(p[152].y - p[10].y) or 1
            vals.append(abs(p[14].y - p[13].y) / face_h)
        else:
            vals.append(np.nan)
        i += 1
    cap.release()
    lm.close()
    return np.array(vals), fps


def loudness(audio, fps, n):
    """RMS loudness envelope with one value per video frame."""
    import librosa
    y, sr = librosa.load(audio, sr=16000, mono=True)
    hop = int(sr / fps)
    rms = librosa.feature.rms(y=y, frame_length=hop * 2, hop_length=hop, center=True)[0]
    out = np.zeros(n)
    out[:min(n, len(rms))] = rms[:n]
    return out


def score(m, e, max_lag=6):
    """Correlation of mouth opening m with loudness e at lags -max_lag..max_lag (positive = mouth lags audio)."""
    ok = ~np.isnan(m)
    m, e = m[ok], e[ok]

    def corr(lag):
        if lag > 0:
            x, y = m[lag:], e[:-lag]
        elif lag < 0:
            x, y = m[:lag], e[-lag:]
        else:
            x, y = m, e
        return float(np.corrcoef(x, y)[0, 1])

    lags = {lag: round(corr(lag), 3) for lag in range(-max_lag, max_lag + 1)}
    best = max(lags, key=lags.get)
    return {"frames": int(len(m)), "corr_at_0": lags[0], "best_lag_frames": best, "best_corr": lags[best],
            "mouth_open_std": round(float(np.std(m)), 4), "by_lag": lags}


def main():
    ap = argparse.ArgumentParser(description="Score lip sync by correlating mouth opening with speech loudness.")
    ap.add_argument("--video", required=True)
    ap.add_argument("--audio", help="speech track; default: extracted from the video with ffmpeg")
    ap.add_argument("--landmarker", default=os.environ.get("FACE_LANDMARKER_TASK"),
                    help="MediaPipe face_landmarker.task model file (or env FACE_LANDMARKER_TASK)")
    ap.add_argument("--max-lag", type=int, default=6, help="lags to test in frames, each way (default 6)")
    a = ap.parse_args()
    if not a.landmarker or not os.path.isfile(a.landmarker):
        sys.exit("need --landmarker path to a MediaPipe face_landmarker.task file")
    tmp = None
    audio = a.audio
    try:
        if not audio:
            tmp = tempfile.mkdtemp()
            audio = os.path.join(tmp, "a.wav")
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.video, "-vn", "-ac", "1", "-ar", "16000", audio],
                           check=True)
        m, fps = mouth_series(a.video, a.landmarker)
        e = loudness(audio, fps, len(m))
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
    if np.count_nonzero(~np.isnan(m)) <= 2 * a.max_lag + 2:
        sys.exit("too few frames with a detected face to score")
    out = {"fps": fps}
    out.update(score(m, e, a.max_lag))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
