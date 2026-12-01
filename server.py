from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal
from uuid import uuid4

import av
from fastapi import FastAPI, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, StrictBool

from analyze import analyze
from detector import LABELS
from evaluation import evaluate
from items import Millis, Place, item_answer, router as item_router
from memory import INCOMING, connect, initialize, saved_frames, search_frames, timeline
from questions import parse_question, recording_scope
from replay import make_clip
from tracking import object_tracks

ROOT = Path(__file__).resolve().parent
FORMATS = {".mp4": "mov", ".mov": "mov", ".m4v": "mov", ".webm": "matroska",
           ".mkv": "matroska", ".avi": "avi"}
MAX_BYTES = 200 * 1024 * 1024


@asynccontextmanager
async def lifespan(app):
    initialize()
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="vision") as pool:
        app.state.pool = pool
        yield


app = FastAPI(title="Visual Memory Assistant", lifespan=lifespan)
app.include_router(item_router)


@app.middleware("http")
async def local_writes(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method in {"POST", "PUT", "DELETE"} and origin and origin != str(request.base_url).rstrip("/"):
        return Response("Open Visual Memory on localhost to change its library.", status_code=403)
    return await call_next(request)


def get_video(db, video_id, ready=False):
    row = db.execute("SELECT * FROM videos WHERE id=?", (video_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "This video is no longer in the library.")
    if ready and row["status"] != "Ready":
        raise HTTPException(409, "Search becomes available when analysis finishes.")
    return dict(row)


@app.get("/api/info")
def info():
    return {"app": "Visual Memory Assistant", "labels": sorted(LABELS), "sample_hz": 1}


@app.get("/api/videos")
def library():
    with connect() as db:
        return [dict(r) for r in db.execute("""SELECT v.*, EXISTS(
                    SELECT 1 FROM replay_sources s WHERE s.video=v.id) AS replay_available
                    FROM videos v ORDER BY v.rowid DESC""")]


def supported_label(label):
    category = label.strip().lower()
    if category not in LABELS:
        raise HTTPException(422, "Unsupported object. Choose one of the detector's 80 categories.")
    return category


@app.get("/api/search")
def library_search(label: str | None = None, also_label: str | None = None,
                   question: str | None = Query(None, min_length=1, max_length=400),
                   operation: Literal["first", "last", "all", "moments"] = "all",
                   video_id: str | None = None, min_confidence: float = Query(0, ge=0, le=1),
                   start_ms: int = Query(0, ge=0), end_ms: int | None = Query(None, ge=0),
                   limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0)):
    if end_ms is not None and end_ms < start_ms:
        raise HTTPException(422, "End time must be at or after start time.")
    with connect() as db:
        if question is not None:
            if label or also_label:
                raise HTTPException(422, "Use either a question or object selectors.")
            db.execute("BEGIN")
            if video_id is not None:
                get_video(db, video_id, ready=True)
            answer = item_answer(db, question, video_id, start_ms, end_ms, min_confidence)
            if answer is not None:
                return answer
            try:
                labels, operation, scope = parse_question(question)
                video_id = recording_scope(db, scope, video_id)
            except ValueError as exc:
                raise HTTPException(422, str(exc)) from exc
        else:
            if not label:
                raise HTTPException(422, "Choose an object or enter a question.")
            labels = [supported_label(label)]
            if also_label:
                extra = supported_label(also_label)
                if extra not in labels:
                    labels.append(extra)
        if video_id is not None:
            get_video(db, video_id, ready=True)
        hits = search_frames(db, labels, operation, video_id=video_id, min_confidence=min_confidence,
                             start_ms=start_ms, end_ms=end_ms, limit=limit+1, offset=offset)
    return {"label": labels[0], "labels": labels, "operation": operation, "matches": hits[:limit],
            "next_offset": offset+limit if len(hits)>limit else None}


@app.get("/api/bookmarks")
def bookmarks():
    with connect() as db:
        return saved_frames(db)


def enqueue(app, video_id, path, name, fmt, keep_source, place, captured_at_ms):
    with connect() as db:
        db.execute("INSERT INTO videos(id,name,status,place,captured_at_ms) VALUES(?,?,'Queued',?,?)",
                   (video_id, name, (place or "").strip() or None, captured_at_ms))
    try:
        app.state.pool.submit(analyze, video_id, path, fmt, keep_source)
    except RuntimeError:
        with connect() as db:
            db.execute("DELETE FROM videos WHERE id=?", (video_id,))
        path.unlink(missing_ok=True)
        raise HTTPException(503, "The server is stopping. Try again after restarting it.")
    return {"id": video_id}


@app.post("/api/videos", status_code=202)
def upload(request: Request, file: UploadFile, keep_source: bool = False,
           place: Place | None = Form(None), captured_at_ms: Millis | None = Form(None)):
    name = (file.filename or "").replace("\\", "/").split("/")[-1]
    fmt = FORMATS.get(Path(name).suffix.lower())
    if not fmt:
        raise HTTPException(415, "Choose an MP4, MOV, M4V, WebM, MKV, or AVI video.")
    video_id = uuid4().hex
    path = INCOMING / (video_id + ".upload")
    size = 0
    try:
        with path.open("xb") as dst:
            while chunk := file.file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise HTTPException(413, "Choose a video smaller than 200 MiB.")
                dst.write(chunk)
        if not size:
            raise HTTPException(400, "This file is empty.")
        return enqueue(request.app, video_id, path, name, fmt, keep_source, place, captured_at_ms)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@app.post("/api/demo", status_code=202)
def demo(request: Request, keep_source: bool = False,
         place: Place | None = Form(None), captured_at_ms: Millis | None = Form(None)):
    import shutil
    video_id = uuid4().hex
    path = INCOMING / (video_id + ".upload")
    try:
        shutil.copyfile(ROOT / "sample" / "coffee-and-cat.mp4", path)
        return enqueue(request.app, video_id, path, "Coffee and cat.mp4", "mov", keep_source, place, captured_at_ms)
    except Exception:
        path.unlink(missing_ok=True)
        raise


@app.get("/api/videos/{video_id}")
def video_info(video_id: str):
    with connect() as db:
        video = get_video(db, video_id)
        source = db.execute("SELECT codec,width,height,file_bytes FROM source_details WHERE video=?",
                            (video_id,)).fetchone()
        retained = db.execute("SELECT 1 FROM replay_sources WHERE video=?", (video_id,)).fetchone()
        return {**video, "source": dict(source) if source else None, "replay_available": retained is not None}


@app.get("/api/videos/{video_id}/timeline")
def get_timeline(video_id: str):
    with connect() as db:
        get_video(db, video_id, ready=True)
        return timeline(db, video_id)


@app.get("/api/videos/{video_id}/tracks")
def get_tracks(video_id: str):
    with connect() as db:
        # A concurrent correction or deletion must not mix two versions of the evidence.
        db.execute("BEGIN")
        get_video(db, video_id, ready=True)
        frames = timeline(db, video_id)
    return object_tracks(frames)


@app.get("/api/videos/{video_id}/search")
def search(video_id: str, label: str, operation: Literal["first", "last", "all"] = "last"):
    label = supported_label(label)
    with connect() as db:
        video = get_video(db, video_id, ready=True)
        times = [r["time_ms"] for r in search_frames(db, [label], operation, video_id=video_id)]
    return {"video": video["name"], "label": label, "operation": operation, "times_ms": times}


@app.get("/api/videos/{video_id}/frames/{time_ms}")
def evidence(video_id: str, time_ms: int):
    with connect() as db:
        get_video(db, video_id, ready=True)
        row = db.execute("SELECT jpeg FROM frames WHERE video=? AND time_ms=?", (video_id, time_ms)).fetchone()
    if row is None:
        raise HTTPException(404, "This frame is unavailable.")
    return Response(row[0], media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/api/videos/{video_id}/frames/{time_ms}/replay")
def replay(video_id: str, time_ms: int):
    with connect() as db:
        db.execute("BEGIN")
        video = get_video(db, video_id, ready=True)
        if not db.execute("SELECT 1 FROM frames WHERE video=? AND time_ms=?", (video_id, time_ms)).fetchone():
            raise HTTPException(404, "This frame is unavailable.")
        source = db.execute("SELECT rowid,format,first_pts FROM replay_sources WHERE video=?", (video_id,)).fetchone()
        if source is None:
            raise HTTPException(409, "This recording was saved as frames only.")
        start = max(0, time_ms - 2000)
        end = min(max(time_ms + 1, video["duration_ms"]), time_ms + 2000)
        try:
            with db.blobopen("replay_sources", "content", source["rowid"], readonly=True) as blob:
                clip = make_clip(blob, source["format"], source["first_pts"], start, end)
        except (ValueError, av.error.FFmpegError) as exc:
            raise HTTPException(422, "Could not create a replay from this interval.") from exc
    return Response(clip, media_type="video/mp4", headers={"Cache-Control": "no-store"})


@app.get("/api/videos/{video_id}/evaluation")
def evaluation(video_id: str, label: str):
    with connect() as db:
        get_video(db, video_id, ready=True)
        return evaluate(db, video_id, supported_label(label))


class FrameLabel(BaseModel):
    present: StrictBool


@app.put("/api/videos/{video_id}/frames/{time_ms}/labels/{label}", status_code=204)
def label_frame(video_id: str, time_ms: int, label: str, reference: FrameLabel):
    label = supported_label(label)
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        get_video(db, video_id, ready=True)
        if not db.execute("SELECT 1 FROM frames WHERE video=? AND time_ms=?", (video_id, time_ms)).fetchone():
            raise HTTPException(404, "This frame is unavailable.")
        db.execute("""INSERT INTO frame_labels(video,time_ms,label,present) VALUES(?,?,?,?)
                   ON CONFLICT(video,label,time_ms) DO UPDATE SET present=excluded.present""",
                   (video_id, time_ms, label, reference.present))
    return Response(status_code=204)


@app.delete("/api/videos/{video_id}/frames/{time_ms}/labels/{label}", status_code=204)
def clear_frame_label(video_id: str, time_ms: int, label: str):
    with connect() as db:
        db.execute("DELETE FROM frame_labels WHERE video=? AND time_ms=? AND label=?",
                   (video_id, time_ms, supported_label(label)))
    return Response(status_code=204)


@app.put("/api/videos/{video_id}/frames/{time_ms}/bookmark", status_code=204)
def bookmark_frame(video_id: str, time_ms: int):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        get_video(db, video_id, ready=True)
        if not db.execute("SELECT 1 FROM frames WHERE video=? AND time_ms=?", (video_id,time_ms)).fetchone():
            raise HTTPException(404, "This frame is unavailable.")
        db.execute("INSERT INTO bookmarks(video,time_ms) VALUES(?,?) ON CONFLICT DO NOTHING", (video_id,time_ms))
    return Response(status_code=204)


@app.delete("/api/videos/{video_id}/frames/{time_ms}/bookmark", status_code=204)
def remove_bookmark(video_id: str, time_ms: int):
    with connect() as db:
        db.execute("DELETE FROM bookmarks WHERE video=? AND time_ms=?", (video_id,time_ms))
    return Response(status_code=204)


class DetectionReview(BaseModel):
    action: Literal["relabel", "dismiss", "restore"]
    label: str | None = None


@app.put("/api/videos/{video_id}/detections/{key}/review", status_code=204)
def review_detection(video_id: str, key: str, review: DetectionReview):
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        get_video(db, video_id, ready=True)
        source = db.execute("SELECT label FROM detections WHERE video=? AND detection_key=?", (video_id,key)).fetchone()
        if source is None:
            raise HTTPException(404, "This detection is no longer available.")
        label = supported_label(review.label or "") if review.action == "relabel" else None
        if review.action == "restore" or label == source["label"]:
            db.execute("DELETE FROM corrections WHERE detection_key=?", (key,))
        else:
            db.execute("""INSERT INTO corrections(detection_key,new_label) VALUES(?,?)
                       ON CONFLICT(detection_key) DO UPDATE SET new_label=excluded.new_label""", (key,label))
    return Response(status_code=204)


@app.delete("/api/videos/{video_id}", status_code=204)
def delete_video(video_id: str):
    with connect() as db:
        get_video(db, video_id)
        db.execute("DELETE FROM videos WHERE id=?", (video_id,))
    return Response(status_code=204)


@app.get("/")
def index():
    return FileResponse(ROOT / "web" / "index.html")


app.mount("/static", StaticFiles(directory=ROOT / "web"), name="static")
