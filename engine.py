import asyncio
import base64
import gc
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import textwrap
import time
import wave
from pathlib import Path
from typing import Callable

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

# Render Free (512 MB RAM) crisp vertical HD: 720x1280 @ 30fps
W, H = 720, 1280
FPS = 30
SR = 44100

X264_LOW_RAM = [
    "-threads", "1",
    "-c:v", "libx264",
    "-preset", "ultrafast",
    "-crf", "21",
    "-x264-params", "rc-lookahead=8:ref=1:bframes=0:sync-lookahead=0:threads=1",
    "-pix_fmt", "yuv420p",
    "-video_track_timescale", "15360",
]

HEADERS = {
    "User-Agent": "ViralShortsStudio/5.2 (Cloud Video Studio)"
}

# Clean Editorial Color Palette
GLASS_DARK = (10, 14, 24, 198)
GLASS_SUBTLE = (16, 22, 36, 180)
BORDER_LIGHT = (255, 255, 255, 52)
ACCENT_GOLD = (255, 208, 0, 255)
ACCENT_MINT = (16, 235, 160, 255)
ACCENT_RED = (239, 68, 68, 255)
WHITE = (255, 255, 255, 255)
MUTED = (203, 213, 225, 255)

# ASS uses BGR hex
HIGHLIGHT_HEX = {
    "gold": "00D0FF",
    "mint": "A0EB10",
    "cyan": "F8BD38",
    "red": "4444EF",
}

COUNTRY_CODES = {
    "japan": "jp", "japonya": "jp", "flag of japan": "jp", "jp": "jp",
    "turkey": "tr", "turkiye": "tr", "türkiye": "tr", "tr": "tr",
    "usa": "us", "united states": "us", "amerika": "us", "us": "us",
    "uk": "gb", "united kingdom": "gb", "england": "gb", "ingiltere": "gb", "gb": "gb",
    "germany": "de", "almanya": "de", "de": "de",
    "france": "fr", "fransa": "fr", "fr": "fr",
    "italy": "it", "italya": "it", "it": "it",
    "spain": "es", "ispanya": "es", "es": "es",
    "brazil": "br", "brezilya": "br", "br": "br",
    "argentina": "ar", "arjantin": "ar", "ar": "ar",
    "netherlands": "nl", "hollanda": "nl", "nl": "nl",
    "portugal": "pt", "portekiz": "pt", "pt": "pt",
    "china": "cn", "çin": "cn", "cn": "cn",
    "south korea": "kr", "güney kore": "kr", "korea": "kr", "kr": "kr",
    "canada": "ca", "kanada": "ca", "ca": "ca",
    "egypt": "eg", "mısır": "eg", "eg": "eg",
    "switzerland": "ch", "isviçre": "ch", "ch": "ch",
    "norway": "no", "norveç": "no", "no": "no",
    "sweden": "se", "isveç": "se", "se": "se",
    "greece": "gr", "yunanistan": "gr", "gr": "gr",
    "russia": "ru", "rusya": "ru", "ru": "ru",
    "india": "in", "hindistan": "in", "in": "in",
    "australia": "au", "avustralya": "au", "au": "au",
    "mexico": "mx", "meksika": "mx", "mx": "mx",
    "uae": "ae", "dubai": "ae", "ae": "ae",
    "saudi arabia": "sa", "suudi arabistan": "sa", "sa": "sa",
    "morocco": "ma", "fas": "ma", "ma": "ma",
}

GEMINI_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.0-flash",
)
OPENROUTER_MODELS = (
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "google/gemini-2.0-flash-exp:free",
)
GROQ_MODELS = (
    "llama-3.3-70b-versatile",
    "llama-3.1-8b-instant",
)


# ---------------------------------------------------------
# Helpers & Proper Turkish Casing
# ---------------------------------------------------------
def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", str(text).strip().lower()).strip("_")
    return s[:56] or "video"


def smart_upper(text: str, lang: str = "en") -> str:
    t = str(text or "")
    is_tr = (lang == "tr") or any(c in t for c in "çğıöşüÇĞİÖŞÜ")
    if is_tr:
        return t.replace("i", "İ").replace("ı", "I").upper()
    return t.upper()


def _redact_secret(msg: str, secret: str) -> str:
    text = str(msg or "")
    if secret and len(secret) >= 6:
        text = text.replace(secret, "***")
    return text


def _extract_http_error(resp: requests.Response, secret: str = "") -> str:
    """Extracts full code/status/reason/message from Google or OpenAI-style JSON errors without leaking keys."""
    code = resp.status_code
    try:
        body = resp.json()
    except Exception:
        return _redact_secret(f"HTTP {code}: {(resp.text or '').strip()[:280]}", secret)

    err = body.get("error") if isinstance(body, dict) else None
    if isinstance(err, dict):
        status = err.get("status") or ""
        message = (err.get("message") or "").replace("\n", " ").strip()
        reason = ""
        details = err.get("details")
        if isinstance(details, list):
            for d in details:
                if isinstance(d, dict) and d.get("reason"):
                    reason = str(d["reason"])
                    break
        parts = [f"HTTP {code}"]
        if status:
            parts.append(str(status))
        if reason:
            parts.append(f"[{reason}]")
        summary = " ".join(parts)
        if message:
            summary += f": {message[:260]}"
        return _redact_secret(summary, secret)

    return _redact_secret(f"HTTP {code}: {json.dumps(body, ensure_ascii=False)[:260]}", secret)


def _concat_escape(path: Path) -> str:
    return str(path.resolve()).replace("'", "'\\''")


def _run_cmd(cmd: list[str], err_prefix: str = "İşlem hatası", timeout: int = 120):
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"{err_prefix}: {(res.stderr or '')[-450:]}")
    return res


def get_media_duration(path: Path) -> float:
    res = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        capture_output=True, text=True, check=True, timeout=20,
    )
    return max(0.0, float(res.stdout.strip()))


def prune_old_files(folder: Path, max_files: int = 18):
    """Prevents Render Free ephemeral disk from filling up."""
    if not folder.exists():
        return
    try:
        files = [p for p in folder.iterdir() if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[max_files:]:
            try:
                old.unlink()
            except Exception:
                pass
    except Exception:
        pass


# ---------------------------------------------------------
# Audio FX & Music Synthesizer (Compact Low-RAM Loops)
# ---------------------------------------------------------
def _save_wav(path: Path, samples: np.ndarray, sr: int = SR):
    path.parent.mkdir(parents=True, exist_ok=True)
    peak = float(np.max(np.abs(samples)))
    if peak > 0.95:
        samples = samples / peak * 0.92
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "w") as wf:
        wf.setnchannels(2 if pcm.ndim == 2 else 1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())


def _lowpass(sig: np.ndarray, cutoff_hz: float, sr: int = SR) -> np.ndarray:
    rc = 1.0 / (2.0 * np.pi * max(cutoff_hz, 20.0))
    dt = 1.0 / sr
    alpha = np.float32(dt / (rc + dt))
    out = np.empty_like(sig, dtype=np.float32)
    out[0] = sig[0]
    for i in range(1, len(sig)):
        out[i] = out[i - 1] + alpha * (sig[i] - out[i - 1])
    return out


def _gen_whoosh(path: Path):
    dur = 0.36
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    noise = np.random.default_rng(42).normal(0, 1, len(t)).astype(np.float32)
    env = np.sin(np.pi * (t / dur)) ** 1.7
    low = _lowpass(noise, 1800) - _lowpass(noise, 260)
    sub = np.sin(2 * np.pi * (135 * np.exp(-3.5 * t)) * t) * np.exp(-8 * t) * 0.45
    sig = (low * env * 1.25) + sub
    _save_wav(
        path,
        np.stack([
            sig * np.linspace(1.0, 0.7, len(t), dtype=np.float32),
            sig * np.linspace(0.7, 1.0, len(t), dtype=np.float32),
        ], axis=1),
    )


def _gen_impact(path: Path):
    dur = 0.75
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(7)
    freq = 36.0 + 60.0 * np.exp(-9.0 * t)
    sub = np.sin(2.0 * np.pi * np.cumsum(freq) / SR) * np.exp(-3.4 * t) * 0.90
    click = _lowpass(rng.normal(0, 1, len(t)).astype(np.float32), 2400) * np.exp(-42.0 * t) * 0.65
    sig = np.tanh((sub + click) * 1.25)
    _save_wav(path, np.stack([sig, sig], axis=1))


def _gen_tick(path: Path):
    dur = 0.12
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    tone = (np.sin(2 * np.pi * 1320 * t) * 0.6 + np.sin(2 * np.pi * 2640 * t) * 0.25) * np.exp(-34.0 * t)
    _save_wav(path, np.stack([tone, tone], axis=1))


def _gen_reveal(path: Path):
    dur = 1.05
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    freq = 38.0 + 52.0 * np.exp(-10.0 * t)
    sub = np.sin(2.0 * np.pi * np.cumsum(freq) / SR) * np.exp(-3.8 * t) * 0.80
    chord = (
        np.sin(2 * np.pi * 440.0 * t) * 0.34
        + np.sin(2 * np.pi * 554.37 * t) * 0.24
        + np.sin(2 * np.pi * 659.25 * t) * 0.24
        + np.sin(2 * np.pi * 880.0 * t) * 0.16
    ) * np.exp(-2.6 * t) * (1.0 - np.exp(-60.0 * t))
    sig = np.tanh((sub + chord) * 1.1)
    _save_wav(path, np.stack([sig, sig], axis=1))


def _gen_beat(path: Path, bpm: int, chord_roots: list[float], kick_steps: set[int], seed: int = 101):
    beat_len = 60.0 / bpm
    bar_len = beat_len * 4.0
    duration_sec = bar_len * 4.0
    n_samples = int(SR * duration_sec)
    sixteenth = beat_len / 4.0
    rng = np.random.default_rng(seed)

    mix_l = np.zeros(n_samples, dtype=np.float32)
    mix_r = np.zeros(n_samples, dtype=np.float32)

    for idx in range(4):
        s0 = int(idx * bar_len * SR)
        s1 = min(n_samples, int((idx + 1) * bar_len * SR))
        if s0 >= n_samples:
            break
        lt = np.linspace(0, (s1 - s0) / SR, s1 - s0, endpoint=False, dtype=np.float32)
        root = chord_roots[idx % len(chord_roots)]
        pulse = 0.60 + 0.40 * np.sin(2 * np.pi * (bpm / 30.0) * lt)
        pad = (
            np.sin(2 * np.pi * root * lt) * 0.32
            + np.sin(2 * np.pi * root * 2.0 * lt) * 0.14
            + np.sin(2 * np.pi * root * 3.0 * lt) * 0.07
        ) * pulse
        env = np.minimum(1.0, lt * 10.0) * np.minimum(1.0, ((s1 - s0) / SR - lt) * 10.0)
        mix_l[s0:s1] += pad * env * 0.44
        mix_r[s0:s1] += pad * env * 0.44

    kick_t = np.linspace(0, 0.20, int(SR * 0.20), endpoint=False, dtype=np.float32)
    kick_freq = 42.0 + 110.0 * np.exp(-26.0 * kick_t)
    kick = np.sin(2 * np.pi * np.cumsum(kick_freq) / SR) * np.exp(-12.0 * kick_t) * 0.64

    snare_t = np.linspace(0, 0.13, int(SR * 0.13), endpoint=False, dtype=np.float32)
    snare_noise = _lowpass(rng.normal(0, 1, len(snare_t)).astype(np.float32), 4000) - _lowpass(
        rng.normal(0, 1, len(snare_t)).astype(np.float32), 600
    )
    snare = (snare_noise * np.exp(-24.0 * snare_t) * 0.28) + (np.sin(2 * np.pi * 185 * snare_t) * np.exp(-30.0 * snare_t) * 0.16)

    hat_t = np.linspace(0, 0.04, int(SR * 0.04), endpoint=False, dtype=np.float32)
    hat_raw = rng.normal(0, 1, len(hat_t)).astype(np.float32)
    hat = (hat_raw - _lowpass(hat_raw, 6500)) * np.exp(-65.0 * hat_t) * 0.12

    for step in range(int(duration_sec / sixteenth)):
        pos = int(step * sixteenth * SR)
        bar_step = step % 16
        if bar_step in kick_steps:
            end = min(n_samples, pos + len(kick))
            mix_l[pos:end] += kick[: end - pos]
            mix_r[pos:end] += kick[: end - pos]
        if bar_step in (4, 12):
            end = min(n_samples, pos + len(snare))
            mix_l[pos:end] += snare[: end - pos] * 0.95
            mix_r[pos:end] += snare[: end - pos] * 1.05
        if bar_step % 2 == 0 or bar_step in (11, 15):
            vel = 0.90 if bar_step % 4 == 2 else 0.48
            end = min(n_samples, pos + len(hat))
            pan_l = 0.85 if bar_step % 4 == 0 else 1.15
            mix_l[pos:end] += hat[: end - pos] * vel * pan_l
            mix_r[pos:end] += hat[: end - pos] * vel * (2.0 - pan_l)

    _save_wav(path, np.tanh(np.stack([mix_l, mix_r], axis=1) * 0.90))
    del mix_l, mix_r
    gc.collect()


