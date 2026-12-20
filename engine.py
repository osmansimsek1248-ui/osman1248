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
import urllib.parse
import wave
from pathlib import Path
from typing import Callable

import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Render Free (512 MB RAM) optimized HD vertical output: 720x1280 @ 30fps
W, H = 720, 1280
SCALE = 2.0 / 3.0
FPS = 30
SR = 44100

# Strict low-RAM x264 flags (keeps FFmpeg peak RAM under ~60 MB instead of 400+ MB)
X264_LOW_RAM = [
    "-threads", "1",
    "-c:v", "libx264",
    "-preset", "ultrafast",
    "-crf", "22",
    "-x264-params", "rc-lookahead=8:ref=1:bframes=0:sync-lookahead=0:threads=1",
    "-pix_fmt", "yuv420p",
]

HEADERS = {
    "User-Agent": "ViralShortsStudio/4.2 (Low-RAM Cloud Edition)"
}
THESPORTSDB_BASE = "https://www.thesportsdb.com/api/v1/json/3"

BG_GLASS = (12, 16, 26, 224)
BG_GLASS_LIGHT = (24, 31, 48, 218)
BORDER_SUBTLE = (255, 255, 255, 42)
ACCENT_GOLD = (255, 212, 0, 255)
ACCENT_MINT = (0, 245, 160, 255)
ACCENT_RED = (239, 68, 68, 255)
WHITE = (255, 255, 255, 255)
MUTED = (182, 192, 212, 255)

# ASS uses BGR hex
HIGHLIGHT_HEX = {
    "gold": "00D4FF",
    "mint": "A0F500",
    "cyan": "FFE500",
    "red": "4444FF",
}


def _s(v: int | float) -> int:
    return int(round(v * SCALE))


def _box(x0: int, y0: int, x1: int, y1: int) -> tuple[int, int, int, int]:
    return (_s(x0), _s(y0), _s(x1), _s(y1))


# ---------------------------------------------------------
# Helpers
# ---------------------------------------------------------
def slugify(text: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", str(text).strip().lower()).strip("_")
    return s[:60] or "video"


def _upper(text: str) -> str:
    t = str(text or "")
    return t.replace("i", "İ").replace("ı", "I").upper() if any(c in t for c in "çğıöşüÇĞİÖŞÜ") else t.upper()


def _run_cmd(cmd: list[str], err_prefix: str = "İşlem hatası", timeout: int = 120):
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=timeout)
    if res.returncode != 0:
        raise RuntimeError(f"{err_prefix}: {(res.stderr or '')[-450:]}")
    return res


def get_media_duration(path: Path) -> float:
    res = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(path)],
        capture_output=True, text=True, check=True, timeout=20,
    )
    return float(res.stdout.strip())


# ---------------------------------------------------------
# Low-RAM Audio FX & Music Synthesizer (float32, compact loops)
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
    dur = 0.40
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    noise = np.random.default_rng(42).normal(0, 1, len(t)).astype(np.float32)
    env = np.sin(np.pi * (t / dur)) ** 1.7
    low = _lowpass(noise, 1800) - _lowpass(noise, 240)
    sub = np.sin(2 * np.pi * (140 * np.exp(-3.5 * t)) * t) * np.exp(-8 * t) * 0.55
    sig = (low * env * 1.4) + sub
    _save_wav(path, np.stack([sig * np.linspace(1.0, 0.7, len(t), dtype=np.float32), sig * np.linspace(0.7, 1.0, len(t), dtype=np.float32)], axis=1))


def _gen_impact(path: Path):
    dur = 0.80
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    rng = np.random.default_rng(7)
    freq = 34.0 + 65.0 * np.exp(-9.0 * t)
    sub = np.sin(2.0 * np.pi * np.cumsum(freq) / SR) * np.exp(-3.2 * t) * 0.95
    click = _lowpass(rng.normal(0, 1, len(t)).astype(np.float32), 2600) * np.exp(-42.0 * t) * 0.75
    tail = _lowpass(rng.normal(0, 1, len(t)).astype(np.float32), 550) * np.exp(-4.5 * t) * 0.28
    sig = np.tanh((sub + click + tail) * 1.35)
    _save_wav(path, np.stack([sig, sig], axis=1))


def _gen_tick(path: Path):
    dur = 0.14
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    tone = (
        np.sin(2 * np.pi * 1320 * t) * 0.65
        + np.sin(2 * np.pi * 2640 * t) * 0.28
        + np.sin(2 * np.pi * 660 * t) * 0.20
    ) * np.exp(-32.0 * t)
    _save_wav(path, np.stack([tone, tone], axis=1))


def _gen_reveal(path: Path):
    dur = 1.10
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    freq = 38.0 + 55.0 * np.exp(-10.0 * t)
    sub = np.sin(2.0 * np.pi * np.cumsum(freq) / SR) * np.exp(-3.8 * t) * 0.85
    chord = (
        np.sin(2 * np.pi * 440.0 * t) * 0.35
        + np.sin(2 * np.pi * 554.37 * t) * 0.25
        + np.sin(2 * np.pi * 659.25 * t) * 0.25
        + np.sin(2 * np.pi * 880.0 * t) * 0.18
    ) * np.exp(-2.6 * t) * (1.0 - np.exp(-60.0 * t))
    sig = np.tanh((sub + chord) * 1.15)
    _save_wav(path, np.stack([sig, sig], axis=1))


def _gen_beat(path: Path, bpm: int, chord_roots: list[float], kick_steps: set[int], seed: int = 101):
    # Seamless 4-bar loop (saves RAM, FFmpeg loops it smoothly)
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
        pulse = 0.58 + 0.42 * np.sin(2 * np.pi * (bpm / 30.0) * lt)
        pad = (
            np.sin(2 * np.pi * root * lt) * 0.34
            + np.sin(2 * np.pi * root * 2.0 * lt) * 0.16
            + np.sin(2 * np.pi * root * 3.0 * lt) * 0.08
            + np.sin(2 * np.pi * root * 2.378 * lt) * 0.06
        ) * pulse
        env = np.minimum(1.0, lt * 10.0) * np.minimum(1.0, ((s1 - s0) / SR - lt) * 10.0)
        mix_l[s0:s1] += pad * env * 0.46
        mix_r[s0:s1] += pad * env * 0.46

    kick_t = np.linspace(0, 0.22, int(SR * 0.22), endpoint=False, dtype=np.float32)
    kick_freq = 42.0 + 115.0 * np.exp(-26.0 * kick_t)
    kick = np.sin(2 * np.pi * np.cumsum(kick_freq) / SR) * np.exp(-12.0 * kick_t) * 0.68

    snare_t = np.linspace(0, 0.14, int(SR * 0.14), endpoint=False, dtype=np.float32)
    snare_noise = _lowpass(rng.normal(0, 1, len(snare_t)).astype(np.float32), 4200) - _lowpass(rng.normal(0, 1, len(snare_t)).astype(np.float32), 600)
    snare = (snare_noise * np.exp(-24.0 * snare_t) * 0.30) + (
        np.sin(2 * np.pi * 185 * snare_t) * np.exp(-30.0 * snare_t) * 0.18
    )

    hat_t = np.linspace(0, 0.045, int(SR * 0.045), endpoint=False, dtype=np.float32)
    hat_raw = rng.normal(0, 1, len(hat_t)).astype(np.float32)
    hat = (hat_raw - _lowpass(hat_raw, 6500)) * np.exp(-65.0 * hat_t) * 0.14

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
            vel = 0.95 if bar_step % 4 == 2 else 0.50
            end = min(n_samples, pos + len(hat))
            pan_l = 0.85 if bar_step % 4 == 0 else 1.15
            mix_l[pos:end] += hat[: end - pos] * vel * pan_l
            mix_r[pos:end] += hat[: end - pos] * vel * (2.0 - pan_l)

    _save_wav(path, np.tanh(np.stack([mix_l, mix_r], axis=1) * 0.92))
    del mix_l, mix_r
    gc.collect()


def ensure_audio_assets(data_dir: Path, music_vibe: str = "energetic", custom_music: str | None = None) -> dict:
    sfx_dir = data_dir / "assets" / "sfx"
    music_dir = data_dir / "assets" / "music"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    music_dir.mkdir(parents=True, exist_ok=True)

    files = {
        "whoosh": sfx_dir / "whoosh.wav",
        "impact": sfx_dir / "impact.wav",
        "tick": sfx_dir / "tick.wav",
        "reveal": sfx_dir / "reveal.wav",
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
        "energetic": (music_dir / "beat_energetic_v2.wav", 126, [73.42, 73.42, 58.27, 65.41], {0, 6, 8, 14}, 101),
        "documentary": (music_dir / "beat_documentary_v2.wav", 98, [65.41, 55.00, 58.27, 49.00], {0, 10}, 202),
        "tech": (music_dir / "beat_tech_v2.wav", 114, [82.41, 73.42, 65.41, 73.42], {0, 4, 8, 12}, 303),
    }
    m_path, bpm, roots, kicks, seed = vibes.get(music_vibe, vibes["energetic"])
    if not m_path.exists():
        _gen_beat(m_path, bpm=bpm, chord_roots=roots, kick_steps=kicks, seed=seed)

    files["music"] = Path(custom_music) if (custom_music and Path(custom_music).exists()) else m_path
    gc.collect()
    return files


