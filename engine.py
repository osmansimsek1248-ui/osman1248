import asyncio
import base64
import gc
import hashlib
import ipaddress
import socket
import urllib.parse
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
    "User-Agent": "ViralShortsStudio/5.7 (https://osman1248.onrender.com; media-studio)"
}

# Editorial Luxury Broadcast Color Palette (v5.4)
GLASS_DARK = (10, 14, 22, 224)
GLASS_TOP = (22, 29, 44, 230)
GLASS_SUBTLE = (15, 20, 32, 210)
GLASS_INSET = (6, 9, 15, 215)
BORDER_LIGHT = (255, 255, 255, 42)
BORDER_SPECULAR = (255, 255, 255, 96)
ACCENT_GOLD = (242, 201, 107, 255)      # Brushed Champagne Gold
ACCENT_GOLD_DEEP = (196, 145, 44, 255)
ACCENT_MINT = (52, 211, 153, 255)       # Platinum Emerald
ACCENT_MINT_DEEP = (16, 158, 114, 255)
ACCENT_CYAN = (96, 198, 250, 255)
ACCENT_RED = (225, 48, 72, 255)         # Cinema Crimson
ACCENT_RED_DEEP = (168, 24, 48, 255)
WHITE = (248, 250, 252, 255)
MUTED = (182, 194, 212, 255)
INK_DARK = (12, 14, 18, 255)

# ASS uses BGR hex
HIGHLIGHT_HEX = {
    "gold": "6BC9F2",   # Champagne Gold #F2C96B
    "mint": "99D334",   # Platinum Emerald #34D399
    "cyan": "FAC660",   # Editorial Ice #60C6FA
    "red": "4830E1",    # Cinema Crimson #E13048
}

# ---------------------------------------------------------
# v5.5 Adaptive Palettes, Layout Themes, Series Tags & xfade Pools
# ---------------------------------------------------------
PALETTES = {
    "champagne": {
        "primary": (242, 201, 107, 255),     # Brushed Champagne Gold
        "primary_deep": (196, 145, 44, 255),
        "secondary": (226, 232, 240, 255),   # Platinum Ivory
        "secondary_deep": (148, 163, 184, 255),
        "glass_top": (24, 22, 30, 232),
        "glass_bot": (11, 11, 16, 226),
        "highlight_bgr": "6BC9F2",           # #F2C96B
    },
    "festive": {
        "primary": (242, 201, 107, 255),     # Warm Gold
        "primary_deep": (188, 136, 40, 255),
        "secondary": (229, 72, 93, 255),     # Holiday Crimson
        "secondary_deep": (162, 32, 52, 255),
        "glass_top": (32, 18, 22, 232),
        "glass_bot": (15, 9, 12, 228),
        "highlight_bgr": "6BC9F2",           # #F2C96B
    },
    "emerald": {
        "primary": (242, 201, 107, 255),     # Trophy Gold for #1
        "primary_deep": (196, 145, 44, 255),
        "secondary": (52, 211, 153, 255),    # Platinum Emerald
        "secondary_deep": (14, 152, 108, 255),
        "glass_top": (18, 29, 32, 232),
        "glass_bot": (9, 14, 18, 228),
        "highlight_bgr": "99D334",           # #34D399
    },
    "electric": {
        "primary": (167, 139, 250, 255),     # Soft Electric Violet
        "primary_deep": (109, 70, 210, 255),
        "secondary": (56, 189, 248, 255),    # Cyber Cyan
        "secondary_deep": (14, 130, 198, 255),
        "glass_top": (18, 24, 42, 232),
        "glass_bot": (8, 12, 24, 228),
        "highlight_bgr": "F8BD38",           # #38BDF8
    },
    "sunset": {
        "primary": (251, 191, 36, 255),      # Warm Amber
        "primary_deep": (202, 118, 14, 255),
        "secondary": (251, 113, 133, 255),   # Editorial Coral
        "secondary_deep": (196, 56, 78, 255),
        "glass_top": (30, 22, 26, 232),
        "glass_bot": (14, 10, 14, 228),
        "highlight_bgr": "24BFFB",           # #FBBF24
    },
    "royal": {
        "primary": (242, 201, 107, 255),     # Champagne Accent
        "primary_deep": (196, 145, 44, 255),
        "secondary": (96, 165, 250, 255),    # Broadcast Cobalt
        "secondary_deep": (37, 99, 235, 255),
        "glass_top": (18, 25, 40, 232),
        "glass_bot": (9, 13, 22, 228),
        "highlight_bgr": "FAA560",           # #60A5FA
    },
}

VISUAL_THEMES = (
    "editorial_obsidian",
    "magazine_minimal",
    "broadcast_split",
    "luxe_framed",
    "neon_cyber",
)

TRANSITION_POOLS = {
    "dynamic": ("smoothleft", "zoomin", "circleopen", "smoothup", "slideleft", "diagtl", "wipeleft", "smoothright"),
    "cinematic": ("fade", "smoothup", "smoothleft", "zoomin", "fadeblack", "smoothright"),
    "punchy": ("zoomin", "slideleft", "circleopen", "slideright", "wipeup", "diagtl"),
    "clean": ("smoothleft", "smoothright", "fade", "smoothup"),
}

GENERIC_SERIES_TAGS = {
    "", "top 5", "top5", "top 10", "top10", "top", "ranking", "list",
    "story", "short story", "short", "quiz", "vs", "versus", "video",
    "en iyi 5", "en iyiler", "sıralama", "siralama", "hikaye",
}

TAG_TOPIC_POOLS = [
    (
        ("yılbaşı", "yilbasi", "christmas", "xmas", "holiday", "noel", "dekor", "decor", "ornament", "wreath", "hediye", "gift", "winter"),
        ("HOLIDAY EDIT", "FESTIVE PICKS", "SEASONAL GUIDE", "WINTER CURATION", "DECOR EDIT"),
        ("YILBAŞI SEÇKİSİ", "DEKOR REHBERİ", "KIŞ EDİSYONU", "ÖZEL DEKOR"),
        "festive",
        ("luxe_framed", "magazine_minimal", "editorial_obsidian"),
    ),
    (
        ("hakem", "referee", "futbol", "football", "soccer", "gol", "goal", "messi", "ronaldo", "champions league", "world cup", "uefa", "fifa", "basket", "nba", "spor", "sport", "ufc", "box", "f1", "formula"),
        ("PITCH LEGENDS", "ICONIC OFFICIALS", "MATCHDAY FILES", "ARENA ICONS", "ELITE TIER"),
        ("SAHA EFSANELERİ", "MAÇ DOSYASI", "ARENA İKONLARI", "ZİRVE LİSTESİ"),
        "emerald",
        ("broadcast_split", "editorial_obsidian", "magazine_minimal"),
    ),
    (
        ("araba", "car", "supercar", "ferrari", "mercedes", "porsche", "lamborghini", "bugatti", "rolls", "motor", "oto", "auto", "hız", "speed"),
        ("GARAGE VAULT", "AUTO ICONS", "SPEED ARCHIVE", "MOTOR LEGENDS", "HORSEPOWER EDIT"),
        ("GARAJ DOSYASI", "HIZ EFSANELERİ", "OTOMOTİV ARŞİVİ", "ÖZEL KOLEKSİYON"),
        "sunset",
        ("luxe_framed", "neon_cyber", "broadcast_split"),
    ),
    (
        ("tech", "teknoloji", "ai", "yapay zeka", "nvidia", "apple", "chip", "microchip", "uzay", "space", "bilim", "science", "robot", "phone", "telefon", "yazılım", "software"),
        ("SILICON FILES", "FUTURE LAB", "TECH BRIEF", "NEXT GEN", "INNOVATION LOG"),
        ("TEKNOLOJİ NOTU", "GELECEK DOSYASI", "DİJİTAL ARŞİV", "BİLİM VİTRİNİ"),
        "electric",
        ("neon_cyber", "broadcast_split", "editorial_obsidian"),
    ),
    (
        ("yemek", "food", "kahve", "coffee", "restoran", "chef", "tarif", "tatlı", "mutfak", "travel", "gezi", "ülke", "country", "şehir", "city", "hotel", "tatil", "tokyo", "paris", "istanbul"),
        ("TASTE & STYLE", "WORLD EDIT", "ATLAS PICKS", "CURATED GUIDE", "DISCOVERY"),
        ("KEŞİF REHBERİ", "ATLAS SEÇKİSİ", "DÜNYA DOSYASI", "ÖZEL ROTA"),
        "sunset",
        ("magazine_minimal", "luxe_framed", "editorial_obsidian"),
    ),
    (
        ("para", "money", "dolar", "dollar", "ekonomi", "finance", "borsa", "stock", "şirket", "company", "tarih", "history", "savaş", "war", "gemi", "ship", "lojistik", "logistics", "suez", "süveyş"),
        ("GLOBAL BRIEF", "INSIDE STORY", "ARCHIVE FILES", "CAPITAL EDIT", "MARKET WATCH"),
        ("KÜRESEL DOSYA", "TARİH NOTU", "EKONOMİ ANALİZ", "PERDE ARKASI"),
        "royal",
        ("editorial_obsidian", "magazine_minimal", "broadcast_split"),
    ),
]

DEFAULT_MODE_TAG_POOLS = {
    "ranking": (
        ("CURATED PICKS", "EDITOR'S EDIT", "HALL OF FAME", "SPOTLIGHT", "SIGNATURE LIST", "PRIME PICKS"),
        ("ÖZEL SEÇKİ", "EDİTÖR SEÇİMİ", "VİTRİN", "ZİRVE SEÇİMİ", "İMZA LİSTE"),
    ),
    "story": (
        ("INSIDE STORY", "THE BRIEF", "DEEP DIVE", "CASE FILE", "SPOTLIGHT"),
        ("DERİN BAKIŞ", "OLAY DOSYASI", "ÖZEL HİKAYE", "KISA DOSYA"),
    ),
    "quiz": (
        ("DAILY CHALLENGE", "BRAIN CHECK", "TRIVIA DROP", "GUESS IT"),
        ("BİL BAKALIM", "GÜNÜN SORUSU", "ZEKA TESTİ", "TAHMİN ET"),
    ),
    "versus": (
        ("HEAD TO HEAD", "SHOWDOWN", "CLASH REPORT", "MATCHUP"),
        ("KAPIŞMA", "KARŞILAŞTIRMA", "BÜYÜK REKABET", "DÜELLO"),
    ),
}


def _stable_pick(options: tuple[str, ...], seed_text: str) -> str:
    if not options:
        return ""
    h = int(hashlib.md5((seed_text or "default").encode("utf-8", errors="ignore")).hexdigest()[:8], 16)
    return options[h % len(options)]


def _resolve_visual_theme_and_palette(job: dict, requested_theme: str = "auto") -> tuple[str, dict, str]:
    """Selects a distinct card layout theme + topic-matched luxury palette + palette name."""
    blob = _ascii_fold(" ".join([
        str(job.get("id") or ""),
        str(job.get("title") or ""),
        str(job.get("series_tag") or ""),
        " ".join(str(sc.get("subject") or sc.get("subtitle") or sc.get("headline") or "") for sc in (job.get("scenes") or [])[:3]),
    ]))
    seed = f"{job.get('id','')}|{job.get('title','')}|{job.get('mode','')}"

    palette_name = "champagne"
    theme_pool = VISUAL_THEMES
    for keywords, _, _, pal_k, t_pool in TAG_TOPIC_POOLS:
        if any(kw in blob for kw in keywords):
            palette_name = pal_k
            theme_pool = t_pool
            break
    else:
        palette_name = _stable_pick(("champagne", "royal", "emerald", "sunset", "electric"), seed)

    req = (requested_theme or "auto").strip().lower()
    if req in VISUAL_THEMES:
        theme = req
    else:
        theme = _stable_pick(theme_pool, seed + "|theme")
    return theme, PALETTES[palette_name], palette_name


def _resolve_series_tag(
    raw_tag: str,
    mode: str,
    job: dict,
    lang: str = "en",
    override: str = "",
) -> str:
    """Replaces lazy generic 'TOP 5' / 'RANKING' / 'STORY' tags with crisp, topic-matched varied labels."""
    ov = (override or "").strip()
    if ov:
        return ov[:32]

    clean_raw = re.sub(r"\s+", " ", str(raw_tag or "")).strip()
    if clean_raw.lower() not in GENERIC_SERIES_TAGS:
        return clean_raw[:32]

    blob = _ascii_fold(" ".join([
        str(job.get("id") or ""),
        str(job.get("title") or ""),
        " ".join(str(sc.get("subject") or sc.get("subtitle") or sc.get("headline") or "") for sc in (job.get("scenes") or [])[:3]),
    ]))
    seed = f"{job.get('id','')}|{job.get('title','')}|{mode}"

    for keywords, en_tags, tr_tags, _, _ in TAG_TOPIC_POOLS:
        if any(kw in blob for kw in keywords):
            return _stable_pick(tr_tags if lang == "tr" else en_tags, seed + "|tag")

    en_def, tr_def = DEFAULT_MODE_TAG_POOLS.get(mode, DEFAULT_MODE_TAG_POOLS["ranking"])
    return _stable_pick(tr_def if lang == "tr" else en_def, seed + "|tag")


def _pick_transition_name(cut_index: int, style: str = "dynamic", seed_text: str = "") -> str:
    pool = TRANSITION_POOLS.get((style or "dynamic").lower(), TRANSITION_POOLS["dynamic"])
    shift = int(hashlib.md5((seed_text or "v55").encode("utf-8", errors="ignore")).hexdigest()[:6], 16) % len(pool)
    return pool[(cut_index + shift) % len(pool)]