def ensure_audio_assets(data_dir: Path, music_vibe: str = "energetic", custom_music: str | None = None) -> dict:
    sfx_dir = data_dir / "assets" / "sfx"
    music_dir = data_dir / "assets" / "music"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    music_dir.mkdir(parents=True, exist_ok=True)

    files = {
        "whoosh": sfx_dir / "whoosh_v5.wav",
        "impact": sfx_dir / "impact_v5.wav",
        "tick": sfx_dir / "tick_v5.wav",
        "reveal": sfx_dir / "reveal_v5.wav",
    }
    if not files["whoosh"].exists():
        _gen_whoosh(files["whoosh"])
    if not files["impact"].exists():
        _gen_impact(files["impact"])
    if not files["tick"].exists():
        _gen_tick(files["tick"])
    if not files["reveal"].exists():
        _gen_reveal(files["reveal"])

    vibes = {
        "energetic": (music_dir / "beat_energetic_v5.wav", 124, [73.42, 73.42, 58.27, 65.41], {0, 6, 8, 14}, 101),
        "documentary": (music_dir / "beat_documentary_v5.wav", 96, [65.41, 55.00, 58.27, 49.00], {0, 10}, 202),
        "tech": (music_dir / "beat_tech_v5.wav", 112, [82.41, 73.42, 65.41, 73.42], {0, 4, 8, 12}, 303),
    }
    m_path, bpm, roots, kicks, seed = vibes.get(music_vibe, vibes["energetic"])
    if not m_path.exists():
        _gen_beat(m_path, bpm=bpm, chord_roots=roots, kick_steps=kicks, seed=seed)

    files["music"] = Path(custom_music) if (custom_music and Path(custom_music).exists()) else m_path
    gc.collect()
    return files


# ---------------------------------------------------------
# Clean Media Engine: Pixabay HD Videos + Pixabay Photos + Pexels + FlagCDN
# ---------------------------------------------------------
def _download_bytes(url: str, timeout: int = 25, max_bytes: int = 20_000_000) -> bytes | None:
    try:
        with requests.get(url, headers=HEADERS, timeout=timeout, stream=True) as resp:
            resp.raise_for_status()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            if "text/html" in ctype:
                return None
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > max_bytes:
                    return None
            return bytes(buf)
    except Exception:
        return None


def fetch_flag_or_badge(query: str | None, cache_dir: Path) -> Path | None:
    if not query or not str(query).strip():
        return None
    key = str(query).strip().lower()
    code = COUNTRY_CODES.get(key)
    if not code:
        for k, v in sorted(COUNTRY_CODES.items(), key=lambda x: len(x[0]), reverse=True):
            if len(k) >= 3 and re.search(rf"\b{re.escape(k)}\b", key):
                code = v
                break
    if not code:
        return None

    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"flag_{code}.png"
    if cached.exists() and cached.stat().st_size > 500:
        return cached

    raw = _download_bytes(f"https://flagcdn.com/w320/{code}.png", timeout=10, max_bytes=500_000)
    if raw:
        try:
            img = Image.open(io.BytesIO(raw)).convert("RGBA")
            img.save(cached, "PNG")
            return cached
        except Exception:
            return None
    return None


def _build_query_variants(query: str) -> list[str]:
    clean = re.sub(r"[^a-zA-Z0-9\s]", " ", query or "").strip()
    words = [w for w in clean.split() if len(w) > 2]
    out = []
    if query and query.strip():
        out.append(query.strip())
    if len(words) > 2:
        cand = " ".join(words[:2])
        if cand not in out:
            out.append(cand)
    if len(words) > 1 and words[0] not in out:
        out.append(words[0])
    return out or ["cinematic city"]


def _pixabay_find_video_candidates(query: str, api_key: str, used_ids: set[str]) -> tuple[list[str], str | None]:
    """Returns ordered candidate MP4 URLs (medium->small->tiny->large) so oversized clips fall back cleanly."""
    if not api_key or not query:
        return [], None

    for q in _build_query_variants(query):
        try:
            resp = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": api_key, "q": q[:90], "per_page": 10, "safesearch": "true"},
                headers=HEADERS,
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            hits = resp.json().get("hits") or []
            if not hits:
                continue
            scored = []
            for h in hits:
                hid = str(h.get("id", ""))
                vids = h.get("videos") or {}
                urls = []
                best_vw, best_vh = 0, 0
                for tier in ("medium", "small", "tiny", "large"):
                    v = vids.get(tier) or {}
                    u = v.get("url")
                    sz = v.get("size", 0) or 0
                    if u and (sz == 0 or sz <= 19_000_000):
                        if not urls:
                            best_vw, best_vh = int(v.get("width", 0) or 0), int(v.get("height", 0) or 0)
                        urls.append(u)
                if not urls:
                    continue
                score = 0
                if hid not in used_ids:
                    score += 10
                if best_vh > best_vw:
                    score += 6
                if 4 <= (h.get("duration") or 0) <= 35:
                    score += 2
                scored.append((score, hid, urls))
            if scored:
                scored.sort(key=lambda x: x[0], reverse=True)
                _, hid, urls = scored[0]
                used_ids.add(hid)
                return urls, hid
        except Exception:
            continue
    return [], None


def _pexels_find_video_url(query: str, api_key: str, used_ids: set[str]) -> tuple[str | None, str | None]:
    if not api_key or not query:
        return None, None
    for q in _build_query_variants(query):
        try:
            resp = requests.get(
                "https://api.pexels.com/videos/search",
                params={"query": q[:80], "orientation": "portrait", "per_page": 8, "size": "medium"},
                headers={"Authorization": api_key, **HEADERS},
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            vids = resp.json().get("videos") or []
            for v in vids:
                vid = f"px_{v.get('id', '')}"
                if vid in used_ids and len(vids) > 1:
                    continue
                files = sorted(v.get("video_files") or [], key=lambda f: abs((f.get("width") or 0) - 720))
                for f in files:
                    if f.get("file_type") == "video/mp4" and f.get("link"):
                        used_ids.add(vid)
                        return f["link"], vid
        except Exception:
            continue
    return None, None


def _pixabay_find_photo(query: str, api_key: str, cache_dir: Path, used_ids: set[str]) -> Path | None:
    if not api_key or not query:
        return None
    for q in _build_query_variants(query):
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={"key": api_key, "q": q[:90], "image_type": "photo", "orientation": "vertical", "per_page": 8, "safesearch": "true"},
                headers=HEADERS,
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            for h in (resp.json().get("hits") or []):
                hid = f"ph_{h.get('id', '')}"
                if hid in used_ids:
                    continue
                url = h.get("largeImageURL") or h.get("webformatURL")
                if not url:
                    continue
                raw = _download_bytes(url, timeout=12, max_bytes=6_000_000)
                if raw:
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    out = cache_dir / f"{hid}.jpg"
                    img = Image.open(io.BytesIO(raw)).convert("RGB")
                    img.thumbnail((960, 1440), Image.Resampling.LANCZOS)
                    img.save(out, "JPEG", quality=88)
                    used_ids.add(hid)
                    return out
        except Exception:
            continue
    return None


def _wikimedia_photo_clean(query: str, cache_dir: Path) -> Path | None:
    if not query:
        return None
    bad_words = ("poster", "film", "logo", "coat of arms", "flag", "map", "diagram", "drawing", "svg", "icon", "emblem", "stamp")
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f"filetype:bitmap {query} photo",
                "gsrnamespace": 6,
                "gsrlimit": 10,
                "prop": "imageinfo",
                "iiprop": "url|mime|size",
                "iiurlwidth": 960,
            },
            headers=HEADERS,
            timeout=10,
        )
        if resp.status_code != 200:
            return None
        pages = resp.json().get("query", {}).get("pages", {})
        for p in pages.values():
            title = (p.get("title") or "").lower()
            if any(bw in title for bw in bad_words):
                continue
            info = (p.get("imageinfo") or [{}])[0]
            mime = info.get("mime", "")
            if "jpeg" not in mime:
                continue
            if info.get("width", 0) < 500 or info.get("height", 0) < 350:
                continue
            url = info.get("thumburl") or info.get("url")
            if not url:
                continue
            raw = _download_bytes(url, timeout=12, max_bytes=5_000_000)
            if raw:
                cache_dir.mkdir(parents=True, exist_ok=True)
                out = cache_dir / f"wm_{slugify(query)}.jpg"
                img = Image.open(io.BytesIO(raw)).convert("RGB")
                img.thumbnail((960, 1440), Image.Resampling.LANCZOS)
                img.save(out, "JPEG", quality=88)
                return out
    except Exception:
        return None
    return None


def _make_ken_burns_clip(photo_path: Path, out_mp4: Path, duration: float, zoom_dir: str = "in") -> Path | None:
    frames = max(30, int(round(duration * FPS)))
    z_expr = f"max(1.0,1.14-0.14*on/{frames})" if zoom_dir == "out" else f"min(1.14,1.0+0.14*on/{frames})"
    vf = [
        "scale=840:1492:force_original_aspect_ratio=increase",
        "crop=840:1492",
        f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS}",
        "setsar=1",
        "eq=contrast=1.08:saturation=1.12:brightness=-0.04",
    ]
    try:
        _run_cmd([
            "ffmpeg", "-y", "-i", str(photo_path),
            "-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=r=44100:cl=stereo",
            "-vf", ",".join(vf), "-t", f"{duration:.3f}",
            *X264_LOW_RAM, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(out_mp4),
        ], timeout=90)
        return out_mp4
    except Exception:
        return None


def _make_cinematic_gradient_fallback(out_mp4: Path, duration: float, scene_index: int) -> Path:
    palettes = ["#0F172A", "#17153B", "#0C1E26", "#1F1228"]
    c1 = palettes[scene_index % len(palettes)]
    _run_cmd([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c={c1}:s={W}x{H}:r={FPS}:d={duration:.3f}",
        "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={duration:.3f}",
        "-vf", "setsar=1,noise=alls=8:allf=t,vignette=PI/4",
        *X264_LOW_RAM, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(out_mp4),
    ], timeout=60)
    return out_mp4


def _build_scale_crop_filter() -> list[str]:
    """Always guarantees output >= 720x1280 before crop, avoiding FFmpeg crash on ultra-tall/wide clips."""
    return [
        f"scale={W}:{H}:force_original_aspect_ratio=increase",
        f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2",
        "setsar=1",
        f"fps={FPS}",
        "eq=contrast=1.08:saturation=1.14:brightness=-0.04",
    ]


