"""Score one presence decision per manually labeled sample and object category."""


def evaluate(db, video_id, label):
    rows = db.execute("""
        SELECT f.time_ms, m.present,
               EXISTS(SELECT 1 FROM detections d WHERE d.video=f.video
                      AND d.time_ms=f.time_ms AND d.label=?) AS predicted
        FROM frames f LEFT JOIN frame_labels m
        ON m.video=f.video AND m.time_ms=f.time_ms AND m.label=?
        WHERE f.video=? ORDER BY f.time_ms""", (label, label, video_id))
    counts = dict(tp=0, fp=0, fn=0, tn=0)
    frames = []
    for row in rows:
        present = None if row["present"] is None else bool(row["present"])
        predicted = bool(row["predicted"])
        outcome = None
        if present is not None:
            outcome = ("t" if predicted == present else "f") + ("p" if predicted else "n")
            counts[outcome] += 1
        frames.append(dict(time_ms=row["time_ms"], present=present, predicted=predicted, outcome=outcome))
    tp = counts["tp"]
    positives, actual = tp + counts["fp"], tp + counts["fn"]
    return dict(frames=frames, counts=counts, labeled=sum(counts.values()),
                precision=tp / positives if positives else None,
                recall=tp / actual if actual else None)