COUNTRY_CODES = {
    "japan": "jp", "japonya": "jp", "flag of japan": "jp", "jp": "jp",
    "turkey": "tr", "turkiye": "tr", "türkiye": "tr", "tr": "tr",
    "usa": "us", "united states": "us", "amerika": "us", "us": "us",
    "uk": "gb", "united kingdom": "gb", "england": "gb", "ingiltere": "gb", "gb": "gb",
    "scotland": "gb-sct", "iskoçya": "gb-sct", "iskocya": "gb-sct",
    "wales": "gb-wls", "galler": "gb-wls",
    "ireland": "ie", "irlanda": "ie", "ie": "ie",
    "germany": "de", "almanya": "de", "de": "de",
    "france": "fr", "fransa": "fr", "fr": "fr",
    "italy": "it", "italya": "it", "it": "it",
    "spain": "es", "ispanya": "es", "es": "es",
    "poland": "pl", "polonya": "pl", "pl": "pl",
    "netherlands": "nl", "hollanda": "nl", "holland": "nl", "nl": "nl",
    "belgium": "be", "belçika": "be", "belcika": "be", "be": "be",
    "portugal": "pt", "portekiz": "pt", "pt": "pt",
    "croatia": "hr", "hırvatistan": "hr", "hirvatistan": "hr", "hr": "hr",
    "serbia": "rs", "sırbistan": "rs", "sirbistan": "rs", "rs": "rs",
    "slovenia": "si", "slovenya": "si", "si": "si",
    "slovakia": "sk", "slovakya": "sk", "sk": "sk",
    "czechia": "cz", "czech republic": "cz", "çekya": "cz", "cekya": "cz", "cz": "cz",
    "austria": "at", "avusturya": "at", "at": "at",
    "switzerland": "ch", "isviçre": "ch", "isvicre": "ch", "ch": "ch",
    "denmark": "dk", "danimarka": "dk", "dk": "dk",
    "norway": "no", "norveç": "no", "norvec": "no", "no": "no",
    "sweden": "se", "isveç": "se", "isvec": "se", "se": "se",
    "finland": "fi", "finlandiya": "fi", "fi": "fi",
    "iceland": "is", "izlanda": "is",
    "hungary": "hu", "macaristan": "hu", "hu": "hu",
    "romania": "ro", "romanya": "ro", "ro": "ro",
    "bulgaria": "bg", "bulgaristan": "bg", "bg": "bg",
    "ukraine": "ua", "ukrayna": "ua", "ua": "ua",
    "greece": "gr", "yunanistan": "gr", "gr": "gr",
    "russia": "ru", "rusya": "ru", "ru": "ru",
    "bosnia": "ba", "bosna": "ba", "bosnia and herzegovina": "ba",
    "albania": "al", "arnavutluk": "al",
    "north macedonia": "mk", "kuzey makedonya": "mk",
    "montenegro": "me", "karadağ": "me",
    "azerbaijan": "az", "azerbaycan": "az", "az": "az",
    "georgia": "ge", "gürcistan": "ge", "gurcistan": "ge",
    "kazakhstan": "kz", "kazakistan": "kz",
    "uzbekistan": "uz", "özbekistan": "uz",
    "brazil": "br", "brezilya": "br", "br": "br",
    "argentina": "ar", "arjantin": "ar", "ar": "ar",
    "uruguay": "uy", "uy": "uy",
    "colombia": "co", "kolombiya": "co", "co": "co",
    "chile": "cl", "şili": "cl", "sili": "cl", "cl": "cl",
    "peru": "pe", "ecuador": "ec", "ekvador": "ec",
    "paraguay": "py", "venezuela": "ve",
    "mexico": "mx", "meksika": "mx", "mx": "mx",
    "canada": "ca", "kanada": "ca", "ca": "ca",
    "egypt": "eg", "mısır": "eg", "misir": "eg", "eg": "eg",
    "morocco": "ma", "fas": "ma", "ma": "ma",
    "senegal": "sn", "nigeria": "ng", "nijerya": "ng",
    "ghana": "gh", "gana": "gh", "cameroon": "cm", "kamerun": "cm",
    "ivory coast": "ci", "fildişi sahili": "ci",
    "algeria": "dz", "cezayir": "dz", "tunisia": "tn", "tunus": "tn",
    "south africa": "za", "güney afrika": "za",
    "china": "cn", "çin": "cn", "cin": "cn", "cn": "cn",
    "south korea": "kr", "güney kore": "kr", "korea": "kr", "kr": "kr",
    "india": "in", "hindistan": "in", "in": "in",
    "pakistan": "pk", "indonesia": "id", "endonezya": "id",
    "thailand": "th", "tayland": "th", "vietnam": "vn",
    "philippines": "ph", "filipinler": "ph",
    "malaysia": "my", "malezya": "my", "singapore": "sg", "singapur": "sg",
    "australia": "au", "avustralya": "au", "au": "au",
    "new zealand": "nz", "yeni zelanda": "nz",
    "uae": "ae", "dubai": "ae", "birleşik arap emirlikleri": "ae", "ae": "ae",
    "saudi arabia": "sa", "suudi arabistan": "sa", "sa": "sa",
    "qatar": "qa", "katar": "qa", "qa": "qa",
    "iran": "ir", "iraq": "iq", "irak": "iq", "israel": "il", "israil": "il",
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
    # Use Turkish İ/I casing only when video lang is Turkish or strictly Turkish letters (ğ,ş,ı,İ,Ğ,Ş) appear.
    # Prevents corrupting European names like "Björn Kuipers" -> "BJÖRN KUİPERS" in English videos.
    is_tr = (lang == "tr") or any(c in t for c in "ğşıİĞŞ")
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


def _gen_whoosh_soft(path: Path):
    """Gentle warm breeze transition for documentary & emotional videos (no harsh static burst)."""
    dur = 0.48
    t = np.linspace(0, dur, int(SR * dur), endpoint=False, dtype=np.float32)
    noise = np.random.default_rng(17).normal(0, 1, len(t)).astype(np.float32)
    env = np.sin(np.pi * (t / dur)) ** 2.1
    warm = _lowpass(noise, 680) - _lowpass(noise, 140)
    pad = np.sin(2 * np.pi * (110.0 * np.exp(-1.1 * t)) * t) * np.exp(-4.5 * t) * 0.28
    sig = (warm * env * 1.15) + pad
    pan_l = np.linspace(0.95, 0.72, len(t), dtype=np.float32)
    pan_r = np.linspace(0.72, 0.95, len(t), dtype=np.float32)
    _save_wav(path, np.stack([sig * pan_l, sig * pan_r], axis=1) * 0.72)


def _gen_ambient_score(
    path: Path,
    chords_hz: list[list[float]],
    bar_sec: float = 4.6,
    pluck_notes_hz: list[float] | None = None,
    seed: int = 404,
):
    """Warm cinematic ambient score: detuned stereo pads, breathing swell, soft felt-piano plucks (zero dry drums)."""
    n_bars = len(chords_hz)
    duration_sec = n_bars * bar_sec
    n_samples = int(SR * duration_sec)
    mix_l = np.zeros(n_samples, dtype=np.float32)
    mix_r = np.zeros(n_samples, dtype=np.float32)

    for b_idx, chord in enumerate(chords_hz):
        ov_sec = 0.8
        s0 = max(0, int((b_idx * bar_sec - (ov_sec * 0.4 if b_idx > 0 else 0.0)) * SR))
        s1 = min(n_samples, int(((b_idx + 1) * bar_sec + ov_sec * 0.6) * SR))
        seg_n = s1 - s0
        if seg_n <= 0:
            continue
        lt = np.linspace(0, seg_n / SR, seg_n, endpoint=False, dtype=np.float32)
        seg_dur = seg_n / SR
        fade_in = np.minimum(1.0, lt / 1.15)
        fade_out = np.minimum(1.0, (seg_dur - lt) / 1.25)
        env = (fade_in * fade_out) ** 1.35
        swell = 0.72 + 0.28 * np.sin(2 * np.pi * lt / max(seg_dur, 1.0) - np.pi / 2)

        pad_l = np.zeros(seg_n, dtype=np.float32)
        pad_r = np.zeros(seg_n, dtype=np.float32)
        for ni, f in enumerate(chord):
            d = 1.003 + 0.001 * (ni % 2)
            w_l = np.sin(2 * np.pi * f * lt) + 0.30 * np.sin(2 * np.pi * (f / d) * lt)
            w_r = np.sin(2 * np.pi * f * lt) + 0.30 * np.sin(2 * np.pi * (f * d) * lt)
            weight = 0.42 if ni == 0 else (0.24 / max(1, len(chord) - 1) * 2.0)
            pad_l += w_l * weight
            pad_r += w_r * weight

        sub = np.sin(2 * np.pi * (chord[0] * 0.5) * lt) * 0.26
        mix_l[s0:s1] += (pad_l + sub) * env * swell * 0.42
        mix_r[s0:s1] += (pad_r + sub) * env * swell * 0.42

        if pluck_notes_hz:
            for p_i in range(2):
                p_freq = pluck_notes_hz[(b_idx * 2 + p_i) % len(pluck_notes_hz)]
                p_start = int((b_idx * bar_sec + (0.65 if p_i == 0 else bar_sec * 0.52)) * SR)
                p_len = min(int(2.4 * SR), n_samples - p_start)
                if p_len > 100:
                    pt = np.linspace(0, p_len / SR, p_len, endpoint=False, dtype=np.float32)
                    p_env = (1.0 - np.exp(-26.0 * pt)) * np.exp(-2.1 * pt)
                    tone = (
                        np.sin(2 * np.pi * p_freq * pt) * 0.68
                        + np.sin(2 * np.pi * (p_freq * 2.0) * pt) * 0.14
                    ) * p_env * 0.19
                    pan = 0.65 if p_i == 0 else 1.25
                    mix_l[p_start:p_start + p_len] += tone * pan
                    mix_r[p_start:p_start + p_len] += tone * (2.0 - pan)

    mix_l = _lowpass(mix_l, 2200)
    mix_r = _lowpass(mix_r, 2200)
    _save_wav(path, np.tanh(np.stack([mix_l, mix_r], axis=1) * 0.92))
    del mix_l, mix_r
    gc.collect()


def ensure_audio_assets(
    data_dir: Path,
    music_vibe: str = "energetic",
    narration_tone: str = "auto",
    custom_music: str | None = None,
) -> dict:
    sfx_dir = data_dir / "assets" / "sfx"
    music_dir = data_dir / "assets" / "music"
    sfx_dir.mkdir(parents=True, exist_ok=True)
    music_dir.mkdir(parents=True, exist_ok=True)

    calm_mood = music_vibe in ("documentary", "emotional") or narration_tone in ("cinematic", "warm")
    files = {
        "whoosh": sfx_dir / ("whoosh_soft_v6.wav" if calm_mood else "whoosh_v5.wav"),
        "impact": sfx_dir / "impact_v5.wav",
        "tick": sfx_dir / "tick_v5.wav",
        "reveal": sfx_dir / "reveal_v5.wav",
    }
    if calm_mood:
        if not files["whoosh"].exists():
            _gen_whoosh_soft(files["whoosh"])
    else:
        if not files["whoosh"].exists():
            _gen_whoosh(files["whoosh"])
    if not files["impact"].exists():
        _gen_impact(files["impact"])
    if not files["tick"].exists():
        _gen_tick(files["tick"])
    if not files["reveal"].exists():
        _gen_reveal(files["reveal"])

    if music_vibe == "emotional" or (music_vibe == "documentary" and narration_tone == "cinematic"):
        m_path = music_dir / "ambient_emo_v6.wav"
        if not m_path.exists():
            _gen_ambient_score(
                m_path,
                chords_hz=[
                    [110.00, 164.81, 220.00, 261.63],
                    [87.31, 130.81, 174.61, 220.00],
                    [130.81, 196.00, 246.94, 329.63],
                    [98.00, 146.83, 196.00, 246.94],
                ],
                bar_sec=4.6,
                pluck_notes_hz=[523.25, 659.25, 587.33, 440.00, 659.25, 523.25, 493.88, 392.00],
                seed=505,
            )
    elif music_vibe == "documentary":
        m_path = music_dir / "ambient_doc_v6.wav"
        if not m_path.exists():
            _gen_ambient_score(
                m_path,
                chords_hz=[
                    [73.42, 110.00, 174.61, 220.00],
                    [116.54, 174.61, 220.00, 293.66],
                    [87.31, 130.81, 174.61, 220.00],
                    [130.81, 196.00, 261.63, 329.63],
                ],
                bar_sec=4.4,
                pluck_notes_hz=[440.00, 523.25, 587.33, 440.00, 523.25, 659.25, 587.33, 392.00],
                seed=404,
            )
    else:
        vibes = {
            "energetic": (music_dir / "beat_energetic_v5.wav", 124, [73.42, 73.42, 58.27, 65.41], {0, 6, 8, 14}, 101),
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


BAD_STOCK_TAGS = (
    "cartoon", "animation", "animated", "vector", "illustration", "clipart",
    "drawing", "icon", "green screen", "chroma", "motion graphics", "comic",
    "anime", "3d", "render", "avatar", "emoji", "silhouette", "stick figure",
    "mascot", "flat design", "doodle", "sketch", "logo", "intro", "template",
    "watermark", "shutterstock", "getty", "istock", "alamy", "dreamstime",
    "123rf", "depositphotos", "stock photo", "sample", "preview",
)

BAD_ENTITY_IMAGE_WORDS = (
    "poster", "logo", "coat of arms", "flag of", "flag_", "map of", "diagram",
    "drawing", "svg", "icon", "emblem", "stamp", "cartoon", "vector",
    "illustration", "plaque", "signature", "autograph", "statue", "jersey",
    "kit ", "uniform", "screenshot", "chart", "graph", "badge", "crest",
    "stadium plan", "tactics", "lineup", "formation", "commons-logo",
    "wikinews", "disambig", "no_image", "placeholder", "seal of", "coin",
    "medal", "trophy", "watermark", "shutterstock", "getty", "istock",
    "alamy", "dreamstime", "123rf", "depositphotos", "reuters", "afp ",
    "grave", "tombstone", "cemetery", "memorial plaque", "stadium seating",
)

CONTEXT_DISAMBIGUATORS = (
    "referee", "footballer", "soccer", "football", "goalkeeper", "coach",
    "manager", "tennis", "basketball", "boxing", "boxer", "fighter", "ufc",
    "f1", "formula one", "driver", "cyclist", "swimmer", "athlete", "olympic",
    "actor", "actress", "singer", "musician", "rapper", "director", "author",
    "president", "minister", "king", "queen", "general", "scientist",
    "physicist", "entrepreneur", "founder", "ceo", "billionaire", "investor",
    "car", "supercar", "coupe", "ferrari", "mercedes", "rolls-royce", "porsche",
    "bugatti", "lamborghini", "ship", "vessel", "aircraft", "plane", "rocket",
    "bridge", "tower", "museum", "temple", "stadium", "volcano", "mountain",
    "christmas", "holiday", "wreath", "ornament", "candle", "lantern", "lamp",
)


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


def _extract_context_hint(sc: dict, job: dict) -> str:
    """Extracts a clean disambiguation keyword (e.g. 'referee', 'car', 'footballer') from scene/job metadata."""
    blob = " ".join([
        str(sc.get("stock_query") or ""),
        str(sc.get("subtitle") or ""),
        str(sc.get("narration") or ""),
        str(job.get("title") or ""),
        str(job.get("series_tag") or ""),
    ]).lower()
    if any(k in blob for k in ("hakem", "referee", " ref ", "officiat", "whistle")):
        return "referee"
    for term in CONTEXT_DISAMBIGUATORS:
        if re.search(rf"\b{re.escape(term)}\b", blob):
            return term
    return ""


def _build_entity_query(sc: dict, mode: str, job: dict) -> str:
    eq = str(sc.get("entity_query") or "").strip()
    if eq:
        return eq
    if mode == "ranking" or sc.get("type") == "reveal":
        subj = str(sc.get("subject") or sc.get("player") or "").strip()
        if subj:
            return subj
    return str(sc.get("stock_query") or sc.get("photo_query") or sc.get("headline") or job.get("title") or "").strip()


def _should_use_entity_photo(sc: dict, mode: str, job: dict, visual_mode: str = "auto") -> bool:
    vm = (visual_mode or "auto").lower()
    if vm == "photo":
        return True
    if vm == "stock":
        return False
    vt = str(sc.get("visual_type") or "").strip().lower()
    if vt == "entity":
        return True
    if vt == "stock":
        return False
    if str(sc.get("entity_query") or "").strip():
        return True
    if mode == "ranking" and str(sc.get("subject") or sc.get("player") or "").strip():
        return True
    return False


def _save_valid_photo_bytes(raw: bytes, out_path: Path, min_w: int = 320, min_h: int = 260) -> Path | None:
    if not raw or len(raw) < 4_000:
        return None
    try:
        img = Image.open(io.BytesIO(raw))
        img.load()
        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            alpha = np.array(rgba.getchannel("A"))
            if float(np.mean(alpha < 128)) > 0.18:
                return None
            bg = Image.new("RGB", rgba.size, (14, 18, 28))
            bg.paste(rgba, mask=rgba.getchannel("A"))
            img = bg
        else:
            img = img.convert("RGB")

        w, h = img.size
        if w < min_w or h < min_h:
            return None
        ratio = w / max(h, 1)
        if ratio < 0.42 or ratio > 2.35:
            return None

        out_path.parent.mkdir(parents=True, exist_ok=True)
        img.thumbnail((1400, 1400), Image.Resampling.LANCZOS)
        img.save(out_path, "JPEG", quality=92)
        return out_path
    except Exception:
        return None


def _entity_tokens(query: str) -> list[str]:
    stop = {"the", "and", "for", "with", "from", "flag", "photo", "portrait", "official", "referee"}
    return [
        t for t in re.split(r"[^a-zA-Z0-9çğıöşüÇĞİÖŞÜąćęłńóśźżäöüß]+", (query or "").lower())
        if len(t) >= 3 and t not in stop
    ]


def _ascii_fold(s: str) -> str:
    rep = str.maketrans("çğıöşüÇĞİÖŞÜáàâäãåéèêëíìîïóòôöõúùûüñýćłńśźżžš", "cgiosuCGIOSUaaaaaaeeeeiiiiooooouuuunyclnszzzs")
    return (s or "").translate(rep).lower()


def _pick_wiki_page_photo_url(p: dict, q_fold_tokens: list[str], ctx_fold: str, clean_q: str, min_score: int = 4) -> tuple[int, str | None]:
    title = str(p.get("title") or "")
    title_fold = _ascii_fold(title)
    desc_fold = _ascii_fold(str(p.get("description") or "") + " " + str(p.get("extract") or ""))
    if "may refer to" in desc_fold or "disambiguation" in desc_fold or "anlam ayrimi" in desc_fold:
        return -99, None

    img_obj = p.get("thumbnail") or {}
    orig_obj = p.get("original") or {}
    url = img_obj.get("source") or orig_obj.get("source")
    if not url:
        return -99, None
    low_u = url.lower()
    if any(ext in low_u for ext in (".svg", ".gif", ".tif", ".tiff")):
        return -99, None
    if any(bw in low_u for bw in ("flag_of", "coat_of_arms", "logo", "emblem", "seal_of", "map_of", "no_free_image", "placeholder")):
        return -99, None

    if orig_obj.get("source") and not any(ext in orig_obj["source"].lower() for ext in (".svg", ".gif", ".tif")):
        ow = int(orig_obj.get("width") or 0)
        oh = int(orig_obj.get("height") or 0)
        if 480 <= ow <= 2600 and 380 <= oh <= 2600:
            url = orig_obj["source"]

    score = 0
    matched_toks = sum(1 for t in q_fold_tokens if t in title_fold)
    if q_fold_tokens and matched_toks == 0:
        return -99, None
    score += matched_toks * 6
    if title_fold == _ascii_fold(clean_q):
        score += 10
    if ctx_fold and ctx_fold in desc_fold:
        score += 8
    if ctx_fold == "referee" and any(w in desc_fold for w in ("referee", "hakem", "football official", "fifa", "arbitro", "schiedsrichter", "scheidsrechter", "sedzia", "arbitre")):
        score += 12
    tw = int(img_obj.get("width") or 0)
    th = int(img_obj.get("height") or 0)
    if max(tw, th) >= 800:
        score += 3
    if th >= tw:
        score += 2
    if score < min_score:
        return -99, None
    return score, url


def _wikipedia_langlink_photo(wk_src: str, page_title: str, target_langs: tuple[str, ...] = ("de", "nl", "pl", "it", "fr", "es", "pt")) -> list[tuple[str, str, str]]:
    """Checks native-language Wikipedia editions via langlinks for higher-res authentic portraits."""
    found = []
    try:
        r = requests.get(
            f"https://{wk_src}.wikipedia.org/w/api.php",
            params={"action": "query", "format": "json", "titles": page_title, "prop": "langlinks", "lllimit": 40},
            headers=HEADERS,
            timeout=8,
        )
        if r.status_code != 200:
            return []
        pages = list((r.json().get("query", {}).get("pages") or {}).values())
        if not pages:
            return []
        ll_map = {ll.get("lang"): ll.get("*") for ll in (pages[0].get("langlinks") or []) if ll.get("lang") in target_langs and ll.get("*")}
    except Exception:
        return []

    for lg in target_langs:
        lt = ll_map.get(lg)
        if not lt:
            continue
        try:
            r2 = requests.get(
                f"https://{lg}.wikipedia.org/w/api.php",
                params={"action": "query", "format": "json", "titles": lt, "prop": "pageimages", "piprop": "original|thumbnail", "pithumbsize": 1080},
                headers=HEADERS,
                timeout=8,
            )
            if r2.status_code != 200:
                continue
            for p2 in (r2.json().get("query", {}).get("pages") or {}).values():
                orig = p2.get("original") or {}
                thumb = p2.get("thumbnail") or {}
                u = orig.get("source") or thumb.get("source")
                if not u:
                    continue
                low_u = u.lower()
                if any(ext in low_u for ext in (".svg", ".gif", ".tif", ".tiff")):
                    continue
                if any(bw in low_u for bw in ("flag_of", "coat_of_arms", "logo", "emblem", "map_of")):
                    continue
                found.append((f"wp_{lg}_{p2.get('pageid')}", u, f"{lt} ({lg.upper()} Wiki)"))
                if len(found) >= 2:
                    return found
        except Exception:
            continue
    return found


def _wikipedia_lead_photo(
    entity_query: str,
    context_hint: str,
    cache_dir: Path,
    used_ids: set[str],
    lang: str = "en",
) -> Path | None:
    """Fetches authentic, curated lead photo from EN/TR Wikipedia and falls back to native-language langlinks."""
    if not entity_query or len(entity_query.strip()) < 2:
        return None

    clean_q = entity_query.strip()
    search_queries = [clean_q]
    if context_hint and context_hint.lower() not in clean_q.lower():
        search_queries.append(f"{clean_q} {context_hint}")

    wikis = ["en", "tr"] if lang != "tr" else ["tr", "en"]
    q_fold_tokens = [_ascii_fold(t) for t in _entity_tokens(clean_q)]
    ctx_fold = _ascii_fold(context_hint)
    matched_titles_for_ll: list[tuple[str, str]] = []

    for wk in wikis:
        api_url = f"https://{wk}.wikipedia.org/w/api.php"
        for sq in search_queries:
            try:
                resp = requests.get(
                    api_url,
                    params={
                        "action": "query",
                        "format": "json",
                        "generator": "search",
                        "gsrsearch": sq,
                        "gsrlimit": 5,
                        "prop": "pageimages|description|extracts",
                        "piprop": "original|thumbnail",
                        "pithumbsize": 1080,
                        "exintro": "1",
                        "explaintext": "1",
                        "exsentences": "2",
                        "redirects": "1",
                    },
                    headers=HEADERS,
                    timeout=10,
                )
                if resp.status_code != 200:
                    continue
                pages = list((resp.json().get("query", {}).get("pages") or {}).values())
                if not pages:
                    continue

                scored = []
                for p in pages:
                    t = str(p.get("title") or "")
                    t_fold = _ascii_fold(t)
                    if q_fold_tokens and sum(1 for tok in q_fold_tokens if tok in t_fold) > 0:
                        matched_titles_for_ll.append((wk, t))
                    sc_val, url = _pick_wiki_page_photo_url(p, q_fold_tokens, ctx_fold, clean_q)
                    if url is None:
                        continue
                    pid_key = f"wp_{wk}_{p.get('pageid')}"
                    if pid_key in used_ids:
                        sc_val -= 12
                    scored.append((sc_val, pid_key, url))

                scored.sort(key=lambda x: x[0], reverse=True)
                for sc_val, pid_key, url in scored:
                    if sc_val < 4:
                        continue
                    raw = _download_bytes(url, timeout=14, max_bytes=8_000_000)
                    if not raw:
                        continue
                    out = cache_dir / f"{pid_key}_{slugify(clean_q)[:24]}.jpg"
                    saved = _save_valid_photo_bytes(raw, out, min_w=320, min_h=260)
                    if saved:
                        used_ids.add(pid_key)
                        return saved
            except Exception:
                continue

    seen_ll = set()
    for wk_src, title in matched_titles_for_ll[:2]:
        if (wk_src, title) in seen_ll:
            continue
        seen_ll.add((wk_src, title))
        for pid_key, url, _ in _wikipedia_langlink_photo(wk_src, title):
            if pid_key in used_ids:
                continue
            raw = _download_bytes(url, timeout=14, max_bytes=8_000_000)
            if not raw:
                continue
            out = cache_dir / f"{pid_key}_{slugify(clean_q)[:24]}.jpg"
            saved = _save_valid_photo_bytes(raw, out, min_w=320, min_h=260)
            if saved:
                used_ids.add(pid_key)
                return saved
    return None


def _is_safe_public_url(url: str) -> bool:
    """Blocks non-HTTP(S) schemes and private/loopback/link-local/reserved IPs to prevent SSRF."""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        host = parsed.hostname.lower()
        if host in ("localhost", "localhost.localdomain") or host.endswith(".local"):
            return False
        infos = socket.getaddrinfo(host, None)
        if not infos:
            return False
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
                return False
        return True
    except Exception:
        return False


def _download_custom_url_media(url: str, photos_dir: Path, clips_dir: Path) -> tuple[Path | None, str]:
    """Downloads a user-supplied direct image/video URL safely. Returns (path, 'image'|'video'|'')."""
    u = (url or "").strip()
    if not u or not _is_safe_public_url(u):
        return None, ""
    try:
        with requests.get(u, headers=HEADERS, timeout=20, stream=True, allow_redirects=True) as resp:
            if not _is_safe_public_url(resp.url):
                return None, ""
            resp.raise_for_status()
            ctype = (resp.headers.get("Content-Type") or "").lower()
            is_video = ctype.startswith("video/") or u.lower().split("?")[0].endswith((".mp4", ".mov", ".webm"))
            if "text/html" in ctype or "application/json" in ctype:
                return None, ""
            max_b = 20_000_000 if is_video else 10_000_000
            buf = bytearray()
            for chunk in resp.iter_content(chunk_size=65536):
                buf.extend(chunk)
                if len(buf) > max_b:
                    return None, ""
            raw = bytes(buf)
    except Exception:
        return None, ""

    uh = hashlib.md5(u.encode()).hexdigest()[:12]
    if is_video and len(raw) > 20_000:
        clips_dir.mkdir(parents=True, exist_ok=True)
        out_v = clips_dir / f"cust_{uh}.mp4"
        out_v.write_bytes(raw)
        return out_v, "video"

    out_i = photos_dir / f"cust_{uh}.jpg"
    saved = _save_valid_photo_bytes(raw, out_i, min_w=240, min_h=200)
    if saved:
        return saved, "image"
    return None, ""



def _google_images_free_search(query: str, limit: int = 8) -> list[dict]:
    """
    Best-effort free Google Images HTML/JSON extraction (no Serper/paid API).
    Returns candidate dicts with source/type/title/thumb/url; may return [] if blocked/CAPTCHA.
    """
    q = (query or "").strip()
    if not q:
        return []
    out: list[dict] = []
    seen: set[str] = set()
    try:
        url = "https://www.google.com/search"
        params = {"q": q, "tbm": "isch", "hl": "en", "safe": "active"}
        hdrs = {
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,tr;q=0.8",
        }
        resp = requests.get(url, params=params, headers=hdrs, timeout=9)
        if resp.status_code != 200:
            return []
        html = resp.text or ""
        if "sorry/index" in html or "unusual traffic" in html.lower():
            return []
        # Extract direct image URLs inside Google Images script blocks
        raw_urls = re.findall(r'\["\'](https?://[^"\']+?\.(?:jpe?g|png|webp))(?:\?[^"\']*)?\["\']', html, flags=re.I)
        for u in raw_urls:
            low = u.lower()
            if "gstatic.com" in low or "google.com" in low or "encrypted-tbn" in low:
                continue
            if any(bw in low for bw in BAD_ENTITY_IMAGE_WORDS):
                continue
            if u in seen:
                continue
            seen.add(u)
            out.append({"source": "Google Görseller", "type": "image", "title": q[:55], "thumb": u, "url": u})
            if len(out) >= limit:
                break
    except Exception:
        return []
    return out


def _openverse_search(query: str, limit: int = 8) -> list[dict]:
    """Free, no-API-key CC image search via Openverse."""
    q = (query or "").strip()
    if not q:
        return []
    out: list[dict] = []
    try:
        resp = requests.get(
            "https://api.openverse.org/v1/images/",
            params={"q": q[:80], "page_size": min(max(limit, 4), 16)},
            headers=HEADERS,
            timeout=9,
        )
        if resp.status_code != 200:
            return []
        for it in (resp.json().get("results") or []):
            u = it.get("url") or ""
            th = it.get("thumbnail") or u
            title = str(it.get("title") or q)[:55]
            low = (u + " " + title).lower()
            if not u or any(bw in low for bw in BAD_ENTITY_IMAGE_WORDS):
                continue
            out.append({"source": "Openverse", "type": "image", "title": title, "thumb": th, "url": u})
            if len(out) >= limit:
                break
    except Exception:
        return []
    return out

def search_media_candidates(query: str, context_hint: str = "", pixabay_key: str = "", lang: str = "en", limit: int = 12) -> list[dict]:
    """Returns real, watermark-free candidate photos & videos for the interactive Scene Media Picker."""
    clean_q = (query or "").strip()
    if not clean_q:
        return []
    pxb_key = (pixabay_key or os.getenv("PIXABAY_API_KEY", "")).strip()
    results: list[dict] = []
    seen_urls: set[str] = set()
    q_fold_tokens = [_ascii_fold(t) for t in _entity_tokens(clean_q)]
    ctx_fold = _ascii_fold(context_hint)

    def _add(item: dict):
        u = item.get("url") or ""
        if not u or u in seen_urls:
            return
        seen_urls.add(u)
        results.append(item)

    search_qs = [clean_q]
    if context_hint and context_hint.lower() not in clean_q.lower():
        search_qs.append(f"{clean_q} {context_hint}")
    for wk in (["en", "tr"] if lang != "tr" else ["tr", "en"]):
        for sq in search_qs[:1]:
            try:
                r = requests.get(
                    f"https://{wk}.wikipedia.org/w/api.php",
                    params={
                        "action": "query", "format": "json", "generator": "search",
                        "gsrsearch": sq, "gsrlimit": 5,
                        "prop": "pageimages|description|extracts",
                        "piprop": "original|thumbnail", "pithumbsize": 640,
                        "exintro": "1", "explaintext": "1", "exsentences": "1", "redirects": "1",
                    },
                    headers=HEADERS, timeout=9,
                )
                if r.status_code != 200:
                    continue
                for p in (r.json().get("query", {}).get("pages") or {}).values():
                    sc_val, url = _pick_wiki_page_photo_url(p, q_fold_tokens, ctx_fold, clean_q, min_score=2)
                    if not url:
                        continue
                    thumb = (p.get("thumbnail") or {}).get("source") or url
                    _add({"source": f"Wikipedia ({wk.upper()})", "type": "image", "title": p.get("title") or clean_q, "thumb": thumb, "url": url})
            except Exception:
                continue

    for sq in ([f"{clean_q} {context_hint}".strip(), clean_q] if context_hint else [clean_q]):
        try:
            r = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query", "format": "json", "generator": "search",
                    "gsrsearch": f"filetype:bitmap {sq}", "gsrnamespace": 6, "gsrlimit": 12,
                    "prop": "imageinfo", "iiprop": "url|mime|size", "iiurlwidth": 640,
                },
                headers=HEADERS, timeout=10,
            )
            if r.status_code != 200:
                continue
            for p in (r.json().get("query", {}).get("pages") or {}).values():
                title = str(p.get("title") or "")
                low_t = _ascii_fold(title)
                if any(bw in low_t for bw in BAD_ENTITY_IMAGE_WORDS):
                    continue
                info = (p.get("imageinfo") or [{}])[0]
                mime = str(info.get("mime") or "").lower()
                if "jpeg" not in mime and "jpg" not in mime and "webp" not in mime:
                    continue
                iw, ih = int(info.get("width") or 0), int(info.get("height") or 0)
                if iw < 420 or ih < 320:
                    continue
                ratio = iw / max(ih, 1)
                if ratio < 0.45 or ratio > 2.25:
                    continue
                thumb = info.get("thumburl") or info.get("url")
                if thumb:
                    _add({"source": "Wikimedia", "type": "image", "title": title.replace("File:", "")[:60], "thumb": thumb, "url": thumb})
                if len(results) >= limit:
                    break
        except Exception:
            continue
        if len(results) >= limit:
            break

    if pxb_key and len(results) < limit:
        try:
            r = requests.get(
                "https://pixabay.com/api/",
                params={"key": pxb_key, "q": clean_q[:90], "image_type": "photo", "per_page": 8, "safesearch": "true"},
                headers=HEADERS, timeout=9,
            )
            if r.status_code == 200:
                for h in (r.json().get("hits") or []):
                    tags = str(h.get("tags") or "")
                    if any(bt in _ascii_fold(tags) for bt in BAD_STOCK_TAGS):
                        continue
                    url = h.get("largeImageURL") or h.get("webformatURL")
                    thumb = h.get("webformatURL") or url
                    if url:
                        _add({"source": "Pixabay Foto", "type": "image", "title": tags[:55], "thumb": thumb, "url": url})
                    if len(results) >= limit:
                        break
        except Exception:
            pass

    if pxb_key and len(results) < limit:
        try:
            r = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": pxb_key, "q": clean_q[:90], "video_type": "film", "per_page": 6, "safesearch": "true"},
                headers=HEADERS, timeout=9,
            )
            if r.status_code == 200:
                for h in (r.json().get("hits") or []):
                    tags = str(h.get("tags") or "")
                    if any(bt in _ascii_fold(tags) for bt in BAD_STOCK_TAGS):
                        continue
                    vids = h.get("videos") or {}
                    med = vids.get("medium") or vids.get("small") or {}
                    v_url = med.get("url")
                    thumb = med.get("thumbnail") or ""
                    if v_url:
                        _add({"source": "Pixabay Video", "type": "video", "title": tags[:55], "thumb": thumb, "url": v_url})
                    if len(results) >= limit:
                        break
        except Exception:
            pass

    if len(results) < limit:
        for gi in _google_images_free_search(clean_q, limit=6):
            _add(gi)
            if len(results) >= limit:
                break

    if len(results) < limit:
        for ov in _openverse_search(clean_q, limit=6):
            _add(ov)
            if len(results) >= limit:
                break

    return results[:limit]


