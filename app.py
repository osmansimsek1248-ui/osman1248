import os
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from engine import (
    PRESETS,
    diagnose_ai_connections,
    diagnose_pixabay,
    generate_ai_script,
    render_kit_only,
    render_video,
    search_media_candidates,
    slugify,
)

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
UPLOADS_DIR = DATA_DIR / "uploads"
OUTPUT_DIR = DATA_DIR / "output"
UPLOADS_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_UPLOAD_EXTS = {".mp3", ".wav", ".m4a", ".mp4", ".mov", ".webm", ".jpg", ".jpeg", ".png", ".webp"}
MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB safe cap for Render Free 512 MB RAM
MAX_JOBS_KEPT = 30

app = FastAPI(title="Viral Shorts Studio v5.7")

JOBS: dict[str, dict[str, Any]] = {}
JOB_SCRIPTS: dict[str, dict[str, Any]] = {}
JOBS_LOCK = threading.Lock()


class AutoRequest(BaseModel):
    topic: str
    mode: str = "auto"
    language: str = "en"
    output_type: str = "video"
    gemini_key: str = ""
    openrouter_key: str = ""
    groq_key: str = ""
    pixabay_key: str = ""
    pexels_key: str = ""
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "auto"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""
    visual_mode: str = "auto"
    visual_theme: str = "auto"
    transition_style: str = "dynamic"
    series_tag_override: str = ""
    narration_tone: str = "auto"


class PresetRequest(BaseModel):
    preset_id: str
    output_type: str = "video"
    pixabay_key: str = ""
    pexels_key: str = ""
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "auto"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""
    visual_mode: str = "auto"
    visual_theme: str = "auto"
    transition_style: str = "dynamic"
    series_tag_override: str = ""
    narration_tone: str = "auto"


class ManualScene(BaseModel):
    text: str = ""
    visual: str = ""
    badge: str = ""
    country: str = ""
    media_id: str = ""
    media_url: str = ""


class ManualRequest(BaseModel):
    title: str
    category: str = "TRUE STORY"
    language: str = "en"
    output_type: str = "video"
    scenes: list[ManualScene]
    pixabay_key: str = ""
    pexels_key: str = ""
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "auto"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""
    visual_mode: str = "auto"
    visual_theme: str = "auto"
    transition_style: str = "dynamic"
    series_tag_override: str = ""
    narration_tone: str = "auto"


class TestKeysRequest(BaseModel):
    gemini_key: str = ""
    openrouter_key: str = ""
    groq_key: str = ""
    pixabay_key: str = ""


class SearchMediaRequest(BaseModel):
    query: str
    context_hint: str = ""
    pixabay_key: str = ""
    language: str = "en"


class SceneOverride(BaseModel):
    index: int
    custom_url: str = ""
    upload_id: str = ""
    query: str = ""


class RerenderRequest(BaseModel):
    job_id: str
    overrides: list[SceneOverride]
    pixabay_key: str = ""
    pexels_key: str = ""
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "auto"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""
    visual_mode: str = "auto"
    visual_theme: str = "auto"
    transition_style: str = "dynamic"
    series_tag_override: str = ""
    narration_tone: str = "auto"


def _pick_voice(voice_choice: str, lang: str) -> str:
    if voice_choice and voice_choice != "auto":
        return voice_choice
    return "auto"


def _mask_hint(val: str) -> str:
    v = (val or "").strip()
    if not v:
        return ""
    prefix = v[:3]
    suffix = v[-4:] if len(v) >= 8 else ""
    return f"{prefix}...{suffix}"


def _resolve_upload(file_id: str) -> str | None:
    if not file_id:
        return None
    safe = Path(file_id).name
    p = UPLOADS_DIR / safe
    return str(p) if p.is_file() else None


def _update_job(job_id: str, **fields):
    with JOBS_LOCK:
        if job_id in JOBS:
            JOBS[job_id].update(fields)


