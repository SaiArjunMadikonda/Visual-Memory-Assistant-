"""Store sampled frames, original playback times, and object detections together."""
import json
import sqlite3
from contextlib import contextmanager

from weights import HOME

DB = HOME / "memory.sqlite3"
INCOMING = HOME / "incoming"


@contextmanager
def connect():
    db = sqlite3.connect(DB, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    try:
        with db:
            yield db
    finally:
        db.close()


def initialize():
    INCOMING.mkdir(parents=True, exist_ok=True)
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript("""
            CREATE TABLE IF NOT EXISTS videos (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, status TEXT NOT NULL,
                created TEXT DEFAULT CURRENT_TIMESTAMP, duration_ms INTEGER DEFAULT 0,
                sampled INTEGER DEFAULT 0, detections INTEGER DEFAULT 0,
                elapsed_ms INTEGER DEFAULT 0, error TEXT
            );
            CREATE TABLE IF NOT EXISTS frames (
                video TEXT REFERENCES videos(id) ON DELETE CASCADE,
                time_ms INTEGER, jpeg BLOB NOT NULL, PRIMARY KEY(video,time_ms)
            );
            CREATE TABLE IF NOT EXISTS detections (
                video TEXT NOT NULL, time_ms INTEGER NOT NULL, label TEXT NOT NULL,
                confidence REAL NOT NULL, box TEXT NOT NULL,
                FOREIGN KEY(video,time_ms) REFERENCES frames(video,time_ms) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS label_times ON detections(video,label,time_ms);
            CREATE INDEX IF NOT EXISTS library_labels ON detections(label,video,time_ms,confidence);
            CREATE TABLE IF NOT EXISTS bookmarks (
                video TEXT NOT NULL, time_ms INTEGER NOT NULL, saved TEXT DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(video,time_ms),
                FOREIGN KEY(video,time_ms) REFERENCES frames(video,time_ms) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS source_details (
                video TEXT PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                codec TEXT, width INTEGER, height INTEGER, file_bytes INTEGER
            );
            CREATE TABLE IF NOT EXISTS replay_sources (
                video TEXT PRIMARY KEY REFERENCES videos(id) ON DELETE CASCADE,
                format TEXT NOT NULL, first_pts INTEGER NOT NULL, content BLOB NOT NULL
            );
            CREATE TABLE IF NOT EXISTS frame_labels (
                video TEXT NOT NULL, time_ms INTEGER NOT NULL, label TEXT NOT NULL,
                present INTEGER NOT NULL CHECK(present IN (0,1)),
                PRIMARY KEY(video,label,time_ms),
                FOREIGN KEY(video,time_ms) REFERENCES frames(video,time_ms) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS personal_items (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE
            );
            CREATE TABLE IF NOT EXISTS item_sightings (
                item TEXT NOT NULL REFERENCES personal_items(id) ON DELETE CASCADE,
                video TEXT NOT NULL, time_ms INTEGER NOT NULL, box TEXT NOT NULL, detection_key TEXT,
                PRIMARY KEY(item,video,time_ms),
                FOREIGN KEY(video,time_ms) REFERENCES frames(video,time_ms) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS sightings_by_frame ON item_sightings(video,time_ms);
            CREATE TRIGGER IF NOT EXISTS remove_empty_item AFTER DELETE ON item_sightings
            BEGIN
                DELETE FROM personal_items WHERE id=OLD.item AND NOT EXISTS
                    (SELECT 1 FROM item_sightings WHERE item=OLD.item);
            END;
        """)
        # Add persistent review IDs in place. Old JPEGs and model predictions remain intact.
        db.execute("BEGIN IMMEDIATE")
        video_columns = {r["name"] for r in db.execute("PRAGMA table_info(videos)")}
        if "place" not in video_columns:
            db.execute("ALTER TABLE videos ADD COLUMN place TEXT")
        if "captured_at_ms" not in video_columns:
            db.execute("ALTER TABLE videos ADD COLUMN captured_at_ms INTEGER")
        if "detection_key" not in {r["name"] for r in db.execute("PRAGMA table_info(detections)")}:
            db.execute("ALTER TABLE detections ADD COLUMN detection_key TEXT")
        db.execute("UPDATE detections SET detection_key=lower(hex(randomblob(16))) WHERE detection_key IS NULL")
        db.execute("CREATE UNIQUE INDEX IF NOT EXISTS observation_keys ON detections(detection_key)")
        db.execute("""CREATE TABLE IF NOT EXISTS corrections (
                   detection_key TEXT PRIMARY KEY REFERENCES detections(detection_key) ON DELETE CASCADE,
                   new_label TEXT)""")
        db.execute("""CREATE VIEW IF NOT EXISTS observations AS
                   SELECT d.*,d.label AS effective_label,0 AS corrected FROM detections d
                   WHERE NOT EXISTS (SELECT 1 FROM corrections c WHERE c.detection_key=d.detection_key)
                   UNION ALL
                   SELECT d.*,c.new_label AS effective_label,1 AS corrected FROM corrections c
                   JOIN detections d USING(detection_key)""")
        db.execute("""UPDATE videos SET status='Failed',error='Analysis was interrupted. Upload the video again.'
                      WHERE status IN ('Queued','Analyzing')""")
        db.execute("DELETE FROM frames WHERE video IN (SELECT id FROM videos WHERE status='Failed')")
    # This application runs one server process per data directory.
    for path in INCOMING.glob("*.upload"):
        path.unlink(missing_ok=True)


def record_sample(db, video_id, time_ms, jpeg, objects):
    with db:
        if not db.execute("UPDATE videos SET sampled=sampled+1, detections=detections+? WHERE id=?",
                          (len(objects), video_id)).rowcount:
            return False
        db.execute("INSERT INTO frames VALUES(?,?,?)", (video_id, time_ms, jpeg))
        db.executemany("""INSERT INTO detections(video,time_ms,label,confidence,box,detection_key)
                       VALUES(?,?,?,?,?,lower(hex(randomblob(16))))""",
                       [(video_id, time_ms, label, score, json.dumps(box)) for label, score, box in objects])
    return True


def timeline(db, video_id):
    samples = {r[0]: {"time_ms": r[0], "bookmarked": bool(r[1]), "objects": []} for r in db.execute(
        """SELECT f.time_ms,b.video IS NOT NULL FROM frames f
           LEFT JOIN bookmarks b USING(video,time_ms) WHERE f.video=? ORDER BY f.time_ms""", (video_id,))}
    for r in db.execute("""SELECT time_ms,label,effective_label,confidence,box,detection_key,corrected
                           FROM observations WHERE video=? ORDER BY time_ms,confidence DESC""", (video_id,)):
        slot = "dismissed" if r["effective_label"] is None else "objects"
        samples[r["time_ms"]].setdefault(slot, []).append({
            "id": r["detection_key"], "label": r["effective_label"], "model_label": r["label"],
            "confidence": r["confidence"], "box": json.loads(r["box"]), "corrected": bool(r["corrected"])
        })
    return list(samples.values())


def search_frames(db, labels, operation, *, video_id=None, min_confidence=0, start_ms=0,
                  end_ms=None, limit=None, offset=0):
    placeholders = ",".join("?" for _ in labels)
    conditions = ["v.status='Ready'", f"d.effective_label IN ({placeholders})", "d.confidence>=?", "d.time_ms>=?"]
    args = [*labels, min_confidence, start_ms]
    if video_id is not None:
        conditions.append("d.video=?")
        args.append(video_id)
    if end_ms is not None:
        conditions.append("d.time_ms<=?")
        args.append(end_ms)
    # Each required category must qualify in the same frame. For a multi-object
    # match the reported score is the lowest of the categories' best model scores.
    query = f"""
        WITH per_label AS (
            SELECT d.video,d.time_ms,d.effective_label,MAX(d.confidence) AS best
            FROM observations d JOIN videos v ON v.id=d.video
            WHERE {' AND '.join(conditions)} GROUP BY d.video,d.time_ms,d.effective_label
        ), matches AS (
            SELECT video,time_ms,MIN(best) AS confidence FROM per_label
            GROUP BY video,time_ms HAVING COUNT(*)=?
        )
    """
    args.append(len(labels))
    if operation == "moments":
        # Compare original playback timestamps before pagination. A missing second
        # in a 1 Hz clip starts a new moment. Each member remains individually accessible.
        query += """
            , gaps AS (
                SELECT *,time_ms-LAG(time_ms) OVER (PARTITION BY video ORDER BY time_ms) AS gap FROM matches
            ), runs AS (
                SELECT *,SUM(CASE WHEN gap IS NULL OR gap>1500 THEN 1 ELSE 0 END)
                OVER (PARTITION BY video ORDER BY time_ms) AS run FROM gaps
            )
            SELECT r.video AS video_id,v.name,MIN(r.time_ms) AS time_ms,MAX(r.time_ms) AS end_ms,
                   GROUP_CONCAT(r.time_ms) AS members,MAX(r.confidence) AS confidence
            FROM runs r JOIN videos v ON v.id=r.video GROUP BY r.video,r.run
            ORDER BY v.rowid DESC,MIN(r.time_ms)
        """
    else:
        ordering = "DESC" if operation == "last" else "ASC"
        query += f"""
            , ranked AS (
                SELECT *,ROW_NUMBER() OVER (PARTITION BY video ORDER BY time_ms {ordering}) AS pos FROM matches
            )
            SELECT r.video AS video_id,v.name,r.time_ms,r.confidence
            FROM ranked r JOIN videos v ON v.id=r.video
            {'WHERE r.pos=1' if operation != 'all' else ''}
            ORDER BY v.rowid DESC,r.time_ms
        """
    if limit is not None:
        query += " LIMIT ? OFFSET ?"
        args.extend((limit, offset))
    rows = [dict(row) for row in db.execute(query, args)]
    if operation == "moments":
        for row in rows:
            row["times_ms"] = sorted(int(ms) for ms in row.pop("members").split(","))
    return rows


def saved_frames(db):
    return [dict(row) for row in db.execute("""
        SELECT b.video AS video_id,v.name,b.time_ms,b.saved,
            (SELECT GROUP_CONCAT(effective_label, ', ') FROM
                (SELECT DISTINCT effective_label FROM observations d
                 WHERE d.video=b.video AND d.time_ms=b.time_ms ORDER BY effective_label)) AS labels
        FROM bookmarks b JOIN videos v ON v.id=b.video WHERE v.status='Ready'
        ORDER BY b.saved DESC,b.rowid DESC
    """)]