# ---------------------------------------------------------
# Real Media Fetcher (Photos + Logos for ANY Topic — Memory Capped)
# ---------------------------------------------------------
def _download_image(url: str, timeout: int = 12) -> Image.Image | None:
    if not url:
        return None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=timeout)
        resp.raise_for_status()
        if len(resp.content) > 8_000_000:
            return None
        img = Image.open(io.BytesIO(resp.content)).convert("RGBA")
        # Downscale huge photos immediately to protect 512 MB RAM
        if img.width > 1200 or img.height > 1200:
            img.thumbnail((1200, 1200), Image.Resampling.LANCZOS)
        return img
    except Exception:
        return None


def _clean_cutout_edges(img: Image.Image) -> Image.Image:
    arr = np.array(img.convert("RGBA"), dtype=np.uint8)
    r, g, b, a = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2], arr[:, :, 3]
    arr[(r > 235) & (g > 235) & (b > 235) & (a > 0) & (a < 210), 3] = 0
    out = Image.fromarray(arr, "RGBA")
    bbox = out.getbbox()
    return out.crop(bbox) if bbox else out


def _wikipedia_main_image(query: str, lang: str = "en") -> Image.Image | None:
    if not query:
        return None
    try:
        s_resp = requests.get(
            f"https://{lang}.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": query, "srlimit": 3, "format": "json"},
            headers=HEADERS,
            timeout=10,
        )
        s_resp.raise_for_status()
        for hit in (s_resp.json().get("query", {}).get("search") or []):
            title = hit.get("title")
            if not title:
                continue
            encoded = urllib.parse.quote(title.replace(" ", "_"))
            p_resp = requests.get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{encoded}", headers=HEADERS, timeout=10)
            if p_resp.status_code != 200:
                continue
            data = p_resp.json()
            # Prefer thumbnail first to avoid downloading giant 20MB originals
            url = (data.get("thumbnail") or {}).get("source") or (data.get("originalimage") or {}).get("source")
            if not url or url.lower().endswith(".svg"):
                continue
            # Ask Wikipedia thumbnailer for crisp 900px wide copy
            url = re.sub(r"/\d+px-", "/900px-", url)
            img = _download_image(url)
            if img and img.width >= 220 and img.height >= 160:
                return img
    except Exception:
        return None
    return None


def _wikimedia_search_image(query: str, prefer_png: bool = False, min_width: int = 320) -> Image.Image | None:
    if not query:
        return None
    try:
        resp = requests.get(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "format": "json",
                "generator": "search",
                "gsrsearch": f"filetype:bitmap {query}",
                "gsrnamespace": 6,
                "gsrlimit": 6,
                "prop": "imageinfo",
                "iiprop": "url|mime|size",
                "iiurlwidth": 900,
            },
            headers=HEADERS,
            timeout=12,
        )
        resp.raise_for_status()
        pages = resp.json().get("query", {}).get("pages", {})
        cands = []
        for p in pages.values():
            info = (p.get("imageinfo") or [{}])[0]
            mime = info.get("mime", "")
            url = info.get("thumburl") or info.get("url")
            if not url or "svg" in mime or "tiff" in mime:
                continue
            if info.get("width", 0) < min_width or info.get("height", 0) < 160:
                continue
            score = (4 if (prefer_png and "png" in mime) else 0) + (2 if info.get("width", 0) >= 600 else 0)
            cands.append((score, url))
        cands.sort(key=lambda x: x[0], reverse=True)
        for _, url in cands[:3]:
            img = _download_image(url)
            if img:
                return img
    except Exception:
        return None
    return None


def _prepare_card_image(img: Image.Image) -> Image.Image:
    arr = np.array(img.convert("RGBA"))
    if np.mean(arr[:, :, 3] < 20) > 0.08:
        return _clean_cutout_edges(img)
    target_w, target_h = _s(820), _s(740)
    scale = max(target_w / max(img.width, 1), target_h / max(img.height, 1))
    nw, nh = int(img.width * scale), int(img.height * scale)
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    left = (nw - target_w) // 2
    top = max(0, int((nh - target_h) * 0.22))
    cropped = resized.crop((left, top, left + target_w, top + target_h))
    mask = Image.new("L", (target_w, target_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, target_w, target_h), radius=_s(42), fill=255)
    cropped.putalpha(mask)
    return cropped


def fetch_logo(name: str | None, cache_dir: Path) -> Path | None:
    if not name or not str(name).strip():
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"{slugify(name)}.png"
    if cached.exists():
        return cached

    for q in (f"{name} logo", f"{name} emblem", f"{name} flag"):
        img = _wikimedia_search_image(q, prefer_png=True, min_width=140)
        if img:
            out = _clean_cutout_edges(img)
            out.thumbnail((320, 320), Image.Resampling.LANCZOS)
            out.save(cached, "PNG")
            return cached

    try:
        resp = requests.get(f"{THESPORTSDB_BASE}/searchteams.php?t={urllib.parse.quote(name)}", headers=HEADERS, timeout=8)
        if resp.status_code == 200:
            for team in (resp.json().get("teams") or []):
                url = team.get("strBadge") or team.get("strTeamBadge") or team.get("strLogo")
                img = _download_image(url)
                if img:
                    out = _clean_cutout_edges(img)
                    out.thumbnail((320, 320), Image.Resampling.LANCZOS)
                    out.save(cached, "PNG")
                    return cached
    except Exception:
        pass
    return None


def fetch_subject_photo(
    name: str | None,
    cache_dir: Path,
    search_hint: str | None = None,
    custom_url: str | None = None,
    for_background: bool = False,
) -> Path | None:
    query = (search_hint or name or "").strip()
    if not query and not custom_url:
        return None
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached = cache_dir / f"{'bg_' if for_background else 'card_'}{slugify(query or custom_url)}.jpg" if for_background else cache_dir / f"card_{slugify(query or custom_url)}.png"
    if cached.exists():
        return cached

    def _save(img: Image.Image) -> Path:
        if for_background:
            rgb = img.convert("RGB")
            rgb.thumbnail((960, 1440), Image.Resampling.LANCZOS)
            rgb.save(cached, "JPEG", quality=88)
        else:
            out = _prepare_card_image(img)
            out.save(cached, "PNG")
        return cached

    if custom_url:
        img = _download_image(custom_url)
        if img:
            return _save(img)

    if not for_background and name:
        try:
            resp = requests.get(f"{THESPORTSDB_BASE}/searchplayers.php?p={urllib.parse.quote(name)}", headers=HEADERS, timeout=7)
            if resp.status_code == 200:
                for p in (resp.json().get("player") or []):
                    url = p.get("strCutout") or p.get("strRender")
                    img = _download_image(url)
                    if img:
                        out = _clean_cutout_edges(img)
                        out.thumbnail((640, 640), Image.Resampling.LANCZOS)
                        out.save(cached, "PNG")
                        return cached
        except Exception:
            pass

    for q_try in (name, query):
        if q_try:
            img = _wikipedia_main_image(q_try, lang="en")
            if img:
                return _save(img)

    img = _wikimedia_search_image(query, prefer_png=False, min_width=360)
    if img:
        return _save(img)

    img = _wikipedia_main_image(query, lang="tr")
    if img:
        return _save(img)
    return None


# ---------------------------------------------------------
# Video Clips + Low-RAM Ken Burns Fallback (720x1280 @ 30fps)
# ---------------------------------------------------------
def _time_to_sec(t) -> float:
    if isinstance(t, (int, float)):
        return float(t)
    parts = [float(p) for p in str(t).strip().split(":")]
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0]


def _sec_to_ts(sec: float) -> str:
    s = max(0.0, float(sec))
    m, rem = divmod(s, 60.0)
    h, m = divmod(m, 60.0)
    return f"{int(h):02d}:{int(m):02d}:{rem:05.2f}"


