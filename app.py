import os
import threading
import uuid
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from pydantic import BaseModel

from engine import PRESETS, generate_ai_script, render_video, slugify

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)
(DATA_DIR / "uploads").mkdir(parents=True, exist_ok=True)
(DATA_DIR / "output").mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Viral Shorts Studio")

# In-memory job tracker
JOBS: dict[str, dict[str, Any]] = {}


class AutoRequest(BaseModel):
    topic: str
    mode: str = "auto"
    language: str = "en"
    gemini_key: str = ""
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "gold"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""


class PresetRequest(BaseModel):
    preset_id: str
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "gold"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""


class ManualScene(BaseModel):
    text: str = ""
    visual: str = ""
    badge: str = ""


class ManualRequest(BaseModel):
    title: str
    category: str = "TRUE STORY"
    logo_query: str = ""
    language: str = "en"
    scenes: list[ManualScene]
    voice: str = "auto"
    music_vibe: str = "energetic"
    highlight_color: str = "gold"
    elevenlabs_key: str = ""
    elevenlabs_voice: str = ""
    custom_music_id: str = ""
    custom_clip_id: str = ""


def _pick_voice(voice_choice: str, lang: str) -> str:
    if voice_choice and voice_choice != "auto":
        return voice_choice
    return "tr-TR-AhmetNeural" if lang == "tr" else "en-US-AndrewNeural"


def _resolve_upload(file_id: str) -> str | None:
    if not file_id:
        return None
    safe = Path(file_id).name
    p = DATA_DIR / "uploads" / safe
    return str(p) if p.exists() else None


def _start_background(job_id: str, worker_fn):
    JOBS[job_id] = {
        "status": "running",
        "step": 1,
        "progress": 5,
        "message": "Başlatılıyor...",
        "video_url": None,
        "download_url": None,
        "error": None,
    }

    def runner():
        try:
            out_path = worker_fn(job_id)
            JOBS[job_id].update({
                "status": "done",
                "step": 4,
                "progress": 100,
                "message": "Videon hazır!",
                "video_url": f"/api/video/{out_path.name}",
                "download_url": f"/api/download/{out_path.name}",
            })
        except Exception as exc:
            JOBS[job_id].update({
                "status": "error",
                "message": "Bir hata oluştu",
                "error": str(exc),
            })

    threading.Thread(target=runner, daemon=True).start()


