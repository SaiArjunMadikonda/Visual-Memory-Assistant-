import logging
import shutil
import time
from functools import lru_cache

import av
import cv2
import numpy as np

from detector import Detector
from memory import connect, record_sample
from weights import MODEL


@lru_cache(maxsize=1)
def detector():
    if not MODEL.is_file():
        raise ValueError("The detector is missing. Run the launcher to download it.")
    return Detector(MODEL)


def analyze(video_id, path, fmt, keep_source=False):
    started = time.perf_counter()
    try:
        with connect() as db, av.open(str(path), format=fmt, options={"protocol_whitelist": "file"}) as source:
            with db:
                if not db.execute("UPDATE videos SET status='Analyzing' WHERE id=?", (video_id,)).rowcount:
                    return
            if not source.streams.video:
                raise ValueError("This file contains no readable video stream.")
            stream = source.streams.video[0]
            if stream.duration is not None:
                duration = round(1000 * stream.duration * stream.time_base)
            else:
                duration = (source.duration or 0) // 1000
            if duration > 600_000:
                raise ValueError("Choose a clip up to 10 minutes long.")
            with db:
                db.execute("UPDATE videos SET duration_ms=? WHERE id=?", (duration, video_id))
                db.execute("""INSERT INTO source_details(video,codec,width,height,file_bytes)
                              SELECT id,?,?,?,? FROM videos WHERE id=?""",
                           (stream.codec_context.name, stream.width, stream.height, path.stat().st_size, video_id))
            model = detector()
            first_time = None
            next_second = 0
            previous_time = -1
            for frame in source.decode(stream):
                if frame.pts is None:
                    raise ValueError("A frame is missing its playback timestamp.")
                absolute = frame.pts * frame.time_base
                if first_time is None:
                    first_time = absolute
                relative = absolute - first_time
                if relative < previous_time:
                    raise ValueError("Video timestamps are out of sequence.")
                previous_time = relative
                if relative >= 600:
                    raise ValueError("Choose a clip up to 10 minutes long.")
                if relative < next_second:
                    continue
                next_second = int(relative) + 1
                image = frame.to_ndarray(format="bgr24")
                rotation = getattr(frame, "rotation", 0) or 0
                if rotation % 90 == 0 and rotation % 360:
                    image = np.ascontiguousarray(np.rot90(image, int(rotation // 90)))
                objects = model.predict(image)
                height, width = image.shape[:2]
                ratio = min(1, 960 / max(height, width))
                if ratio < 1:
                    image = cv2.resize(image, (max(1, round(width * ratio)), max(1, round(height * ratio))),
                                       interpolation=cv2.INTER_AREA)
                ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 84])
                if not ok:
                    raise ValueError("Could not save an evidence frame.")
                if not record_sample(db, video_id, round(relative * 1000), jpeg.tobytes(), objects):
                    return
            if first_time is None:
                raise ValueError("The video contains no decodable frames.")
            if frame.duration:
                duration = round((previous_time + frame.duration * frame.time_base) * 1000)
            elif stream.duration is None:
                frame_period = 1000 / float(stream.average_rate) if stream.average_rate else 1
                duration = round(previous_time * 1000 + frame_period)
            duration = max(duration, round(previous_time * 1000) + 1)
            with db:
                updated = db.execute("UPDATE videos SET status='Ready',duration_ms=?,elapsed_ms=? WHERE id=?",
                           (duration, round((time.perf_counter()-started)*1000), video_id))
                if updated.rowcount and keep_source:
                    row = db.execute("""INSERT INTO replay_sources(video,format,first_pts,content)
                                      VALUES(?,?,?,zeroblob(?))""",
                                     (video_id, fmt, int(first_time / stream.time_base), path.stat().st_size))
                    with db.blobopen("replay_sources", "content", row.lastrowid) as blob, path.open("rb") as src:
                        shutil.copyfileobj(src, blob, length=1024 * 1024)
    except Exception as exc:
        logging.exception("Could not analyze %s", video_id)
        message = str(exc) if type(exc) is ValueError else "Could not analyze the file. Check its video format and the local server log."
        with connect() as db:
            db.execute("DELETE FROM frames WHERE video=?", (video_id,))
            db.execute("UPDATE videos SET status='Failed',sampled=0,detections=0,error=? WHERE id=?",
                       (message, video_id))
    finally:
        path.unlink(missing_ok=True)