def _wikimedia_photo_clean(
    query: str,
    cache_dir: Path,
    used_ids: set[str] | None = None,
    context_hint: str = "",
    require_entity_match: bool = False,
) -> Path | None:
    if not query:
        return None
    used = used_ids if used_ids is not None else set()
    clean_q = query.strip()
    q_variants = [clean_q]
    if context_hint and context_hint.lower() not in clean_q.lower():
        q_variants.insert(0, f"{clean_q} {context_hint}")

    req_tokens = [_ascii_fold(t) for t in _entity_tokens(clean_q)]
    ctx_fold = _ascii_fold(context_hint)

    for sq in q_variants:
        try:
            resp = requests.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrsearch": f"filetype:bitmap {sq}",
                    "gsrnamespace": 6,
                    "gsrlimit": 14,
                    "prop": "imageinfo",
                    "iiprop": "url|mime|size",
                    "iiurlwidth": 1080,
                },
                headers=HEADERS,
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            pages = list((resp.json().get("query", {}).get("pages") or {}).values())
            scored = []
            for p in pages:
                title = str(p.get("title") or "")
                low_t = _ascii_fold(title)
                if any(bw in low_t for bw in BAD_ENTITY_IMAGE_WORDS):
                    continue
                info = (p.get("imageinfo") or [{}])[0]
                mime = str(info.get("mime") or "").lower()
                if "jpeg" not in mime and "jpg" not in mime and "webp" not in mime:
                    continue
                iw = int(info.get("width") or 0)
                ih = int(info.get("height") or 0)
                if iw < 420 or ih < 320:
                    continue
                ratio = iw / max(ih, 1)
                if ratio < 0.45 or ratio > 2.25:
                    continue

                matched = sum(1 for t in req_tokens if t in low_t)
                if require_entity_match and req_tokens and matched == 0:
                    continue

                wid = f"wm_{p.get('pageid')}"
                if wid in used:
                    continue

                score = matched * 6
                if ctx_fold and ctx_fold in low_t:
                    score += 5
                if ih >= iw:
                    score += 3
                if iw >= 800:
                    score += 2
                url = info.get("thumburl") or info.get("url")
                if url:
                    scored.append((score, wid, url))

            scored.sort(key=lambda x: x[0], reverse=True)
            for _, wid, url in scored[:3]:
                raw = _download_bytes(url, timeout=14, max_bytes=8_000_000)
                if not raw:
                    continue
                out = cache_dir / f"{wid}_{slugify(clean_q)[:20]}.jpg"
                saved = _save_valid_photo_bytes(raw, out, min_w=360, min_h=280)
                if saved:
                    used.add(wid)
                    return saved
        except Exception:
            continue
    return None


HABITAT_CONFLICT_GROUPS = [
    (
        ("forest", "woodland", "mushroom", "mushrooms", "fungi", "fungus", "mycelium", "moss", "jungle", "pine", "oak", "bark", "orman", "mantar"),
        ("beach", "ocean", "sea", "coast", "coastal", "seaside", "cliff", "wave", "waves", "surf", "island", "desert", "dune", "office", "traffic", "city", "car", "highway", "airplane"),
    ),
    (
        ("desert", "canyon", "dune", "sahara", "sand"),
        ("snow", "winter", "glacier", "ice", "ocean", "wave", "office", "city"),
    ),
    (
        ("snow", "winter", "arctic", "glacier", "blizzard", "kar"),
        ("beach", "palm", "tropical", "desert", "summer", "surf"),
    ),
    (
        ("ocean", "underwater", "coral", "whale", "dolphin", "sea", "submarine", "okyanus", "deniz"),
        ("desert", "mountain", "office", "forest", "city", "car"),
    ),
    (
        ("space", "galaxy", "nebula", "planet", "astronaut", "rocket", "uzay"),
        ("forest", "beach", "kitchen", "car", "city", "office"),
    ),
]


def _habitat_conflict_penalty(query_blob: str, tags_low: str) -> int:
    """Heavily penalizes mismatched biomes (e.g. ocean cliff root for a forest mushroom video)."""
    q_fold = _ascii_fold(query_blob)
    pen = 0
    for triggers, banned in HABITAT_CONFLICT_GROUPS:
        if any(re.search(rf"\b{re.escape(tr)}\b", q_fold) for tr in triggers):
            for bw in banned:
                if not re.search(rf"\b{re.escape(bw)}\b", q_fold) and re.search(rf"\b{re.escape(bw)}\b", tags_low):
                    pen += 14
    return min(pen, 42)