@app.get("/", response_class=HTMLResponse)
def serve_ui():
    return (BASE_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/health")
def health():
    return {"ok": True, "has_server_gemini_key": bool(os.getenv("GEMINI_API_KEY", "").strip())}


@app.get("/api/presets")
def list_presets():
    return [v["meta"] for v in PRESETS.values()]


@app.post("/api/upload")
async def upload_file(file: UploadFile = File(...)):
    ext = Path(file.filename or "file.bin").suffix.lower()[:8]
    fid = f"{uuid.uuid4().hex[:10]}{ext}"
    dest = DATA_DIR / "uploads" / fid
    dest.write_bytes(await file.read())
    return {"file_id": fid, "filename": file.filename}


@app.post("/api/generate/auto")
def api_generate_auto(req: AutoRequest):
    if not req.topic.strip():
        raise HTTPException(status_code=400, detail="Lütfen önce bir konu yaz.")
    jid = f"vid_{uuid.uuid4().hex[:8]}"

    def worker(job_id: str) -> Path:
        def cb(step, pct, msg):
            JOBS[job_id].update({"step": step, "progress": pct, "message": msg})

        cb(1, 8, "Yapay zeka senaryoyu ve sahne planını yazıyor...")
        script = generate_ai_script(req.topic.strip(), req.mode, req.language, req.gemini_key)
        return render_video(
            job=script,
            data_dir=DATA_DIR,
            out_id=f"{slugify(req.topic)[:28]}_{job_id[-6:]}",
            voice=_pick_voice(req.voice, req.language),
            music_vibe=req.music_vibe,
            highlight_color=req.highlight_color,
            elevenlabs_key=req.elevenlabs_key,
            elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            progress_cb=cb,
        )

    _start_background(jid, worker)
    return {"job_id": jid}


@app.post("/api/generate/preset")
def api_generate_preset(req: PresetRequest):
    if req.preset_id not in PRESETS:
        raise HTTPException(status_code=404, detail="Şablon bulunamadı.")
    preset = PRESETS[req.preset_id]
    jid = f"pre_{uuid.uuid4().hex[:8]}"

    def worker(job_id: str) -> Path:
        def cb(step, pct, msg):
            JOBS[job_id].update({"step": step, "progress": pct, "message": msg})

        return render_video(
            job=preset["job"],
            data_dir=DATA_DIR,
            out_id=f"{req.preset_id}_{job_id[-6:]}",
            voice=_pick_voice(req.voice, preset["meta"]["lang"]),
            music_vibe=preset["job"].get("music_vibe") or req.music_vibe,
            highlight_color=req.highlight_color,
            elevenlabs_key=req.elevenlabs_key,
            elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            progress_cb=cb,
        )

    _start_background(jid, worker)
    return {"job_id": jid}


@app.post("/api/generate/manual")
def api_generate_manual(req: ManualRequest):
    valid_scenes = [s for s in req.scenes if s.text.strip()]
    if not valid_scenes:
        raise HTTPException(status_code=400, detail="En az 1 sahne metni yazmalısın.")
    jid = f"man_{uuid.uuid4().hex[:8]}"

    scenes_payload = []
    for idx, sc in enumerate(valid_scenes):
        vis = (sc.visual or req.title or "cinematic").strip()
        is_url = vis.startswith("http://") or vis.startswith("https://")
        scenes_payload.append({
            "narration": sc.text.strip(),
            "youtube_url": vis if is_url else None,
            "youtube_search": None if is_url else vis,
            "photo_query": req.title if is_url else vis,
            "badge": sc.badge.strip(),
            "sfx": "reveal" if idx == len(valid_scenes) - 1 else ("impact" if idx == 2 else "whoosh"),
        })

    script = {
        "id": slugify(req.title),
        "mode": "story",
        "series_tag": req.category.strip() or "STORY",
        "title": req.title.strip() or "MY VIDEO",
        "logo_query": req.logo_query.strip(),
        "music_volume": 0.16,
        "scenes": scenes_payload,
    }

    def worker(job_id: str) -> Path:
        def cb(step, pct, msg):
            JOBS[job_id].update({"step": step, "progress": pct, "message": msg})

        return render_video(
            job=script,
            data_dir=DATA_DIR,
            out_id=f"{slugify(req.title)[:24]}_{job_id[-6:]}",
            voice=_pick_voice(req.voice, req.language),
            music_vibe=req.music_vibe,
            highlight_color=req.highlight_color,
            elevenlabs_key=req.elevenlabs_key,
            elevenlabs_voice=req.elevenlabs_voice,
            custom_music=_resolve_upload(req.custom_music_id),
            fallback_clip=_resolve_upload(req.custom_clip_id),
            progress_cb=cb,
        )

    _start_background(jid, worker)
    return {"job_id": jid}


@app.get("/api/status/{job_id}")
def api_status(job_id: str):
    if job_id not in JOBS:
        raise HTTPException(status_code=404, detail="İş bulunamadı.")
    return JOBS[job_id]


@app.get("/api/video/{filename}")
def api_video(filename: str):
    p = DATA_DIR / "output" / Path(filename).name
    if not p.exists():
        raise HTTPException(status_code=404, detail="Video bulunamadı.")
    return FileResponse(p, media_type="video/mp4")


@app.get("/api/download/{filename}")
def api_download(filename: str):
    p = DATA_DIR / "output" / Path(filename).name
    if not p.exists():
        raise HTTPException(status_code=404, detail="Video bulunamadı.")
    return FileResponse(p, media_type="video/mp4", filename=p.name)
