import json
import sys
import numpy as np
import av
from faster_whisper import WhisperModel


def decode(path):
    resampler = av.AudioResampler(format="s16", layout="mono", rate=16000)
    parts = []
    with av.open(path) as container:
        for frame in container.decode(audio=0):
            parts.extend(
                out.to_ndarray().reshape(-1) for out in resampler.resample(frame)
            )
        parts.extend(out.to_ndarray().reshape(-1) for out in resampler.resample(None))
    if not parts:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(parts).astype(np.float32) / 32768


audio = decode(sys.argv[1])


def voice(block):
    frames = block[: len(block) // 640 * 640].reshape(-1, 640)
    if not len(frames):
        return {}
    db = 10 * np.log10(np.mean(frames**2, axis=1) + 1e-10)
    pitches = []
    for f in frames[db > max(-48, np.percentile(db, 85) - 22)][::2]:
        x = f - f.mean()
        ac = np.correlate(x, x, mode="full")[639:]
        lag = 46 + np.argmax(ac[46:228])
        if ac[lag] > 0.48 * ac[0]:
            pitches.append(16000 / lag)
    out = {"level_dBFS_p85": round(float(np.percentile(db, 85)), 1)}
    if len(pitches) >= 12:
        out["estimated_pitch_Hz_p20_p80"] = (
            np.percentile(pitches, [20, 80]).round().astype(int).tolist()
        )
    return out


def load(local):
    return WhisperModel(
        "base.en",
        device="cpu",
        compute_type="int8",
        cpu_threads=4,
        local_files_only=local,
    )


try:
    model = load(True)
except Exception:
    model = load(False)
segments, _ = model.transcribe(
    audio, language="en", word_timestamps=True, vad_filter=True, beam_size=2
)
words = [w for s in segments for w in s.words]
if not words:
    print(
        json.dumps(
            dict(
                notes="No speech detected. Check the mic level before recording.",
                transcript="",
            )
        )
    )
    sys.exit()
duration = len(audio) / 16000
pace = round(60 * len(words) / max(1, words[-1].end - words[0].start))
gaps = []
for a, b in zip(words, words[1:]):
    if b.start - a.end > 1.4:
        clip = audio[int((a.end + 0.12) * 16000) : int((b.start - 0.12) * 16000)]
        if len(clip) and np.mean(clip**2) < 0.0001:
            gaps.append([round(a.end, 1), round(b.start, 1)])
timeline = []
for t in range(0, int(duration) + 1, 15):
    chunk = [w for w in words if t <= w.start < t + 15]
    if not chunk:
        continue
    timeline.append(
        dict(start_s=t, words=len(chunk), **voice(audio[t * 16000 : (t + 15) * 16000]))
    )
print(
    json.dumps(
        dict(
            notes=f"{int(duration) // 60}:{int(duration) % 60:02} · {len(words)} words · {pace} wpm",
            duration_s=round(duration, 1),
            pace_wpm=pace,
            quiet_gaps_s=gaps[:15],
            voice_windows_15s=timeline,
            transcript=" ".join(
                f"[{words[i].start:.1f}s]" + "".join(w.word for w in words[i : i + 8])
                for i in range(0, len(words), 8)
            ),
        )
    )
)