def _make_ken_burns_clip(photo_path: Path, out_mp4: Path, duration: float, dark_bg_mode: bool, zoom_dir: str = "in") -> Path | None:
    frames = max(30, int(round(duration * FPS)))
    z_expr = f"max(1.0,1.14-0.14*on/{frames})" if zoom_dir == "out" else f"min(1.14,1.0+0.14*on/{frames})"
    # Compact pre-scale (840x1492) keeps zoompan memory tiny (~25 MB)
    vf = [
        "scale=840:1492:force_original_aspect_ratio=increase",
        "crop=840:1492",
        f"zoompan=z='{z_expr}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d={frames}:s={W}x{H}:fps={FPS}",
    ]
    if dark_bg_mode:
        vf += ["eq=brightness=-0.30:contrast=1.08:saturation=0.82"]
    else:
        vf += ["eq=contrast=1.06:saturation=1.10:brightness=-0.03"]

    try:
        _run_cmd([
            "ffmpeg", "-y",
            "-i", str(photo_path),
            "-f", "lavfi", "-t", f"{duration:.3f}", "-i", "anullsrc=r=44100:cl=stereo",
            "-vf", ",".join(vf),
            "-t", f"{duration:.3f}",
            *X264_LOW_RAM,
            "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
            str(out_mp4),
        ], timeout=90)
        return out_mp4
    except Exception:
        return None


def fetch_scene_footage(
    clips_dir: Path,
    photos_dir: Path,
    duration: float,
    local_clip: str | None = None,
    youtube_url: str | None = None,
    youtube_search: str | None = None,
    photo_fallback_query: str | None = None,
    start_time: float | str = 15,
    dark_bg_mode: bool = False,
    scene_index: int = 0,
) -> Path | None:
    clips_dir.mkdir(parents=True, exist_ok=True)
    start_sec = _time_to_sec(start_time)
    dur = max(1.0, float(duration))

    key = hashlib.md5(f"v2|{local_clip}|{youtube_url}|{youtube_search}|{photo_fallback_query}|{start_sec:.1f}|{dur:.2f}|{dark_bg_mode}".encode()).hexdigest()[:12]
    final_clip = clips_dir / f"seg_{key}.mp4"
    if final_clip.exists() and final_clip.stat().st_size > 10_000:
        return final_clip

    raw_source: Path | None = Path(local_clip) if (local_clip and Path(local_clip).exists()) else None

    if raw_source is None and (youtube_url or youtube_search):
        yt_dlp = shutil.which("yt-dlp")
        if yt_dlp:
            targets = [t for t in (youtube_url, f"ytsearch1:{youtube_search}" if youtube_search else None) if t]
            raw_hash = hashlib.md5(f"{youtube_url}|{youtube_search}|{start_sec:.1f}|{dur:.1f}".encode()).hexdigest()[:10]
            raw_path = clips_dir / f"raw_{raw_hash}.mp4"
            if raw_path.exists() and raw_path.stat().st_size > 10_000:
                raw_source = raw_path
            else:
                section = f"*{_sec_to_ts(start_sec)}-{_sec_to_ts(start_sec + dur + 2.0)}"
                for target in targets:
                    try:
                        _run_cmd([
                            yt_dlp, "--no-playlist", "--match-filter", "duration < 600",
                            "-f", "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/best[height<=720][ext=mp4]/best[height<=720]",
                            "--merge-output-format", "mp4",
                            "--download-sections", section,
                            "--force-keyframes-at-cuts",
                            "--extractor-args", "youtube:player_client=android_vr,android,web",
                            "-o", str(raw_path), target,
                        ], timeout=30)
                        if raw_path.exists() and raw_path.stat().st_size > 10_000:
                            raw_source = raw_path
                            break
                    except Exception:
                        pass

    if raw_source is not None:
        vf = [
            f"scale=-2:{H}:force_original_aspect_ratio=increase",
            f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2",
            f"fps={FPS}",
        ]
        if dark_bg_mode:
            vf += ["eq=brightness=-0.30:contrast=1.08:saturation=0.82"]
        else:
            vf += ["eq=contrast=1.06:saturation=1.12:brightness=-0.03"]

        seek = ["-ss", f"{start_sec:.2f}"] if local_clip else []
        try:
            _run_cmd([
                "ffmpeg", "-y", *seek, "-stream_loop", "-1", "-i", str(raw_source),
                "-t", f"{dur:.3f}", "-vf", ",".join(vf),
                *X264_LOW_RAM,
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                str(final_clip),
            ], timeout=90)
            return final_clip
        except Exception:
            pass

    q_photo = photo_fallback_query or youtube_search
    if q_photo:
        photo = fetch_subject_photo(q_photo, photos_dir, search_hint=q_photo, for_background=True)
        if photo and photo.exists():
            kb = _make_ken_burns_clip(photo, final_clip, dur, dark_bg_mode, "in" if scene_index % 2 == 0 else "out")
            if kb:
                return kb
    return None


# ---------------------------------------------------------
# Voice (Free Edge-TTS EN/TR + Optional ElevenLabs)
# ---------------------------------------------------------
async def _edge_tts(text: str, out_mp3: Path, voice: str, rate: str = "+6%") -> list[dict]:
    import edge_tts

    comm = edge_tts.Communicate(text, voice=voice, rate=rate, boundary="WordBoundary")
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


def synthesize_line(text: str, out_mp3: Path, voice: str, elevenlabs_key: str = "", elevenlabs_voice: str = "") -> tuple[Path, float, list[dict]]:
    text = (text or "").strip()
    if not text:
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
            for ch, st, en in zip(al.get("characters") or [], al.get("character_start_times_seconds") or [], al.get("character_end_times_seconds") or []):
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

    words = asyncio.run(_edge_tts(text, out_mp3, voice=voice or "en-US-AndrewNeural"))
    dur = get_media_duration(out_mp3)
    if not words and dur > 0:
        toks = text.split()
        step = dur / max(len(toks), 1)
        words = [{"word": t, "start": round(i * step, 3), "end": round((i + 1) * step, 3)} for i, t in enumerate(toks)]
    return out_mp3, dur, words


# ---------------------------------------------------------
# Broadcast Overlays (Scaled Cleanly to 720x1280 for Low RAM)
# ---------------------------------------------------------
def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont:
    scaled = max(12, _s(size))
    paths = (
        ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf", "/System/Library/Fonts/Supplemental/Arial Bold.ttf"]
        if bold
        else ["/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf", "/System/Library/Fonts/Supplemental/Arial.ttf"]
    )
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=scaled)
            except Exception:
                continue
    return ImageFont.load_default()


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w_1080: int, start_sz: int, min_sz: int = 22, bold: bool = True):
    max_w = _s(max_w_1080)
    sz = start_sz
    while sz >= min_sz:
        f = _load_font(sz, bold=bold)
        bb = draw.textbbox((0, 0), text, font=f)
        if (bb[2] - bb[0]) <= max_w:
            return f
        sz -= 3
    return _load_font(min_sz, bold=bold)


def _paste_contain(canvas: Image.Image, img_path: Path | None, box_1080: tuple[int, int, int, int], shadow: bool = True):
    if not img_path or not Path(img_path).exists():
        return
    with Image.open(img_path) as raw:
        img = raw.convert("RGBA")
    x0, y0, x1, y1 = _box(*box_1080)
    bw, bh = x1 - x0, y1 - y0
    scale = min(bw / max(img.width, 1), bh / max(img.height, 1))
    nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    px, py = x0 + (bw - nw) // 2, y0 + (bh - nh) // 2
    if shadow:
        pad = _s(18)
        sh = Image.new("RGBA", (nw + pad * 2, nh + pad * 2), (0, 0, 0, 0))
        sh.paste(Image.new("RGBA", (nw, nh), (0, 0, 0, 165)), (pad, pad + _s(4)), mask=resized.split()[3])
        canvas.alpha_composite(sh.filter(ImageFilter.GaussianBlur(_s(10))), (px - pad, py - pad + _s(2)))
    canvas.alpha_composite(resized, (px, py))