def _estimate_eta_sec(job: dict, now_ts: float) -> int:
    started = float(job.get("started_at") or now_ts)
    elapsed = max(0.0, now_ts - started)
    pct = max(0, min(99, int(job.get("progress") or 5)))
    out_type = job.get("output_type") or "video"
    base_total = 32.0 if out_type == "kit" else 115.0
    if pct >= 93:
        return max(3, int(round(12 - min(9, elapsed * 0.05))))
    if pct <= 14 or elapsed < 6.0:
        return max(5, int(round(base_total - elapsed)))
    est_total_obs = elapsed / max(pct / 100.0, 0.12)
    blended_total = est_total_obs * 0.65 + base_total * 0.35
    return max(3, int(round(blended_total - elapsed)))


def _start_background(job_id: str, worker_fn, output_type: str = "video"):
    with JOBS_LOCK:
        if len(JOBS) >= MAX_JOBS_KEPT:
            oldest = next(iter(JOBS))
            if JOBS[oldest].get("status") != "running":
                JOBS.pop(oldest, None)
                JOB_SCRIPTS.pop(oldest, None)
        JOBS[job_id] = {
            "status": "running",
            "output_type": output_type,
            "started_at": time.time(),
            "finished_at": None,
            "elapsed_sec": 0,
            "eta_sec": 32 if output_type == "kit" else 115,
            "step": 1,
            "progress": 5,
            "message": "Başlatılıyor...",
            "video_url": None,
            "download_url": None,
            "audio_url": None,
            "srt_url": None,
            "prompts": [],
            "scenes_meta": [],
            "can_edit_scenes": False,
            "error": None,
        }

    def runner():
        try:
            res = worker_fn(job_id)
            v_path = res.get("video_path")
            a_path = res.get("audio_path")
            s_path = res.get("srt_path")
            _update_job(
                job_id,
                status="done",
                finished_at=time.time(),
                eta_sec=0,
                step=4,
                progress=100,
                message="Hazır!",
                video_url=f"/api/media/{v_path.name}" if v_path else None,
                download_url=f"/api/download/{v_path.name}" if v_path else None,
                audio_url=f"/api/download/{a_path.name}" if a_path else None,
                srt_url=f"/api/download/{s_path.name}" if s_path else None,
                prompts=res.get("prompts") or [],
                scenes_meta=res.get("scenes_meta") or [],
                can_edit_scenes=bool(res.get("script")),
                theme_used=res.get("theme_used", ""),
                palette_used=res.get("palette_used", ""),
                series_tag_used=res.get("series_tag_used", ""),
                transitions_used=res.get("transitions_used") or [],
            )
            if res.get("script"):
                with JOBS_LOCK:
                    JOB_SCRIPTS[job_id] = {
                        "script": res["script"],
                        "lang": res["script"].get("lang", "en"),
                    }
        except Exception as exc:
            _update_job(
                job_id,
                status="error",
                finished_at=time.time(),
                eta_sec=0,
                message="Bir hata oluştu",
                error=str(exc),
            )

    threading.Thread(target=runner, daemon=True).start()


