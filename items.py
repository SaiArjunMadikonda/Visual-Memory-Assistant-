"""Human-confirmed item sightings and their recording-time chronology."""
import json
import re
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from memory import connect

router = APIRouter(prefix="/api")
Millis = Annotated[int, Field(ge=-62135596800000, le=253402300799999)]
Place = Annotated[str, Field(max_length=120)]
Coordinate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class RecordingContext(BaseModel):
    place: Place | None
    captured_at_ms: Millis | None


class Sighting(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    detection_id: str | None = None
    box: tuple[Coordinate, Coordinate, Coordinate, Coordinate] | None = None


@router.put("/videos/{video_id}/context", status_code=204)
def save_context(video_id: str, context: RecordingContext):
    with connect() as db:
        updated = db.execute("UPDATE videos SET place=?,captured_at_ms=? WHERE id=?",
                             ((context.place or "").strip() or None, context.captured_at_ms, video_id))
        if not updated.rowcount:
            raise HTTPException(404, "This recording is no longer in the library.")
    return Response(status_code=204)


@router.put("/videos/{video_id}/frames/{time_ms}/items")
def confirm_sighting(video_id: str, time_ms: int, sighting: Sighting):
    name = " ".join(sighting.name.split())
    if not name:
        raise HTTPException(422, "Enter a name for this item.")
    if (sighting.detection_id is None) == (sighting.box is None):
        raise HTTPException(422, "Choose one detection or draw one box.")
    with connect() as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("""SELECT 1 FROM frames f JOIN videos v ON v.id=f.video
                          WHERE f.video=? AND f.time_ms=? AND v.status='Ready'""", (video_id,time_ms)).fetchone():
            raise HTTPException(404, "This evidence frame is unavailable.")
        if sighting.detection_id is not None:
            row = db.execute("""SELECT box FROM observations WHERE video=? AND time_ms=?
                             AND detection_key=? AND effective_label IS NOT NULL""",
                             (video_id,time_ms,sighting.detection_id)).fetchone()
            if row is None:
                raise HTTPException(404, "That detection is no longer available in this frame.")
            box = row["box"]
        else:
            x1, y1, x2, y2 = sighting.box
            if x2 <= x1 or y2 <= y1:
                raise HTTPException(422, "Draw a box with a positive width and height.")
            box = json.dumps(sighting.box)
        key = name.casefold()
        db.execute("INSERT INTO personal_items VALUES(?,?,?) ON CONFLICT(name_key) DO NOTHING",
                   (uuid4().hex,name,key))
        item = db.execute("SELECT id,name FROM personal_items WHERE name_key=?", (key,)).fetchone()
        db.execute("""INSERT INTO item_sightings(item,video,time_ms,box,detection_key) VALUES(?,?,?,?,?)
                   ON CONFLICT(item,video,time_ms) DO UPDATE SET box=excluded.box,detection_key=excluded.detection_key""",
                   (item["id"],video_id,time_ms,box,sighting.detection_id))
        return dict(item)


@router.delete("/videos/{video_id}/frames/{time_ms}/items/{item_id}", status_code=204)
def remove_sighting(video_id: str, time_ms: int, item_id: str):
    with connect() as db:
        db.execute("DELETE FROM item_sightings WHERE item=? AND video=? AND time_ms=?", (item_id,video_id,time_ms))
    return Response(status_code=204)


@router.get("/items")
def list_items():
    with connect() as db:
        return [dict(row) for row in db.execute("""SELECT i.id,i.name,COUNT(*) AS sightings
                FROM personal_items i JOIN item_sightings s ON s.item=i.id GROUP BY i.id ORDER BY i.name_key""")]


def sightings(db, item_id, video_id=None, start_ms=0, end_ms=None):
    rows = db.execute("""SELECT s.video AS video_id,v.name AS recording,v.place,s.time_ms,s.box,
                      v.captured_at_ms+s.time_ms AS seen_at_ms
                      FROM item_sightings s JOIN videos v ON v.id=s.video
                      WHERE s.item=? AND (? IS NULL OR s.video=?) AND s.time_ms>=?
                      AND (? IS NULL OR s.time_ms<=?)
                      ORDER BY seen_at_ms DESC, v.name, s.video, s.time_ms DESC""",
                      (item_id,video_id,video_id,start_ms,end_ms,end_ms))
    return [{**row, "box": json.loads(row["box"])} for row in rows]


@router.get("/items/{item_id}")
def item_history(item_id: str):
    with connect() as db:
        db.execute("BEGIN")
        item = db.execute("SELECT id,name FROM personal_items WHERE id=?", (item_id,)).fetchone()
        if item is None:
            raise HTTPException(404, "This item has no saved sightings.")
        return {**item, "sightings": sightings(db,item_id)}


def item_answer(db, question, video_id, start_ms, end_ms, min_confidence):
    phrase = " ".join(question.strip().rstrip("?.!").casefold().split())
    match = re.fullmatch(r"(?:where|when) did i last see (.+)|(?:where|when) was (.+) last seen", phrase)
    if not match:
        return None
    name = (match[1] or match[2]).strip('"“”')
    core = name.removeprefix("my ")
    item = None
    for key in dict.fromkeys([name, core, "my " + core]):
        item = db.execute("SELECT id,name FROM personal_items WHERE name_key=?", (key,)).fetchone()
        if item:
            break
    if item is None and core and (name.startswith("my ") or phrase.startswith("where did i ")):
        candidates = [row for row in db.execute("SELECT id,name,name_key FROM personal_items ORDER BY name_key")
                      if " " + core + " " in " " + row["name_key"] + " "]
        if len(candidates) > 1:
            raise HTTPException(422, "Several items match. Ask using the full saved name, such as “" +
                                candidates[0]["name"] + "” or “" + candidates[1]["name"] + "”.")
        if candidates:
            item = {"id": candidates[0]["id"], "name": candidates[0]["name"]}
    if item is None:
        if phrase.startswith("when was "):
            return None  # Existing category questions also use this wording.
        raise HTTPException(422, "No confirmed item with that name. Choose a name from My Items.")
    if min_confidence:
        raise HTTPException(422, "Choose Any saved score for a question about a personally confirmed item.")
    history = sightings(db, item["id"], video_id, start_ms, end_ms)
    latest = history[0]["seen_at_ms"] if history else None
    return {"kind": "item", "item": dict(item), "total": len(history),
            "undated": sum(row["seen_at_ms"] is None for row in history),
            "matches": [row for row in history if latest is not None and row["seen_at_ms"] == latest]}