def _draw_gradients(canvas: Image.Image, top_h_1080: int = 420, top_a: int = 185, bot_h_1080: int = 620, bot_a: int = 220):
    top_h, bot_h = _s(top_h_1080), _s(bot_h_1080)
    tg = Image.new("RGBA", (W, top_h), (0, 0, 0, 0))
    td = ImageDraw.Draw(tg)
    for y in range(top_h):
        td.line([(0, y), (W, y)], fill=(6, 9, 16, int(top_a * ((1.0 - y / top_h) ** 1.6))))
    canvas.alpha_composite(tg, (0, 0))

    bg = Image.new("RGBA", (W, bot_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bg)
    for y in range(bot_h):
        bd.line([(0, y), (W, y)], fill=(6, 9, 16, int(bot_a * ((y / bot_h) ** 1.5))))
    canvas.alpha_composite(bg, (0, H - bot_h))


def render_story_overlay(out_png: Path, category: str, title: str, badge: str = "", headline: str = "", logo: Path | None = None, accent=ACCENT_GOLD):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_gradients(canvas, 410, 185, 580, 215)
    draw = ImageDraw.Draw(canvas)

    x0, y0, x1, y1 = 80, 108, 1000, 230
    draw.rounded_rectangle(_box(x0, y0, x1, y1), radius=_s(24), fill=BG_GLASS, outline=BORDER_SUBTLE, width=2)
    tx = x0 + 30
    if logo and Path(logo).exists():
        _paste_contain(canvas, logo, (x0 + 22, y0 + 18, x0 + 106, y1 - 18), shadow=False)
        tx = x0 + 124

    rb = x1 - 24
    if badge:
        bt = _upper(badge)
        fb = _fit_font(draw, bt, 220, 30, 20)
        bb = draw.textbbox((0, 0), bt, font=fb)
        bw_1080 = int((bb[2] - bb[0]) / SCALE) + 40
        bx0 = x1 - bw_1080 - 18
        draw.rounded_rectangle(_box(bx0, y0 + 22, x1 - 18, y1 - 22), radius=_s(14), fill=ACCENT_RED)
        draw.text((_s(bx0 + 20), _s(y0 + 42)), bt, font=fb, fill=WHITE)
        rb = bx0 - 20

    draw.text((_s(tx), _s(y0 + 20)), _upper(category or "STORY"), font=_load_font(22), fill=accent)
    ft = _fit_font(draw, _upper(title), max(220, rb - tx), 40, 24)
    draw.text((_s(tx), _s(y0 + 54)), _upper(title), font=ft, fill=WHITE)

    if headline:
        hl = _upper(headline)
        fhl = _fit_font(draw, hl, 860, 38, 24)
        hb = draw.textbbox((0, 0), hl, font=fhl)
        hw = hb[2] - hb[0]
        draw.rounded_rectangle(((W - hw) // 2 - _s(28), _s(254), (W + hw) // 2 + _s(28), _s(320)), radius=_s(14), fill=(10, 14, 22, 215), outline=accent, width=2)
        draw.text(((W - hw) // 2, _s(266)), hl, font=fhl, fill=accent)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def render_ranking_overlay(out_png: Path, series_tag: str, subject: str, subtitle: str, rank: str = "", stat_l: str = "", stat_v: str = "", sub_stats=None, img: Path | None = None, logo: Path | None = None, accent=ACCENT_MINT):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_gradients(canvas, 400, 185, 780, 240)
    draw = ImageDraw.Draw(canvas)

    tag = _upper(series_tag or "TOP 5")
    ft = _load_font(28)
    tb = draw.textbbox((0, 0), tag, font=ft)
    draw.rounded_rectangle((_s(76), _s(108), _s(132) + (tb[2] - tb[0]), _s(162)), radius=_s(14), fill=BG_GLASS, outline=accent, width=2)
    draw.text((_s(104), _s(119)), tag, font=ft, fill=accent)

    if rank:
        rk = _upper(rank)
        fr = _load_font(54)
        rb = draw.textbbox((0, 0), rk, font=fr)
        rw = rb[2] - rb[0]
        draw.rounded_rectangle((W - _s(76) - rw - _s(54), _s(96), W - _s(76), _s(184)), radius=_s(20), fill=accent)
        draw.text((W - _s(76) - rw - _s(27), _s(108)), rk, font=fr, fill=(10, 14, 22, 255))

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(glow).ellipse(_box(190, 250, 890, 950), fill=(accent[0], accent[1], accent[2], 52))
    canvas.alpha_composite(glow.filter(ImageFilter.GaussianBlur(_s(50))), (0, 0))

    _paste_contain(canvas, img, (110, 225, 970, 995), shadow=True)
    if logo and Path(logo).exists():
        draw.rounded_rectangle(_box(800, 235, 985, 420), radius=_s(28), fill=BG_GLASS, outline=BORDER_SUBTLE, width=2)
        _paste_contain(canvas, logo, (824, 259, 961, 396), shadow=True)

    py0 = 1010
    draw.rounded_rectangle(_box(72, py0, 1008, 1370), radius=_s(30), fill=BG_GLASS, outline=accent, width=2)
    draw.text((_s(112), _s(py0 + 30)), _upper(subtitle), font=_load_font(26), fill=accent)
    draw.text((_s(112), _s(py0 + 68)), _upper(subject), font=_fit_font(draw, _upper(subject), 856, 64, 34), fill=WHITE)

    ry0 = py0 + 168
    if stat_l and stat_v:
        draw.rounded_rectangle(_box(112, ry0, 470, ry0 + 150), radius=_s(20), fill=accent)
        draw.text((_s(138), _s(ry0 + 20)), _upper(stat_l), font=_load_font(23), fill=(14, 18, 28, 220))
        draw.text((_s(138), _s(ry0 + 58)), _upper(stat_v), font=_fit_font(draw, _upper(stat_v), 310, 54, 30), fill=(10, 14, 22, 255))

    if sub_stats:
        bx = 494 if (stat_l and stat_v) else 112
        cols = min(len(sub_stats), 2)
        cw = (968 - bx - (cols - 1) * 20) // cols
        for i, (k, v) in enumerate(sub_stats[:2]):
            cx0 = bx + i * (cw + 20)
            draw.rounded_rectangle(_box(cx0, ry0, cx0 + cw, ry0 + 150), radius=_s(20), fill=BG_GLASS_LIGHT, outline=BORDER_SUBTLE, width=2)
            draw.text((_s(cx0 + 22), _s(ry0 + 24)), _upper(k), font=_load_font(21), fill=MUTED)
            draw.text((_s(cx0 + 22), _s(ry0 + 66)), _upper(v), font=_fit_font(draw, _upper(v), cw - 36, 38, 22), fill=WHITE)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def render_quiz_overlay(out_png: Path, series_tag: str, title: str, clues: list[dict], revealed: int, logo: Path | None = None, show_logo: bool = False, countdown: str = ""):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_gradients(canvas, 440, 200, 640, 225)
    draw = ImageDraw.Draw(canvas)

    tag = _upper(series_tag or "QUIZ")
    ft = _load_font(28)
    tb = draw.textbbox((0, 0), tag, font=ft)
    tw = tb[2] - tb[0]
    draw.rounded_rectangle(((W - tw) // 2 - _s(28), _s(108), (W + tw) // 2 + _s(28), _s(158)), radius=_s(14), fill=ACCENT_GOLD)
    draw.text(((W - tw) // 2, _s(117)), tag, font=ft, fill=(12, 15, 22, 255))

    tt = _upper(title)
    ftt = _fit_font(draw, tt, 920, 62, 36)
    ttb = draw.textbbox((0, 0), tt, font=ftt)
    draw.text(((W - (ttb[2] - ttb[0])) // 2, _s(184)), tt, font=ftt, fill=WHITE)

    sy = 320
    if show_logo and logo and Path(logo).exists():
        draw.rounded_rectangle(_box(430, 290, 650, 500), radius=_s(28), fill=BG_GLASS, outline=ACCENT_MINT, width=2)
        _paste_contain(canvas, logo, (458, 316, 622, 474), shadow=True)
        sy = 535

    for idx, clue in enumerate(clues[:4]):
        cy0 = sy + idx * 156
        cy1 = cy0 + 132
        if idx < revealed:
            latest = idx == revealed - 1
            draw.rounded_rectangle(_box(84, cy0, 996, cy1), radius=_s(22), fill=BG_GLASS, outline=ACCENT_GOLD if latest else BORDER_SUBTLE, width=2)
            draw.rounded_rectangle(_box(110, cy0 + 28, 186, cy1 - 28), radius=_s(14), fill=ACCENT_GOLD if latest else (42, 52, 74, 255))
            fn = _load_font(38)
            nb = draw.textbbox((0, 0), f"0{idx + 1}", font=fn)
            draw.text((_s(148) - (nb[2] - nb[0]) // 2, _s(cy0 + 44)), f"0{idx + 1}", font=fn, fill=(12, 15, 22, 255) if latest else WHITE)
            draw.text((_s(216), _s(cy0 + 22)), _upper(clue.get("label", "")), font=_load_font(23), fill=MUTED)
            val = str(clue.get("value", ""))
            draw.text((_s(216), _s(cy0 + 58)), val, font=_fit_font(draw, val, 740, 42, 26), fill=WHITE)
        else:
            draw.rounded_rectangle(_box(84, cy0, 996, cy1), radius=_s(22), fill=(14, 18, 28, 145), outline=(255, 255, 255, 18), width=2)
            draw.text((_s(216), _s(cy0 + 46)), f"0{idx + 1}  •  • • •", font=_load_font(32), fill=(110, 122, 148, 190))

    if countdown:
        draw.rounded_rectangle(_box(390, 1180, 690, 1300), radius=_s(28), fill=ACCENT_RED, outline=WHITE, width=2)
        fc = _load_font(60)
        cb = draw.textbbox((0, 0), countdown, font=fc)
        draw.text((_s(540) - (cb[2] - cb[0]) // 2, _s(1206)), countdown, font=fc, fill=WHITE)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


def render_versus_overlay(out_png: Path, series_tag: str, round_t: str, l_name: str, r_name: str, l_val: str, r_val: str, metric: str, winner: str = "none", score: str = "", l_img: Path | None = None, r_img: Path | None = None, l_logo: Path | None = None, r_logo: Path | None = None):
    canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_gradients(canvas, 420, 200, 740, 240)
    draw = ImageDraw.Draw(canvas)

    tag = _upper(series_tag or "VS")
    ft = _load_font(26)
    tb = draw.textbbox((0, 0), tag, font=ft)
    tw = tb[2] - tb[0]
    draw.rounded_rectangle(((W - tw) // 2 - _s(26), _s(98), (W + tw) // 2 + _s(26), _s(146)), radius=_s(14), fill=ACCENT_GOLD)
    draw.text(((W - tw) // 2, _s(107)), tag, font=ft, fill=(10, 14, 22, 255))

    rt = _upper(round_t)
    frt = _fit_font(draw, rt, 920, 52, 30)
    rb = draw.textbbox((0, 0), rt, font=frt)
    draw.text(((W - (rb[2] - rb[0])) // 2, _s(168)), rt, font=frt, fill=WHITE)

    draw.rounded_rectangle(_box(56, 280, 514, 900), radius=_s(28), fill=BG_GLASS, outline=ACCENT_MINT if winner == "left" else BORDER_SUBTLE, width=3 if winner == "left" else 2)
    draw.rounded_rectangle(_box(566, 280, 1024, 900), radius=_s(28), fill=BG_GLASS, outline=ACCENT_MINT if winner == "right" else BORDER_SUBTLE, width=3 if winner == "right" else 2)

    _paste_contain(canvas, l_img, (76, 304, 494, 760), shadow=True)
    _paste_contain(canvas, r_img, (586, 304, 1004, 760), shadow=True)
    if l_logo and Path(l_logo).exists():
        draw.rounded_rectangle(_box(74, 298, 168, 392), radius=_s(18), fill=BG_GLASS, outline=BORDER_SUBTLE, width=1)
        _paste_contain(canvas, l_logo, (86, 310, 156, 380), shadow=False)
    if r_logo and Path(r_logo).exists():
        draw.rounded_rectangle(_box(912, 298, 1006, 392), radius=_s(18), fill=BG_GLASS, outline=BORDER_SUBTLE, width=1)
        _paste_contain(canvas, r_logo, (924, 310, 994, 380), shadow=False)

    ln, rn = _upper(l_name), _upper(r_name)
    fln, frn = _fit_font(draw, ln, 400, 40, 24), _fit_font(draw, rn, 400, 40, 24)
    draw.text((_s(285) - (draw.textbbox((0, 0), ln, font=fln)[2] // 2), _s(804)), ln, font=fln, fill=ACCENT_MINT if winner == "left" else WHITE)
    draw.text((_s(795) - (draw.textbbox((0, 0), rn, font=frn)[2] // 2), _s(804)), rn, font=frn, fill=ACCENT_MINT if winner == "right" else WHITE)

    draw.ellipse(_box(486, 520, 594, 628), fill=ACCENT_RED, outline=WHITE, width=3)
    fvs = _load_font(44)
    vsb = draw.textbbox((0, 0), "VS", font=fvs)
    draw.text((_s(540) - (vsb[2] - vsb[0]) // 2, _s(548)), "VS", font=fvs, fill=WHITE)

    draw.rounded_rectangle(_box(56, 940, 1024, 1275), radius=_s(28), fill=BG_GLASS, outline=ACCENT_GOLD, width=2)
    ml = _upper(metric)
    fml = _load_font(28)
    mlb = draw.textbbox((0, 0), ml, font=fml)
    draw.text((_s(540) - (mlb[2] - mlb[0]) // 2, _s(968)), ml, font=fml, fill=ACCENT_GOLD)

    draw.rounded_rectangle(_box(88, 1025, 518, 1235), radius=_s(22), fill=ACCENT_MINT if winner == "left" else BG_GLASS_LIGHT, outline=BORDER_SUBTLE, width=2)
    draw.rounded_rectangle(_box(562, 1025, 992, 1235), radius=_s(22), fill=ACCENT_MINT if winner == "right" else BG_GLASS_LIGHT, outline=BORDER_SUBTLE, width=2)

    lv, rv = _upper(l_val), _upper(r_val)
    flv, frv = _fit_font(draw, lv, 390, 56, 28), _fit_font(draw, rv, 390, 56, 28)
    draw.text((_s(303) - (draw.textbbox((0, 0), lv, font=flv)[2] // 2), _s(1098)), lv, font=flv, fill=(10, 14, 22, 255) if winner == "left" else WHITE)
    draw.text((_s(777) - (draw.textbbox((0, 0), rv, font=frv)[2] // 2), _s(1098)), rv, font=frv, fill=(10, 14, 22, 255) if winner == "right" else WHITE)

    if score:
        st = _upper(score)
        fsc = _load_font(30)
        scw = draw.textbbox((0, 0), st, font=fsc)[2]
        draw.rounded_rectangle(((W - scw) // 2 - _s(28), _s(1295), (W + scw) // 2 + _s(28), _s(1352)), radius=_s(16), fill=BG_GLASS, outline=BORDER_SUBTLE, width=2)
        draw.text(((W - scw) // 2, _s(1306)), st, font=fsc, fill=WHITE)

    out_png.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(out_png, "PNG")


# ---------------------------------------------------------
# ASS Dynamic Word-Pop Subtitles (720x1280 PlayRes)
# ---------------------------------------------------------
def _fmt_ass_time(sec: float) -> str:
    s = max(0.0, float(sec))
    h, m = int(s // 3600), int((s % 3600) // 60)
    rem = s % 60
    cs = int(round((rem - int(rem)) * 100))
    if cs >= 100:
        cs, rem = 0, rem + 1
    return f"{h}:{m:02d}:{int(rem):02d}.{cs:02d}"


def build_ass_captions(word_events: list[dict], out_ass: Path, highlight_hex: str = "00D4FF", margin_v_1080: int = 350):
    margin_v = _s(margin_v_1080)
    header = textwrap.dedent(f"""\
        [Script Info]
        Title: Viral Shorts Studio
        ScriptType: v4.00+
        PlayResX: {W}
        PlayResY: {H}
        WrapStyle: 2
        ScaledBorderAndShadow: yes

        [V4+ Styles]
        Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
        Style: Main,DejaVu Sans,54,&H00FFFFFF,&H00FFFFFF,&H000A0C12,&H96000000,-1,0,0,0,100,100,1,0,1,5,3,2,46,46,{margin_v},1

        [Events]
        Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
    """).strip()
    lines = [header]

    groups, cur = [], []
    for w in word_events:
        txt = w.get("word", "").replace("{", "").replace("}", "").replace("\n", " ").strip()
        if not txt:
            continue
        if cur:
            gap = w["start"] - cur[-1]["end"]
            if len(cur) >= 3 or gap > 0.45 or cur[-1]["word"].endswith((".", "!", "?", ":")) or len(" ".join(x["word"] for x in cur)) > 16:
                groups.append(cur)
                cur = []
        cur.append({"word": txt, "start": w["start"], "end": w["end"]})
    if cur:
        groups.append(cur)

    for grp in groups:
        for idx, active in enumerate(grp):
            st = active["start"]
            en = grp[idx + 1]["start"] if idx + 1 < len(grp) else max(active["end"], st + 0.18)
            if en <= st:
                en = st + 0.12
            toks = []
            for j, tok in enumerate(grp):
                up = _upper(tok["word"])
                if j == idx:
                    toks.append("{\\c&H" + highlight_hex + "&\\fscx108\\fscy108}" + up + "{\\c&HFFFFFF&\\fscx100\\fscy100}")
                else:
                    toks.append(up)
            lines.append(f"Dialogue: 0,{_fmt_ass_time(st)},{_fmt_ass_time(en)},Main,,0,0,0,,{' '.join(toks)}")

    out_ass.parent.mkdir(parents=True, exist_ok=True)
    out_ass.write_text("\n".join(lines) + "\n", encoding="utf-8")


# ---------------------------------------------------------
# AI Scriptwriter (Supports BOTH AIza... AND AQ... Vertex Express Keys!)
# ---------------------------------------------------------
SYSTEM_PROMPT = """You are a world-class viral YouTube Shorts / Reels producer for ANY topic (sports, history, logistics, tech, cars, finance, movies, science, geography).
Output STRICT JSON ONLY (no markdown fences, no commentary).
Write punchy, high-retention 22-30 second scripts with a 2-second hook and a comment-bait ending.
CRITICAL: Always write `youtube_search`, `photo_query`, and `logo_query` in clear ENGLISH so Wikipedia/Wikimedia/YouTube find real crisp media—even when narration is Turkish!

Choose schema matching `mode` (if `auto`, pick best of `story`, `ranking`, `quiz`, `versus`):
1) `story`: {"id":"slug","mode":"story","series_tag":"TAG","title":"SHORT TITLE","logo_query":"optional brand/club","music_volume":0.15,"scenes":[{"narration":"...","youtube_search":"English clip query","photo_query":"Exact English Wikipedia topic","clip_start":18,"badge":"2021","headline":"SHORT BANNER","sfx":"whoosh","climax":false}]} (4 scenes)
2) `ranking`: {"id":"slug","mode":"ranking","series_tag":"TOP 5","title":"TITLE","music_volume":0.17,"scenes":[{"type":"card","rank_badge":"#5","subject":"Exact Name","subtitle":"Brand/Club/Year","logo_query":"optional logo","photo_query":"Exact English Wikipedia title","stat_label":"METRIC","stat_value":"VAL","sub_stats":[{"label":"K1","value":"V1"},{"label":"K2","value":"V2"}],"narration":"...","youtube_search":"English clip query","clip_start":15,"sfx":"whoosh","accent":"mint"}]} (5 scenes #5->#1, #1 gold+reveal)
3) `quiz`: {"id":"slug","mode":"quiz","series_tag":"QUIZ","title":"99% MISS THIS","music_volume":0.17,"clues":[{"label":"L1","value":"V1"},{"label":"L2","value":"V2"},{"label":"L3","value":"V3"},{"label":"L4","value":"V4"}],"scenes":[{"type":"clue","revealed_clues":1,"narration":"...","youtube_search":"...","photo_query":"...","clip_start":15,"sfx":"whoosh"},{"type":"clue","revealed_clues":2,"narration":"...","youtube_search":"...","photo_query":"...","clip_start":20,"sfx":"whoosh"},{"type":"clue","revealed_clues":3,"narration":"...","youtube_search":"...","photo_query":"...","clip_start":25,"sfx":"tick"},{"type":"clue","revealed_clues":4,"show_logo":true,"logo_query":"optional logo/flag","countdown":"3 • 2 • 1","narration":"...","youtube_search":"...","photo_query":"...","clip_start":30,"sfx":"tick"},{"type":"reveal","subject":"Answer","subtitle":"Category","photo_query":"Exact English Wikipedia name","logo_query":"optional","rank_badge":"ANSWER","stat_label":"FACT","stat_value":"VAL","sub_stats":[{"label":"K1","value":"V1"},{"label":"K2","value":"V2"}],"narration":"...","youtube_search":"...","clip_start":12,"sfx":"reveal","accent":"gold"}]}
4) `versus`: {"id":"slug","mode":"versus","series_tag":"VS","title":"A VS B","music_volume":0.17,"left":{"name":"A","photo_query":"English Wikipedia A","logo_query":"Logo A"},"right":{"name":"B","photo_query":"English Wikipedia B","logo_query":"Logo B"},"scenes":[{"round_title":"ROUND 1","metric_label":"METRIC","left_value":"V1","right_value":"V2","winner":"left","score_text":"1 - 0","narration":"...","youtube_search":"...","photo_query":"...","clip_start":15,"sfx":"whoosh"}]} (3 rounds)
"""


def generate_ai_script(topic: str, mode: str, language: str, api_key: str) -> dict:
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    if not key:
        raise RuntimeError("Kendi konunu üretmek için ⚙️ Ayarlar'dan Gemini API Anahtarını gir (veya Hazır Örnekler sekmesini anahtarsız dene).")
    from google import genai
    from google.genai import types

    lang_txt = "Turkish (natural, punchy spoken Turkish; keep youtube_search/photo_query/logo_query in English)" if language == "tr" else "English (punchy viral broadcast English)"
    prompt = f"Requested Mode: {mode}\nLanguage: {lang_txt}\nTopic: {topic}\nReturn strict JSON."
    cfg = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        response_mime_type="application/json",
        temperature=0.7,
    )

    # Support BOTH Vertex AI Express Mode keys (AQ....) and standard AI Studio keys (AIza...)
    modes_to_try = [True, False] if key.startswith("AQ.") else [False, True]
    last_err = None
    for use_vertex in modes_to_try:
        try:
            client = genai.Client(vertexai=use_vertex, api_key=key) if use_vertex else genai.Client(api_key=key)
            resp = client.models.generate_content(model="gemini-2.5-flash", contents=prompt, config=cfg)
            raw = (resp.text or "").strip()
            raw = re.sub(r"^```json\s*|```$", "", raw, flags=re.MULTILINE).strip()
            data = json.loads(raw)
            if mode != "auto":
                data["mode"] = mode
            data["id"] = slugify(data.get("id") or topic)
            return data
        except Exception as exc:
            last_err = exc
    raise RuntimeError(f"API anahtarı doğrulanamadı: {last_err}")


# ---------------------------------------------------------
# Master Pipeline — Ultra-Low-RAM for Render Free (512 MB)
# ---------------------------------------------------------
def _compose_scene(bg_clip: Path, overlay_png: Path, out_mp4: Path, duration: float, sfx_path: Path | None, sfx_vol: float, clip_vol: float, narr_mp3: Path | None):
    inputs = ["-i", str(bg_clip), "-loop", "1", "-t", f"{duration:.3f}", "-i", str(overlay_png)]
    fp = [f"[0:v][1:v]overlay=0:0:shortest=1,fps={FPS},format=yuv420p[vout]"]
    astreams = []

    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(bg_clip)],
        capture_output=True, text=True, timeout=15,
    )
    if probe.stdout.strip() and clip_vol > 0.001:
        fp.append(f"[0:a]aresample=44100,aformat=channel_layouts=stereo,volume={clip_vol:.3f}[aclip]")
        astreams.append("[aclip]")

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
        fp.append(f"{''.join(astreams)}amix=inputs={len(astreams)}:duration=longest:dropout_transition=0:normalize=0,apad=whole_dur={duration:.3f},atrim=0:{duration:.3f}[aout]")

    _run_cmd([
        "ffmpeg", "-y", *inputs, "-filter_complex", ";".join(fp),
        "-map", "[vout]", "-map", "[aout]", "-t", f"{duration:.3f}",
        *X264_LOW_RAM,
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(out_mp4),
    ], err_prefix="Sahne birleştirme hatası", timeout=120)


def render_video(
    job: dict,
    data_dir: Path,
    out_id: str,
    voice: str = "en-US-AndrewNeural",
    music_vibe: str = "energetic",
    highlight_color: str = "gold",
    elevenlabs_key: str = "",
    elevenlabs_voice: str = "",
    custom_music: str | None = None,
    fallback_clip: str | None = None,
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> Path:
    def report(step_idx: int, pct: int, msg: str):
        if progress_cb:
            progress_cb(step_idx, pct, msg)

    mode = job.get("mode", "story").lower()
    work_dir = data_dir / "work" / out_id
    if work_dir.exists():
        shutil.rmtree(work_dir)
    work_dir.mkdir(parents=True, exist_ok=True)

    logos_dir = data_dir / "assets" / "logos"
    photos_dir = data_dir / "assets" / "photos"
    clips_dir = data_dir / "assets" / "clips"
    output_dir = data_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    report(1, 15, "Ses efektleri ve arka plan müziği hazırlanıyor...")
    audio_assets = ensure_audio_assets(data_dir, music_vibe=job.get("music_vibe") or music_vibe, custom_music=custom_music)
    music_vol = float(job.get("music_volume", 0.16))

    story_logo = fetch_logo(job.get("logo_query"), logos_dir) if job.get("logo_query") else None
    vl_img = vr_img = vl_logo = vr_logo = None
    if mode == "versus":
        l_inf, r_inf = job.get("left", {}), job.get("right", {})
        vl_img = fetch_subject_photo(l_inf.get("name"), photos_dir, search_hint=l_inf.get("photo_query"))
        vr_img = fetch_subject_photo(r_inf.get("name"), photos_dir, search_hint=r_inf.get("photo_query"))
        vl_logo = fetch_logo(l_inf.get("logo_query"), logos_dir)
        vr_logo = fetch_logo(r_inf.get("logo_query"), logos_dir)

    scenes = job.get("scenes", [])
    scene_mp4s, all_words, cursor = [], [], 0.0

    for idx, sc in enumerate(scenes):
        base_pct = 20 + int((idx / max(len(scenes), 1)) * 55)
        report(2, base_pct, f"Sahne {idx + 1}/{len(scenes)}: Görseller, klipler ve ses hazırlanıyor...")

        text = (sc.get("narration") or "").strip()
        is_climax = bool(sc.get("climax", False))
        narr_mp3 = work_dir / f"narr_{idx:02d}.mp3"
        narr_dur, words = 0.0, []
        if text:
            _, narr_dur, words = synthesize_line(text, narr_mp3, voice=voice, elevenlabs_key=elevenlabs_key, elevenlabs_voice=elevenlabs_voice)

        scene_dur = max(float(sc.get("duration", 0.0)), narr_dur + (0.22 if text else 0.0), 1.5)
        for w in words:
            all_words.append({"word": w["word"], "start": round(cursor + w["start"], 3), "end": round(cursor + w["end"], 3)})

        dark_bg = (mode != "story") and not bool(sc.get("bright_clip", False))
        bg_clip = fetch_scene_footage(
            clips_dir=clips_dir,
            photos_dir=photos_dir,
            duration=scene_dur,
            local_clip=sc.get("local_clip") or fallback_clip,
            youtube_url=sc.get("youtube_url"),
            youtube_search=sc.get("youtube_search"),
            photo_fallback_query=sc.get("photo_query") or sc.get("subject") or job.get("title"),
            start_time=sc.get("clip_start", 15),
            dark_bg_mode=dark_bg,
            scene_index=idx,
        )
        if bg_clip is None:
            bg_clip = work_dir / f"fb_{idx:02d}.mp4"
            _run_cmd([
                "ffmpeg", "-y",
                "-f", "lavfi", "-i", f"color=c=#0B101C:s={W}x{H}:r={FPS}:d={scene_dur:.3f}",
                "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={scene_dur:.3f}",
                *X264_LOW_RAM,
                "-c:a", "aac", "-b:a", "128k", str(bg_clip),
            ])

        ov_png = work_dir / f"ov_{idx:02d}.png"
        st = sc.get("type", mode)
        if mode == "story":
            sc_logo = fetch_logo(sc.get("logo_query"), logos_dir) if sc.get("logo_query") else story_logo
            render_story_overlay(ov_png, sc.get("category_tag") or job.get("series_tag", "STORY"), sc.get("bar_title") or job.get("title", ""), sc.get("badge", ""), sc.get("headline", ""), sc_logo, ACCENT_MINT if is_climax else ACCENT_GOLD)
        elif mode == "versus":
            l_inf, r_inf = job.get("left", {}), job.get("right", {})
            render_versus_overlay(ov_png, job.get("series_tag", "VS"), sc.get("round_title") or job.get("title", ""), l_inf.get("name", "A"), r_inf.get("name", "B"), sc.get("left_value", ""), sc.get("right_value", ""), sc.get("metric_label", ""), sc.get("winner", "none"), sc.get("score_text", ""), vl_img, vr_img, vl_logo, vr_logo)
        elif st == "clue":
            hl = fetch_logo(sc.get("logo_query"), logos_dir) if sc.get("logo_query") else None
            render_quiz_overlay(ov_png, job.get("series_tag", "QUIZ"), sc.get("title") or job.get("title", ""), job.get("clues", []), int(sc.get("revealed_clues", idx + 1)), hl, bool(sc.get("show_logo", False)), sc.get("countdown", ""))
        else:
            subj = sc.get("subject") or sc.get("player") or ""
            s_img = fetch_subject_photo(subj, photos_dir, search_hint=sc.get("photo_query") or subj) if subj else None
            s_logo = fetch_logo(sc.get("logo_query"), logos_dir) if sc.get("logo_query") else None
            subs = [(x["label"], x["value"]) for x in sc.get("sub_stats", [])]
            render_ranking_overlay(ov_png, job.get("series_tag", "TOP 5"), subj, sc.get("subtitle", ""), sc.get("rank_badge", ""), sc.get("stat_label", ""), sc.get("stat_value", ""), subs, s_img, s_logo, ACCENT_GOLD if sc.get("accent") == "gold" else ACCENT_MINT)

        sfx_key = sc.get("sfx", "impact" if is_climax else ("reveal" if st == "reveal" else "whoosh"))
        clip_vol = float(sc.get("clip_audio_volume", 1.25 if is_climax else (0.14 if mode == "story" else 0.04)))
        scene_out = work_dir / f"scene_{idx:02d}.mp4"
        _compose_scene(bg_clip, ov_png, scene_out, scene_dur, audio_assets.get(sfx_key), float(sc.get("sfx_volume", 0.72)), clip_vol, narr_mp3 if text else None)
        scene_mp4s.append(scene_out)
        cursor += scene_dur
        gc.collect()

    report(3, 80, "Sahneler birleştiriliyor ve dinamik altyazılar hazırlanıyor...")
    concat_txt = work_dir / "concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.resolve()}'" for p in scene_mp4s) + "\n")
    merged = work_dir / "merged.mp4"
    # Zero-RAM stream copy concat (all scene clips share identical 720x1280 30fps h264/aac codec)
    _run_cmd([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt),
        "-c", "copy", str(merged),
    ], err_prefix="Birleştirme hatası", timeout=60)

    total_dur = get_media_duration(merged)
    ass_path = work_dir / "captions.ass"
    build_ass_captions(all_words, ass_path, highlight_hex=HIGHLIGHT_HEX.get(highlight_color, "00D4FF"), margin_v_1080=360 if mode == "story" else 305)

    report(4, 92, "Final HD MP4 (720×1280) dışa aktarılıyor...")
    final_mp4 = output_dir / f"{out_id}.mp4"
    ass_esc = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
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
        *X264_LOW_RAM,
        "-movflags", "+faststart", "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(final_mp4),
    ], err_prefix="Final render hatası", timeout=150)

    shutil.rmtree(work_dir, ignore_errors=True)
    gc.collect()
    report(4, 100, "Video hazır!")
    return final_mp4


# ---------------------------------------------------------
# 4 Ready-to-Use Zero-API-Key Presets
# ---------------------------------------------------------
PRESETS = {
    "suez": {
        "meta": {"id": "suez", "title": "Süveyş Kanalı'nı Kilitleyen Gemi", "category": "Lojistik • Belgesel", "lang": "en", "badge": "EN", "emoji": "🚢", "desc": "Tek bir geminin dünya ticaretini 6 gün nasıl durdurduğu."},
        "job": {
            "id": "ever_given_suez", "mode": "story", "series_tag": "GLOBAL LOGISTICS", "title": "THE SHIP THAT STOPPED TRADE", "logo_query": "Evergreen Marine", "music_vibe": "documentary", "music_volume": 0.16,
            "scenes": [
                {"narration": "In March twenty twenty-one, a single four-hundred-meter cargo ship wedged itself diagonally across the Suez Canal.", "youtube_search": "Ever Given Suez Canal blocked aerial footage", "photo_query": "Ever Given", "clip_start": 12, "badge": "MARCH 2021", "headline": "400 METERS • STUCK", "sfx": "impact"},
                {"narration": "Within hours, over four hundred ships were trapped in a massive floating traffic jam connecting Europe and Asia.", "youtube_search": "Suez Canal traffic jam ships waiting satellite", "photo_query": "Suez Canal", "clip_start": 20, "badge": "400+ SHIPS", "headline": "12% OF WORLD TRADE FROZEN", "sfx": "whoosh"},
                {"narration": "Every single hour the Ever Given stayed stuck cost the global economy four hundred million dollars.", "youtube_search": "Ever Given excavator digging Suez Canal", "photo_query": "2021 Suez Canal obstruction", "clip_start": 16, "badge": "$9.6B / DAY", "headline": "$400 MILLION PER HOUR", "sfx": "impact"},
                {"narration": "Six days later, a supermoon high tide helped tugboats pull it free—proving how fragile global supply chains really are.", "youtube_search": "Ever Given refloated Suez Canal tugboats", "photo_query": "Container ship", "clip_start": 24, "badge": "6 DAYS LATER", "headline": "HOW FRAGILE IS TRADE?", "sfx": "reveal"},
            ],
        },
    },
    "nvidia_apple": {
        "meta": {"id": "nvidia_apple", "title": "NVIDIA vs APPLE — 3 Trilyon $ Savaşı", "category": "Teknoloji • VS", "lang": "en", "badge": "EN", "emoji": "⚔️", "desc": "İki dev şirketin gelir, kâr marjı ve hisse patlaması kapışması."},
        "job": {
            "id": "nvidia_vs_apple", "mode": "versus", "series_tag": "TECH GIANTS VS", "title": "NVIDIA VS APPLE", "music_vibe": "tech", "music_volume": 0.17,
            "left": {"name": "NVIDIA", "photo_query": "Jensen Huang", "logo_query": "Nvidia"},
            "right": {"name": "APPLE", "photo_query": "Tim Cook", "logo_query": "Apple Inc."},
            "scenes": [
                {"round_title": "ROUND 1 • REVENUE", "metric_label": "ANNUAL SALES", "left_value": "$130B+", "right_value": "$391B", "winner": "right", "score_text": "NVIDIA 0 - 1 APPLE", "narration": "Nvidia versus Apple—who actually rules tech? Round one: annual revenue. Apple still towers with nearly four hundred billion dollars.", "youtube_search": "Apple Park headquarters aerial 4k", "photo_query": "Apple Park", "clip_start": 15, "sfx": "whoosh"},
                {"round_title": "ROUND 2 • MARGIN", "metric_label": "GROSS PROFIT MARGIN", "left_value": "75%", "right_value": "46%", "winner": "left", "score_text": "NVIDIA 1 - 1 APPLE", "narration": "Round two: profit margins. Nvidia's AI chips print cash at an insane seventy-five percent margin, tying the score.", "youtube_search": "Nvidia AI data center GPU showcase", "photo_query": "Nvidia headquarters", "clip_start": 18, "sfx": "impact"},
                {"round_title": "FINAL ROUND • GROWTH", "metric_label": "5-YEAR STOCK SURGE", "left_value": "+2,200%", "right_value": "+240%", "winner": "left", "score_text": "WINNER: NVIDIA (2 - 1)", "narration": "Final round: five-year growth. Nvidia exploded over two thousand percent to power the entire AI revolution. Which stock would you buy? Comment below!", "youtube_search": "Stock market trading futuristic screen", "photo_query": "Graphics processing unit", "clip_start": 12, "sfx": "reveal"},
            ],
        },
    },
    "cars": {
        "meta": {"id": "cars", "title": "Tarihin En Pahalı 5 Arabası", "category": "Otomobil • Top 5", "lang": "en", "badge": "EN", "emoji": "🏎️", "desc": "Rolls-Royce, Ferrari ve 143 milyon dolarlık rekor Mercedes."},
        "job": {
            "id": "top5_expensive_cars", "mode": "ranking", "series_tag": "LUXURY CARS", "title": "MOST EXPENSIVE CARS", "music_vibe": "energetic", "music_volume": 0.17,
            "scenes": [
                {"type": "card", "rank_badge": "#5", "subject": "Rolls-Royce Boat Tail", "subtitle": "Rolls-Royce • UK", "logo_query": "Rolls-Royce", "photo_query": "Rolls-Royce Boat Tail", "stat_label": "PRICE", "stat_value": "$28M", "sub_stats": [{"label": "UNITS", "value": "ONLY 3"}, {"label": "TYPE", "value": "COACHBUILT"}], "narration": "The five most expensive cars ever sold. Number five: the Rolls-Royce Boat Tail at twenty-eight million dollars.", "youtube_search": "Rolls Royce Boat Tail 4k", "clip_start": 15, "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#4", "subject": "Rolls-Royce Droptail", "subtitle": "La Rose Noire", "logo_query": "Rolls-Royce", "photo_query": "Rolls-Royce Droptail", "stat_label": "PRICE", "stat_value": "$30M", "sub_stats": [{"label": "UNITS", "value": "ONLY 4"}, {"label": "ENGINE", "value": "V12"}], "narration": "Number four: the Rolls-Royce Droptail, hand-built for thirty million dollars.", "youtube_search": "Rolls Royce Droptail reveal 4k", "clip_start": 18, "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#3", "subject": "Ferrari 335 S Spider", "subtitle": "Ferrari • 1957", "logo_query": "Ferrari", "photo_query": "Ferrari 335 S", "stat_label": "AUCTION", "stat_value": "$35.7M", "sub_stats": [{"label": "YEAR", "value": "1957"}, {"label": "ORIGIN", "value": "ITALY"}], "narration": "Number three: the nineteen fifty-seven Ferrari three-thirty-five S, sold for thirty-five point seven million.", "youtube_search": "Ferrari 335 S classic race car", "clip_start": 14, "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#2", "subject": "Ferrari 250 GTO", "subtitle": "Ferrari • 1962", "logo_query": "Ferrari", "photo_query": "Ferrari 250 GTO", "stat_label": "AUCTION", "stat_value": "$51.7M", "sub_stats": [{"label": "YEAR", "value": "1962"}, {"label": "UNITS", "value": "36 BUILT"}], "narration": "Number two: the legendary Ferrari two-fifty GTO, fetching fifty-one point seven million dollars.", "youtube_search": "Ferrari 250 GTO driving 4k", "clip_start": 16, "sfx": "impact"},
                {"type": "card", "rank_badge": "#1", "subject": "Mercedes 300 SLR Uhlenhaut", "subtitle": "Mercedes-Benz • 1955", "logo_query": "Mercedes-Benz", "photo_query": "Mercedes-Benz 300 SLR", "stat_label": "RECORD", "stat_value": "$143M", "sub_stats": [{"label": "YEAR", "value": "1955"}, {"label": "UNITS", "value": "ONLY 2"}], "narration": "And number one: the Mercedes three-hundred SLR Uhlenhaut Coupe—sold secretly for one hundred forty-three million dollars! Would you ever drive it?", "youtube_search": "Mercedes 300 SLR Uhlenhaut Coupe", "clip_start": 15, "sfx": "reveal", "accent": "gold"},
            ],
        },
    },
    "quiz_tr": {
        "meta": {"id": "quiz_tr", "title": "Bu Ülkeyi 4 İpucundan Tanı!", "category": "Genel Kültür • Quiz", "lang": "tr", "badge": "TR", "emoji": "❓", "desc": "4 kademeli ipucu, bayrak sürprizi ve 3-2-1 geri sayımlı Türkçe quiz."},
        "job": {
            "id": "ulkeyi_tahmin_et", "mode": "quiz", "series_tag": "ÜLKEYİ TAHMİN ET", "title": "%90 İLK İPUCUDA BİLEMİYOR", "music_vibe": "energetic", "music_volume": 0.17,
            "clues": [
                {"label": "COĞRAFYA", "value": "14.000'den fazla adadan oluşur"},
                {"label": "ULAŞIM", "value": "Hızlı trenleri yılda 1 dk bile gecikmez"},
                {"label": "KÜLTÜR", "value": "Otomat sayısı 4 milyonu geçer"},
                {"label": "SON İPUCU", "value": "Başkenti dünyanın en kalabalık metropolü"},
            ],
            "scenes": [
                {"type": "clue", "revealed_clues": 1, "narration": "Bu ülkeyi süren dolmadan bilebilir misin? İlk ipucu: tam on dört binden fazla adadan oluşuyor.", "youtube_search": "aerial island ocean coast 4k", "photo_query": "Mount Fuji", "clip_start": 15, "sfx": "whoosh"},
                {"type": "clue", "revealed_clues": 2, "narration": "İkinci ipucu: hızlı tren ağında yıllık ortalama gecikme bir dakikanın bile altında.", "youtube_search": "Shinkansen bullet train passing 4k", "photo_query": "Shinkansen", "clip_start": 18, "sfx": "whoosh"},
                {"type": "clue", "revealed_clues": 3, "narration": "Üçüncü ipucu: sokaklarında dört milyondan fazla yiyecek ve içecek otomatı bulunuyor.", "youtube_search": "Tokyo neon street night walk 4k", "photo_query": "Shibuya Crossing", "clip_start": 20, "sfx": "tick"},
                {"type": "clue", "revealed_clues": 4, "show_logo": True, "logo_query": "Flag of Japan", "countdown": "3 • 2 • 1", "narration": "Ve son ipucu: başkenti dünyanın en kalabalık metropolü. Üç, iki, bir...", "youtube_search": "Tokyo skyline aerial 4k", "photo_query": "Tokyo Tower", "clip_start": 22, "sfx": "tick"},
                {"type": "reveal", "subject": "JAPONYA", "subtitle": "DOĞU ASYA • TOKYO", "photo_query": "Tokyo", "logo_query": "Flag of Japan", "rank_badge": "CEVAP", "stat_label": "NÜFUS", "stat_value": "124 MİLYON", "sub_stats": [{"label": "BAŞKENT", "value": "TOKYO"}, {"label": "ADA", "value": "14.125"}], "narration": "Doğru cevap Japonya! Kaçıncı ipucunda bildin? Yorumlara yaz!", "youtube_search": "Japan cinematic montage 4k", "clip_start": 15, "sfx": "reveal", "accent": "gold"},
            ],
        },
    },
}