def _media_type_for(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    if ext == ".mp4":
        return "video/mp4"
    if ext == ".mp3":
        return "audio/mpeg"
    if ext == ".srt":
        return "text/plain; charset=utf-8"
    return "application/octet-stream"


@app.get("/", response_class=HTMLResponse)
def serve_ui():
    return (BASE_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health():
    g_key = os.getenv("GEMINI_API_KEY", "").strip()
    or_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    gr_key = os.getenv("GROQ_API_KEY", "").strip()
    pxb_key = os.getenv("PIXABAY_API_KEY", "").strip()
    return {
        "ok": True,
        "version": "5.7",
        "has_server_gemini_key": bool(g_key),
        "has_server_openrouter_key": bool(or_key),
        "has_server_groq_key": bool(gr_key),
        "has_server_ai_key": bool(g_key or or_key or gr_key),
        "has_server_pixabay_key": bool(pxb_key),
        "server_gemini_hint": _mask_hint(g_key),
    }


@app.post("/api/test-keys")
def api_test_keys(req: TestKeysRequest):
    ai_checks = diagnose_ai_connections(
        gemini_key=req.gemini_key,
        openrouter_key=req.openrouter_key,
        groq_key=req.groq_key,
    )
    pxb_check = diagnose_pixabay(req.pixabay_key)
    return {
        "ai": ai_checks,
        "pixabay": pxb_check,
    }


@app.get("/api/presets")
def list_presets():
    return [v["meta"] for v in PRESETS.values()]


@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    orig_name = Path(file.filename or "file.bin").name
    ext = Path(orig_name).suffix.lower()
    if ext not in ALLOWED_UPLOAD_EXTS:
        raise HTTPException(status_code=400, detail=f"Desteklenmeyen dosya türü: {ext or 'yok'}")

    fid = f"{uuid.uuid4().hex[:10]}{ext}"
    dest = UPLOADS_DIR / fid
    total = 0
    try:
        with dest.open("wb") as out:
            while True:
                chunk = await file.read(256 * 1024)
                if not chunk:
                    break
                total += len(chunk)
                if total > MAX_UPLOAD_BYTES:
                    raise HTTPException(status_code=413, detail="Dosya 25 MB sınırını aşıyor.")
                out.write(chunk)
    except HTTPException:
        dest.unlink(missing_ok=True)
        raise
    except Exception as exc:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"Dosya kaydedilemedi: {exc}")

    return {"file_id": fid, "filename": orig_name}


@app.post("/api/generate/auto")
def api_generate_auto(req: AutoRequest):
    topic = req.topic.strip()
    if not topic:
        raise HTTPException(status_code=400, detail="Lütfen önce bir konu yaz.")
    lang = "tr" if req.language == "tr" else "en"
    out_type = "kit" if req.output_type == "kit" else "video"
    mode = req.mode if req.mode in ("auto", "story", "ranking", "quiz", "versus") else "auto"
    jid = f"vid_{uuid.uuid4().hex[:8]}"

    def worker(job_id: str) -> dict:
        def cb(step, pct, msg):
            _update_job(job_id, step=step, progress=pct, message=msg)

        cb(1, 8, "Yapay zeka senaryo ve sahne planını yazıyor...")
        script = generate_ai_script(
            topic,
            mode,
            lang,
            req.gemini_key,
            openrouter_key=req.openrouter_key,
            groq_key=req.groq_key,
            narration_tone=req.narration_tone,
        )
        out_id = f"{slugify(topic)[:26]}_{job_id[-6:]}"
        voice = _pick_voice(req.voice, lang)

        if out_type == "kit":
            return render_kit_only(
                script, DATA_DIR, out_id, voice=voice, lang=lang,
                elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
                narration_tone=req.narration_tone, music_vibe=req.music_vibe,
                progress_cb=cb,
            )

        return render_video(
            job=script, data_dir=DATA_DIR, out_id=out_id,
            voice=voice, lang=lang, music_vibe=req.music_vibe,
            highlight_color=req.highlight_color,
            pixabay_key=req.pixabay_key, pexels_key=req.pexels_key,
            elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            visual_mode=req.visual_mode if req.visual_mode in ("auto", "photo", "stock") else "auto",
            visual_theme=req.visual_theme,
            transition_style=req.transition_style,
            series_tag_override=req.series_tag_override,
            narration_tone=req.narration_tone,
            progress_cb=cb,
        )

    _start_background(jid, worker, output_type=out_type)
    return {"job_id": jid}


@app.post("/api/generate/preset")
def api_generate_preset(req: PresetRequest):
    if req.preset_id not in PRESETS:
        raise HTTPException(status_code=404, detail="Şablon bulunamadı.")
    preset = PRESETS[req.preset_id]
    out_type = "kit" if req.output_type == "kit" else "video"
    jid = f"pre_{uuid.uuid4().hex[:8]}"

    def worker(job_id: str) -> dict:
        def cb(step, pct, msg):
            _update_job(job_id, step=step, progress=pct, message=msg)

        lang = preset["meta"]["lang"]
        out_id = f"{req.preset_id}_{job_id[-6:]}"
        voice = _pick_voice(req.voice, lang)

        if out_type == "kit":
            return render_kit_only(
                preset["job"], DATA_DIR, out_id, voice=voice, lang=lang,
                elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
                narration_tone=req.narration_tone, music_vibe=req.music_vibe,
                progress_cb=cb,
            )

        return render_video(
            job=preset["job"], data_dir=DATA_DIR, out_id=out_id,
            voice=voice, lang=lang, music_vibe=preset["job"].get("music_vibe") or req.music_vibe,
            highlight_color=req.highlight_color,
            pixabay_key=req.pixabay_key, pexels_key=req.pexels_key,
            elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            visual_mode=req.visual_mode if req.visual_mode in ("auto", "photo", "stock") else "auto",
            visual_theme=req.visual_theme,
            transition_style=req.transition_style,
            series_tag_override=req.series_tag_override,
            narration_tone=req.narration_tone,
            progress_cb=cb,
        )

    _start_background(jid, worker, output_type=out_type)
    return {"job_id": jid}


@app.post("/api/generate/manual")
def api_generate_manual(req: ManualRequest):
    valid_scenes = [s for s in req.scenes[:10] if s.text.strip()]
    if not valid_scenes:
        raise HTTPException(status_code=400, detail="En az 1 sahne metni yazmalısın.")
    lang = "tr" if req.language == "tr" else "en"
    out_type = "kit" if req.output_type == "kit" else "video"
    title = req.title.strip() or "MY VIDEO"
    jid = f"man_{uuid.uuid4().hex[:8]}"

    scenes_payload = []
    for idx, sc in enumerate(valid_scenes):
        vis = (sc.visual.strip() or "cinematic nature")
        resolved_m = _resolve_upload(sc.media_id) if sc.media_id else None
        is_img = bool(resolved_m and Path(resolved_m).suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"})
        scenes_payload.append({
            "narration": sc.text.strip(),
            "stock_query": vis,
            "entity_query": vis,
            "custom_url": sc.media_url.strip(),
            "local_image": resolved_m if is_img else None,
            "local_clip": resolved_m if (resolved_m and not is_img) else None,
            "ai_prompt": f"Cinematic vertical 9:16 footage of {vis}, 4k sharp lighting",
            "badge": sc.badge.strip(),
            "country": sc.country.strip(),
            "headline": title,
            "sfx": "reveal" if idx == len(valid_scenes) - 1 else ("impact" if idx == 2 else "whoosh"),
        })

    script = {
        "id": slugify(title),
        "mode": "story",
        "lang": lang,
        "series_tag": req.category.strip() or "STORY",
        "title": title,
        "music_volume": 0.16,
        "scenes": scenes_payload,
    }

    def worker(job_id: str) -> dict:
        def cb(step, pct, msg):
            _update_job(job_id, step=step, progress=pct, message=msg)

        out_id = f"{slugify(title)[:24]}_{job_id[-6:]}"
        voice = _pick_voice(req.voice, lang)
        if out_type == "kit":
            return render_kit_only(
                script, DATA_DIR, out_id, voice=voice, lang=lang,
                elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
                narration_tone=req.narration_tone, music_vibe=req.music_vibe,
                progress_cb=cb,
            )

        return render_video(
            job=script, data_dir=DATA_DIR, out_id=out_id,
            voice=voice, lang=lang, music_vibe=req.music_vibe,
            highlight_color=req.highlight_color,
            pixabay_key=req.pixabay_key, pexels_key=req.pexels_key,
            elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            visual_mode=req.visual_mode if req.visual_mode in ("auto", "photo", "stock") else "auto",
            visual_theme=req.visual_theme,
            transition_style=req.transition_style,
            series_tag_override=req.series_tag_override,
            narration_tone=req.narration_tone,
            progress_cb=cb,
        )

    _start_background(jid, worker, output_type=out_type)
    return {"job_id": jid}


@app.get("/api/status/{job_id}")
def api_status(job_id: str):
    now_ts = time.time()
    with JOBS_LOCK:
        job = JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="İş bulunamadı.")
        snap = dict(job)
    started = float(snap.get("started_at") or now_ts)
    if snap.get("status") == "running":
        snap["elapsed_sec"] = max(0, int(round(now_ts - started)))
        snap["eta_sec"] = _estimate_eta_sec(snap, now_ts)
    else:
        fin = float(snap.get("finished_at") or now_ts)
        snap["elapsed_sec"] = max(0, int(round(fin - started)))
        snap["eta_sec"] = 0
    return snap


@app.get("/api/media/{filename}")
def api_media(filename: str):
    p = OUTPUT_DIR / Path(filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    return FileResponse(p, media_type=_media_type_for(p.name))


@app.get("/api/download/{filename}")
def api_download(filename: str):
    p = OUTPUT_DIR / Path(filename).name
    if not p.is_file():
        raise HTTPException(status_code=404, detail="Dosya bulunamadı.")
    return FileResponse(p, filename=p.name, media_type=_media_type_for(p.name))


@app.post("/api/search-media")
def api_search_media(req: SearchMediaRequest):
    q = req.query.strip()
    if not q:
        raise HTTPException(status_code=400, detail="Arama kelimesi boş.")
    items = search_media_candidates(
        query=q,
        context_hint=req.context_hint.strip(),
        pixabay_key=req.pixabay_key,
        lang="tr" if req.language == "tr" else "en",
        limit=12,
    )
    return {"items": items}


@app.post("/api/rerender")
def api_rerender(req: RerenderRequest):
    out_type = "video"
    import copy

    with JOBS_LOCK:
        saved = JOB_SCRIPTS.get(req.job_id)
    if not saved:
        raise HTTPException(status_code=404, detail="Önceki senaryo bellekte bulunamadı (sunucu yeniden başlamış olabilir). Yeniden üret.")

    script = copy.deepcopy(saved["script"])
    scenes = script.get("scenes") or []
    lang = "tr" if saved.get("lang") == "tr" else "en"

    for ov in req.overrides:
        if 0 <= ov.index < len(scenes):
            sc = scenes[ov.index]
            if ov.query.strip():
                sc["entity_query"] = ov.query.strip()
                sc["stock_query"] = ov.query.strip()
            if ov.upload_id.strip():
                rp = _resolve_upload(ov.upload_id.strip())
                if rp:
                    ext = Path(rp).suffix.lower()
                    if ext in {".jpg", ".jpeg", ".png", ".webp"}:
                        sc["local_image"] = rp
                        sc["local_clip"] = None
                        sc["custom_url"] = ""
                    else:
                        sc["local_clip"] = rp
                        sc["local_image"] = None
                        sc["custom_url"] = ""
            elif ov.custom_url.strip():
                sc["custom_url"] = ov.custom_url.strip()
                sc["local_image"] = None
                sc["local_clip"] = None

    jid = f"re_{uuid.uuid4().hex[:8]}"

    def worker(job_id: str) -> dict:
        def cb(step, pct, msg):
            _update_job(job_id, step=step, progress=pct, message=msg)

        out_id = f"{slugify(script.get('title') or 'video')[:24]}_{job_id[-6:]}"
        voice = _pick_voice(req.voice, lang)
        return render_video(
            job=script, data_dir=DATA_DIR, out_id=out_id,
            voice=voice, lang=lang, music_vibe=req.music_vibe,
            highlight_color=req.highlight_color,
            pixabay_key=req.pixabay_key, pexels_key=req.pexels_key,
            elevenlabs_key=req.elevenlabs_key, elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            visual_mode=req.visual_mode if req.visual_mode in ("auto", "photo", "stock") else "auto",
            visual_theme=req.visual_theme,
            transition_style=req.transition_style,
            series_tag_override=req.series_tag_override,
            narration_tone=req.narration_tone,
            progress_cb=cb,
        )

    _start_background(jid, worker, output_type=out_type)
    return {"job_id": jid}


@app.get("/api/asset-preview/{filename}")
def api_asset_preview(filename: str):
    safe = Path(filename).name
    for folder in (DATA_DIR / "assets" / "photos", UPLOADS_DIR):
        p = folder / safe
        if p.is_file():
            ext = p.suffix.lower()
            if ext in (".jpg", ".jpeg"):
                mt = "image/jpeg"
            elif ext == ".png":
                mt = "image/png"
            elif ext == ".webp":
                mt = "image/webp"
            else:
                continue
            return FileResponse(p, media_type=mt)
    raise HTTPException(status_code=404, detail="Önizleme bulunamadı.")
