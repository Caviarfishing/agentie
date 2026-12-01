"""Subtitrări automate în română (faster-whisper, rulează pe serverul tău, gratuit)."""
import logging

from ..config import WHISPER_MODEL

log = logging.getLogger(__name__)
_model = None


def _load():
    global _model
    if _model is None:
        from faster_whisper import WhisperModel
        _model = WhisperModel(WHISPER_MODEL, device="cpu", compute_type="int8")
    return _model


def transcribe(path: str, lang: str = "ro") -> list[tuple[float, float, str]]:
    """Întoarce cuvintele cu timpi. Dacă modelul nu e disponibil, întoarce listă goală (clipul iese fără subtitrări)."""
    try:
        segs, _ = _load().transcribe(path, language=lang, word_timestamps=True, vad_filter=True)
        words = []
        for s in segs:
            for w in s.words or []:
                if w.word.strip():
                    words.append((float(w.start), float(w.end), w.word.strip()))
        return words
    except Exception as e:  # fără model / fără vorbire
        log.warning("Transcriere indisponibilă: %s", e)
        return []


def subs_for(words, parts, timeline, max_words=3, max_len=1.3):
    """Mută cuvintele din timpul clipului original în timpul clipului montat și le grupează câte 2-3."""
    out = []
    for (a, _b), p in zip(timeline, parts):
        if p.is_image:
            continue
        chunk = []
        for ws, we, w in words:
            if ws < p.start or we > p.end:
                continue
            t0 = a + (ws - p.start) / p.speed
            t1 = a + (we - p.start) / p.speed
            if chunk and (len(chunk) >= max_words or t1 - chunk[0][0] > max_len):
                out.append((chunk[0][0], chunk[-1][1], " ".join(c[2] for c in chunk)))
                chunk = []
            chunk.append((t0, t1, w))
        if chunk:
            out.append((chunk[0][0], chunk[-1][1], " ".join(c[2] for c in chunk)))
    return out