def _pixabay_find_video_candidates(
    query: str,
    api_key: str,
    used_ids: set[str],
    topic_context: str = "",
) -> tuple[list[str], str | None]:
    """Pixabay real-film HD video search with strict primary-noun matching & habitat conflict penalty."""
    if not api_key or not query:
        return [], None

    q_words = [_ascii_fold(w) for w in re.sub(r"[^a-zA-Z0-9\s]", " ", query).split() if len(w) > 2]
    ctx_blob = f"{query} {topic_context}".strip()
    ctx_words = [w for w in {_ascii_fold(x) for x in re.sub(r"[^a-zA-Z0-9\s]", " ", topic_context).split() if len(x) > 3} if w not in q_words]

    for q in _build_query_variants(query):
        try:
            resp = requests.get(
                "https://pixabay.com/api/videos/",
                params={"key": api_key, "q": q[:90], "video_type": "film", "per_page": 20, "safesearch": "true"},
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
                tags_low = _ascii_fold(str(h.get("tags") or ""))
                if any(bt in tags_low for bt in BAD_STOCK_TAGS):
                    continue
                if h.get("type") and str(h.get("type")).lower() == "animation":
                    continue
                dur_h = float(h.get("duration") or 0)
                if dur_h and dur_h < 3.0:
                    continue

                vids = h.get("videos") or {}
                urls = []
                best_vw, best_vh = 0, 0
                for tier in ("medium", "large", "small", "tiny"):
                    v = vids.get(tier) or {}
                    u = v.get("url")
                    sz = v.get("size", 0) or 0
                    vw = int(v.get("width", 0) or 0)
                    vh = int(v.get("height", 0) or 0)
                    if u and (sz == 0 or sz <= 19_000_000):
                        if not urls:
                            best_vw, best_vh = vw, vh
                        urls.append(u)
                if not urls:
                    continue

                q_matches = sum(1 for kw in q_words if kw in tags_low)
                c_matches = sum(1 for cw in ctx_words[:6] if cw in tags_low)
                score = 0
                if hid not in used_ids:
                    score += 12
                score += q_matches * 7
                score += min(c_matches, 3) * 4
                if q_words and q_matches == 0:
                    score -= 18
                score -= _habitat_conflict_penalty(ctx_blob, tags_low)
                if best_vh > best_vw:
                    score += 6
                if max(best_vw, best_vh) >= 1280:
                    score += 3
                elif max(best_vw, best_vh) < 640:
                    score -= 6
                if 4 <= dur_h <= 35:
                    score += 2
                scored.append((score, hid, urls))

            if scored:
                scored.sort(key=lambda x: x[0], reverse=True)
                best_score, hid, urls = scored[0]
                if best_score < -4:
                    continue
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


def _pixabay_find_photo(
    query: str,
    api_key: str,
    cache_dir: Path,
    used_ids: set[str],
    topic_context: str = "",
) -> Path | None:
    if not api_key or not query:
        return None
    q_words = [_ascii_fold(w) for w in re.sub(r"[^a-zA-Z0-9\s]", " ", query).split() if len(w) > 2]
    ctx_blob = f"{query} {topic_context}".strip()
    for q in _build_query_variants(query):
        try:
            resp = requests.get(
                "https://pixabay.com/api/",
                params={"key": api_key, "q": q[:90], "image_type": "photo", "orientation": "vertical", "per_page": 16, "safesearch": "true"},
                headers=HEADERS,
                timeout=12,
            )
            if resp.status_code != 200:
                continue
            hits = resp.json().get("hits") or []
            scored = []
            for h in hits:
                hid = f"ph_{h.get('id', '')}"
                if hid in used_ids:
                    continue
                tags_low = _ascii_fold(str(h.get("tags") or ""))
                if any(bt in tags_low for bt in BAD_STOCK_TAGS):
                    continue
                q_matches = sum(1 for kw in q_words if kw in tags_low)
                score = q_matches * 6 - _habitat_conflict_penalty(ctx_blob, tags_low)
                if q_words and q_matches == 0:
                    score -= 10
                url = h.get("largeImageURL") or h.get("webformatURL")
                if url:
                    scored.append((score, hid, url))
            scored.sort(key=lambda x: x[0], reverse=True)
            for sc_v, hid, url in scored[:2]:
                if sc_v < -4:
                    continue
                raw = _download_bytes(url, timeout=12, max_bytes=6_000_000)
                if raw:
                    out = cache_dir / f"{hid}.jpg"
                    saved = _save_valid_photo_bytes(raw, out, min_w=480, min_h=480)
                    if saved:
                        used_ids.add(hid)
                        return saved
        except Exception:
            continue
    return None


def _compose_editorial_photo_frame(
    photo_path: Path,
    out_jpg: Path,
    layout_mode: str = "card",
    accent_rgb: tuple[int, int, int] = (52, 211, 153),
    canvas_w: int = 792,
    canvas_h: int = 1408,
) -> tuple[Path, bool]:
    """
    Cinema-grade dual-layer editorial composer (v5.4, 1.1x oversampled 792x1408):
    - Tall vertical portraits -> full-bleed head-safe crop (top-weighted so heads never chop) + film grade.
    - Landscape / square / mid-res photos -> dark moody real-photo backdrop + radial spotlight halo +
      double-bezel glass-framed sharp hero photo centered cleanly in overlay safe zone.
    """
    from PIL import ImageEnhance, ImageFilter

    with Image.open(photo_path) as raw:
        img = raw.convert("RGB")
    iw, ih = img.size
    ratio = iw / max(ih, 1)

    if ratio <= 0.80 and iw >= 600 and ih >= 800:
        target_r = canvas_w / canvas_h
        if ratio > target_r:
            scale = canvas_h / ih
            nw, nh = int(round(iw * scale)), canvas_h
            resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
            left = max(0, (nw - canvas_w) // 2)
            frame = resized.crop((left, 0, left + canvas_w, canvas_h))
        else:
            scale = canvas_w / iw
            nw, nh = canvas_w, int(round(ih * scale))
            resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
            top = int(max(0, (nh - canvas_h) * 0.12))
            frame = resized.crop((0, top, canvas_w, top + canvas_h))
        frame = ImageEnhance.Contrast(frame).enhance(1.09)
        frame = ImageEnhance.Color(frame).enhance(1.04)
        frame = ImageEnhance.Brightness(frame).enhance(0.94)
        frame = ImageEnhance.Sharpness(frame).enhance(1.06)
        ov = Image.new("RGBA", (canvas_w, canvas_h), (8, 12, 20, 22))
        out_im = Image.alpha_composite(frame.convert("RGBA"), ov).convert("RGB")
        out_jpg.parent.mkdir(parents=True, exist_ok=True)
        out_im.save(out_jpg, "JPEG", quality=93)
        return out_jpg, True

    small_r = max(180 / iw, 320 / ih)
    sw, sh = max(180, int(round(iw * small_r))), max(320, int(round(ih * small_r)))
    bg_small = img.resize((sw, sh), Image.Resampling.BILINEAR)
    bx0, by0 = (sw - 180) // 2, (sh - 320) // 2
    bg_small = bg_small.crop((bx0, by0, bx0 + 180, by0 + 320))
    bg_small = bg_small.filter(ImageFilter.GaussianBlur(radius=12))
    bg = bg_small.resize((canvas_w, canvas_h), Image.Resampling.BICUBIC)
    bg = ImageEnhance.Brightness(bg).enhance(0.28)
    bg = ImageEnhance.Color(bg).enhance(0.68)
    canvas = bg.convert("RGBA")

    stages = {
        "card": (48, 174, 744, 774),
        "reveal": (48, 174, 744, 774),
        "story": (48, 250, 744, 838),
        "versus": (48, 260, 744, 738),
        "clue": (48, 420, 744, 940),
    }
    x0, y0, x1, y1 = stages.get(layout_mode, stages["card"])
    box_w, box_h = x1 - x0, y1 - y0
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2

    glow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for step in range(5):
        r_x = int(box_w * (0.62 - step * 0.08))
        r_y = int(box_h * (0.68 - step * 0.09))
        gd.ellipse((cx - r_x, cy - r_y, cx + r_x, cy + r_y), fill=(*accent_rgb, 11 + step * 5))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=48))
    canvas.alpha_composite(glow)

    fit_s = min(box_w / iw, box_h / ih, 1.48)
    fw, fh = max(140, int(round(iw * fit_s))), max(140, int(round(ih * fit_s)))
    hero = img.resize((fw, fh), Image.Resampling.LANCZOS)
    hero = ImageEnhance.Sharpness(hero).enhance(1.14)
    hero = ImageEnhance.Contrast(hero).enhance(1.07)
    hero = ImageEnhance.Color(hero).enhance(1.03)

    hx = x0 + (box_w - fw) // 2
    hy = y0 + (box_h - fh) // 2
    rad = 28

    shadow = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    ImageDraw.Draw(shadow).rounded_rectangle((hx, hy + 20, hx + fw, hy + fh + 20), radius=rad, fill=(0, 0, 0, 175))
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=22))
    canvas.alpha_composite(shadow)

    bezel = 5
    bd_layer = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
    ImageDraw.Draw(bd_layer).rounded_rectangle(
        (hx - bezel, hy - bezel, hx + fw + bezel, hy + fh + bezel),
        radius=rad + 4, fill=(14, 18, 28, 175), outline=(255, 255, 255, 58), width=2,
    )
    canvas.alpha_composite(bd_layer)

    mask = Image.new("L", (fw, fh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, fw, fh), radius=rad, fill=255)
    hero_rgba = hero.convert("RGBA")
    hero_rgba.putalpha(mask)
    canvas.alpha_composite(hero_rgba, (hx, hy))

    od = ImageDraw.Draw(canvas)
    od.rounded_rectangle((hx, hy, hx + fw, hy + fh), radius=rad, outline=(255, 255, 255, 72), width=2)
    bar_w = min(96, fw // 3)
    od.rounded_rectangle((hx + (fw - bar_w) // 2, hy + fh + 1, hx + (fw + bar_w) // 2, hy + fh + 5), radius=2, fill=(*accent_rgb, 210))

    out_jpg.parent.mkdir(parents=True, exist_ok=True)
    canvas.convert("RGB").save(out_jpg, "JPEG", quality=94)
    return out_jpg, False


def _make_ken_burns_clip(
    photo_path: Path,
    out_mp4: Path,
    duration: float,
    zoom_dir: str = "in",
    editorial: bool = True,
    layout_mode: str = "card",
    accent_rgb: tuple[int, int, int] = (242, 201, 107),
    camera_rig: int = 0,
) -> Path | None:
    """5 dynamic camera rigs (punch-in settle, push+pan R, pull+pan L, diagonal drift, hero zoom)."""
    frames = max(30, int(round(duration * FPS)))
    src_img = photo_path
    tmp_frame: Path | None = None
    is_full_bleed = True

    if editorial:
        tmp_frame = out_mp4.with_suffix(".frame.jpg")
        try:
            src_img, is_full_bleed = _compose_editorial_photo_frame(
                photo_path, tmp_frame, layout_mode=layout_mode, accent_rgb=accent_rgb,
            )
        except Exception:
            src_img = photo_path
            tmp_frame = None
            is_full_bleed = True

    rig = int(camera_rig) % 5
    if is_full_bleed:
        y_top = "0.14"
        if rig == 0:
            z_expr = f"if(lte(on,15),1.16-0.11*(on/15),min(1.10,1.05+0.05*(on-15)/{max(1, frames-15)}))"
            x_expr = "iw/2-(iw/zoom/2)"
            y_expr = f"ih*{y_top}-(ih/zoom*{y_top})"
        elif rig == 1:
            z_expr = f"min(1.14,1.02+0.12*on/{frames})"
            x_expr = f"(iw-iw/zoom)*(0.20+0.60*on/{frames})"
            y_expr = f"ih*{y_top}-(ih/zoom*{y_top})"
        elif rig == 2:
            z_expr = f"max(1.01,1.14-0.13*on/{frames})"
            x_expr = f"(iw-iw/zoom)*(0.80-0.60*on/{frames})"
            y_expr = f"ih*{y_top}-(ih/zoom*{y_top})"
        elif rig == 3:
            z_expr = f"min(1.13,1.01+0.12*on/{frames})"
            x_expr = f"(iw-iw/zoom)*(0.15+0.70*on/{frames})"
            y_expr = f"(ih-ih/zoom)*(0.42-0.28*on/{frames})"
        else:
            z_expr = f"min(1.15,1.00+0.15*on/{frames})"
            x_expr = "iw/2-(iw/zoom/2)"
            y_expr = f"ih*{y_top}-(ih/zoom*{y_top})"
    else:
        if rig == 0:
            z_expr = f"if(lte(on,14),1.065-0.045*(on/14),min(1.055,1.02+0.035*(on-14)/{max(1, frames-14)}))"
            x_expr = "iw/2-(iw/zoom/2)"
            y_expr = "ih/2-(ih/zoom/2)"
        elif rig == 1:
            z_expr = f"min(1.06,1.00+0.06*on/{frames})"
            x_expr = f"(iw-iw/zoom)*(0.35+0.30*on/{frames})"
            y_expr = "ih/2-(ih/zoom/2)"
        elif rig == 2:
            z_expr = f"max(1.00,1.06-0.06*on/{frames})"
            x_expr = f"(iw-iw/zoom)*(0.65-0.30*on/{frames})"
            y_expr = "ih/2-(ih/zoom/2)"
        elif rig == 3:
            z_expr = f"min(1.055,1.00+0.055*on/{frames})"
            x_expr = f"(iw-iw/zoom)*(0.30+0.40*on/{frames})"
            y_expr = f"(ih-ih/zoom)*(0.60-0.20*on/{frames})"
        else:
            z_expr = f"min(1.068,1.00+0.068*on/{frames})"
            x_expr = "iw/2-(iw/zoom/2)"
            y_expr = "ih/2-(ih/zoom/2)"

    vf = (
        [
            f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={W}x{H}:fps={FPS}",
            "setsar=1",
        ]
        if tmp_frame is not None
        else [
            "scale=840:1492:force_original_aspect_ratio=increase",
            "crop=840:1492",
            f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d={frames}:s={W}x{H}:fps={FPS}",
            "setsar=1",
            "eq=contrast=1.08:saturation=1.06:brightness=-0.04",
        ]
    )

    try:
        _run_cmd([
            "ffmpeg", "-y", "-i", str(src_img),
            "-vf", ",".join(vf), "-t", f"{duration:.3f}", "-an",
            *X264_LOW_RAM,
            str(out_mp4),
        ], timeout=90)
        return out_mp4
    except Exception:
        return None
    finally:
        if tmp_frame is not None:
            try:
                tmp_frame.unlink(missing_ok=True)
            except Exception:
                pass


def _make_cinematic_gradient_fallback(out_mp4: Path, duration: float, scene_index: int) -> Path:
    palettes = ["#0B101B", "#1A121C", "#0B191E", "#191022"]
    c1 = palettes[scene_index % len(palettes)]
    _run_cmd([
        "ffmpeg", "-y",
        "-f", "lavfi", "-i", f"color=c={c1}:s={W}x{H}:r={FPS}:d={duration:.3f}",
        "-vf", "setsar=1,noise=alls=7:allf=t,vignette=PI/4",
        "-an", *X264_LOW_RAM,
        str(out_mp4),
    ], timeout=60)
    return out_mp4


def _build_scale_crop_filter() -> list[str]:
    return [
        f"scale={W}:{H}:force_original_aspect_ratio=increase",
        f"crop={W}:{H}:(iw-{W})/2:(ih-{H})/2",
        "setsar=1",
        f"fps={FPS}",
        "eq=contrast=1.09:saturation=1.06:brightness=-0.03",
        "vignette=PI/5",
    ]


def _render_video_segment(clips_dir: Path, raw_video: Path, media_tag: str, dur: float) -> Path | None:
    seg_hash = hashlib.md5(f"v55|{media_tag}|{dur:.2f}".encode()).hexdigest()[:12]
    out_seg = clips_dir / f"seg_{seg_hash}.mp4"
    if out_seg.exists() and out_seg.stat().st_size > 15_000:
        return out_seg
    vf = _build_scale_crop_filter()
    try:
        _run_cmd([
            "ffmpeg", "-y", "-stream_loop", "-1", "-i", str(raw_video),
            "-map", "0:v:0", "-an",
            "-t", f"{dur:.3f}", "-vf", ",".join(vf),
            *X264_LOW_RAM,
            str(out_seg),
        ], timeout=90)
        return out_seg
    except Exception:
        return None


def _render_photo_segment(
    clips_dir: Path,
    photo: Path,
    dur: float,
    scene_index: int,
    layout_mode: str,
    accent_rgb: tuple[int, int, int],
) -> Path | None:
    st = photo.stat()
    rig = scene_index % 5
    seg_hash = hashlib.md5(f"kb55|{photo.name}|{st.st_size}|{dur:.2f}|{rig}|{layout_mode}|{accent_rgb}".encode()).hexdigest()[:12]
    out_kb = clips_dir / f"kb_{seg_hash}.mp4"
    if out_kb.exists() and out_kb.stat().st_size > 15_000:
        return out_kb
    return _make_ken_burns_clip(
        photo, out_kb, dur,
        zoom_dir="in" if scene_index % 2 == 0 else "out",
        editorial=True,
        layout_mode=layout_mode,
        accent_rgb=accent_rgb,
        camera_rig=rig,
    )


def fetch_scene_video(
    clips_dir: Path,
    photos_dir: Path,
    duration: float,
    query: str,
    pixabay_key: str = "",
    pexels_key: str = "",
    local_clip: str | None = None,
    local_image: str | None = None,
    custom_url: str | None = None,
    used_ids: set[str] | None = None,
    scene_index: int = 0,
    prefer_entity_photo: bool = False,
    entity_query: str = "",
    context_hint: str = "",
    topic_context: str = "",
    lang: str = "en",
    layout_mode: str = "card",
    accent_rgb: tuple[int, int, int] = (52, 211, 153),
    media_info_out: dict | None = None,
) -> Path:
    clips_dir.mkdir(parents=True, exist_ok=True)
    photos_dir.mkdir(parents=True, exist_ok=True)
    used = used_ids if used_ids is not None else set()
    dur = max(1.5, float(duration))

    def _rec(src_label: str, m_type: str, local_preview_path: Path | None = None):
        if media_info_out is not None:
            media_info_out["source"] = src_label
            media_info_out["media_type"] = m_type
            if local_preview_path and local_preview_path.exists():
                media_info_out["preview_file"] = local_preview_path.name

    if local_image and Path(local_image).exists():
        lp = Path(local_image)
        kb = _render_photo_segment(clips_dir, lp, dur, scene_index, layout_mode, accent_rgb)
        if kb:
            _rec("Özel Fotoğraf", "image", lp)
            return kb

    if local_clip and Path(local_clip).exists():
        lp = Path(local_clip)
        st = lp.stat()
        seg = _render_video_segment(clips_dir, lp, f"local_{lp.name}_{st.st_size}_{st.st_mtime_ns}", dur)
        if seg:
            _rec("Özel Video", "video")
            return seg

    if custom_url and str(custom_url).strip():
        c_path, c_type = _download_custom_url_media(str(custom_url).strip(), photos_dir, clips_dir)
        if c_path and c_type == "image":
            kb = _render_photo_segment(clips_dir, c_path, dur, scene_index, layout_mode, accent_rgb)
            if kb:
                _rec("Seçilen Görsel", "image", c_path)
                return kb
        elif c_path and c_type == "video":
            seg = _render_video_segment(clips_dir, c_path, f"cust_{c_path.name}", dur)
            if seg:
                _rec("Seçilen Video", "video")
                return seg

    if prefer_entity_photo:
        eq = (entity_query or query or "").strip()
        photo = _wikipedia_lead_photo(eq, context_hint, photos_dir, used, lang=lang)
        src_lbl = "Wikipedia"
        if photo is None:
            photo = _wikimedia_photo_clean(eq, photos_dir, used_ids=used, context_hint=context_hint, require_entity_match=True)
            src_lbl = "Wikimedia"
        if photo is None and eq.lower() != (query or "").strip().lower():
            photo = _wikimedia_photo_clean(query, photos_dir, used_ids=used, context_hint=context_hint, require_entity_match=False)
            src_lbl = "Wikimedia"
        if photo and photo.exists():
            kb = _render_photo_segment(clips_dir, photo, dur, scene_index, layout_mode, accent_rgb)
            if kb:
                _rec(src_lbl, "image", photo)
                return kb

    raw_video: Path | None = None
    media_tag = "none"
    v_src = ""
    if pixabay_key:
        urls, vid = _pixabay_find_video_candidates(query, pixabay_key, used, topic_context=topic_context)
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
                v_src = "Pixabay Video"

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
                v_src = "Pexels Video"

    if raw_video is not None:
        seg = _render_video_segment(clips_dir, raw_video, media_tag, dur)
        if seg:
            _rec(v_src, "video")
            return seg

    photo = _pixabay_find_photo(query, pixabay_key, photos_dir, used, topic_context=topic_context) if pixabay_key else None
    src_lbl = "Pixabay Foto"
    if photo is None and not prefer_entity_photo:
        eq = (entity_query or query or "").strip()
        photo = _wikipedia_lead_photo(eq, context_hint, photos_dir, used, lang=lang)
        src_lbl = "Wikipedia"
        if photo is None:
            photo = _wikimedia_photo_clean(query, photos_dir, used_ids=used, context_hint=context_hint)
            src_lbl = "Wikimedia"

    if photo and photo.exists():
        kb = _render_photo_segment(clips_dir, photo, dur, scene_index, layout_mode, accent_rgb)
        if kb:
            _rec(src_lbl, "image", photo)
            return kb

    # v5.7: Last-resort free Google Images / Openverse photo before static gradient
    for cand in (_google_images_free_search(query, limit=4) + _openverse_search(query, limit=4)):
        raw = _download_bytes(cand.get("url") or "", timeout=10, max_bytes=6_000_000)
        if raw:
            p_cand = photos_dir / f"gfree_{scene_index}_{hashlib.md5((cand.get('url') or '').encode()).hexdigest()[:8]}.jpg"
            saved = _save_valid_photo_bytes(raw, p_cand, min_w=360, min_h=280)
            if saved:
                kb = _render_photo_segment(clips_dir, saved, dur, scene_index, layout_mode, accent_rgb)
                if kb:
                    _rec(cand.get("source") or "Google Görseller", "image", saved)
                    return kb

    _rec("Stüdyo Arkaplan", "fallback")
    fb = clips_dir / f"grad_{scene_index}_{int(dur * 10)}.mp4"
    return _make_cinematic_gradient_fallback(fb, dur, scene_index)


# ---------------------------------------------------------
# Voice (Free Edge-TTS v6/v7 Compatible + Optional ElevenLabs)
# ---------------------------------------------------------
def _resolve_tts_prosody(
    voice_choice: str,
    lang: str,
    music_vibe: str = "energetic",
    narration_tone: str = "auto",
    is_climax: bool = False,
) -> tuple[str, str, str]:
    """Selects expressive voice + natural rate & pitch matched to emotion/mood."""
    tone = (narration_tone or "auto").strip().lower()
    if tone == "auto":
        if music_vibe == "emotional":
            tone = "cinematic"
        elif music_vibe == "documentary":
            tone = "documentary"
        elif music_vibe == "tech":
            tone = "curious"
        else:
            tone = "energetic"

    vc = (voice_choice or "auto").strip()
    if not vc or vc == "auto":
        if lang == "tr":
            vc = "tr-TR-EmelNeural" if tone == "warm" else "tr-TR-AhmetNeural"
        else:
            if tone in ("cinematic", "documentary"):
                vc = "en-US-ChristopherNeural"
            elif tone == "warm":
                vc = "en-US-EmmaNeural"
            elif tone == "curious":
                vc = "en-GB-RyanNeural"
            else:
                vc = "en-US-AndrewNeural"

    if tone == "cinematic":
        rate, pitch = ("-6%", "-4Hz") if is_climax else ("-4%", "-3Hz")
    elif tone == "documentary":
        rate, pitch = ("-4%", "-3Hz") if is_climax else ("-2%", "-2Hz")
    elif tone == "warm":
        rate, pitch = ("-3%", "+0Hz") if is_climax else ("-1%", "+1Hz")
    elif tone == "curious":
        rate, pitch = ("+0%", "-1Hz") if is_climax else ("+2%", "+0Hz")
    else:
        rate, pitch = ("+3%", "+1Hz") if is_climax else ("+5%", "+1Hz")
    return vc, rate, pitch


def _align_sentence_breaks(words: list[dict], source_text: str) -> list[dict]:
    """Transfers sentence/clause endings from source narration onto WordBoundary tokens."""
    if not words or not source_text:
        return words
    src_tokens = [t.strip() for t in re.split(r"\s+", source_text.strip()) if t.strip()]
    if not src_tokens:
        return words

    def _clean(tok: str) -> str:
        return _ascii_fold(re.sub(r"[^a-zA-Z0-9çğıöşüÇĞİÖŞÜ]+", "", tok))

    src_clean = [_clean(t) for t in src_tokens]
    si = 0
    for w in words:
        wc = _clean(w.get("word", ""))
        if not wc:
            continue
        matched = -1
        for k in range(si, min(si + 4, len(src_tokens))):
            if src_clean[k] == wc or (len(wc) >= 3 and wc in src_clean[k]):
                matched = k
                break
        if matched >= 0:
            raw_t = src_tokens[matched]
            if raw_t.endswith((".", "!", "?", ":", "…")) or "…" in raw_t:
                w["sent_end"] = True
            elif raw_t.endswith(("—", ",", ";")):
                w["clause_end"] = True
            si = matched + 1
    return words


async def _edge_tts(
    text: str,
    out_mp3: Path,
    voice: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
    use_word_boundary: bool = True,
) -> list[dict]:
    import edge_tts

    kwargs: dict = {"voice": voice, "rate": rate}
    if pitch and pitch != "+0Hz":
        kwargs["pitch"] = pitch

    if use_word_boundary:
        try:
            comm = edge_tts.Communicate(text, boundary="WordBoundary", **kwargs)
        except TypeError:
            try:
                comm = edge_tts.Communicate(text, **kwargs)
            except TypeError:
                comm = edge_tts.Communicate(text, voice=voice, rate=rate)
    else:
        try:
            comm = edge_tts.Communicate(text, **kwargs)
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

    if not chunks:
        raise RuntimeError("Edge-TTS boş ses verisi döndürdü.")

    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    out_mp3.write_bytes(bytes(chunks))
    return words


def _edge_tts_attempts(
    primary_voice: str,
    rate: str = "+0%",
    pitch: str = "+0Hz",
) -> list[tuple[str, str, str, bool, float]]:
    """Returns (voice_id, rate, pitch, use_word_boundary, wait_seconds_after_error)."""
    pv = (primary_voice or "en-US-ChristopherNeural").strip()
    if pv.startswith("tr-"):
        fallbacks = [v for v in ("tr-TR-AhmetNeural", "tr-TR-EmelNeural") if v != pv]
    else:
        fallbacks = [
            v for v in ("en-US-ChristopherNeural", "en-GB-RyanNeural", "en-US-AndrewNeural", "en-US-EmmaNeural")
            if v != pv
        ]

    plan: list[tuple[str, str, str, bool, float]] = [
        (pv, rate, pitch, True, 1.5),
        (pv, rate, "+0Hz", True, 3.0),
        (pv, "+0%", "+0Hz", False, 3.0),
    ]
    for fb in fallbacks[:2]:
        plan.append((fb, rate, "+0Hz", True, 3.5))
    return plan


def synthesize_line(
    text: str,
    out_mp3: Path,
    voice: str,
    elevenlabs_key: str = "",
    elevenlabs_voice: str = "",
    rate: str = "+0%",
    pitch: str = "+0Hz",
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
                    "voice_settings": {"stability": 0.36, "similarity_boost": 0.85, "style": 0.62, "use_speaker_boost": True},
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
            words = _align_sentence_breaks(words, text)
            return out_mp3, get_media_duration(out_mp3), words
        except Exception:
            pass

    last_err = None
    words: list[dict] = []
    plan = _edge_tts_attempts(voice, rate=rate, pitch=pitch)
    for i, (try_voice, try_rate, try_pitch, use_wb, wait_sec) in enumerate(plan):
        try:
            words = asyncio.run(
                _edge_tts(text, out_mp3, voice=try_voice, rate=try_rate, pitch=try_pitch, use_word_boundary=use_wb)
            )
            last_err = None
            break
        except Exception as exc:
            last_err = exc
            if i < len(plan) - 1:
                time.sleep(wait_sec)
    if last_err is not None:
        raise RuntimeError(f"Seslendirme hatası (Edge-TTS): {last_err}")

    dur = get_media_duration(out_mp3)
    if not words and dur > 0:
        toks = text.split()
        step = dur / max(len(toks), 1)
        words = [{"word": t, "start": round(i * step, 3), "end": round((i + 1) * step, 3)} for i, t in enumerate(toks)]
    words = _align_sentence_breaks(words, text)
    return out_mp3, dur, words


# ---------------------------------------------------------
# Editorial Luxury Broadcast Overlays (v5.4 — Obsidian Glass + Champagne Gold)
# ---------------------------------------------------------
def _load_font(size: int, bold: bool = True, condensed: bool = False) -> ImageFont.FreeTypeFont:
    if condensed and bold:
        paths = [
            "/usr/share/fonts/truetype/noto/NotoSans-CondensedExtraBold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-CondensedBold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
    elif bold:
        paths = [
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        ]
    else:
        paths = [
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/System/Library/Fonts/Supplemental/Arial.ttf",
        ]
    for p in paths:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _load_font_for_text(text: str, size: int, bold: bool = True, condensed: bool = False) -> ImageFont.FreeTypeFont:
    if "₺" in (text or ""):
        for p in (
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ):
            if Path(p).exists():
                try:
                    return ImageFont.truetype(p, size=size)
                except Exception:
                    continue
    return _load_font(size, bold=bold, condensed=condensed)


def _fit_font(draw: ImageDraw.ImageDraw, text: str, max_w: int, start_sz: int, min_sz: int = 13, bold: bool = True, condensed: bool = False):
    sz = start_sz
    while sz >= min_sz:
        f = _load_font_for_text(text, sz, bold=bold, condensed=condensed)
        bb = draw.textbbox((0, 0), text, font=f)
        if (bb[2] - bb[0]) <= max_w:
            return f
        sz -= 2
    return _load_font_for_text(text, min_sz, bold=bold, condensed=condensed)


def _draw_cinematic_vignette(canvas: Image.Image, top_h: int = 240, top_a: int = 165, bot_h: int = 470, bot_a: int = 225):
    tg = Image.new("RGBA", (W, top_h), (0, 0, 0, 0))
    td = ImageDraw.Draw(tg)
    for y in range(top_h):
        td.line([(0, y), (W, y)], fill=(6, 9, 15, int(top_a * ((1.0 - y / top_h) ** 1.85))))
    canvas.alpha_composite(tg, (0, 0))

    bg = Image.new("RGBA", (W, bot_h), (0, 0, 0, 0))
    bd = ImageDraw.Draw(bg)
    for y in range(bot_h):
        bd.line([(0, y), (W, y)], fill=(6, 9, 15, int(bot_a * ((y / bot_h) ** 1.55))))
    canvas.alpha_composite(bg, (0, H - bot_h))


def _make_linear_gradient(size: tuple[int, int], c1: tuple[int, int, int, int], c2: tuple[int, int, int, int], vertical: bool = True) -> Image.Image:
    gw, gh = max(1, size[0]), max(1, size[1])
    arr = np.zeros((gh, gw, 4), dtype=np.uint8)
    t = np.linspace(0.0, 1.0, gh if vertical else gw, dtype=np.float32)
    for ch in range(4):
        vals = c1[ch] + (c2[ch] - c1[ch]) * t
        arr[:, :, ch] = vals[:, None] if vertical else vals[None, :]
    return Image.fromarray(arr, mode="RGBA")


def _draw_glass_panel(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    radius: int = 22,
    top_col: tuple[int, int, int, int] = GLASS_TOP,
    bot_col: tuple[int, int, int, int] = GLASS_DARK,
    border_col: tuple[int, int, int, int] = BORDER_LIGHT,
    shadow_alpha: int = 140,
    shadow_blur: int = 14,
):
    from PIL import ImageFilter

    x0, y0, x1, y1 = box
    pw, ph = max(2, x1 - x0), max(2, y1 - y0)

    if shadow_alpha > 0:
        pad = shadow_blur * 2 + 16
        sh = Image.new("RGBA", (pw + pad * 2, ph + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle(
            (pad, pad + 8, pad + pw, pad + ph + 8), radius=radius, fill=(0, 0, 0, shadow_alpha),
        )
        sh = sh.filter(ImageFilter.GaussianBlur(radius=shadow_blur))
        canvas.alpha_composite(sh, (x0 - pad, y0 - pad))

    grad = _make_linear_gradient((pw, ph), top_col, bot_col, vertical=True)
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=radius, fill=255)
    alpha_arr = (np.array(grad.getchannel("A"), dtype=np.float32) * (np.array(mask, dtype=np.float32) / 255.0)).astype(np.uint8)
    grad.putalpha(Image.fromarray(alpha_arr, mode="L"))
    canvas.alpha_composite(grad, (x0, y0))

    draw = ImageDraw.Draw(canvas)
    draw.rounded_rectangle((x0, y0, x1, y1), radius=radius, outline=border_col, width=1)
    draw.line([(x0 + radius, y0 + 1), (x1 - radius, y0 + 1)], fill=BORDER_SPECULAR, width=1)


def _draw_gradient_pill(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    c_start: tuple[int, int, int, int],
    c_end: tuple[int, int, int, int],
    radius: int = 12,
    glow_alpha: int = 0,
):
    from PIL import ImageFilter

    x0, y0, x1, y1 = box
    pw, ph = max(2, x1 - x0), max(2, y1 - y0)

    if glow_alpha > 0:
        pad = 24
        gl = Image.new("RGBA", (pw + pad * 2, ph + pad * 2), (0, 0, 0, 0))
        ImageDraw.Draw(gl).rounded_rectangle((pad, pad, pad + pw, pad + ph), radius=radius + 2, fill=(*c_start[:3], glow_alpha))
        gl = gl.filter(ImageFilter.GaussianBlur(radius=12))
        canvas.alpha_composite(gl, (x0 - pad, y0 - pad))

    grad = _make_linear_gradient((pw, ph), c_start, c_end, vertical=False)
    mask = Image.new("L", (pw, ph), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, pw - 1, ph - 1), radius=radius, fill=255)
    alpha_arr = (np.array(grad.getchannel("A"), dtype=np.float32) * (np.array(mask, dtype=np.float32) / 255.0)).astype(np.uint8)
    grad.putalpha(Image.fromarray(alpha_arr, mode="L"))
    canvas.alpha_composite(grad, (x0, y0))
    ImageDraw.Draw(canvas).line([(x0 + radius, y0 + 1), (x1 - radius, y0 + 1)], fill=(255, 255, 255, 115), width=1)


def _draw_top_progress_bar(canvas: Image.Image, scene_index: int, total_scenes: int, accent: tuple[int, int, int, int] = ACCENT_GOLD):
    n = max(1, int(total_scenes or 1))
    if n <= 1:
        return
    margin_x, gap, bar_y, bar_h = 38, 8, 42, 4
    seg_w = (W - margin_x * 2 - gap * (n - 1)) / n
    draw = ImageDraw.Draw(canvas)
    for i in range(n):
        sx0 = int(round(margin_x + i * (seg_w + gap)))
        sx1 = int(round(sx0 + seg_w))
        if i < scene_index:
            fill = (255, 255, 255, 185)
        elif i == scene_index:
            fill = accent
        else:
            fill = (255, 255, 255, 58)
        draw.rounded_rectangle((sx0, bar_y, sx1, bar_y + bar_h), radius=2, fill=fill)


def _paste_badge_icon(canvas: Image.Image, icon_path: Path | None, box: tuple[int, int, int, int]):
    from PIL import ImageFilter

    if not icon_path or not Path(icon_path).exists():
        return
    with Image.open(icon_path) as raw:
        img = raw.convert("RGBA")
    x0, y0, x1, y1 = box
    bw, bh = x1 - x0, y1 - y0
    scale = min(bw / max(img.width, 1), bh / max(img.height, 1))
    nw, nh = max(1, int(img.width * scale)), max(1, int(img.height * scale))
    resized = img.resize((nw, nh), Image.Resampling.LANCZOS)
    px = x0 + (bw - nw) // 2
    py = y0 + (bh - nh) // 2
    rad = 8

    sh = Image.new("RGBA", (nw + 20, nh + 20), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle((10, 12, 10 + nw, 12 + nh), radius=rad, fill=(0, 0, 0, 130))
    sh = sh.filter(ImageFilter.GaussianBlur(radius=5))
    canvas.alpha_composite(sh, (px - 10, py - 10))

    mask = Image.new("L", (nw, nh), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, nw - 1, nh - 1), radius=rad, fill=255)
    resized.putalpha(mask)
    canvas.alpha_composite(resized, (px, py))
    ImageDraw.Draw(canvas).rounded_rectangle((px, py, px + nw - 1, py + nh - 1), radius=rad, outline=(255, 255, 255, 78), width=1)


def _draw_centered_text(draw: ImageDraw.ImageDraw, cx: int, y: int, text: str, font, fill):
    bb = draw.textbbox((0, 0), text, font=font)
    tw = bb[2] - bb[0]
    draw.text((cx - tw // 2 - bb[0], y - bb[1]), text, font=font, fill=fill)


def _draw_centered_box_text(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], text: str, font, fill):
    x0, y0, x1, y1 = box
    bb = draw.textbbox((0, 0), text, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    draw.text((x0 + (x1 - x0 - tw) // 2 - bb[0], y0 + (y1 - y0 - th) // 2 - bb[1]), text, font=font, fill=fill)


def _draw_chamfer_poly(
    canvas: Image.Image,
    box: tuple[int, int, int, int],
    fill: tuple[int, int, int, int],
    cut: int = 12,
    outline: tuple[int, int, int, int] | None = None,
):
    x0, y0, x1, y1 = box
    pts = [(x0 + cut, y0), (x1, y0), (x1 - cut, y1), (x0, y1)]
    draw = ImageDraw.Draw(canvas)
    draw.polygon(pts, fill=fill)
    if outline:
        draw.line(pts + [pts[0]], fill=outline, width=2)


def _draw_l_brackets(canvas: Image.Image, box: tuple[int, int, int, int], color: tuple[int, int, int, int], arm: int = 20, width: int = 3):
    x0, y0, x1, y1 = box
    d = ImageDraw.Draw(canvas)
    d.line([(x0, y0 + arm), (x0, y0), (x0 + arm, y0)], fill=color, width=width)
    d.line([(x1 - arm, y0), (x1, y0), (x1, y0 + arm)], fill=color, width=width)
    d.line([(x0, y1 - arm), (x0, y1), (x0 + arm, y1)], fill=color, width=width)
    d.line([(x1 - arm, y1), (x1, y1), (x1, y1 - arm)], fill=color, width=width)


def _draw_corner_diamonds(canvas: Image.Image, box: tuple[int, int, int, int], color: tuple[int, int, int, int], r: int = 4):
    x0, y0, x1, y1 = box
    d = ImageDraw.Draw(canvas)
    for cx, cy in ((x0, y0), (x1, y0), (x0, y1), (x1, y1)):
        d.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], fill=color)


def _save_split_or_merged(top_img: Image.Image, card_img: Image.Image, out_png: Path | None, out_top: Path | None, out_card: Path | None):
    if out_top is not None:
        out_top.parent.mkdir(parents=True, exist_ok=True)
        top_img.save(out_top, "PNG")
    if out_card is not None:
        out_card.parent.mkdir(parents=True, exist_ok=True)
        card_img.save(out_card, "PNG")
    if out_png is not None:
        merged = top_img.copy()
        merged.alpha_composite(card_img)
        out_png.parent.mkdir(parents=True, exist_ok=True)
        merged.save(out_png, "PNG")


def _draw_themed_top_bar(
    top_canvas: Image.Image,
    tag_txt: str,
    rank_txt: str,
    theme: str,
    pal: dict,
    accent: tuple[int, int, int, int],
    accent_deep: tuple[int, int, int, int],
    is_gold: bool,
    scene_index: int,
    total_scenes: int,
    rank_right_box: bool = True,
):
    _draw_top_progress_bar(top_canvas, scene_index, total_scenes, accent=accent)
    draw = ImageDraw.Draw(top_canvas)
    g_top = pal["glass_top"]
    g_bot = pal["glass_bot"]

    if theme in ("magazine_minimal", "clean_no_box"):
        f_tag = _fit_font(draw, tag_txt, 380, 18, 12, condensed=True)
        tb = draw.textbbox((0, 0), tag_txt, font=f_tag)
        tw = tb[2] - tb[0]
        draw.text((40 - tb[0], 68 - tb[1]), tag_txt, font=f_tag, fill=WHITE)
        draw.rounded_rectangle((40, 92, 40 + min(max(tw, 40), 76), 95), radius=1, fill=accent)
        if rank_txt and rank_right_box:
            num_disp = rank_txt.replace("#", "").strip()
            if num_disp.isdigit() and len(num_disp) == 1:
                num_disp = f"0{num_disp}"
            f_rk = _fit_font(draw, num_disp, 170, 56, 26, condensed=True)
            rb = draw.textbbox((0, 0), num_disp, font=f_rk)
            rw = rb[2] - rb[0]
            draw.text((W - 40 - rw - rb[0] + 2, 58 - rb[1] + 2), num_disp, font=f_rk, fill=(0, 0, 0, 165))
            draw.text((W - 40 - rw - rb[0], 56 - rb[1]), num_disp, font=f_rk, fill=accent)
        return

    if theme == "broadcast_split":
        f_tag = _fit_font(draw, tag_txt, 340, 17, 12, condensed=True)
        tb = draw.textbbox((0, 0), tag_txt, font=f_tag)
        tw = tb[2] - tb[0]
        x1 = 36 + tw + 46
        _draw_chamfer_poly(top_canvas, (36, 66, x1, 102), fill=g_bot, cut=10, outline=(*accent[:3], 185))
        draw = ImageDraw.Draw(top_canvas)
        _draw_centered_box_text(draw, (46, 66, x1 - 10, 102), tag_txt, f_tag, WHITE)
        if rank_txt and rank_right_box:
            f_rk = _fit_font(draw, rank_txt, 170, 29, 18, condensed=True)
            rb = draw.textbbox((0, 0), rank_txt, font=f_rk)
            rw = max(46, rb[2] - rb[0])
            rx0 = W - 36 - rw - 42
            _draw_chamfer_poly(top_canvas, (rx0, 62, W - 36, 112), fill=accent, cut=12)
            draw = ImageDraw.Draw(top_canvas)
            _draw_centered_box_text(draw, (rx0 + 6, 62, W - 42, 112), rank_txt, f_rk, INK_DARK)
        return

    if theme == "luxe_framed":
        f_tag = _fit_font(draw, tag_txt, 360, 16, 11, condensed=True)
        tb = draw.textbbox((0, 0), tag_txt, font=f_tag)
        tw = tb[2] - tb[0]
        cx = W // 2
        _draw_centered_text(draw, cx, 66, tag_txt, f_tag, WHITE)
        rule_l_end = cx - tw // 2 - 14
        rule_r_start = cx + tw // 2 + 14
        if rule_l_end > 54:
            draw.line([(48, 75), (rule_l_end, 75)], fill=(*accent[:3], 150), width=1)
        if rule_r_start < W - 54:
            draw.line([(rule_r_start, 75), (W - 48, 75)], fill=(*accent[:3], 150), width=1)
        if rank_txt and rank_right_box:
            f_rk = _fit_font(draw, rank_txt, 150, 24, 16, condensed=True)
            rb = draw.textbbox((0, 0), rank_txt, font=f_rk)
            rw = max(46, rb[2] - rb[0])
            rx0, rx1 = cx - rw // 2 - 22, cx + rw // 2 + 22
            _draw_glass_panel(top_canvas, (rx0, 96, rx1, 134), radius=19, top_col=g_top, bot_col=g_bot, border_col=(*accent[:3], 175), shadow_alpha=120, shadow_blur=10)
            draw = ImageDraw.Draw(top_canvas)
            _draw_centered_box_text(draw, (rx0, 96, rx1, 134), rank_txt, f_rk, accent)
        return

    if theme == "neon_cyber":
        brk_tag = f"[ {tag_txt} ]"
        f_tag = _fit_font(draw, brk_tag, 360, 17, 12, condensed=True)
        tb = draw.textbbox((0, 0), brk_tag, font=f_tag)
        tw = tb[2] - tb[0]
        _draw_glass_panel(top_canvas, (36, 66, 36 + tw + 26, 100), radius=4, top_col=g_top, bot_col=g_bot, border_col=(*accent[:3], 115), shadow_alpha=100, shadow_blur=8)
        draw = ImageDraw.Draw(top_canvas)
        _draw_centered_box_text(draw, (36, 66, 36 + tw + 26, 100), brk_tag, f_tag, accent)
        if rank_txt and rank_right_box:
            disp = f"{rank_txt} //"
            f_rk = _fit_font(draw, disp, 175, 28, 18, condensed=True)
            rb = draw.textbbox((0, 0), disp, font=f_rk)
            rw = rb[2] - rb[0]
            draw.text((W - 38 - rw - rb[0], 66 - rb[1]), disp, font=f_rk, fill=WHITE)
            draw.rounded_rectangle((W - 38 - rw, 102, W - 38, 106), radius=1, fill=accent)
        return

    f_tag = _fit_font(draw, tag_txt, 340 if (rank_txt and rank_right_box) else (W - 116), 17, 12, condensed=True)
    tb = draw.textbbox((0, 0), tag_txt, font=f_tag)
    tag_x1 = 38 + (tb[2] - tb[0]) + 46
    _draw_glass_panel(top_canvas, (38, 66, tag_x1, 104), radius=10, top_col=g_top, bot_col=g_bot, shadow_alpha=95, shadow_blur=8)
    draw = ImageDraw.Draw(top_canvas)
    draw.ellipse((52, 81, 60, 89), fill=accent)
    _draw_centered_box_text(draw, (64, 66, tag_x1 - 12, 104), tag_txt, f_tag, WHITE)
    if rank_txt and rank_right_box:
        avail_rk_w = max(68, (W - 38) - (tag_x1 + 16) - 34)
        f_rk = _fit_font(draw, rank_txt, avail_rk_w, 30, 18, condensed=True)
        rb = draw.textbbox((0, 0), rank_txt, font=f_rk)
        rw = max(46, rb[2] - rb[0])
        rx0 = W - 38 - rw - 34
        if is_gold:
            _draw_gradient_pill(top_canvas, (rx0, 62, W - 38, 114), accent, accent_deep, radius=13, glow_alpha=70)
            draw = ImageDraw.Draw(top_canvas)
            _draw_centered_box_text(draw, (rx0, 62, W - 38, 114), rank_txt, f_rk, INK_DARK)
        else:
            _draw_glass_panel(top_canvas, (rx0, 62, W - 38, 114), radius=13, top_col=g_top, bot_col=g_bot, border_col=(*accent[:3], 130), shadow_alpha=110, shadow_blur=10)
            draw = ImageDraw.Draw(top_canvas)
            _draw_centered_box_text(draw, (rx0, 62, W - 38, 114), rank_txt, f_rk, accent)


def render_minimal_story_overlay(
    out_png: Path | None,
    tag: str,
    headline: str,
    badge: str = "",
    lang: str = "en",
    accent=ACCENT_GOLD,
    scene_index: int = 0,
    total_scenes: int = 1,
    theme: str = "editorial_obsidian",
    palette: dict | None = None,
    out_top: Path | None = None,
    out_card: Path | None = None,
):
    pal = palette or PALETTES["champagne"]
    eff_accent = pal["primary"] if accent[:3] == ACCENT_GOLD[:3] else pal["secondary"]
    eff_deep = pal["primary_deep"] if accent[:3] == ACCENT_GOLD[:3] else pal["secondary_deep"]

    top_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(top_img, top_h=240, top_a=165, bot_h=1, bot_a=0)
    _draw_cinematic_vignette(card_img, top_h=1, top_a=0, bot_h=480, bot_a=225)

    tag_txt = smart_upper(tag or "INSIDE STORY", lang)
    b_txt = smart_upper(badge, lang) if badge else ""
    _draw_themed_top_bar(
        top_img, tag_txt, b_txt, theme, pal, eff_accent, eff_deep,
        is_gold=(accent[:3] == ACCENT_GOLD[:3]), scene_index=scene_index, total_scenes=total_scenes,
    )

    if headline:
        hl = smart_upper(headline, lang)
        draw = ImageDraw.Draw(card_img)
        if theme in ("magazine_minimal", "clean_no_box"):
            f_hl = _fit_font(draw, hl, W - 82, 40, 20, condensed=True)
            hb = draw.textbbox((0, 0), hl, font=f_hl)
            hw, hh = hb[2] - hb[0], hb[3] - hb[1]
            draw.line([(38, 768), (W - 38, 768)], fill=(*eff_accent[:3], 120), width=1)
            draw.text((40, 788 - hb[1]), hl, font=f_hl, fill=(0, 0, 0, 210))
            draw.text((38, 786 - hb[1]), hl, font=f_hl, fill=WHITE)
            draw.rounded_rectangle((38, 790 + hh + 12, 38 + min(max(hw, 60), 120), 790 + hh + 16), radius=2, fill=eff_accent)
        else:
            py0, py1 = 768, 886
            if theme == "luxe_framed":
                _draw_glass_panel(card_img, (36, py0, W - 36, py1), radius=6, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(*eff_accent[:3], 150))
                ImageDraw.Draw(card_img).rectangle((44, py0 + 8, W - 44, py1 - 8), outline=(*eff_accent[:3], 70), width=1)
                _draw_corner_diamonds(card_img, (36, py0, W - 36, py1), eff_accent, r=4)
            elif theme == "neon_cyber":
                _draw_glass_panel(card_img, (36, py0, W - 36, py1), radius=4, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(255, 255, 255, 28))
                _draw_l_brackets(card_img, (36, py0, W - 36, py1), eff_accent, arm=22, width=3)
            elif theme == "broadcast_split":
                _draw_chamfer_poly(card_img, (32, py0, W - 32, py1), fill=pal["glass_bot"], cut=14, outline=(*eff_accent[:3], 160))
            else:
                _draw_glass_panel(card_img, (34, py0, W - 34, py1), radius=20, top_col=pal["glass_top"], bot_col=pal["glass_bot"])
                _draw_gradient_pill(card_img, (46, py0 + 22, 52, py1 - 22), eff_accent, eff_deep, radius=3)
            draw = ImageDraw.Draw(card_img)
            f_hl = _fit_font(draw, hl, W - 124, 34, 18, condensed=True)
            _draw_centered_box_text(draw, (60, py0, W - 52, py1), hl, f_hl, WHITE)

    _save_split_or_merged(top_img, card_img, out_png, out_top, out_card)


def render_minimal_quiz_overlay(
    out_png: Path | None,
    series_tag: str,
    clue_index: int,
    total_clues: int,
    clue_label: str,
    clue_value: str,
    lang: str = "en",
    countdown: str = "",
    flag_path: Path | None = None,
    scene_index: int = 0,
    total_scenes: int = 5,
    theme: str = "editorial_obsidian",
    palette: dict | None = None,
    out_top: Path | None = None,
    out_card: Path | None = None,
):
    pal = palette or PALETTES["champagne"]
    eff_accent = pal["primary"]
    eff_deep = pal["primary_deep"]

    top_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(top_img, top_h=240, top_a=165, bot_h=1, bot_a=0)
    _draw_cinematic_vignette(card_img, top_h=1, top_a=0, bot_h=460, bot_a=215)

    tag = smart_upper(series_tag or "TRIVIA DROP", lang)
    _draw_themed_top_bar(
        top_img, tag, f"{clue_index}/{total_clues}", theme, pal, eff_accent, eff_deep,
        is_gold=True, scene_index=scene_index, total_scenes=total_scenes,
    )

    px0, py0, px1, py1 = 36, 742, W - 36, 868
    if theme == "luxe_framed":
        _draw_glass_panel(card_img, (px0, py0, px1, py1), radius=6, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(*eff_accent[:3], 150))
        ImageDraw.Draw(card_img).rectangle((px0 + 8, py0 + 8, px1 - 8, py1 - 8), outline=(*eff_accent[:3], 70), width=1)
        _draw_corner_diamonds(card_img, (px0, py0, px1, py1), eff_accent, r=4)
    elif theme == "neon_cyber":
        _draw_glass_panel(card_img, (px0, py0, px1, py1), radius=4, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(255, 255, 255, 28))
        _draw_l_brackets(card_img, (px0, py0, px1, py1), eff_accent, arm=22, width=3)
    elif theme == "broadcast_split":
        _draw_chamfer_poly(card_img, (px0, py0, px1, py1), fill=pal["glass_bot"], cut=12, outline=(*eff_accent[:3], 165))
    elif theme == "magazine_minimal":
        ImageDraw.Draw(card_img).line([(px0, py0), (px1, py0)], fill=(*eff_accent[:3], 160), width=2)
        ImageDraw.Draw(card_img).line([(px0, py1), (px1, py1)], fill=(255, 255, 255, 80), width=1)
    else:
        _draw_glass_panel(card_img, (px0, py0, px1, py1), radius=20, top_col=pal["glass_top"], bot_col=pal["glass_bot"])

    _draw_gradient_pill(card_img, (px0 + 18, py0 + 22, px0 + 78, py1 - 22), eff_accent, eff_deep, radius=13, glow_alpha=32)
    draw = ImageDraw.Draw(card_img)
    _draw_centered_box_text(draw, (px0 + 18, py0 + 22, px0 + 78, py1 - 22), f"{clue_index:02d}", _load_font(28, bold=True, condensed=True), INK_DARK)

    text_max_w = (px1 - 24) - (px0 + 98)
    if flag_path and Path(flag_path).exists():
        _paste_badge_icon(card_img, flag_path, (px1 - 102, py0 + 24, px1 - 20, py1 - 24))
        text_max_w -= 94

    lbl = smart_upper(clue_label, lang)
    draw.text((px0 + 98, py0 + 24), lbl, font=_fit_font(draw, lbl, max(120, text_max_w), 15, 11, condensed=True), fill=eff_accent)
    draw.text((px0 + 98, py0 + 50), str(clue_value), font=_fit_font(draw, str(clue_value), max(120, text_max_w), 29, 15, bold=True), fill=WHITE)

    if countdown:
        f_cd = _fit_font(draw, countdown, W - 150, 36, 22, condensed=True)
        cb = draw.textbbox((0, 0), countdown, font=f_cd)
        cw = cb[2] - cb[0]
        cx0, cx1 = (W - cw) // 2 - 30, (W + cw) // 2 + 30
        _draw_gradient_pill(card_img, (cx0, 650, cx1, 714), ACCENT_RED, ACCENT_RED_DEEP, radius=16, glow_alpha=85)
        draw = ImageDraw.Draw(card_img)
        _draw_centered_box_text(draw, (cx0, 650, cx1, 714), countdown, f_cd, WHITE)

    _save_split_or_merged(top_img, card_img, out_png, out_top, out_card)


def render_minimal_card_overlay(
    out_png: Path | None,
    series_tag: str,
    rank_badge: str,
    subject: str,
    subtitle: str,
    stat_label: str = "",
    stat_value: str = "",
    flag_path: Path | None = None,
    lang: str = "en",
    accent=ACCENT_MINT,
    scene_index: int = 0,
    total_scenes: int = 5,
    theme: str = "editorial_obsidian",
    palette: dict | None = None,
    out_top: Path | None = None,
    out_card: Path | None = None,
):
    """5 genuinely distinct broadcast card layouts so every video looks bespoke."""
    pal = palette or PALETTES["emerald"]
    is_gold = (accent[:3] == ACCENT_GOLD[:3]) or (str(rank_badge).strip() in ("#1", "1", "CEVAP", "ANSWER"))
    eff_accent = pal["primary"] if is_gold else pal["secondary"]
    eff_deep = pal["primary_deep"] if is_gold else pal["secondary_deep"]

    top_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(top_img, top_h=230, top_a=165, bot_h=1, bot_a=0)
    _draw_cinematic_vignette(card_img, top_h=1, top_a=0, bot_h=520, bot_a=232)

    tag = smart_upper(series_tag or "CURATED PICKS", lang)
    rk = smart_upper(rank_badge, lang) if rank_badge else ""
    _draw_themed_top_bar(
        top_img, tag, rk, theme, pal, eff_accent, eff_deep,
        is_gold=is_gold, scene_index=scene_index, total_scenes=total_scenes,
    )

    sub_txt = smart_upper(subtitle, lang)
    subj_txt = smart_upper(subject, lang)
    sv = smart_upper(stat_value, lang) if stat_value else ""
    sl = smart_upper(stat_label, lang) if stat_label else ""

    if theme in ("magazine_minimal", "clean_no_box"):
        draw = ImageDraw.Draw(card_img)
        tx = 40
        if flag_path and Path(flag_path).exists():
            _paste_badge_icon(card_img, flag_path, (40, 770, 120, 824))
            tx = 136
        draw.line([(40, 742), (W - 40, 742)], fill=(*eff_accent[:3], 150), width=1)
        draw.text((tx, 756), sub_txt, font=_fit_font(draw, sub_txt, 380, 17, 11, condensed=True), fill=eff_accent)
        if sl and sv:
            pill_txt = f"{sl}  •  {sv}"
            f_pt = _fit_font(draw, pill_txt, 220, 15, 11, condensed=True)
            pb = draw.textbbox((0, 0), pill_txt, font=f_pt)
            pw = pb[2] - pb[0]
            px0 = W - 40 - pw - 26
            _draw_gradient_pill(card_img, (px0, 748, W - 40, 780), eff_accent, eff_deep, radius=16)
            draw = ImageDraw.Draw(card_img)
            _draw_centered_box_text(draw, (px0, 748, W - 40, 780), pill_txt, f_pt, INK_DARK)
        f_subj = _fit_font(draw, subj_txt, W - tx - 44, 48, 24, condensed=True)
        sb = draw.textbbox((0, 0), subj_txt, font=f_subj)
        draw.text((tx + 2, 794 - sb[1] + 2), subj_txt, font=f_subj, fill=(0, 0, 0, 200))
        draw.text((tx, 792 - sb[1]), subj_txt, font=f_subj, fill=WHITE)
        draw.line([(40, 872), (W - 40, 872)], fill=(255, 255, 255, 65), width=1)

    elif theme == "broadcast_split":
        draw = ImageDraw.Draw(card_img)
        if sub_txt:
            f_sub = _fit_font(draw, sub_txt, 360, 15, 11, condensed=True)
            sb_e = draw.textbbox((0, 0), sub_txt, font=f_sub)
            ey_w = max(140, (sb_e[2] - sb_e[0]) + 42)
            _draw_chamfer_poly(card_img, (34, 728, 34 + ey_w, 762), fill=eff_accent, cut=10)
            draw = ImageDraw.Draw(card_img)
            _draw_centered_box_text(draw, (42, 728, 34 + ey_w - 10, 762), sub_txt, f_sub, INK_DARK)
        py0, py1 = 762, 886
        _draw_chamfer_poly(card_img, (34, py0, W - 34, py1), fill=pal["glass_bot"], cut=14, outline=(255, 255, 255, 52))
        tx = 64
        if flag_path and Path(flag_path).exists():
            _paste_badge_icon(card_img, flag_path, (62, py0 + 30, 146, py1 - 30))
            tx = 164
        right_lim = W - 62
        if sl and sv:
            bx0, by0, bx1, by1 = W - 216, py0 + 16, W - 54, py1 - 16
            _draw_chamfer_poly(card_img, (bx0, by0, bx1, by1), fill=eff_accent if is_gold else GLASS_INSET, cut=10, outline=None if is_gold else (*eff_accent[:3], 150))
            draw = ImageDraw.Draw(card_img)
            _draw_centered_box_text(draw, (bx0 + 10, by0 + 12, bx1 - 10, by0 + 38), sl, _fit_font(draw, sl, 130, 13, 10, condensed=True), (26, 22, 12, 230) if is_gold else eff_accent)
            _draw_centered_box_text(draw, (bx0 + 10, by0 + 36, bx1 - 10, by1 - 10), sv, _fit_font(draw, sv, 134, 34, 18, condensed=True), INK_DARK if is_gold else WHITE)
            right_lim = bx0 - 16
        draw = ImageDraw.Draw(card_img)
        f_subj = _fit_font(draw, subj_txt, max(160, right_lim - tx), 42, 20, condensed=True)
        _draw_centered_box_text(draw, (tx, py0 + 10, right_lim, py1 - 10), subj_txt, f_subj, WHITE)

    elif theme == "luxe_framed":
        py0, py1 = 744, 892
        _draw_glass_panel(card_img, (38, py0, W - 38, py1), radius=6, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(*eff_accent[:3], 165), shadow_alpha=175, shadow_blur=18)
        draw = ImageDraw.Draw(card_img)
        draw.rectangle((47, py0 + 9, W - 47, py1 - 9), outline=(*eff_accent[:3], 78), width=1)
        _draw_corner_diamonds(card_img, (38, py0, W - 38, py1), eff_accent, r=5)
        tx = 68
        if flag_path and Path(flag_path).exists():
            _paste_badge_icon(card_img, flag_path, (66, py0 + 36, 150, py1 - 36))
            tx = 168
        right_lim = W - 66
        if sl and sv:
            bx0 = W - 220
            draw.line([(bx0 - 14, py0 + 26), (bx0 - 14, py1 - 26)], fill=(*eff_accent[:3], 110), width=1)
            _draw_centered_box_text(draw, (bx0, py0 + 26, W - 56, py0 + 54), sl, _fit_font(draw, sl, 148, 13, 10, condensed=True), eff_accent)
            _draw_centered_box_text(draw, (bx0, py0 + 56, W - 56, py1 - 24), sv, _fit_font(draw, sv, 152, 34, 18, condensed=True), WHITE)
            right_lim = bx0 - 26
        sub_w = max(150, right_lim - tx)
        draw.text((tx, py0 + 36), sub_txt, font=_fit_font(draw, sub_txt, sub_w, 15, 11, condensed=True), fill=eff_accent)
        f_subj = _fit_font(draw, subj_txt, sub_w, 38, 19, condensed=True)
        sb = draw.textbbox((0, 0), subj_txt, font=f_subj)
        draw.text((tx - sb[0], py0 + 66 - sb[1] + max(0, (44 - (sb[3] - sb[1])) // 2)), subj_txt, font=f_subj, fill=WHITE)

    elif theme == "neon_cyber":
        py0, py1 = 744, 892
        _draw_glass_panel(card_img, (34, py0, W - 34, py1), radius=4, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(255, 255, 255, 26), shadow_alpha=155, shadow_blur=14)
        _draw_l_brackets(card_img, (34, py0, W - 34, py1), eff_accent, arm=22, width=3)
        draw = ImageDraw.Draw(card_img)
        tx = 58
        if flag_path and Path(flag_path).exists():
            _paste_badge_icon(card_img, flag_path, (56, py0 + 36, 140, py1 - 36))
            tx = 158
        right_lim = W - 54
        if sl and sv:
            bx0, by0, bx1, by1 = W - 216, py0 + 22, W - 52, py1 - 22
            draw.rounded_rectangle((bx0, by0, bx1, by1), radius=4, fill=GLASS_INSET, outline=(*eff_accent[:3], 140), width=1)
            _draw_centered_box_text(draw, (bx0 + 6, by0 + 12, bx1 - 6, by0 + 38), sl, _fit_font(draw, sl, 142, 13, 10, condensed=True), eff_accent)
            _draw_centered_box_text(draw, (bx0 + 6, by0 + 38, bx1 - 6, by1 - 10), sv, _fit_font(draw, sv, 144, 34, 18, condensed=True), WHITE)
            right_lim = bx0 - 18
        sub_w = max(150, right_lim - tx)
        draw.text((tx, py0 + 30), f"// {sub_txt}", font=_fit_font(draw, f"// {sub_txt}", sub_w, 14, 11, condensed=True), fill=eff_accent)
        draw.line([(tx, py0 + 54), (right_lim, py0 + 54)], fill=(*eff_accent[:3], 85), width=1)
        f_subj = _fit_font(draw, subj_txt, sub_w, 38, 19, condensed=True)
        sb = draw.textbbox((0, 0), subj_txt, font=f_subj)
        draw.text((tx - sb[0], py0 + 68 - sb[1] + max(0, (44 - (sb[3] - sb[1])) // 2)), subj_txt, font=f_subj, fill=WHITE)

    else:
        py0, py1 = 742, 894
        _draw_glass_panel(card_img, (34, py0, W - 34, py1), radius=22, top_col=pal["glass_top"], bot_col=pal["glass_bot"], shadow_alpha=165, shadow_blur=16)
        _draw_gradient_pill(card_img, (46, py0 + 24, 52, py1 - 24), eff_accent, eff_deep, radius=3)
        tx = 66
        if flag_path and Path(flag_path).exists():
            _paste_badge_icon(card_img, flag_path, (66, py0 + 34, 152, py1 - 34))
            tx = 170
        right_lim = W - 54
        if sl and sv:
            draw = ImageDraw.Draw(card_img)
            f_sv = _fit_font(draw, sv, 152, 34, 18, condensed=True)
            f_sl = _fit_font(draw, sl, 156, 13, 10, condensed=True)
            svb = draw.textbbox((0, 0), sv, font=f_sv)
            slb = draw.textbbox((0, 0), sl, font=f_sl)
            box_w = min(192, max(132, max(svb[2] - svb[0], slb[2] - slb[0]) + 34))
            bx0, by0, by1 = W - 50 - box_w, py0 + 20, py1 - 20
            if is_gold:
                _draw_gradient_pill(card_img, (bx0, by0, W - 50, by1), eff_accent, eff_deep, radius=15, glow_alpha=45)
                sl_col, sv_col = (26, 22, 12, 225), INK_DARK
            else:
                draw.rounded_rectangle((bx0, by0, W - 50, by1), radius=15, fill=GLASS_INSET, outline=(255, 255, 255, 36), width=1)
                sl_col, sv_col = eff_accent, WHITE
            draw = ImageDraw.Draw(card_img)
            _draw_centered_box_text(draw, (bx0 + 6, by0 + 16, W - 56, by0 + 42), sl, f_sl, sl_col)
            _draw_centered_box_text(draw, (bx0 + 6, by0 + 42, W - 56, by1 - 12), sv, f_sv, sv_col)
            right_lim = bx0 - 18
        draw = ImageDraw.Draw(card_img)
        sub_w = max(150, right_lim - tx)
        draw.text((tx, py0 + 36), sub_txt, font=_fit_font(draw, sub_txt, sub_w, 16, 11, condensed=True), fill=eff_accent)
        f_subj = _fit_font(draw, subj_txt, sub_w, 40, 20, condensed=True)
        sb = draw.textbbox((0, 0), subj_txt, font=f_subj)
        draw.text((tx - sb[0], py0 + 64 - sb[1] + max(0, (46 - (sb[3] - sb[1])) // 2)), subj_txt, font=f_subj, fill=WHITE)

    _save_split_or_merged(top_img, card_img, out_png, out_top, out_card)


def render_minimal_versus_overlay(
    out_png: Path | None,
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
    scene_index: int = 0,
    total_scenes: int = 3,
    theme: str = "editorial_obsidian",
    palette: dict | None = None,
    out_top: Path | None = None,
    out_card: Path | None = None,
):
    pal = palette or PALETTES["electric"]
    eff_gold = pal["primary"]
    eff_win = pal["secondary"]
    eff_win_deep = pal["secondary_deep"]

    top_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    card_img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    _draw_cinematic_vignette(top_img, top_h=250, top_a=175, bot_h=1, bot_a=0)
    _draw_cinematic_vignette(card_img, top_h=1, top_a=0, bot_h=500, bot_a=232)

    tag = smart_upper(series_tag or "SHOWDOWN", lang)
    _draw_themed_top_bar(
        top_img, tag, score, theme, pal, eff_gold, pal["primary_deep"],
        is_gold=True, scene_index=scene_index, total_scenes=total_scenes,
    )
    draw = ImageDraw.Draw(top_img)
    rt = smart_upper(round_title, lang)
    _draw_centered_text(draw, W // 2, 146 if theme == "luxe_framed" else 124, rt, _fit_font(draw, rt, W - 72, 28, 16, condensed=True), WHITE)

    py0, py1 = 710, 894
    if theme == "neon_cyber":
        _draw_glass_panel(card_img, (32, py0, W - 32, py1), radius=4, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(255, 255, 255, 26))
        _draw_l_brackets(card_img, (32, py0, W - 32, py1), eff_win, arm=22, width=3)
    elif theme == "luxe_framed":
        _draw_glass_panel(card_img, (32, py0, W - 32, py1), radius=6, top_col=pal["glass_top"], bot_col=pal["glass_bot"], border_col=(*eff_gold[:3], 150))
        _draw_corner_diamonds(card_img, (32, py0, W - 32, py1), eff_gold, r=4)
    elif theme == "broadcast_split":
        _draw_chamfer_poly(card_img, (30, py0, W - 30, py1), fill=pal["glass_bot"], cut=14, outline=(*eff_gold[:3], 140))
    else:
        _draw_glass_panel(card_img, (32, py0, W - 32, py1), radius=22, top_col=pal["glass_top"], bot_col=pal["glass_bot"])

    draw = ImageDraw.Draw(card_img)
    ml = smart_upper(metric, lang)
    _draw_centered_text(draw, W // 2, py0 + 18, ml, _fit_font(draw, ml, W - 120, 15, 11, condensed=True), eff_gold)

    l_box = (48, py0 + 48, 342, py1 - 18)
    r_box = (378, py0 + 48, 672, py1 - 18)
    rad_side = 4 if theme in ("neon_cyber", "broadcast_split") else 15
    if winner == "left":
        _draw_gradient_pill(card_img, l_box, eff_win, eff_win_deep, radius=rad_side, glow_alpha=42)
        draw = ImageDraw.Draw(card_img)
        draw.rounded_rectangle(r_box, radius=rad_side, fill=GLASS_INSET, outline=(255, 255, 255, 32), width=1)
        l_n_col, l_v_col, r_n_col, r_v_col = (12, 24, 18, 225), INK_DARK, MUTED, WHITE
    elif winner == "right":
        draw.rounded_rectangle(l_box, radius=rad_side, fill=GLASS_INSET, outline=(255, 255, 255, 32), width=1)
        _draw_gradient_pill(card_img, r_box, eff_win, eff_win_deep, radius=rad_side, glow_alpha=42)
        draw = ImageDraw.Draw(card_img)
        l_n_col, l_v_col, r_n_col, r_v_col = MUTED, WHITE, (12, 24, 18, 225), INK_DARK
    else:
        draw.rounded_rectangle(l_box, radius=rad_side, fill=GLASS_INSET, outline=(255, 255, 255, 32), width=1)
        draw.rounded_rectangle(r_box, radius=rad_side, fill=GLASS_INSET, outline=(255, 255, 255, 32), width=1)
        l_n_col, l_v_col, r_n_col, r_v_col = MUTED, WHITE, MUTED, WHITE

    ln, rn = smart_upper(l_name, lang), smart_upper(r_name, lang)
    lv, rv = smart_upper(l_val, lang), smart_upper(r_val, lang)
    _draw_centered_box_text(draw, (l_box[0], l_box[1] + 10, l_box[2], l_box[1] + 38), ln, _fit_font(draw, ln, 254, 17, 12, condensed=True), l_n_col)
    _draw_centered_box_text(draw, (r_box[0], r_box[1] + 10, r_box[2], r_box[1] + 38), rn, _fit_font(draw, rn, 254, 17, 12, condensed=True), r_n_col)
    _draw_centered_box_text(draw, (l_box[0], l_box[1] + 38, l_box[2], l_box[3] - 8), lv, _fit_font(draw, lv, 254, 38, 20, condensed=True), l_v_col)
    _draw_centered_box_text(draw, (r_box[0], r_box[1] + 38, r_box[2], r_box[3] - 8), rv, _fit_font(draw, rv, 254, 38, 20, condensed=True), r_v_col)

    vs_cy = (l_box[1] + l_box[3]) // 2
    draw.ellipse((W // 2 - 20, vs_cy - 20, W // 2 + 20, vs_cy + 20), fill=(18, 24, 36, 255), outline=(255, 255, 255, 90), width=1)
    _draw_centered_box_text(draw, (W // 2 - 20, vs_cy - 20, W // 2 + 20, vs_cy + 20), "VS", _load_font(14, bold=True, condensed=True), eff_gold)

    _save_split_or_merged(top_img, card_img, out_png, out_top, out_card)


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
        cleaned.append({
            "word": txt,
            "start": st,
            "end": en,
            "sent_end": bool(w.get("sent_end")) or txt.endswith((".", "!", "?", ":", "…")),
            "clause_end": bool(w.get("clause_end")),
        })

    cleaned.sort(key=lambda x: x["start"])

    for w in cleaned:
        if cur:
            gap = w["start"] - cur[-1]["end"]
            projected = " ".join([x["word"] for x in cur] + [w["word"]])
            if (
                len(cur) >= max_words
                or gap > 0.24
                or cur[-1]["sent_end"]
                or cur[-1]["clause_end"]
                or len(projected) > max_chars
            ):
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
        Title: Viral Shorts Studio v5.7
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
SYSTEM_PROMPT = """You are an award-winning viral YouTube Shorts / Reels storyteller (style: National Geographic + warm human cinema + Kurzgesagt wonder).
Output STRICT JSON ONLY (no markdown fences, no commentary).
Write emotionally moving, human 22-30 second scripts — NEVER dry textbook facts or robotic summaries!

STORYTELLING & EMOTION RULES (CRITICAL):
- Sound like a captivated human narrator sharing a secret with a close friend — NOT an encyclopedia!
- Open with sensory wonder, human feeling, or an intimate hook ("Pause for a second...", "Imagine standing beneath...", "Kimsenin fark etmediği o sessizlikte...").
- Build emotional contrast across the scenes: quiet mystery -> awe/discovery -> surprising human connection -> poetic lingering closing line + warm curiosity question.
- Use natural spoken breathing punctuation (`...`, `—`, `?`, `!`) so the voice pauses, breathes, and emotes naturally.
- Respect the requested `Tone` (`cinematic`, `documentary`, `warm`, `curious`, `energetic`) deeply in every word choice and sentence rhythm.

BRANDING, HEADLINES & LITERAL VISUAL ACCURACY (FOLLOW STRICTLY):
- `series_tag`: NEVER output generic "TOP 5", "RANKING", "LIST", "STORY", "QUIZ", or "VS"! Write a fresh, poetic, topic-specific 2-word editorial header matching the video language (e.g. "WOODLAND SECRETS", "LIVING FOREST", "HOLIDAY EDIT", "ORMANIN HAFIZASI", "DOĞANIN GİZEMİ").
- `headline` (story mode): MUST stay unmistakably tied to the ACTUAL subject (e.g. for forest mushrooms write "MUSHROOM NETWORK" or "SECRET OF FUNGI" — NEVER vague "HIDDEN METROPOLIS" without context!).
- Every scene MUST specify:
  1) `visual_type`: `"entity"` ONLY for real named people, specific car/product models, ships, or landmarks. Use `"stock"` for nature, science, ecosystems, moods, and B-roll.
  2) `entity_query`: Exact Wikipedia-friendly ENGLISH name when `visual_type` is `"entity"`; empty string "" when `"stock"`.
  3) `stock_query`: ULTRA-LITERAL 2-4 word ENGLISH filmable query that ALWAYS keeps the exact biome/subject anchor (e.g. for forest mushrooms write "mushrooms forest floor", "wild mushrooms moss", "fungi forest closeup", "sunlight forest canopy" — NEVER ambiguous isolated phrases like "tree roots" or "underground network" that pull beach/cliff or tech clips!).
  4) `country`: Exact English country name whenever a flag genuinely fits (otherwise omit or "").
  5) `ai_prompt`: Rich cinematic vertical 9:16 shot description for CapCut/Veo users.

Choose schema matching `mode` (if `auto`, pick best of `story`, `ranking`, `quiz`, `versus`):
1) `story`: {"id":"slug","mode":"story","series_tag":"CREATIVE 2-WORD TAG","title":"CLEAR SUBJECT TITLE","music_volume":0.20,"scenes":[{"narration":"...","visual_type":"stock|entity","entity_query":"","stock_query":"literal anchored English query","ai_prompt":"...","badge":"01","headline":"CLEAR SHORT BANNER","sfx":"whoosh"}]} (4 scenes; mark final emotional turning point with `"climax":true`)
2) `ranking`: {"id":"slug","mode":"ranking","series_tag":"CREATIVE 2-WORD TAG","title":"TITLE","music_volume":0.16,"scenes":[{"type":"card","rank_badge":"#5","subject":"Exact Name","subtitle":"Category/Year","country":"optional english country name","stat_label":"METRIC","stat_value":"VAL","narration":"...","visual_type":"entity|stock","entity_query":"Exact Name role or empty","stock_query":"literal anchored English query","ai_prompt":"...","sfx":"whoosh","accent":"mint"}]} (5 scenes #5->#1, #1 gold+reveal)
3) `quiz`: {"id":"slug","mode":"quiz","series_tag":"CREATIVE 2-WORD TAG","title":"99% MISS THIS","music_volume":0.16,"clues":[{"label":"L1","value":"Short clue 1"},{"label":"L2","value":"Short clue 2"},{"label":"L3","value":"Short clue 3"},{"label":"L4","value":"Short clue 4"}],"scenes":[{"type":"clue","revealed_clues":1,"narration":"...","visual_type":"stock","entity_query":"","stock_query":"literal English query","ai_prompt":"...","sfx":"whoosh"},{"type":"clue","revealed_clues":2,"narration":"...","visual_type":"stock","entity_query":"","stock_query":"...","ai_prompt":"...","sfx":"whoosh"},{"type":"clue","revealed_clues":3,"narration":"...","visual_type":"stock","entity_query":"","stock_query":"...","ai_prompt":"...","sfx":"tick"},{"type":"clue","revealed_clues":4,"country":"english country","countdown":"3 • 2 • 1","narration":"...","visual_type":"stock","entity_query":"","stock_query":"...","ai_prompt":"...","sfx":"tick"},{"type":"reveal","subject":"Answer","subtitle":"Category","country":"english country","rank_badge":"ANSWER","stat_label":"FACT","stat_value":"VAL","narration":"...","visual_type":"entity|stock","entity_query":"Answer name","stock_query":"...","ai_prompt":"...","sfx":"reveal","accent":"gold"}]}
4) `versus`: {"id":"slug","mode":"versus","series_tag":"CREATIVE 2-WORD TAG","title":"A VS B","music_volume":0.16,"left":{"name":"A"},"right":{"name":"B"},"scenes":[{"round_title":"ROUND 1","metric_label":"METRIC","left_value":"V1","right_value":"V2","winner":"left","score_text":"1 - 0","narration":"...","visual_type":"stock|entity","entity_query":"","stock_query":"literal English query","ai_prompt":"...","sfx":"whoosh"}]} (3 rounds)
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
        item["entity_query"] = str(item.get("entity_query") or "").strip()
        raw_vt = str(item.get("visual_type") or "").strip().lower()
        item["visual_type"] = raw_vt if raw_vt in ("entity", "stock") else ("entity" if item["entity_query"] else "")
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
    narration_tone: str = "auto",
) -> dict:
    key = (api_key or os.getenv("GEMINI_API_KEY", "")).strip()
    or_key = (openrouter_key or os.getenv("OPENROUTER_API_KEY", "")).strip()
    gr_key = (groq_key or os.getenv("GROQ_API_KEY", "")).strip()

    lang_txt = (
        "Turkish (natural spoken Turkish; keep stock_query and ai_prompt in English)"
        if language == "tr"
        else "English (punchy viral broadcast English)"
    )
    tone_map = {
        "cinematic": "Deeply cinematic, poetic, emotional, awe-inspiring human storytelling",
        "documentary": "Warm, thoughtful National Geographic documentary narrator with natural pauses",
        "warm": "Intimate, warm, comforting storytelling like speaking softly to a friend",
        "curious": "Intriguing, suspenseful, wonder-filled curiosity hook",
        "energetic": "Vibrant, lively, enthusiastic human host (still natural, never robotic)",
    }
    eff_tone_desc = tone_map.get((narration_tone or "auto").lower(), "Emotionally engaging, warm, human, vivid cinematic storytelling")
    prompt = f"Requested Mode: {mode}\nTone: {eff_tone_desc}\nLanguage: {lang_txt}\nTopic: {topic}\nReturn strict JSON."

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
        q = sc.get("entity_query") or sc.get("stock_query") or sc.get("photo_query") or sc.get("youtube_search") or job.get("title", "")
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
    narration_tone: str = "auto",
    music_vibe: str = "documentary",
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
            ev, er, ep = _resolve_tts_prosody(voice, eff_lang, music_vibe=music_vibe, narration_tone=narration_tone, is_climax=bool(sc.get("climax") or idx == len(scenes) - 1))
            _, dur, words = synthesize_line(text, mp3, voice=ev, elevenlabs_key=elevenlabs_key, elevenlabs_voice=elevenlabs_voice, rate=er, pitch=ep)
            if idx < len(scenes) - 1:
                time.sleep(0.9)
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
            "scenes_meta": [],
            "script": job,
        }
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


# ---------------------------------------------------------
# Full HD Video + Production Kit Pipeline
# ---------------------------------------------------------
def _compose_scene(
    bg_clip: Path,
    ov_top_png: Path,
    ov_card_png: Path,
    out_mp4: Path,
    duration: float,
    enter_delay: float = 0.04,
):
    """Composites video-only scene with ease-out animated top badge (slides down) & lower-third card (glides up)."""
    d0 = max(0.0, float(enter_delay))
    d1 = d0 + 0.05
    inputs = [
        "-i", str(bg_clip),
        "-loop", "1", "-t", f"{duration:.3f}", "-i", str(ov_top_png),
        "-loop", "1", "-t", f"{duration:.3f}", "-i", str(ov_card_png),
    ]
    u_top = f"(1-(t-{d0:.3f})/0.30)"
    y_top = f"if(lt(t,{d0:.3f}),-34,if(lt(t,{d0+0.30:.3f}),-34*{u_top}*{u_top}*{u_top},0))"
    u_crd = f"(1-(t-{d1:.3f})/0.34)"
    y_crd = f"if(lt(t,{d1:.3f}),72,if(lt(t,{d1+0.34:.3f}),72*{u_crd}*{u_crd}*{u_crd},0))"

    fp = ";".join([
        f"[1:v]format=rgba,fade=t=in:st={d0:.3f}:d=0.22:alpha=1[top]",
        f"[2:v]format=rgba,fade=t=in:st={d1:.3f}:d=0.25:alpha=1[crd]",
        f"[0:v][top]overlay=x=0:y='{y_top}':eval=frame:shortest=1[v1]",
        f"[v1][crd]overlay=x=0:y='{y_crd}':eval=frame:shortest=1,setsar=1,fps={FPS},format=yuv420p[vout]",
    ])
    _run_cmd([
        "ffmpeg", "-y", *inputs, "-filter_complex", fp,
        "-map", "[vout]", "-an", "-t", f"{duration:.3f}",
        *X264_LOW_RAM,
        str(out_mp4),
    ], err_prefix="Sahne birleştirme hatası", timeout=120)


def _merge_videos_with_xfade(
    scene_mp4s: list[Path],
    work_dir: Path,
    transition_style: str = "dynamic",
    transition_dur: float = 0.40,
    seed_text: str = "",
) -> tuple[Path, list[float], list[str]]:
    """Pairwise low-RAM FFmpeg xfade merger (only 2 decoded streams at a time — safe on Render Free 512 MB RAM)."""
    if not scene_mp4s:
        raise RuntimeError("Birleştirilecek sahne yok.")
    if len(scene_mp4s) == 1:
        return scene_mp4s[0], [0.0], []

    acc = scene_mp4s[0]
    scene_starts = [0.0]
    used_trs: list[str] = []

    for i in range(1, len(scene_mp4s)):
        nxt = scene_mp4s[i]
        acc_dur = max(0.5, get_media_duration(acc))
        nxt_dur = max(0.5, get_media_duration(nxt))
        tr_name = _pick_transition_name(i - 1, style=transition_style, seed_text=seed_text)
        tr_dur = min(float(transition_dur), acc_dur * 0.32, nxt_dur * 0.32)
        out_acc = work_dir / f"xf_{i:02d}.mp4"

        def _try_xfade(t_name: str, off: float) -> bool:
            try:
                _run_cmd([
                    "ffmpeg", "-y", "-i", str(acc), "-i", str(nxt),
                    "-filter_complex",
                    (
                        f"[0:v]fps={FPS},settb=AVTB,format=yuv420p[v0];"
                        f"[1:v]fps={FPS},settb=AVTB,format=yuv420p[v1];"
                        f"[v0][v1]xfade=transition={t_name}:duration={tr_dur:.3f}:offset={off:.3f},format=yuv420p[vout]"
                    ),
                    "-map", "[vout]", "-an",
                    "-threads", "1", "-c:v", "libx264", "-preset", "ultrafast",
                    "-crf", "19", "-x264-params", "rc-lookahead=8:ref=1:bframes=0:sync-lookahead=0:threads=1",
                    "-pix_fmt", "yuv420p", "-video_track_timescale", "15360",
                    str(out_acc),
                ], timeout=140)
                return out_acc.exists() and out_acc.stat().st_size > 10_000
            except Exception:
                return False

        offset = max(0.05, acc_dur - tr_dur)
        if _try_xfade(tr_name, offset):
            scene_starts.append(offset)
            used_trs.append(tr_name)
        elif tr_name != "fade" and _try_xfade("fade", offset):
            scene_starts.append(offset)
            used_trs.append("fade")
        else:
            c_txt = work_dir / f"fb_cat_{i}.txt"
            c_txt.write_text(f"file '{_concat_escape(acc)}'\nfile '{_concat_escape(nxt)}'\n", encoding="utf-8")
            _run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(c_txt), "-c", "copy", str(out_acc)], timeout=60)
            scene_starts.append(acc_dur)
            used_trs.append("cut")

        if i >= 2 and acc.parent == work_dir and acc.name.startswith("xf_"):
            try:
                acc.unlink(missing_ok=True)
            except Exception:
                pass
        acc = out_acc
        gc.collect()

    return acc, scene_starts, used_trs


def _build_synced_audio_tracks(
    total_dur: float,
    narr_events: list[tuple[Path, float]],
    sfx_events: list[tuple[Path, float, float]],
    music_path: Path,
    music_vol: float,
    out_voice_mp3: Path,
    out_mixed_m4a: Path,
):
    """Places narration & SFX on exact millisecond timeline with gentle voice-triggered music ducking."""
    v_inputs = ["-f", "lavfi", "-t", f"{total_dur:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
    v_chains = ["[0:a]aresample=44100,aformat=channel_layouts=stereo[vbase]"]
    v_labels = ["[vbase]"]
    idx = 1
    for p, start_s in narr_events:
        if not p or not p.exists():
            continue
        ms = max(0, int(round(start_s * 1000)))
        delay_f = f",adelay={ms}|{ms}" if ms > 0 else ""
        v_inputs += ["-i", str(p)]
        v_chains.append(f"[{idx}:a]aresample=44100,aformat=channel_layouts=stereo{delay_f}[vn{idx}]")
        v_labels.append(f"[vn{idx}]")
        idx += 1

    if len(v_labels) == 1:
        v_filter = f"{v_chains[0]};[vbase]anull[vout]"
    else:
        v_filter = ";".join(v_chains) + f";{''.join(v_labels)}amix=inputs={len(v_labels)}:duration=first:dropout_transition=0:normalize=0[vout]"
    _run_cmd([
        "ffmpeg", "-y", *v_inputs, "-filter_complex", v_filter,
        "-map", "[vout]", "-t", f"{total_dur:.3f}",
        "-c:a", "libmp3lame", "-b:a", "192k", "-ar", "44100", "-ac", "2",
        str(out_voice_mp3),
    ], err_prefix="Ses izi hatası", timeout=60)

    fade_st = max(0.5, total_dur - 1.4)
    if narr_events:
        m_inputs = ["-stream_loop", "-1", "-i", str(music_path), "-i", str(out_voice_mp3)]
        m_chains = [
            f"[0:a]aresample=44100,aformat=channel_layouts=stereo,atrim=0:{total_dur:.3f},"
            f"volume={min(0.42, music_vol * 1.45):.3f},afade=t=in:st=0:d=0.6,afade=t=out:st={fade_st:.2f}:d=1.3[mraw]",
            "[1:a]aresample=44100,aformat=channel_layouts=stereo,volume=1.24,asplit=2[vmain][vsc]",
            "[mraw][vsc]sidechaincompress=threshold=0.04:ratio=5:attack=180:release=650[mduck]",
        ]
        mix_labels = ["[mduck]", "[vmain]"]
        s_idx = 2
        for p, start_s, vol in sfx_events:
            if not p or not p.exists():
                continue
            ms = max(0, int(round(max(0.0, start_s) * 1000)))
            delay_f = f",adelay={ms}|{ms}" if ms > 0 else ""
            m_inputs += ["-i", str(p)]
            m_chains.append(f"[{s_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={vol:.3f}{delay_f}[ms{s_idx}]")
            mix_labels.append(f"[ms{s_idx}]")
            s_idx += 1
        sc_filter = ";".join(m_chains) + f";{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
        try:
            _run_cmd([
                "ffmpeg", "-y", *m_inputs, "-filter_complex", sc_filter,
                "-map", "[aout]", "-t", f"{total_dur:.3f}",
                "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
                str(out_mixed_m4a),
            ], err_prefix="Miksaj hatası", timeout=80)
            return
        except Exception:
            pass

    m_inputs = ["-stream_loop", "-1", "-i", str(music_path)]
    m_chains = [
        f"[0:a]aresample=44100,aformat=channel_layouts=stereo,atrim=0:{total_dur:.3f},"
        f"volume={music_vol:.3f},afade=t=in:st=0:d=0.5,afade=t=out:st={fade_st:.2f}:d=1.2[mbase]"
    ]
    m_labels = ["[mbase]"]
    m_idx = 1
    for p, start_s in narr_events:
        if not p or not p.exists():
            continue
        ms = max(0, int(round(start_s * 1000)))
        delay_f = f",adelay={ms}|{ms}" if ms > 0 else ""
        m_inputs += ["-i", str(p)]
        m_chains.append(f"[{m_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume=1.22{delay_f}[mn{m_idx}]")
        m_labels.append(f"[mn{m_idx}]")
        m_idx += 1
    for p, start_s, vol in sfx_events:
        if not p or not p.exists():
            continue
        ms = max(0, int(round(max(0.0, start_s) * 1000)))
        delay_f = f",adelay={ms}|{ms}" if ms > 0 else ""
        m_inputs += ["-i", str(p)]
        m_chains.append(f"[{m_idx}:a]aresample=44100,aformat=channel_layouts=stereo,volume={vol:.3f}{delay_f}[ms{m_idx}]")
        m_labels.append(f"[ms{m_idx}]")
        m_idx += 1

    if len(m_labels) == 1:
        m_filter = f"{m_chains[0]};[mbase]alimiter=limit=0.95[aout]"
    else:
        m_filter = ";".join(m_chains) + f";{''.join(m_labels)}amix=inputs={len(m_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.95[aout]"
    _run_cmd([
        "ffmpeg", "-y", *m_inputs, "-filter_complex", m_filter,
        "-map", "[aout]", "-t", f"{total_dur:.3f}",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        str(out_mixed_m4a),
    ], err_prefix="Miksaj hatası", timeout=80)


def render_video(
    job: dict,
    data_dir: Path,
    out_id: str,
    voice: str = "en-US-AndrewNeural",
    lang: str = "en",
    music_vibe: str = "energetic",
    highlight_color: str = "auto",
    pixabay_key: str = "",
    pexels_key: str = "",
    elevenlabs_key: str = "",
    elevenlabs_voice: str = "",
    custom_music: str | None = None,
    fallback_clip: str | None = None,
    visual_mode: str = "auto",
    visual_theme: str = "auto",
    transition_style: str = "dynamic",
    series_tag_override: str = "",
    narration_tone: str = "auto",
    progress_cb: Callable[[int, int, str], None] | None = None,
) -> dict:
    def report(step_idx: int, pct: int, msg: str):
        if progress_cb:
            progress_cb(step_idx, pct, msg)

    mode = str(job.get("mode", "story")).lower()
    eff_lang = "tr" if (lang == "tr" or job.get("lang") == "tr" or (voice or "").startswith("tr-")) else "en"
    pxb_key = (pixabay_key or os.getenv("PIXABAY_API_KEY", "")).strip()
    pxl_key = (pexels_key or os.getenv("PEXELS_API_KEY", "")).strip()

    eff_theme, eff_palette, palette_name = _resolve_visual_theme_and_palette(job, requested_theme=visual_theme)
    eff_series_tag = _resolve_series_tag(
        raw_tag=job.get("series_tag", ""),
        mode=mode,
        job=job,
        lang=eff_lang,
        override=series_tag_override,
    )
    eff_highlight_hex = (
        eff_palette["highlight_bgr"]
        if (not highlight_color or highlight_color == "auto")
        else HIGHLIGHT_HEX.get(highlight_color, eff_palette["highlight_bgr"])
    )
    tr_dur = 0.40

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
        report(1, 12, "Ses efektleri, müzik ve tema ayarlanıyor...")
        eff_music_vibe = job.get("music_vibe") or music_vibe
        audio_assets = ensure_audio_assets(
            data_dir,
            music_vibe=eff_music_vibe,
            narration_tone=narration_tone,
            custom_music=custom_music,
        )
        topic_context_str = f"{job.get('title', '')} {job.get('series_tag', '')}".strip()
        default_mvol = 0.22 if eff_music_vibe in ("documentary", "emotional") or narration_tone in ("cinematic", "warm") else 0.16
        try:
            music_vol = max(0.0, min(0.45, float(job.get("music_volume", default_mvol))))
        except Exception:
            music_vol = default_mvol

        scenes = job.get("scenes", [])
        if not scenes:
            raise RuntimeError("Video üretmek için en az 1 sahne gerekli.")

        scene_mp4s: list[Path] = []
        narr_items: list[tuple[Path | None, float, list[dict], float]] = []
        sfx_keys: list[str] = []
        scenes_meta: list[dict] = []
        used_media_ids: set[str] = set()

        for idx, sc in enumerate(scenes):
            base_pct = 16 + int((idx / max(len(scenes), 1)) * 54)
            report(2, base_pct, f"Sahne {idx + 1}/{len(scenes)}: HD görsel, kamera hareketi ve seslendirme...")

            text = (sc.get("narration") or "").strip()
            narr_mp3 = work_dir / f"narr_{idx:02d}.mp3"
            narr_dur, words = 0.0, []
            if text:
                eff_voice, eff_rate, eff_pitch = _resolve_tts_prosody(
                    voice, eff_lang, music_vibe=eff_music_vibe,
                    narration_tone=narration_tone, is_climax=bool(sc.get("climax") or idx == len(scenes) - 1),
                )
                _, narr_dur, words = synthesize_line(
                    text, narr_mp3, voice=eff_voice,
                    elevenlabs_key=elevenlabs_key, elevenlabs_voice=elevenlabs_voice,
                    rate=eff_rate, pitch=eff_pitch,
                )
                if idx < len(scenes) - 1:
                    time.sleep(0.9)

            is_last = (idx == len(scenes) - 1)
            v_lead = 0.08 if idx == 0 else (tr_dur + 0.06)
            v_tail = 0.46 if is_last else (tr_dur + 0.14)
            scene_dur = max(float(sc.get("duration", 0.0) or 0.0), v_lead + narr_dur + v_tail, 2.2)

            default_sfx_v = 0.34 if (eff_music_vibe in ("documentary", "emotional") or narration_tone in ("cinematic", "warm")) else 0.54
            narr_items.append((narr_mp3 if (text and narr_dur > 0) else None, v_lead, words, float(sc.get("sfx_volume", default_sfx_v) or default_sfx_v)))

            st = sc.get("type", mode)
            sfx_key = sc.get("sfx", "reveal" if (st == "reveal" or is_last) else ("impact" if idx == 0 else "whoosh"))
            sfx_keys.append(sfx_key)

            query = sc.get("stock_query") or sc.get("photo_query") or sc.get("youtube_search") or job.get("title") or "cinematic city"
            prefer_ent = _should_use_entity_photo(sc, mode, job, visual_mode=visual_mode)
            ent_q = _build_entity_query(sc, mode, job)
            ctx_hint = _extract_context_hint(sc, job)

            if mode == "story":
                layout_mode = "story"
                accent_rgb = (eff_palette["secondary"] if sc.get("climax") else eff_palette["primary"])[:3]
            elif mode == "versus":
                layout_mode = "versus"
                accent_rgb = eff_palette["primary"][:3]
            elif st == "clue":
                layout_mode = "clue"
                accent_rgb = eff_palette["primary"][:3]
            else:
                layout_mode = "card"
                is_g = (sc.get("accent") == "gold") or (str(sc.get("rank_badge") or "").strip() in ("#1", "1", "CEVAP", "ANSWER"))
                accent_rgb = (eff_palette["primary"] if is_g else eff_palette["secondary"])[:3]

            m_info: dict = {}
            bg_clip = fetch_scene_video(
                clips_dir=clips_dir,
                photos_dir=photos_dir,
                duration=scene_dur,
                query=query,
                pixabay_key=pxb_key,
                pexels_key=pxl_key,
                local_clip=sc.get("local_clip") or fallback_clip,
                local_image=sc.get("local_image"),
                custom_url=sc.get("custom_url"),
                used_ids=used_media_ids,
                scene_index=idx,
                prefer_entity_photo=prefer_ent,
                entity_query=ent_q,
                context_hint=ctx_hint,
                topic_context=topic_context_str,
                lang=eff_lang,
                layout_mode=layout_mode,
                accent_rgb=accent_rgb,
                media_info_out=m_info,
            )

            label_for_ui = (
                sc.get("subject") or sc.get("player") or sc.get("headline")
                or sc.get("round_title") or f"Sahne {idx + 1}"
            )
            scenes_meta.append({
                "index": idx,
                "label": str(label_for_ui)[:48],
                "rank_badge": str(sc.get("rank_badge") or "").strip(),
                "query": ent_q if prefer_ent else query,
                "context_hint": ctx_hint,
                "source": m_info.get("source", ""),
                "media_type": m_info.get("media_type", ""),
                "preview_file": m_info.get("preview_file", ""),
            })

            ov_top = work_dir / f"ov_top_{idx:02d}.png"
            ov_card = work_dir / f"ov_crd_{idx:02d}.png"
            flag_q = sc.get("country") or sc.get("logo_query")
            flag_path = fetch_flag_or_badge(flag_q, flags_dir) if flag_q else None

            if mode == "story":
                render_minimal_story_overlay(
                    out_png=None,
                    tag=sc.get("category_tag") or eff_series_tag,
                    headline=sc.get("headline") or job.get("title", ""),
                    badge=sc.get("badge", ""),
                    lang=eff_lang,
                    accent=ACCENT_MINT if sc.get("climax") else ACCENT_GOLD,
                    scene_index=idx,
                    total_scenes=len(scenes),
                    theme=eff_theme,
                    palette=eff_palette,
                    out_top=ov_top,
                    out_card=ov_card,
                )
            elif mode == "versus":
                l_inf, r_inf = job.get("left", {}), job.get("right", {})
                render_minimal_versus_overlay(
                    out_png=None,
                    series_tag=eff_series_tag,
                    round_title=sc.get("round_title") or job.get("title", ""),
                    l_name=l_inf.get("name", "A"),
                    r_name=r_inf.get("name", "B"),
                    l_val=sc.get("left_value", ""),
                    r_val=sc.get("right_value", ""),
                    metric=sc.get("metric_label", ""),
                    winner=sc.get("winner", "none"),
                    score=sc.get("score_text", ""),
                    lang=eff_lang,
                    scene_index=idx,
                    total_scenes=len(scenes),
                    theme=eff_theme,
                    palette=eff_palette,
                    out_top=ov_top,
                    out_card=ov_card,
                )
            elif st == "clue":
                clues = job.get("clues", [])
                c_idx = max(1, min(int(sc.get("revealed_clues", idx + 1) or (idx + 1)), max(len(clues), 1)))
                c_obj = clues[c_idx - 1] if clues else {"label": "CLUE", "value": ""}
                render_minimal_quiz_overlay(
                    out_png=None,
                    series_tag=eff_series_tag,
                    clue_index=c_idx,
                    total_clues=max(len(clues), 4),
                    clue_label=c_obj.get("label", f"CLUE {c_idx}"),
                    clue_value=c_obj.get("value", ""),
                    lang=eff_lang,
                    countdown=sc.get("countdown", ""),
                    flag_path=flag_path if sc.get("show_logo") or sc.get("country") else None,
                    scene_index=idx,
                    total_scenes=len(scenes),
                    theme=eff_theme,
                    palette=eff_palette,
                    out_top=ov_top,
                    out_card=ov_card,
                )
            else:
                subj = sc.get("subject") or sc.get("player") or ""
                render_minimal_card_overlay(
                    out_png=None,
                    series_tag=eff_series_tag,
                    rank_badge=sc.get("rank_badge", ""),
                    subject=subj,
                    subtitle=sc.get("subtitle", ""),
                    stat_label=sc.get("stat_label", ""),
                    stat_value=sc.get("stat_value", ""),
                    flag_path=flag_path,
                    lang=eff_lang,
                    accent=ACCENT_GOLD if sc.get("accent") == "gold" else ACCENT_MINT,
                    scene_index=idx,
                    total_scenes=len(scenes),
                    theme=eff_theme,
                    palette=eff_palette,
                    out_top=ov_top,
                    out_card=ov_card,
                )

            scene_out = work_dir / f"scene_{idx:02d}.mp4"
            enter_delay = 0.02 if idx == 0 else max(0.08, tr_dur * 0.42)
            _compose_scene(bg_clip, ov_top, ov_card, scene_out, scene_dur, enter_delay=enter_delay)
            scene_mp4s.append(scene_out)
            gc.collect()

        report(3, 74, "Dinamik sahne geçişleri (xfade) uygulanıyor...")
        merged, scene_starts, used_trs = _merge_videos_with_xfade(
            scene_mp4s, work_dir,
            transition_style=transition_style,
            transition_dur=tr_dur,
            seed_text=f"{out_id}|{eff_series_tag}",
        )
        total_dur = max(1.0, get_media_duration(merged))

        narr_events: list[tuple[Path, float]] = []
        sfx_events: list[tuple[Path, float, float]] = []
        all_words: list[dict] = []
        for idx, (n_mp3, v_lead, words, sfx_vol) in enumerate(narr_items):
            s_start = scene_starts[idx]
            if n_mp3 is not None:
                v_start = s_start + v_lead
                narr_events.append((n_mp3, v_start))
                for w in words:
                    all_words.append({
                        "word": w["word"],
                        "start": round(v_start + w["start"], 3),
                        "end": round(v_start + w["end"], 3),
                    })
            sk = sfx_keys[idx]
            sp = audio_assets.get(sk)
            if sp is not None:
                sfx_t = 0.0 if idx == 0 else max(0.0, s_start - 0.04)
                sfx_events.append((sp, sfx_t, sfx_vol))

        report(3, 85, "Ses miksajı ve senkronize altyazılar hazırlanıyor...")
        out_mp3 = output_dir / f"{out_id}.mp3"
        mixed_m4a = work_dir / "mixed.m4a"
        _build_synced_audio_tracks(
            total_dur=total_dur,
            narr_events=narr_events,
            sfx_events=sfx_events,
            music_path=audio_assets["music"],
            music_vol=music_vol,
            out_voice_mp3=out_mp3,
            out_mixed_m4a=mixed_m4a,
        )

        ass_path = work_dir / "captions.ass"
        out_srt = output_dir / f"{out_id}.srt"
        build_ass_and_srt(all_words, ass_path, out_srt, highlight_hex=eff_highlight_hex, lang=eff_lang, margin_v=210)

        report(4, 93, "Final HD MP4 (720×1280) dışa aktarılıyor...")
        final_mp4 = output_dir / f"{out_id}.mp4"
        ass_esc = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")
        _run_cmd([
            "ffmpeg", "-y", "-i", str(merged), "-i", str(mixed_m4a),
            "-vf", f"ass='{ass_esc}'",
            "-map", "0:v:0", "-map", "1:a:0", "-t", f"{total_dur:.3f}",
            *X264_LOW_RAM, "-movflags", "+faststart", "-c:a", "copy",
            str(final_mp4),
        ], err_prefix="Final render hatası", timeout=150)

        prune_old_files(output_dir, max_files=24)
        prune_old_files(clips_dir, max_files=18)
        gc.collect()
        report(4, 100, "Video ve prodüksiyon kiti hazır!")

        saved_job = dict(job)
        saved_job["series_tag"] = eff_series_tag
        return {
            "video_path": final_mp4,
            "audio_path": out_mp3 if out_mp3.exists() else None,
            "srt_path": out_srt if out_srt.exists() else None,
            "prompts": _extract_scene_prompts(saved_job),
            "scenes_meta": scenes_meta,
            "script": saved_job,
            "theme_used": eff_theme,
            "palette_used": palette_name,
            "series_tag_used": eff_series_tag,
            "transitions_used": used_trs,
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
            "id": "top5_expensive_cars", "mode": "ranking", "lang": "en", "series_tag": "GARAGE VAULT", "title": "MOST EXPENSIVE CARS", "music_vibe": "energetic", "music_volume": 0.16,
            "scenes": [
                {"type": "card", "rank_badge": "#5", "subject": "Rolls-Royce Boat Tail", "subtitle": "ROLLS-ROYCE • UK", "country": "uk", "visual_type": "entity", "entity_query": "Rolls-Royce Boat Tail", "stat_label": "PRICE", "stat_value": "$28M", "narration": "The five most expensive cars ever sold. Number five: the Rolls-Royce Boat Tail at twenty-eight million dollars.", "stock_query": "luxury car driving city", "ai_prompt": "Ultra luxury bespoke convertible parked by Mediterranean yacht harbor at golden hour, 9:16", "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#4", "subject": "Rolls-Royce Droptail", "subtitle": "LA ROSE NOIRE", "country": "uk", "visual_type": "entity", "entity_query": "Rolls-Royce Droptail", "stat_label": "PRICE", "stat_value": "$30M", "narration": "Number four: the Rolls-Royce Droptail, hand-built for thirty million dollars.", "stock_query": "luxury black sports car", "ai_prompt": "Dark crimson bespoke luxury roadster under moody studio spotlights, cinematic slow pan, 9:16", "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#3", "subject": "Ferrari 335 S Spider", "subtitle": "FERRARI • 1957", "country": "italy", "visual_type": "entity", "entity_query": "Ferrari 335 S", "stat_label": "AUCTION", "stat_value": "$35.7M", "narration": "Number three: the nineteen fifty-seven Ferrari three-thirty-five S, sold for thirty-five point seven million.", "stock_query": "red classic sports car", "ai_prompt": "Vintage red 1950s Italian race car speeding along scenic coastal mountain road, film grain, 9:16", "sfx": "whoosh"},
                {"type": "card", "rank_badge": "#2", "subject": "Ferrari 250 GTO", "subtitle": "FERRARI • 1962", "country": "italy", "visual_type": "entity", "entity_query": "Ferrari 250 GTO", "stat_label": "AUCTION", "stat_value": "$51.7M", "narration": "Number two: the legendary Ferrari two-fifty GTO, fetching fifty-one point seven million dollars.", "stock_query": "red ferrari supercar road", "ai_prompt": "Classic red Ferrari coupe roaring through Italian cypress hills at sunset, cinematic tracking shot, 9:16", "sfx": "impact"},
                {"type": "card", "rank_badge": "#1", "subject": "Mercedes 300 SLR", "subtitle": "UHLENHAUT COUPE • 1955", "country": "germany", "visual_type": "entity", "entity_query": "Mercedes-Benz 300 SLR Uhlenhaut", "stat_label": "RECORD", "stat_value": "$143M", "narration": "And number one: the nineteen fifty-five Mercedes three-hundred SLR—sold secretly for one hundred forty-three million dollars! Would you ever drive it?", "stock_query": "silver vintage sports car", "ai_prompt": "Iconic silver gullwing 1955 Mercedes coupe gleaming inside dramatic dark museum spotlight, 9:16", "sfx": "reveal", "accent": "gold"},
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