def fetch_scene_video(
    clips_dir: Path,
    photos_dir: Path,
    duration: float,
    query: str,
    pixabay_key: str = "",
    pexels_key: str = "",
    local_clip: str | None = None,
    used_ids: set[str] | None = None,
    scene_index: int = 0,
) -> Path:
    clips_dir.mkdir(parents=True, exist_ok=True)
    used = used_ids if used_ids is not None else set()
    dur = max(1.5, float(duration))

    raw_video: Path | None = None
    media_tag = "none"

    if local_clip and Path(local_clip).exists():
        lp = Path(local_clip)
        st = lp.stat()
        raw_video = lp
        media_tag = f"local_{lp.name}_{st.st_size}_{st.st_mtime_ns}"

    # 1. Pixabay HD Video API (try fallback tiers if first URL exceeds 20MB or fails)
    if raw_video is None and pixabay_key:
        urls, vid = _pixabay_find_video_candidates(query, pixabay_key, used)
        if urls and vid:
            raw_path = clips_dir / f"pxb_{vid}.mp4"
            if not (raw_path.exists() and raw_path.stat().st_size > 20_000):
                for u in urls:
                    data = _download_bytes(u, timeout=25, max_bytes=19_500_000)
                    if data and len(data) > 20_000:
                        raw_path.write_bytes(data)
                        break
            if raw_path.exists() and raw_path.stat().st_size > 20_000:
                raw_video = raw_path
                media_tag = f"pxb_{vid}"

    # 2. Pexels Vertical HD Video API (if user has a Pexels key)
    if raw_video is None and pexels_key:
        v_url, vid = _pexels_find_video_url(query, pexels_key, used)
        if v_url and vid:
            raw_path = clips_dir / f"{vid}.mp4"
            if not (raw_path.exists() and raw_path.stat().st_size > 20_000):
                data = _download_bytes(v_url, timeout=25, max_bytes=19_500_000)
                if data and len(data) > 20_000:
                    raw_path.write_bytes(data)
            if raw_path.exists() and raw_path.stat().st_size > 20_000:
                raw_video = raw_path
                media_tag = vid

    if raw_video is not None:
        seg_hash = hashlib.md5(f"v51|{media_tag}|{dur:.2f}".encode()).hexdigest()[:12]
        out_seg = clips_dir / f"seg_{seg_hash}.mp4"
        if out_seg.exists() and out_seg.stat().st_size > 15_000:
            return out_seg
        vf = _build_scale_crop_filter()
        try:
            _run_cmd([
                "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(raw_video),
                "-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo",
                "-map", "0:v:0", "-map", "1:a:0",
                "-t", f"{dur:.3f}", "-vf", ",".join(vf),
                *X264_LOW_RAM, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                str(out_seg),
            ], timeout=90)
            return out_seg
        except Exception:
            pass

    # 3. Pixabay High-Res Vertical Photo + Smooth Ken Burns
    photo = _pixabay_find_photo(query, pixabay_key, photos_dir, used) if pixabay_key else None
    # 4. Strict Real Photo Wikimedia Fallback
    if photo is None:
        photo = _wikimedia_photo_clean(query, photos_dir)

    if photo and photo.exists():
        seg_hash = hashlib.md5(f"kb51|{photo.name}|{dur:.2f}|{scene_index}".encode()).hexdigest()[:12]
        out_kb = clips_dir / f"kb_{seg_hash}.mp4"
        kb = _make_ken_burns_clip(photo, out_kb, dur, "in" if scene_index % 2 == 0 else "out")
        if kb:
            return kb

    # 5. Subtle textured editorial gradient fallback
    fb = clips_dir / f"grad_{scene_index}_{int(dur * 10)}.mp4"
    return _make_cinematic_gradient_fallback(fb, dur, scene_index)


# ---------------------------------------------------------
# Voice (Free Edge-TTS v6/v7 Compatible + Optional ElevenLabs)
# ---------------------------------------------------------
async def _edge_tts(text: str, out_mp3: Path, voice: str, rate: str = "+6%") -> list[dict]:
    import edge_tts

    try:
        comm = edge_tts.Communicate(text, voice=voice, rate=rate, boundary="WordBoundary")
    except TypeError:
        comm = edge_tts.Communicate(text, voice=voice, rate=rate)

    words, chunks = [], bytearray()
    async for ch in comm.stream():
        if ch.get("type") == "audio":
            chunks.extend(ch["data"])
        elif ch.get("type") == "WordBoundary":
            st = ch["offset"] / 10_000_000.0
            dur = ch["duration"] / 10_000_000.0
            words.append({"word": ch["text"], "start": round(st, 3), "end": round(st + max(dur, 0.08), 3)})
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_mp3.write_bytes(bytes(chunks))
    return words


def synthesize_line(
    text: str,
    out_mp3: Path,
    voice: str,
    elevenlabs_key: str = "",
    elevenlabs_voice: str = "",
) -> tuple[Path, float, list[dict]]:
    text = (text or "").strip()
    if not text or not re.search(r"[a-zA-Z0-9çğıöşüÇĞİÖŞÜ]", text):
        return out_mp3, 0.0, []

    el_key = (elevenlabs_key or os.getenv("ELEVENLABS_API_KEY", "")).strip()
    if el_key:
        vid = (elevenlabs_voice or os.getenv("ELEVENLABS_VOICE_ID", "pNInz6obpgDQGcFmaJgB")).strip()
        try:
            resp = requests.post(
                f"https://api.elevenlabs.io/v1/text-to-speech/{vid}/with-timestamps",
                headers={"xi-api-key": el_key, "Content-Type": "application/json"},
                json={
                    "text": text,
                    "model_id": "eleven_multilingual_v2",
                    "voice_settings": {"stability": 0.42, "similarity_boost": 0.82, "style": 0.45, "use_speaker_boost": True},
                },
                timeout=35,
            )
            resp.raise_for_status()
            data = resp.json()
            out_mp3.parent.mkdir(parents=True, exist_ok=True)
            out_mp3.write_bytes(base64.b64decode(data["audio_base64"]))
            al = data.get("alignment") or {}
            words, cw, cs, ce = [], "", None, None
            for ch, st, en in zip(
                al.get("characters") or [],
                al.get("character_start_times_seconds") or [],
                al.get("character_end_times_seconds") or [],
            ):
                if ch.isspace():
                    if cw:
                        words.append({"word": cw, "start": round(cs, 3), "end": round(ce, 3)})
                        cw, cs = "", None
                else:
                    if cs is None:
                        cs = st
                    cw += ch
                    ce = en
            if cw:
                words.append({"word": cw, "start": round(cs, 3), "end": round(ce, 3)})
            return out_mp3, get_media_duration(out_mp3), words
        except Exception:
            pass

    last_err = None
    words: list[dict] = []
    for attempt in range(2):
        try:
            words = asyncio.run(_edge_tts(text, out_mp3, voice=voice or "en-US-AndrewNeural"))
            last_err = None
            break
        except Exception as exc:
            last_err = exc
            time.sleep(0.8)
    if last_err is not None:
        raise RuntimeError(f"Seslendirme hatası (Edge-TTS): {last_err}")

    dur = get_media_duration(out_mp3)
    if not words and dur > 0:
        toks = text.split()
        step = dur / max(len(toks), 1)
        words = [{"word": t, "start": round(i * step, 3), "end": round((i + 1) * step, 3)} for i, t in enumerate(toks)]
    return out_mp3, dur, words


# ---------------------------------------------------------
# Minimalist Modern Broadcast Overlays (Overlap-Safe)
# ---------------------------------------------------------
def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    paths = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    )
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w: int, start_sz: int, min_sz: int = 14, bold: bool = True):
    sz = start_sz
    while sz >= min_sz:
        f = _load_font(sz, bold=bold)
        bb = draw.textbbox((0, 0), text, font=f)
        if (bb[2] - bb[0]) <= max_w:
            return f
        sz -= 2
    return _load_font(min_sz, bold=bold)


def _draw_cinematic_vignette(canvas: Image.Image, top_h: int = 300, top_a: int = 175, bot_h: int = 440, bot_a: int = 210):
    tg = Image.new("RGBA", (W, top_h), (0, 0, 0, 0))
    td = ImageDraw.Draw(tg)
    for y in range(top_h):
        td.line([(0, y), (W, y)], fill=(6, 9, 16, int(top_a * ((1.0 - y / top_h) ** 1.7))))
    canvas.alpha_composite(tg, (0, 0))

    bg = Image.new("RGBA", (W, bot_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bg)
    for y in range(bot_h):
        bd.line([(0, y), (W, y)], fill=(6, 9, 16, int(bot_a * ((y / bot_h) ** 1.5))))
    canvas.alpha_composite(bg, (0, H - bot_h))


def _paste_badge_icon(canvas: Image.Image, icon_path: Path | None, box: tuple[int, int, int, int]):
    if not icon_path or not Path(icon_path).exists():
        return
    with Image.open(icon_path) as raw:
        img = raw.convert("RGBA")
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    scale = min(bw / max(img.width, 1), bh / max(img.height, 1))
    nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    mask = Image.new("L", (nw, nh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, nw, nh), radius=8, fill=255)
    resized.putalpha(mask)
    canvas.alpha_composite(resized, (x0 + (bw - nw) // 2, y0 + (bh - nh) // 2))


def _draw_centered_text(draw: ImageDraw.ImageDraw, cx: int, y: int, text: str, font, fill):
    bb = draw.textbbox((0, 0), text, font=font)
    tw = bb[2] - bb[0]
    draw.text((cx - tw // 2 - bb[0], y), text, font=font, fill=fill)


def render_minimal_story_overlay(out_png: Path, tag: str, headline: str, badge: str = "", lang: str = "en", accent=ACCENT_GOLD):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(canvas)
    draw = ImageDraw.Draw(canvas)

    tag_txt = smart_upper(tag or "SHORT STORY", lang)
    b_txt = smart_upper(badge, lang) if badge else ""
    max_tag_w = 340 if b_txt else (W - 110)
    f_tag = _fit_font(draw, tag_txt, max_tag_w, 18, 12)
    tb = draw.textbbox((0, 0), tag_txt, font=f_tag)
    tw = tb[2] - tb[0]
    tag_x1 = 40 + tw + 30
    draw.rounded_rectangle((40, 74, tag_x1, 108), radius=10, fill=accent)
    draw.text((55 - tb[0], 81), tag_txt, font=f_tag, fill=(10, 14, 22, 255))

    if b_txt:
        avail_badge_w = max(80, (W - 40) - (tag_x1 + 16) - 30)
        f_b = _fit_font(draw, b_txt, avail_badge_w, 18, 12)
        bb = draw.textbbox((0, 0), b_txt, font=f_b)
        bw = bb[2] - bb[0]
        bx0 = W - 40 - bw - 30
        draw.rounded_rectangle((bx0, 74, W - 40, 108), radius=10, fill=GLASS_DARK, outline=BORDER_LIGHT, width=1)
        draw.text((bx0 + 15 - bb[0], 81), b_txt, font=f_b, fill=WHITE)

    if headline:
        hl = smart_upper(headline, lang)
        f_hl = _fit_font(draw, hl, W - 88, 30, 16)
        hb = draw.textbbox((0, 0), hl, font=f_hl)
        hw = hb[2] - hb[0]
        hh = hb[3] - hb[1]
        draw.text((42, 128), hl, font=f_hl, fill=(0, 0, 0, 190))
        draw.text((40, 126), hl, font=f_hl, fill=WHITE)
        draw.rounded_rectangle((40, 126 + hh + 12, 40 + min(hw, 140), 126 + hh + 16), radius=2, fill=accent)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def render_minimal_quiz_overlay(
    out_png: Path,
    series_tag: str,
    clue_index: int,
    total_clues: int,
    clue_label: str,
    clue_value: str,
    lang: str = "en",
    countdown: str = "",
    flag_path: Path | None = None,
):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(canvas)
    draw = ImageDraw.Draw(canvas)

    tag = smart_upper(series_tag or "QUIZ", lang)
    f_tag = _fit_font(draw, tag, W - 120, 19, 13)
    tb = draw.textbbox((0, 0), tag, font=f_tag)
    tw = tb[2] - tb[0]
    draw.rounded_rectangle(((W - tw) // 2 - 20, 72, (W + tw) // 2 + 20, 108), radius=12, fill=ACCENT_GOLD)
    _draw_centered_text(draw, W // 2, 80, tag, f_tag, (10, 14, 22, 255))

    dot_r, gap = 6, 22
    total_w = total_clues * (dot_r * 2) + max(0, total_clues - 1) * (gap - dot_r * 2)
    dx = (W - total_w) // 2
    for i in range(total_clues):
        fill = ACCENT_GOLD if i < clue_index else (255, 255, 255, 70)
        cx = dx + i * gap
        draw.ellipse((cx, 124, cx + dot_r * 2, 124 + dot_r * 2), fill=fill)

    px0, py0, px1, py1 = 36, 160, W - 36, 266
    draw.rounded_rectangle((px0, py0, px1, py1), radius=20, fill=GLASS_DARK, outline=ACCENT_GOLD, width=2)
    draw.rounded_rectangle((px0 + 16, py0 + 22, px0 + 72, py1 - 22), radius=12, fill=ACCENT_GOLD)
    f_num = _load_font(26)
    _draw_centered_text(draw, px0 + 44, py0 + 36, f"{clue_index:02d}", f_num, (10, 14, 22, 255))

    text_max_w = (px1 - 24) - (px0 + 90)
    if flag_path and Path(flag_path).exists():
        _paste_badge_icon(canvas, flag_path, (px1 - 92, py0 + 24, px1 - 18, py1 - 24))
        text_max_w -= 84

    lbl = smart_upper(clue_label, lang)
    f_lbl = _fit_font(draw, lbl, max(120, text_max_w), 16, 12)
    draw.text((px0 + 90, py0 + 18), lbl, font=f_lbl, fill=ACCENT_GOLD)
    f_val = _fit_font(draw, str(clue_value), max(120, text_max_w), 28, 15)
    draw.text((px0 + 90, py0 + 48), str(clue_value), font=f_val, fill=WHITE)

    if countdown:
        f_cd = _fit_font(draw, countdown, W - 140, 36, 22)
        cb = draw.textbbox((0, 0), countdown, font=f_cd)
        cw = cb[2] - cb[0]
        draw.rounded_rectangle(((W - cw) // 2 - 28, 290, (W + cw) // 2 + 28, 354), radius=18, fill=ACCENT_RED, outline=WHITE, width=2)
        _draw_centered_text(draw, W // 2, 303, countdown, f_cd, WHITE)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def render_minimal_card_overlay(
    out_png: Path,
    series_tag: str,
    rank_badge: str,
    subject: str,
    subtitle: str,
    stat_label: str = "",
    stat_value: str = "",
    flag_path: Path | None = None,
    lang: str = "en",
    accent=ACCENT_MINT,
):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(canvas, 280, 170, 520, 225)
    draw = ImageDraw.Draw(canvas)

    tag = smart_upper(series_tag or "TOP 5", lang)
    rk = smart_upper(rank_badge, lang) if rank_badge else ""
    max_tag_w = 340 if rk else (W - 110)
    f_tag = _fit_font(draw, tag, max_tag_w, 18, 12)
    tb = draw.textbbox((0, 0), tag, font=f_tag)
    tag_x1 = 36 + (tb[2] - tb[0]) + 30
    draw.rounded_rectangle((36, 72, tag_x1, 108), radius=11, fill=GLASS_DARK, outline=accent, width=2)
    draw.text((51 - tb[0], 80), tag, font=f_tag, fill=accent)

    if rk:
        avail_rk_w = max(80, (W - 36) - (tag_x1 + 16) - 34)
        f_rk = _fit_font(draw, rk, avail_rk_w, 30, 18)
        rb = draw.textbbox((0, 0), rk, font=f_rk)
        rw = rb[2] - rb[0]
        draw.rounded_rectangle((W - 36 - rw - 34, 66, W - 36, 118), radius=14, fill=accent)
        draw.text((W - 36 - rw - 17 - rb[0], 75), rk, font=f_rk, fill=(10, 14, 22, 255))

    py0, py1 = 755, 895
    draw.rounded_rectangle((36, py0, W - 36, py1), radius=22, fill=GLASS_DARK, outline=accent, width=2)

    tx = 58
    if flag_path and Path(flag_path).exists():
        _paste_badge_icon(canvas, flag_path, (54, py0 + 28, 146, py1 - 28))
        tx = 164

    right_lim = W - 56
    if stat_label and stat_value:
        sv = smart_upper(stat_value, lang)
        sl = smart_upper(stat_label, lang)
        f_sv = _fit_font(draw, sv, 170, 28, 16)
        svb = draw.textbbox((0, 0), sv, font=f_sv)
        box_w = max(130, (svb[2] - svb[0]) + 34)
        bx0 = W - 50 - box_w
        draw.rounded_rectangle((bx0, py0 + 20, W - 50, py1 - 20), radius=15, fill=accent)
        f_sl = _fit_font(draw, sl, box_w - 28, 13, 10)
        draw.text((bx0 + 16, py0 + 30), sl, font=f_sl, fill=(12, 16, 24, 220))
        draw.text((bx0 + 16, py0 + 54), sv, font=f_sv, fill=(10, 14, 22, 255))
        right_lim = bx0 - 16

    sub_w = max(150, right_lim - tx)
    sub_txt = smart_upper(subtitle, lang)
    f_sub = _fit_font(draw, sub_txt, sub_w, 16, 12)
    draw.text((tx, py0 + 26), sub_txt, font=f_sub, fill=accent)

    subj_txt = smart_upper(subject, lang)
    f_subj = _fit_font(draw, subj_txt, sub_w, 38, 18)
    draw.text((tx, py0 + 56), subj_txt, font=f_subj, fill=WHITE)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def render_minimal_versus_overlay(
    out_png: Path,
    series_tag: str,
    round_title: str,
    l_name: str,
    r_name: str,
    l_val: str,
    r_val: str,
    metric: str,
    winner: str = "none",
    score: str = "",
    lang: str = "en",
):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(canvas, 320, 185, 500, 225)
    draw = ImageDraw.Draw(canvas)

    tag = smart_upper(series_tag or "VS", lang)
    f_tag = _fit_font(draw, tag, W - 120, 18, 12)
    tb = draw.textbbox((0, 0), tag, font=f_tag)
    tw = tb[2] - tb[0]
    draw.rounded_rectangle(((W - tw) // 2 - 20, 68, (W + tw) // 2 + 20, 102), radius=11, fill=ACCENT_GOLD)
    _draw_centered_text(draw, W // 2, 76, tag, f_tag, (10, 14, 22, 255))

    rt = smart_upper(round_title, lang)
    f_rt = _fit_font(draw, rt, W - 72, 28, 16)
    _draw_centered_text(draw, W // 2, 118, rt, f_rt, WHITE)

    py0, py1 = 710, 895
    draw.rounded_rectangle((32, py0, W - 32, py1), radius=22, fill=GLASS_DARK, outline=BORDER_LIGHT, width=2)

    ml = smart_upper(metric, lang)
    f_ml = _fit_font(draw, ml, W - 120, 16, 12)
    _draw_centered_text(draw, W // 2, py0 + 16, ml, f_ml, ACCENT_GOLD)

    l_bg = ACCENT_MINT if winner == "left" else GLASS_SUBTLE
    r_bg = ACCENT_MINT if winner == "right" else GLASS_SUBTLE
    l_fg = (10, 14, 22, 255) if winner == "left" else WHITE
    r_fg = (10, 14, 22, 255) if winner == "right" else WHITE

    draw.rounded_rectangle((50, py0 + 48, 344, py1 - 18), radius=16, fill=l_bg, outline=BORDER_LIGHT, width=1)
    draw.rounded_rectangle((376, py0 + 48, 670, py1 - 18), radius=16, fill=r_bg, outline=BORDER_LIGHT, width=1)

    ln, rn = smart_upper(l_name, lang), smart_upper(r_name, lang)
    lv, rv = smart_upper(l_val, lang), smart_upper(r_val, lang)
    f_ln, f_rn = _fit_font(draw, ln, 260, 18, 12), _fit_font(draw, rn, 260, 18, 12)
    f_lv, f_rv = _fit_font(draw, lv, 260, 34, 18), _fit_font(draw, rv, 260, 34, 18)

    _draw_centered_text(draw, 197, py0 + 60, ln, f_ln, (10, 14, 22, 210) if winner == "left" else MUTED)
    _draw_centered_text(draw, 523, py0 + 60, rn, f_rn, (10, 14, 22, 210) if winner == "right" else MUTED)
    _draw_centered_text(draw, 197, py0 + 92, lv, f_lv, l_fg)
    _draw_centered_text(draw, 523, py0 + 92, rv, f_rv, r_fg)

    if score:
        st = smart_upper(score, lang)
        f_sc = _fit_font(draw, st, W - 120, 17, 12)
        sb = draw.textbbox((0, 0), st, font=f_sc)
        scw = sb[2] - sb[0]
        draw.rounded_rectangle(((W - scw) // 2 - 18, 162, (W + scw) // 2 + 18, 194), radius=10, fill=GLASS_DARK, outline=BORDER_LIGHT, width=1)
        _draw_centered_text(draw, W // 2, 169, st, f_sc, WHITE)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


# ---------------------------------------------------------
# Zero-Overflow, Turkish-Safe Dynamic Subtitles (ASS + CapCut SRT)
# ---------------------------------------------------------
def _sanitize_sub_word(word: str) -> str:
    return re.sub(r"[{}\\\r\n]+", " ", str(word or "")).strip()


def _group_words_safe(word_events: list[dict], max_words: int = 2, max_chars: int = 13) -> list[list[dict]]:
    groups, cur = [], []
    cleaned = []
    for w in word_events or []:
        txt = _sanitize_sub_word(w.get("word", ""))
        if not txt:
            continue
        st = max(0.0, float(w.get("start", 0.0)))
        en = max(st + 0.05, float(w.get("end", st + 0.15)))
        cleaned.append({"word": txt, "start": st, "end": en})

    cleaned.sort(key=lambda x: x["start"])

    for w in cleaned:
        if cur:
            gap = w["start"] - cur[-1]["end"]
            projected = " ".join([x["word"] for x in cur] + [w["word"]])
            if len(cur) >= max_words or gap > 0.42 or cur[-1]["word"].endswith((".", "!", "?", ":")) or len(projected) > max_chars:
                groups.append(cur)
                cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    return groups


def _fmt_ass_time(sec: float) -> str:
    s = max(0.0, float(sec))
    h, m = int(s // 3600), int((s % 3600) // 60)
    rem = s % 60
    whole = int(rem)
    cs = int(round((rem - whole) * 100))
    if cs >= 100:
        cs = 0
        whole += 1
    if whole >= 60:
        whole -= 60
        m += 1
    if m >= 60:
        m -= 60
        h += 1
    return f"{h}:{m:02d}:{whole:02d}.{cs:02d}"


def _fmt_srt_time(sec: float) -> str:
    s = max(0.0, float(sec))
    h, m = int(s // 3600), int((s % 3600) // 60)
    rem = s % 60
    whole = int(rem)
    ms = int(round((rem - whole) * 1000))
    if ms >= 1000:
        ms = 0
        whole += 1
    if whole >= 60:
        whole -= 60
        m += 1
    if m >= 60:
        m -= 60
        h += 1
    return f"{h:02d}:{m:02d}:{whole:02d},{ms:03d}"


def build_ass_and_srt(
    word_events: list[dict],
    out_ass: Path,
    out_srt: Path,
    highlight_hex: str = "00D0FF",
    lang: str = "en",
    margin_v: int = 225,
):
    header = textwrap.dedent(f"""\
        [Script Info]
        Title: Viral Shorts Studio v5.2
        ScriptType: v4.00+
        PlayResX: {W}
        PlayResY: {H}
        WrapStyle: 2
        ScaledBorderAndShadow: yes

        [V4+ Styles]
        Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
        Style: Main,DejaVu Sans,44,&H00FFFFFF,&H00FFFFFF,&H00080A10,&H96000000,-1,0,0,0,100,100,0.5,0,1,4.5,2.5,2,56,56,{margin_v},1

        [Events]
        Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
    """).strip()
    ass_lines = [header]
    srt_blocks = []

    groups = _group_words_safe(word_events, max_words=2, max_chars=13)
    last_ass_end = 0.0

    for g_idx, grp in enumerate(groups, start=1):
        g_start = grp[0]["start"]
        g_end = max(grp[-1]["end"], g_start + 0.25)
        # Prevent overlap with next group start
        if g_idx < len(groups):
            next_start = groups[g_idx][0]["start"]
            if next_start > g_start:
                g_end = min(g_end, next_start)

        srt_text = " ".join(smart_upper(x["word"], lang) for x in grp)
        srt_blocks.append(f"{g_idx}\n{_fmt_srt_time(g_start)} --> {_fmt_srt_time(g_end)}\n{srt_text}\n")

        # Shrink font dynamically if a single ultra-long Turkish word exceeds 15 chars
        total_len = len(srt_text)
        fs_override = ""
        if total_len >= 21:
            fs_override = r"{\fs30}"
        elif total_len >= 16:
            fs_override = r"{\fs36}"

        for idx, active in enumerate(grp):
            st = max(active["start"], last_ass_end)
            en = grp[idx + 1]["start"] if idx + 1 < len(grp) else max(g_end, st + 0.14)
            if en <= st:
                en = st + 0.12
            last_ass_end = en

            toks = []
            for j, tok in enumerate(grp):
                up = smart_upper(tok["word"], lang)
                if j == idx:
                    toks.append("{\\c&H" + highlight_hex + "&\\fscx106\\fscy106}" + up + "{\\c&HFFFFFF&\\fscx100\\fscy100}")
                else:
                    toks.append(up)
            ass_lines.append(f"Dialogue: 0,{_fmt_ass_time(st)},{_fmt_ass_time(en)},Main,,0,0,0,,{fs_override}{' '.join(toks)}")

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text("\n".join(ass_lines) + "\n", encoding="utf-8")
    out_srt.parent.mkdir(parents=True, exist_ok=True)
    out_srt.write_text("\n".join(srt_blocks), encoding="utf-8")


# ---------------------------------------------------------
# AI Scriptwriter (AQ. / AIza / OpenRouter / Groq + Full Diagnostics)
# ---------------------------------------------------------
SYSTEM_PROMPT = """You are a viral YouTube Shorts / Reels producer for ANY topic.
Output STRICT JSON ONLY (no markdown fences, no commentary).
Write punchy 22-30 second scripts with a 2-second hook and a comment-bait ending.
CRITICAL FOR VISUALS: Every scene MUST include a short, clean 2-3 word ENGLISH `stock_query` designed for Pixabay/Pexels stock HD video search (e.g. "container ship ocean", "tokyo neon street", "bullet train japan", "supercar driving road", "football stadium crowd", "microchip technology"). Avoid niche proper nouns in `stock_query`—use visual, filmable English phrases! Also include a rich `ai_prompt` describing a cinematic 9:16 shot for users who edit in CapCut/Veo.

Choose schema matching `mode` (if `auto`, pick best of `story`, `ranking`, `quiz`, `versus`):
1) `story`: {"id":"slug","mode":"story","series_tag":"TAG","title":"SHORT TITLE","music_volume":0.16,"scenes":[{"narration":"...","stock_query":"2-3 word visual English video query","ai_prompt":"Cinematic 9:16 shot description...","badge":"2021","headline":"SHORT BANNER","sfx":"whoosh"}]} (4 scenes)
2) `ranking`: {"id":"slug","mode":"ranking","series_tag":"TOP 5","title":"TITLE","music_volume":0.16,"scenes":[{"type":"card","rank_badge":"#5","subject":"Item Name","subtitle":"Category/Year","country":"optional country for flag","stat_label":"METRIC","stat_value":"VAL","narration":"...","stock_query":"2-3 word visual English query","ai_prompt":"Cinematic shot...","sfx":"whoosh","accent":"mint"}]} (5 scenes #5->#1, #1 gold+reveal)
3) `quiz`: {"id":"slug","mode":"quiz","series_tag":"QUIZ","title":"99% MISS THIS","music_volume":0.16,"clues":[{"label":"L1","value":"Short clue 1"},{"label":"L2","value":"Short clue 2"},{"label":"L3","value":"Short clue 3"},{"label":"L4","value":"Short clue 4"}],"scenes":[{"type":"clue","revealed_clues":1,"narration":"...","stock_query":"2-3 word English visual query","ai_prompt":"...","sfx":"whoosh"},{"type":"clue","revealed_clues":2,"narration":"...","stock_query":"...","ai_prompt":"...","sfx":"whoosh"},{"type":"clue","revealed_clues":3,"narration":"...","stock_query":"...","ai_prompt":"...","sfx":"tick"},{"type":"clue","revealed_clues":4,"country":"optional country name for flag hint","countdown":"3 • 2 • 1","narration":"...","stock_query":"...","ai_prompt":"...","sfx":"tick"},{"type":"reveal","subject":"Answer","subtitle":"Category","country":"optional country for flag","rank_badge":"ANSWER","stat_label":"FACT","stat_value":"VAL","narration":"...","stock_query":"...","ai_prompt":"...","sfx":"reveal","accent":"gold"}]}
4) `versus`: {"id":"slug","mode":"versus","series_tag":"VS","title":"A VS B","music_volume":0.16,"left":{"name":"A"},"right":{"name":"B"},"scenes":[{"round_title":"ROUND 1","metric_label":"METRIC","left_value":"V1","right_value":"V2","winner":"left","score_text":"1 - 0","narration":"...","stock_query":"2-3 word English visual query","ai_prompt":"...","sfx":"whoosh"}]} (3 rounds)
"""


def _validate_and_normalize_script(data: dict, mode: str, language: str, topic: str) -> dict:
    if not isinstance(data, dict):
        raise ValueError("Model JSON nesnesi yerine farklı veri döndürdü.")

    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, list) or not raw_scenes:
        raise ValueError("Model çıktısında geçerli 'scenes' listesi yok.")

    eff_mode = (mode if mode in ("story", "ranking", "quiz", "versus") else str(data.get("mode") or "story")).lower()
    if eff_mode not in ("story", "ranking", "quiz", "versus"):
        eff_mode = "story"

    norm_scenes = []
    for i, sc in enumerate(raw_scenes[:8]):
        if not isinstance(sc, dict):
            continue
        narration = str(sc.get("narration") or sc.get("text") or "").strip()
        if not narration and not sc.get("headline") and not sc.get("subject"):
            continue
        item = dict(sc)
        item["narration"] = narration
        item["stock_query"] = str(item.get("stock_query") or item.get("photo_query") or item.get("visual") or "cinematic city").strip()
        item["ai_prompt"] = str(item.get("ai_prompt") or f"Cinematic vertical 9:16 footage of {item['stock_query']}, dramatic lighting, 4k").strip()
        if "sfx" not in item or item["sfx"] not in ("whoosh", "impact", "tick", "reveal"):
            item["sfx"] = "reveal" if i == len(raw_scenes) - 1 else "whoosh"
        norm_scenes.append(item)

    if not norm_scenes:
        raise ValueError("Model çıktısındaki sahnelerin tamamı boş.")

    try:
        mvol = float(data.get("music_volume", 0.16))
    except Exception:
        mvol = 0.16
    mvol = max(0.0, min(0.45, mvol))

    out = {
        "id": slugify(data.get("id") or topic),
        "mode": eff_mode,
        "lang": language,
        "series_tag": str(data.get("series_tag") or eff_mode.upper()).strip()[:32],
        "title": str(data.get("title") or topic).strip()[:64],
        "music_vibe": str(data.get("music_vibe") or "").strip(),
        "music_volume": mvol,
        "scenes": norm_scenes,
    }

    if eff_mode == "quiz":
        clues = data.get("clues")
        if not isinstance(clues, list) or not clues:
            clues = [{"label": f"İPUCU {k+1}", "value": sc.get("narration", "")[:46]} for k, sc in enumerate(norm_scenes[:4])]
        norm_clues = []
        for k, c in enumerate(clues[:6]):
            if isinstance(c, dict):
                norm_clues.append({
                    "label": str(c.get("label") or f"CLUE {k+1}").strip(),
                    "value": str(c.get("value") or "").strip(),
                })
        out["clues"] = norm_clues or [{"label": "CLUE 1", "value": out["title"]}]

    if eff_mode == "versus":
        left = data.get("left") if isinstance(data.get("left"), dict) else {"name": "A"}
        right = data.get("right") if isinstance(data.get("right"), dict) else {"name": "B"}
        out["left"] = {"name": str(left.get("name") or "A")}
        out["right"] = {"name": str(right.get("name") or "B")}

    return out


def _parse_json_script(raw_text: str, mode: str, language: str, topic: str) -> dict:
    raw = (raw_text or "").strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.MULTILINE).strip()
    m = re.search(r"\{[\s\S]*\}", raw)
    if m:
        raw = m.group(0)
    data = json.loads(raw)
    return _validate_and_normalize_script(data, mode, language, topic)


def _call_gemini_http(
    key: str,
    prompt: str,
    model: str,
    endpoint: str,
    auth_mode: str = "header",  # "header" (x-goog-api-key) or "query" (?key=...)
    system_text: str = SYSTEM_PROMPT,
    json_mode: bool = True,
    max_tokens: int | None = None,
) -> str:
    url = f"{endpoint}/{model}:generateContent"
    headers = {"Content-Type": "application/json"}
    params = {}
    if auth_mode == "query":
        params["key"] = key
    else:
        headers["x-goog-api-key"] = key

    gen_cfg: dict = {"temperature": 0.7}
    if json_mode:
        gen_cfg["responseMimeType"] = "application/json"
    if max_tokens is not None:
        gen_cfg["maxOutputTokens"] = max_tokens

    payload: dict = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": gen_cfg,
    }
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}

    resp = requests.post(url, headers=headers, params=params, json=payload, timeout=35)
    # Retry once without responseMimeType if a specific model rejects JSON mime mode with HTTP 400
    if resp.status_code == 400 and json_mode:
        low = (resp.text or "").lower()
        if any(k in low for k in ("responsemimetype", "response_mime_type", "json mode", "not support", "unsupported")):
            payload["generationConfig"].pop("responseMimeType", None)
            resp = requests.post(url, headers=headers, params=params, json=payload, timeout=35)

    if resp.status_code != 200:
        raise RuntimeError(_extract_http_error(resp, secret=key))

    body = resp.json()
    cands = body.get("candidates") or []
    parts = (cands[0].get("content") or {}).get("parts") or [] if cands else []
    visible_parts = [p.get("text", "") for p in parts if isinstance(p, dict) and not p.get("thought")]
    text = "".join(visible_parts).strip()
    if not text:
        fin = (cands[0].get("finishReason") or "") if cands else ""
        raise RuntimeError(f"Boş model yanıtı{f' ({fin})' if fin else ''}")
    return text


def _extract_suggested_gemini_model(err_msg: str) -> str | None:
    """Pulls replacement model ID from Google 404 messages like 'use models/gemini-3.5-flash-lite'."""
    m = re.search(r"use models/(gemini-[a-zA-Z0-9._-]+)", err_msg or "")
    return m.group(1) if m else None


def _discover_gemini_models(key: str, endpoint: str, auth_mode: str = "query") -> list[str]:
    """Queries ListModels on AI Studio as a fallback when hardcoded IDs all return 404."""
    if "generativelanguage.googleapis.com" not in endpoint:
        return []
    headers = {}
    params = {}
    if auth_mode == "query":
        params["key"] = key
    else:
        headers["x-goog-api-key"] = key
    skip_words = ("embedding", "imagen", "veo", "tts", "audio", "live", "aqa", "robotics", "computer-use", "image")
    try:
        resp = requests.get(endpoint, headers=headers, params=params, timeout=10)
        if resp.status_code != 200:
            return []
        models = resp.json().get("models") or []
        cands = []
        for m in models:
            name = str(m.get("name") or "")
            methods = m.get("supportedGenerationMethods") or []
            if "generateContent" not in methods or not name.startswith("models/gemini-"):
                continue
            mid = name.split("/", 1)[1]
            low = mid.lower()
            if any(sw in low for sw in skip_words):
                continue
            ver_m = re.search(r"gemini-(\d+(?:\.\d+)?)", low)
            ver = float(ver_m.group(1)) if ver_m else 0.0
            pref = 2 if "flash-lite" in low else (1 if "flash" in low else 0)
            cands.append((ver, pref, mid))
        cands.sort(key=lambda x: (x[0], x[1]), reverse=True)
        return [x[2] for x in cands[:4]]
    except Exception:
        return []


def _call_openai_compat(
    url: str,
    key: str,
    model: str,
    prompt: str,
    extra_headers: dict | None = None,
    system_text: str = SYSTEM_PROMPT,
    json_mode: bool = True,
    max_tokens: int | None = None,
) -> str:
    headers = {
        "Authorization": f"Bearer {key}",
        "Content-Type": "application/json",
    }
    if extra_headers:
        headers.update(extra_headers)

    messages = []
    if system_text:
        messages.append({"role": "system", "content": system_text})
    messages.append({"role": "user", "content": prompt})

    payload: dict = {
        "model": model,
        "temperature": 0.7,
        "messages": messages,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if max_tokens is not None:
        payload["max_tokens"] = max_tokens

    resp = requests.post(url, headers=headers, json=payload, timeout=40)
    # Retry once without response_format if free router/model rejects it with HTTP 400
    if resp.status_code == 400 and json_mode:
        low = (resp.text or "").lower()
        if any(k in low for k in ("response_format", "json_object", "not support", "unsupported")):
            payload.pop("response_format", None)
            resp = requests.post(url, headers=headers, json=payload, timeout=40)

    if resp.status_code != 200:
        raise RuntimeError(_extract_http_error(resp, secret=key))

    data = resp.json()
    choices = data.get("choices") or []
    msg = (choices[0].get("message") or {}) if choices else {}
    text = (msg.get("content") or "").strip()
    if not text:
        raise RuntimeError("Boş model yanıtı")
    return text


def _gemini_endpoint_plan(key: str) -> list[tuple[str, str, str]]:
    """Returns (label, url, auth_mode) plan covering both AI Studio & Vertex/Gemini Platform endpoints + header/query."""
    gen_url = "https://generativelanguage.googleapis.com/v1beta/models"
    aip_url = "https://aiplatform.googleapis.com/v1/publishers/google/models"
    if key.startswith("AQ."):
        # Google's AQ. dialog recommends key=API_KEY while docs mention x-goog-api-key; test both cleanly!
        return [
            ("AIStudio(?key)", gen_url, "query"),
            ("AIStudio(header)", gen_url, "header"),
            ("Vertex(?key)", aip_url, "query"),
            ("Vertex(header)", aip_url, "header"),
        ]
    return [
        ("AIStudio(header)", gen_url, "header"),
        ("AIStudio(?key)", gen_url, "query"),
        ("Vertex(header)", aip_url, "header"),
    ]


def _compact_error_summary(errors: list[str], limit: int = 6) -> str:
    """Deduplicates and keeps at least one distinct error per provider/endpoint so nothing gets masked."""
    seen_buckets = set()
    kept = []
    for e in errors:
        bucket = e.split(":", 1)[0].strip()
        if bucket in seen_buckets:
            continue
        seen_buckets.add(bucket)
        kept.append(e)
        if len(kept) >= limit:
            break
    return " | ".join(kept)


def generate_ai_script(
    topic: str,
    mode: str,
    language: str,
    api_key: str = "",
    openrouter_key: str = "",
    groq_key: str = "",
) -> dict:
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    or_key = (openrouter_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    gr_key = (groq_key or os.getenv("GROQ_API_KEY", "")).strip()

    lang_txt = (
        "Turkish (natural spoken Turkish; keep stock_query and ai_prompt in English)"
        if language == "tr"
        else "English (punchy viral broadcast English)"
    )
    prompt = f"Requested Mode: {mode}\nLanguage: {lang_txt}\nTopic: {topic}\nReturn strict JSON."

    errors: list[str] = []

    # 1) OpenRouter (bypasses AQ. 403 immediately when configured)
    if or_key:
        for mdl in OPENROUTER_MODELS:
            try:
                raw = _call_openai_compat(
                    "https://openrouter.ai/api/v1/chat/completions",
                    or_key,
                    mdl,
                    prompt,
                    extra_headers={"HTTP-Referer": "https://osman1248.onrender.com", "X-Title": "Viral Shorts Studio"},
                )
                return _parse_json_script(raw, mode, language, topic)
            except Exception as exc:
                errors.append(f"OpenRouter[{mdl}]: {_redact_secret(str(exc), or_key)}")

    # 2) Groq (very fast free tier alternative)
    if gr_key:
        for mdl in GROQ_MODELS:
            try:
                raw = _call_openai_compat("https://api.groq.com/openai/v1/chat/completions", gr_key, mdl, prompt)
                return _parse_json_script(raw, mode, language, topic)
            except Exception as exc:
                errors.append(f"Groq[{mdl}]: {_redact_secret(str(exc), gr_key)}")

    # 3) Gemini / Vertex AI (tries BOTH ?key= and x-goog-api-key header across BOTH AI Studio & Vertex)
    if key:
        plan = _gemini_endpoint_plan(key)
        for label, ep, auth_mode in plan:
            queue = list(GEMINI_MODELS)
            tried: set[str] = set()
            discovered_once = False
            saw_404 = False
            blocked_ep = False

            while queue:
                mdl = queue.pop(0)
                if mdl in tried:
                    continue
                tried.add(mdl)
                try:
                    raw = _call_gemini_http(key, prompt, mdl, ep, auth_mode=auth_mode)
                    return _parse_json_script(raw, mode, language, topic)
                except Exception as exc:
                    err_s = _redact_secret(str(exc), key)
                    errors.append(f"{label}/{mdl}: {err_s}")
                    if "HTTP 403" in err_s or "HTTP 401" in err_s:
                        blocked_ep = True
                        break
                    if "HTTP 404" in err_s:
                        saw_404 = True
                        sugg = _extract_suggested_gemini_model(err_s)
                        if sugg and sugg not in tried and sugg not in queue:
                            queue.insert(0, sugg)

                if not queue and saw_404 and not discovered_once and not blocked_ep:
                    discovered_once = True
                    for d_mdl in _discover_gemini_models(key, ep, auth_mode=auth_mode):
                        if d_mdl not in tried and d_mdl not in queue:
                            queue.append(d_mdl)

        # 4) Fallback to google-genai SDK (optional, only if installed)
        try:
            from google import genai
            from google.genai import types

            cfg = types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                response_mime_type="application/json",
                temperature=0.7,
            )
            modes_to_try = [False, True]
            for use_vertex in modes_to_try:
                for mdl in GEMINI_MODELS[:4]:
                    try:
                        client = genai.Client(vertexai=use_vertex, api_key=key) if use_vertex else genai.Client(api_key=key)
                        resp = client.models.generate_content(model=mdl, contents=prompt, config=cfg)
                        return _parse_json_script(resp.text or "", mode, language, topic)
                    except Exception as exc:
                        err_s = _redact_secret(str(exc), key)
                        errors.append(f"SDK(v={use_vertex})/{mdl}: {err_s}")
                        if "403" in err_s or "PERMISSION_DENIED" in err_s:
                            break
        except Exception as exc:
            errors.append(f"SDK: {_redact_secret(str(exc), key)[:100]}")

    if not (key or or_key or gr_key):
        raise RuntimeError(
            "AI senaryo anahtarı bulunamadı. ⚙️ Ayarlar'a OpenRouter/Groq veya Gemini anahtarı ekle; "
            "ya da Hazır Örnekler / Kendi Metnin sekmesinden devam et."
        )

    raise RuntimeError(
        "AI senaryo üretilemedi. Tüm uç nokta sonuçları -> " + _compact_error_summary(errors, limit=5)
    )


def diagnose_ai_connections(gemini_key: str = "", openrouter_key: str = "", groq_key: str = "") -> list[dict]:
    """Quick non-destructive check of all configured AI providers & endpoints."""
    key = (gemini_key or os.getenv("GEMINI_API_KEY", "")).strip()
    or_key = (openrouter_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    gr_key = (groq_key or os.getenv("GROQ_API_KEY", "")).strip()
    results = []

    if or_key:
        try:
            _call_openai_compat(
                "https://openrouter.ai/api/v1/chat/completions",
                or_key,
                OPENROUTER_MODELS[0],
                'Reply strictly with {"ok":true}',
                extra_headers={"HTTP-Referer": "https://osman1248.onrender.com", "X-Title": "Viral Shorts Studio"},
                system_text="Reply with JSON only.",
                json_mode=True,
                max_tokens=256,
            )
            results.append({"provider": "OpenRouter", "ok": True, "detail": f"Çalışıyor ({OPENROUTER_MODELS[0]})"})
        except Exception as exc:
            results.append({"provider": "OpenRouter", "ok": False, "detail": _redact_secret(str(exc), or_key)})

    if gr_key:
        try:
            _call_openai_compat(
                "https://api.groq.com/openai/v1/chat/completions",
                gr_key,
                GROQ_MODELS[0],
                'Reply strictly with {"ok":true}',
                system_text="Reply with JSON only.",
                json_mode=True,
                max_tokens=256,
            )
            results.append({"provider": "Groq", "ok": True, "detail": f"Çalışıyor ({GROQ_MODELS[0]})"})
        except Exception as exc:
            results.append({"provider": "Groq", "ok": False, "detail": _redact_secret(str(exc), gr_key)})

    if key:
        for label, ep, auth_mode in _gemini_endpoint_plan(key):
            ok_found = False
            last_err = ""
            queue = list(GEMINI_MODELS)
            tried: set[str] = set()
            discovered_once = False
            saw_404 = False
            blocked_ep = False
            while queue:
                mdl = queue.pop(0)
                if mdl in tried:
                    continue
                tried.add(mdl)
                try:
                    _call_gemini_http(
                        key,
                        'Reply strictly with {"ok":true}',
                        mdl,
                        ep,
                        auth_mode=auth_mode,
                        system_text="",
                        json_mode=True,
                        max_tokens=None,
                    )
                    results.append({"provider": f"Gemini {label}", "ok": True, "detail": f"Çalışıyor ({mdl})"})
                    ok_found = True
                    break
                except Exception as exc:
                    last_err = _redact_secret(str(exc), key)
                    if "HTTP 403" in last_err or "HTTP 401" in last_err:
                        blocked_ep = True
                        break
                    if "HTTP 404" in last_err:
                        saw_404 = True
                        sugg = _extract_suggested_gemini_model(last_err)
                        if sugg and sugg not in tried and sugg not in queue:
                            queue.insert(0, sugg)
                if not queue and saw_404 and not discovered_once and not blocked_ep:
                    discovered_once = True
                    for d_mdl in _discover_gemini_models(key, ep, auth_mode=auth_mode):
                        if d_mdl not in tried and d_mdl not in queue:
                            queue.append(d_mdl)
            if ok_found:
                break
            results.append({"provider": f"Gemini {label}", "ok": False, "detail": last_err})

    if not results:
        results.append({"provider": "AI", "ok": False, "detail": "Hiçbir AI anahtarı tanımlı değil (ne tarayıcıda ne Render Environment'ta)."})
    return results


def diagnose_pixabay(pixabay_key: str = "") -> dict:
    key = (pixabay_key or os.getenv("PIXABAY_API_KEY", "")).strip()
    if not key:
        return {"ok": False, "detail": "Pixabay API anahtarı tanımlı değil."}
    try:
        resp = requests.get(
            "https://pixabay.com/api/videos/",
            params={"key": key, "q": "ocean", "per_page": 3, "safesearch": "true"},
            headers=HEADERS,
            timeout=10,
        )
        if resp.status_code != 200:
            return {"ok": False, "detail": _extract_http_error(resp, secret=key)}
        hits = resp.json().get("hits") or []
        return {"ok": True, "detail": f"Çalışıyor ({len(hits)} örnek video bulundu)"}
    except Exception as exc:
        return {"ok": False, "detail": _redact_secret(str(exc), key)}


def _extract_scene_prompts(job: dict) -> list[dict]:
    out = []
    for i, sc in enumerate(job.get("scenes", []), start=1):
        q = sc.get("stock_query") or sc.get("photo_query") or sc.get("youtube_search") or job.get("title", "")
        prompt = sc.get("ai_prompt") or f"Cinematic vertical 9:16 footage of {q}, dramatic lighting, 4k, ultra sharp"
        out.append({
            "scene": i,
            "narration": (sc.get("narration") or "").strip(),
            "stock_query": q,
            "ai_prompt": prompt,
        })
    return out


# ---------------------------------------------------------
# Fast Production Kit Mode (Voice MP3 + CapCut SRT + Prompts)
# ---------------------------------------------------------
def render_kit_only(
    job: dict,
    data_dir: Path,
    out_id: str,
    voice: str = "en-US-AndrewNeural",
    lang: str = "en",
    elevenlabs_key: str = "",
    elevenlabs_voice: str = "",
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict:
    def report(step_idx: int, pct: int, msg: str):
        if progress_cb:
            progress_cb(step_idx, pct, msg)

    work_dir = data_dir / "work" / f"kit_{out_id}"
    if work_dir.exists():
        shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)
    output_dir = data_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        scenes = job.get("scenes", [])
        narr_files, all_words, cursor = [], [], 0.0
        eff_lang = "tr" if (lang == "tr" or (voice or "").startswith("tr-")) else "en"

        for idx, sc in enumerate(scenes):
            report(2, 20 + int((idx / max(len(scenes), 1)) * 55), f"Seslendirme hazırlanıyor ({idx + 1}/{len(scenes)})...")
            text = (sc.get("narration") or "").strip()
            if not text:
                continue
            mp3 = work_dir / f"narr_{idx:02d}.mp3"
            _, dur, words = synthesize_line(text, mp3, voice=voice, elevenlabs_key=elevenlabs_key, elevenlabs_voice=elevenlabs_voice)
            if dur <= 0:
                continue
            for w in words:
                all_words.append({"word": w["word"], "start": round(cursor + w["start"], 3), "end": round(cursor + w["end"], 3)})
            padded = work_dir / f"pad_{idx:02d}.mp3"
            _run_cmd([
                "ffmpeg", "-y", "-i", str(mp3),
                "-af", f"apad=whole_dur={dur + 0.22:.3f},atrim=0:{dur + 0.22:.3f}",
                "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                str(padded),
            ], timeout=40)
            narr_files.append(padded)
            cursor += dur + 0.22

        report(3, 82, "Temiz ses dosyası (MP3) ve CapCut altyazısı (SRT) birleştiriliyor...")
        out_mp3 = output_dir / f"{out_id}.mp3"
        out_srt = output_dir / f"{out_id}.srt"
        tmp_ass = work_dir / "tmp.ass"

        if narr_files:
            clist = work_dir / "alist.txt"
            clist.write_text("\n".join(f"file '{_concat_escape(p)}'" for p in narr_files) + "\n", encoding="utf-8")
            _run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(clist), "-c", "copy", str(out_mp3)], timeout=40)
        build_ass_and_srt(all_words, tmp_ass, out_srt, lang=eff_lang)

        prune_old_files(output_dir, max_files=24)
        report(4, 100, "Prodüksiyon kiti hazır! (MP3 + SRT + Promptlar)")
        return {
            "video_path": None,
            "audio_path": out_mp3 if out_mp3.exists() else None,
            "srt_path": out_srt if out_srt.exists() else None,
            "prompts": _extract_scene_prompts(job),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


# ---------------------------------------------------------
# Full HD Video + Production Kit Pipeline
# ---------------------------------------------------------
def _compose_scene(
    bg_clip: Path,
    overlay_png: Path,
    out_mp4: Path,
    duration: float,
    sfx_path: Path | None,
    sfx_vol: float,
    narr_mp3: Path | None,
):
    inputs = ["-i", str(bg_clip), "-loop", "1", "-t", f"{duration:.3f}", "-i", str(overlay_png)]
    fp = [f"[0:v][1:v]overlay=0:0:shortest=1,setsar=1,fps={FPS},format=yuv420p[vout]"]
    astreams = []

    n_idx = 2
    if narr_mp3 and narr_mp3.exists():
        inputs += ["-i", str(narr_mp3)]
        fp.append(f"[{n_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume=1.18[anarr]")
        astreams.append("[anarr]")
        n_idx += 1
    if sfx_path and sfx_path.exists():
        inputs += ["-i", str(sfx_path)]
        fp.append(f"[{n_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={sfx_vol:.3f}[asfx]")
        astreams.append("[asfx]")
        n_idx += 1

    if not astreams:
        inputs += ["-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        fp.append(f"[{n_idx}:a]anull[aout]")
    elif len(astreams) == 1:
        fp.append(f"{astreams[0]}apad=whole_dur={duration:.3f},atrim=0:{duration:.3f}[aout]")
    else:
        fp.append(
            f"{''.join(astreams)}amix=inputs={len(astreams)}:duration=longest:dropout_transition=0:normalize=0,"
            f"apad=whole_dur={duration:.3f},atrim=0:{duration:.3f}[aout]"
        )

    _run_cmd([
        "ffmpeg", "-y", *inputs, "-filter_complex", ";".join(fp),
        "-map", "[vout]", "-map", "[aout]", "-t", f"{duration:.3f}",
        *X264_LOW_RAM, "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(out_mp4),
    ], err_prefix="Sahne birleştirme hatası", timeout=120)


def render_video(
    job: dict,
    data_dir: Path,
    out_id: str,
    voice: str = "en-US-AndrewNeural",
    lang: str = "en",
    music_vibe: str = "energetic",
    highlight_color: str = "gold",
    pixabay_key: str = "",
    pexels_key: str = "",
    elevenlabs_key: str = "",
    elevenlabs_voice: str = "",
    custom_music: str | None = None,
    fallback_clip: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict:
    def report(step_idx: int, pct: int, msg: str):
        if progress_cb:
            progress_cb(step_idx, pct, msg)

    mode = str(job.get("mode", "story")).lower()
    eff_lang = "tr" if (lang == "tr" or job.get("lang") == "tr" or (voice or "").startswith("tr-")) else "en"
    pxb_key = (pixabay_key or os.getenv("PIXABAY_API_KEY", "")).strip()
    pxl_key = (pexels_key or os.getenv("PEXELS_API_KEY", "")).strip()

    work_dir = data_dir / "work" / out_id
    if work_dir.exists():
        shutil.rmtree(work_dir, ignore_errors=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    flags_dir = data_dir / "assets" / "flags"
    photos_dir = data_dir / "assets" / "photos"
    clips_dir = data_dir / "assets" / "clips"
    output_dir = data_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        report(1, 12, "Ses efektleri ve arka plan müziği hazırlanıyor...")
        audio_assets = ensure_audio_assets(
            data_dir,
            music_vibe=job.get("music_vibe") or music_vibe,
            custom_music=custom_music,
        )
        try:
            music_vol = max(0.0, min(0.45, float(job.get("music_volume", 0.16))))
        except Exception:
            music_vol = 0.16

        scenes = job.get("scenes", [])
        if not scenes:
            raise RuntimeError("Video üretmek için en az 1 sahne gerekli.")

        scene_mp4s, voice_pads, all_words, cursor = [], [], [], 0.0
        used_media_ids: set[str] = set()

        for idx, sc in enumerate(scenes):
            base_pct = 18 + int((idx / max(len(scenes), 1)) * 58)
            report(2, base_pct, f"Sahne {idx + 1}/{len(scenes)}: HD stok video ve seslendirme hazırlanıyor...")

            text = (sc.get("narration") or "").strip()
            narr_mp3 = work_dir / f"narr_{idx:02d}.mp3"
            narr_dur, words = 0.0, []
            if text:
                _, narr_dur, words = synthesize_line(
                    text, narr_mp3, voice=voice,
                    elevenlabs_key=elevenlabs_key, elevenlabs_voice=elevenlabs_voice,
                )

            scene_dur = max(float(sc.get("duration", 0.0) or 0.0), narr_dur + (0.22 if text else 0.0), 1.8)
            for w in words:
                all_words.append({"word": w["word"], "start": round(cursor + w["start"], 3), "end": round(cursor + w["end"], 3)})

            vpad = work_dir / f"vpad_{idx:02d}.mp3"
            if text and narr_mp3.exists() and narr_dur > 0:
                _run_cmd([
                    "ffmpeg", "-y", "-i", str(narr_mp3),
                    "-af", f"apad=whole_dur={scene_dur:.3f},atrim=0:{scene_dur:.3f}",
                    "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", "-ac", "2",
                    str(vpad),
                ], timeout=40)
            else:
                _run_cmd([
                    "ffmpeg", "-y", "-f", "lavfi", "-t", f"{scene_dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo",
                    "-c:a", "libmp3lame", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                    str(vpad),
                ], timeout=40)
            voice_pads.append(vpad)

            query = sc.get("stock_query") or sc.get("photo_query") or sc.get("youtube_search") or job.get("title") or "cinematic city"
            bg_clip = fetch_scene_video(
                clips_dir=clips_dir,
                photos_dir=photos_dir,
                duration=scene_dur,
                query=query,
                pixabay_key=pxb_key,
                pexels_key=pxl_key,
                local_clip=sc.get("local_clip") or fallback_clip,
                used_ids=used_media_ids,
                scene_index=idx,
            )

            ov_png = work_dir / f"ov_{idx:02d}.png"
            st = sc.get("type", mode)
            flag_q = sc.get("country") or sc.get("logo_query")
            flag_path = fetch_flag_or_badge(flag_q, flags_dir) if flag_q else None

            if mode == "story":
                render_minimal_story_overlay(
                    ov_png,
                    tag=sc.get("category_tag") or job.get("series_tag", "STORY"),
                    headline=sc.get("headline") or job.get("title", ""),
                    badge=sc.get("badge", ""),
                    lang=eff_lang,
                    accent=ACCENT_MINT if sc.get("climax") else ACCENT_GOLD,
                )
            elif mode == "versus":
                l_inf, r_inf = job.get("left", {}), job.get("right", {})
                render_minimal_versus_overlay(
                    ov_png,
                    series_tag=job.get("series_tag", "VS"),
                    round_title=sc.get("round_title") or job.get("title", ""),
                    l_name=l_inf.get("name", "A"),
                    r_name=r_inf.get("name", "B"),
                    l_val=sc.get("left_value", ""),
                    r_val=sc.get("right_value", ""),
                    metric=sc.get("metric_label", ""),
                    winner=sc.get("winner", "none"),
                    score=sc.get("score_text", ""),
                    lang=eff_lang,
                )
            elif st == "clue":
                clues = job.get("clues", [])
                c_idx = max(1, min(int(sc.get("revealed_clues", idx + 1) or (idx + 1)), max(len(clues), 1)))
                c_obj = clues[c_idx - 1] if clues else {"label": "CLUE", "value": ""}
                render_minimal_quiz_overlay(
                    ov_png,
                    series_tag=job.get("series_tag", "QUIZ"),
                    clue_index=c_idx,
                    total_clues=max(len(clues), 4),
                    clue_label=c_obj.get("label", f"CLUE {c_idx}"),
                    clue_value=c_obj.get("value", ""),
                    lang=eff_lang,
                    countdown=sc.get("countdown", ""),
                    flag_path=flag_path if sc.get("show_logo") or sc.get("country") else None,
                )
            else:
                subj = sc.get("subject") or sc.get("player") or ""
                render_minimal_card_overlay(
                    ov_png,
                    series_tag=job.get("series_tag", "TOP 5"),
                    rank_badge=sc.get("rank_badge", ""),
                    subject=subj,
                    subtitle=sc.get("subtitle", ""),
                    stat_label=sc.get("stat_label", ""),
                    stat_value=sc.get("stat_value", ""),
                    flag_path=flag_path,
                    lang=eff_lang,
                    accent=ACCENT_GOLD if sc.get("accent") == "gold" else ACCENT_MINT,
                )

            sfx_key = sc.get("sfx", "reveal" if st == "reveal" else "whoosh")
            scene_out = work_dir / f"scene_{idx:02d}.mp4"
            _compose_scene(
                bg_clip, ov_png, scene_out, scene_dur,
                audio_assets.get(sfx_key),
                float(sc.get("sfx_volume", 0.55) or 0.55),
                narr_mp3 if (text and narr_dur > 0) else None,
            )
            scene_mp4s.append(scene_out)
            cursor += scene_dur
            gc.collect()

        report(3, 82, "Sahneler birleştiriliyor ve taşmayan altyazılar hazırlanıyor...")
        concat_txt = work_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{_concat_escape(p)}'" for p in scene_mp4s) + "\n", encoding="utf-8")
        merged = work_dir / "merged.mp4"
        _run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(merged)], timeout=60)

        out_mp3 = output_dir / f"{out_id}.mp3"
        vlist = work_dir / "vlist.txt"
        vlist.write_text("\n".join(f"file '{_concat_escape(p)}'" for p in voice_pads) + "\n", encoding="utf-8")
        _run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(vlist), "-c", "copy", str(out_mp3)], timeout=40)

        total_dur = max(1.0, get_media_duration(merged))
        ass_path = work_dir / "captions.ass"
        out_srt = output_dir / f"{out_id}.srt"
        build_ass_and_srt(all_words, ass_path, out_srt, highlight_hex=HIGHLIGHT_HEX.get(highlight_color, "00D0FF"), lang=eff_lang, margin_v=225)

        report(4, 92, "Final HD MP4 (720×1280) dışa aktarılıyor...")
        final_mp4 = output_dir / f"{out_id}.mp4"
        ass_esc = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        fade_st = max(0.5, total_dur - 1.2)
        _run_cmd([
            "ffmpeg", "-y", "-i", str(merged), "-stream_loop", "-1", "-i", str(audio_assets["music"]),
            "-filter_complex", (
                f"[0:v]ass='{ass_esc}'[vfinal];"
                f"[1:a]aresample=44100,aformat=channel_layouts=stereo,atrim=0:{total_dur:.3f},"
                f"volume={music_vol:.3f},afade=t=in:st=0:d=0.4,afade=t=out:st={fade_st:.2f}:d=1.1[music];"
                f"[0:a][music]amix=inputs=2:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[afinal]"
            ),
            "-map", "[vfinal]", "-map", "[afinal]", "-t", f"{total_dur:.3f}",
            *X264_LOW_RAM, "-movflags", "+faststart", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(final_mp4),
        ], err_prefix="Final render hatası", timeout=150)

        prune_old_files(output_dir, max_files=24)
        prune_old_files(clips_dir, max_files=18)
        gc.collect()
        report(4, 100, "Video ve prodüksiyon kiti hazır!")
        return {
            "video_path": final_mp4,
            "audio_path": out_mp3 if out_mp3.exists() else None,
            "srt_path": out_srt if out_srt.exists() else None,
            "prompts": _extract_scene_prompts(job),
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
        gc.collect()


# ---------------------------------------------------------
# 4 Clean Stock-Video-Optimized Presets
# ---------------------------------------------------------
PRESETS = {
    "suez": {
        "meta": {"id": "suez", "title": "Süveyş Kanalı'nı Kilitleyen Gemi", "category": "Lojistik • Belgesel", "lang": "en", "badge": "EN", "emoji": "🚢", "desc": "Tek bir geminin dünya ticaretini 6 gün nasıl durdurduğu."},
        "job": {
            "id": "ever_given_suez", "mode": "story", "lang": "en", "series_tag": "GLOBAL LOGISTICS", "title": "THE SHIP THAT STOPPED TRADE", "music_vibe": "documentary", "music_volume": 0.16,
            "scenes": [
                {"narration": "In March twenty twenty-one, a single four-hundred-meter cargo ship wedged itself diagonally across the Suez Canal.", "stock_query": "container ship ocean", "ai_prompt": "Aerial drone view of a massive container cargo ship stuck diagonally in a narrow desert canal, golden hour lighting, 9:16 vertical 4k", "badge": "MARCH 2021", "headline": "400 METERS • STUCK", "sfx": "impact"},
                {"narration": "Within hours, over four hundred ships were trapped in a massive floating traffic jam connecting Europe and Asia.", "stock_query": "cargo ships port aerial", "ai_prompt": "Hundreds of cargo ships waiting anchored in turquoise sea near a desert coastline, cinematic aerial shot, 9:16", "badge": "400+ SHIPS", "headline": "12% OF TRADE FROZEN", "sfx": "whoosh"},
                {"narration": "Every single hour the ship stayed stuck cost the global economy four hundred million dollars.", "stock_query": "shipping containers crane", "ai_prompt": "Busy international shipping port cranes and towering colorful containers at dusk, dramatic financial tension, 9:16", "badge": "$9.6B / DAY", "headline": "$400M EVERY HOUR", "sfx": "impact"},
                {"narration": "Six days later, a supermoon high tide helped tugboats pull it free—proving how fragile global supply chains really are.", "stock_query": "cargo ship sailing sea", "ai_prompt": "Massive container vessel sailing freely through sunlit ocean waves escorted by tugboats, epic cinematic shot, 9:16", "badge": "6 DAYS LATER", "headline": "HOW FRAGILE IS TRADE?", "sfx": "reveal"},
            ],
        },
    },
    "nvidia_apple": {
        "meta": {"id": "nvidia_apple", "title": "NVIDIA vs APPLE — 3 Trilyon $ Savaşı", "category": "Teknoloji • VS", "lang": "en", "badge": "EN", "emoji": "⚔️", "desc": "İki dev şirketin gelir, kâr marjı ve hisse patlaması kapışması."},
        "job": {
            "id": "nvidia_vs_apple", "mode": "versus", "lang": "en", "series_tag": "TECH GIANTS VS", "title": "NVIDIA VS APPLE", "music_vibe": "tech", "music_volume": 0.16,
            "left": {"name": "NVIDIA"},
            "right": {"name": "APPLE"},
            "scenes": [
                {"round_title": "ROUND 1 • ANNUAL SALES", "metric_label": "YEARLY REVENUE", "left_value": "$130B+", "right_value": "$391B", "winner": "right", "score_text": "NVIDIA 0 - 1 APPLE", "narration": "Nvidia versus Apple—who actually rules tech? Round one: annual revenue. Apple still towers with nearly four hundred billion dollars.", "stock_query": "modern glass tech office", "ai_prompt": "Sleek futuristic glass corporate headquarters surrounded by trees at sunset, cinematic aerial, 9:16", "sfx": "whoosh"},
                {"round_title": "ROUND 2 • MARGINS", "metric_label": "GROSS PROFIT MARGIN", "left_value": "75%", "right_value": "46%", "winner": "left", "score_text": "NVIDIA 1 - 1 APPLE", "narration": "Round two: profit margins. Nvidia's AI chips print cash at an insane seventy-five percent margin, tying the score.", "stock_query": "microchip circuit technology", "ai_prompt": "Macro cinematic glowing AI silicon microchip inside a dark neon server room, ultra detailed 4k, 9:16", "sfx": "impact"},
                {"round_title": "FINAL • 5-YEAR GROWTH", "metric_label": "STOCK SURGE", "left_value": "+2,200%", "right_value": "+240%", "winner": "left", "score_text": "WINNER: NVIDIA (2 - 1)", "narration": "Final round: five-year growth. Nvidia exploded over two thousand percent to power the AI revolution. Which stock would you buy? Comment below!", "stock_query": "stock market chart screen", "ai_prompt": "Glowing green financial stock chart skyrocketing upward on sleek dark glass trading screens, 9:16", "sfx": "reveal"},
            ],
        },
    },
    "cars": {
        "meta": {"id": "cars", "title": "Tarihin En Pahalı 5 Arabası", "category": "Otomobil • Top 5", "lang": "en", "badge": "EN", "emoji": "🏎️", "desc": "Rolls-Royce, Ferrari ve 143 milyon dolarlık rekor Mercedes."},
        "job": {
            "id": "top5_expensive_cars", "mode": "ranking", "lang": "en", "series_tag": "LUXURY CARS", "title": "MOST EXPENSIVE CARS", "music_vibe": "energetic", "music_volume": 0.16,
            "scenes": [
                {"type": "card", "rank_badge": "#5", "subject": "Rolls-Royce Boat Tail", "subtitle": "ROLLS-ROYCE • UK", "country": "uk", "stat_label": "PRICE", "stat_value": "$28M", "narration": "The five most expensive cars ever sold. Number five: the Rolls-Royce Boat Tail at twenty-eight million dollars.", "stock_query": "luxury car driving city", "ai_prompt": "Ultra luxury bespoke convertible parked by Mediterranean yacht harbor at golden hour, 9:16", "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#4", "subject": "Rolls-Royce Droptail", "subtitle": "LA ROSE NOIRE", "country": "uk", "stat_label": "PRICE", "stat_value": "$30M", "narration": "Number four: the Rolls-Royce Droptail, hand-built for thirty million dollars.", "stock_query": "luxury black sports car", "ai_prompt": "Dark crimson bespoke luxury roadster under moody studio spotlights, cinematic slow pan, 9:16", "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#3", "subject": "Ferrari 335 S Spider", "subtitle": "FERRARI • 1957", "country": "italy", "stat_label": "AUCTION", "stat_value": "$35.7M", "narration": "Number three: the nineteen fifty-seven Ferrari three-thirty-five S, sold for thirty-five point seven million.", "stock_query": "red classic sports car", "ai_prompt": "Vintage red 1950s Italian race car speeding along scenic coastal mountain road, film grain, 9:16", "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#2", "subject": "Ferrari 250 GTO", "subtitle": "FERRARI • 1962", "country": "italy", "stat_label": "AUCTION", "stat_value": "$51.7M", "narration": "Number two: the legendary Ferrari two-fifty GTO, fetching fifty-one point seven million dollars.", "stock_query": "red ferrari supercar road", "ai_prompt": "Classic red Ferrari coupe roaring through Italian cypress hills at sunset, cinematic tracking shot, 9:16", "sfx": "impact"},
                {"type": "card", "rank_badge": "#1", "subject": "Mercedes 300 SLR", "subtitle": "UHLENHAUT COUPE • 1955", "country": "germany", "stat_label": "RECORD", "stat_value": "$143M", "narration": "And number one: the nineteen fifty-five Mercedes three-hundred SLR—sold secretly for one hundred forty-three million dollars! Would you ever drive it?", "stock_query": "silver vintage sports car", "ai_prompt": "Iconic silver gullwing 1955 Mercedes coupe gleaming inside dramatic dark museum spotlight, 9:16", "sfx": "reveal", "accent": "gold"},
            ],
        },
    },
    "quiz_tr": {
        "meta": {"id": "quiz_tr", "title": "Bu Ülkeyi 4 İpucundan Tanı!", "category": "Genel Kültür • Quiz", "lang": "tr", "badge": "TR", "emoji": "❓", "desc": "4 kademeli ipucu, gerçek HD şehir görüntüleri ve 3-2-1 geri sayımlı Türkçe quiz."},
        "job": {
            "id": "ulkeyi_tahmin_et", "mode": "quiz", "lang": "tr", "series_tag": "ÜLKEYİ TAHMİN ET", "title": "%90 İLK İPUCUNDA BİLEMİYOR", "music_vibe": "energetic", "music_volume": 0.16,
            "clues": [
                {"label": "COĞRAFYA", "value": "14.000'den fazla adadan oluşur"},
                {"label": "ULAŞIM", "value": "Hızlı trenleri 1 dk bile gecikmez"},
                {"label": "KÜLTÜR", "value": "4 milyondan fazla otomat bulunur"},
                {"label": "SON İPUCU", "value": "Dünyanın en kalabalık başkenti"},
            ],
            "scenes": [
                {"type": "clue", "revealed_clues": 1, "narration": "Bu ülkeyi süren dolmadan bilebilir misin? İlk ipucu: tam on dört binden fazla adadan oluşuyor.", "stock_query": "ocean island aerial coast", "ai_prompt": "Dramatic aerial drone shot over volcanic green islands surrounded by deep blue Pacific ocean, 9:16", "sfx": "whoosh"},
                {"type": "clue", "revealed_clues": 2, "narration": "İkinci ipucu: hızlı tren ağında yıllık ortalama gecikme bir dakikanın bile altında.", "stock_query": "high speed train moving", "ai_prompt": "Sleek white bullet train gliding rapidly past snow-capped mountain at sunrise, 9:16", "sfx": "whoosh"},
                {"type": "clue", "revealed_clues": 3, "narration": "Üçüncü ipucu: sokaklarında dört milyondan fazla yiyecek ve içecek otomatı bulunuyor.", "stock_query": "neon city street night", "ai_prompt": "Vibrant rain-slicked Asian neon alley at night with glowing vending machines, cyberpunk mood, 9:16", "sfx": "tick"},
                {"type": "clue", "revealed_clues": 4, "country": "japan", "show_logo": True, "countdown": "3 • 2 • 1", "narration": "Ve son ipucu: başkenti dünyanın en kalabalık metropolü. Üç, iki, bir...", "stock_query": "tokyo city skyline night", "ai_prompt": "Breathtaking night aerial shot over glowing Tokyo skyscrapers and bustling crosswalk, 9:16", "sfx": "tick"},
                {"type": "reveal", "subject": "JAPONYA", "subtitle": "DOĞU ASYA • TOKYO", "country": "japan", "rank_badge": "CEVAP", "stat_label": "NÜFUS", "stat_value": "124 MİLYON", "narration": "Doğru cevap Japonya! Kaçıncı ipucunda bildin? Yorumlara yaz!", "stock_query": "mount fuji japan", "ai_prompt": "Iconic Mount Fuji framed by pink cherry blossoms and traditional pagoda at golden hour, 9:16", "sfx": "reveal", "accent": "gold"},
            ],
        },
    },
}
