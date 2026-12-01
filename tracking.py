"""Link same-category detections across a recording's saved, timestamped samples."""
from collections import Counter, defaultdict
from dataclasses import dataclass

import numpy as np

from detector import box_iou


MAX_LINK_MS = 2500
MAX_SAMPLE_STEP = 2  # Allow one sampled frame without a match.
CONTIGUOUS_MS = 1500


@dataclass
class Sighting:
    index: int
    time_ms: int
    detection_id: str
    box: np.ndarray


@dataclass
class Track:
    label: str
    number: int
    hits: list[Sighting]

    def scores(self, boxes, time_ms):
        last = self.hits[-1]
        predicted = last.box
        if len(self.hits) >= 2:
            previous = self.hits[-2]
            shift = (last.box[:2] + last.box[2:] - previous.box[:2] - previous.box[2:]) / 2
            elapsed_ratio = (time_ms - last.time_ms) / (last.time_ms - previous.time_ms)
            predicted = last.box + np.tile(shift * elapsed_ratio, 2)

        # Compare both extrapolated and last observed positions so a moving object
        # can slow down. Sizes and distances are relative to the boxes in the image.
        sizes = np.maximum(boxes[:, 2:] - boxes[:, :2], 1e-6)
        last_size = np.maximum(last.box[2:] - last.box[:2], 1e-6)
        size_ratio = np.min(np.minimum(sizes / last_size, last_size / sizes), axis=1)
        center_delta = (boxes[:, :2] + boxes[:, 2:] - predicted[:2] - predicted[2:]) / 2
        distance = np.linalg.norm(center_delta / ((sizes + last_size) / 2), axis=1)
        overlap = box_iou(predicted, boxes)
        fallback = box_iou(last.box, boxes) * 0.65
        score = np.maximum(overlap, fallback) + 0.35 * np.maximum(0, 1 - distance)
        return np.where((size_ratio >= 0.45) & (score >= 0.26), score, 0)

    def summary(self, sample_times):
        runs = []
        first_ms = self.hits[0].time_ms
        for i, hit in enumerate(self.hits):
            following = self.hits[i + 1] if i + 1 < len(self.hits) else None
            consecutive = following is not None and following.index == hit.index + 1
            if consecutive and following.time_ms - hit.time_ms <= CONTIGUOUS_MS:
                continue
            next_index = hit.index + 1
            next_ms = sample_times[next_index] if next_index < len(sample_times) else None
            if next_ms is None:
                end = "recording_end"
            elif consecutive:
                end = "sampling_gap"
            else:
                end = "unmatched_sample"
            runs.append(dict(first_ms=first_ms, last_ms=hit.time_ms, next_ms=next_ms, end=end))
            if following:
                first_ms = following.time_ms
        return dict(id=self.hits[0].detection_id, label=self.label, number=self.number, runs=runs,
                    sightings=[dict(time_ms=h.time_ms, detection_id=h.detection_id, box=h.box.tolist())
                               for h in self.hits])


def associate(tracks, observations, time_ms):
    """Select strongest admissible links, using each box and each track at most once."""
    boxes = np.array([item.box for item in observations])
    candidates = []
    for i, track in enumerate(tracks):
        scores = track.scores(boxes, time_ms)
        for j in np.flatnonzero(scores):
            candidates.append((-scores[j], i, int(j)))
    used_tracks, used_boxes = set(), set()
    for _, i, j in sorted(candidates):
        if i not in used_tracks and j not in used_boxes:
            tracks[i].hits.append(observations[j])
            used_tracks.add(i)
            used_boxes.add(j)
    return used_boxes


def object_tracks(frames):
    sample_times = [frame["time_ms"] for frame in frames]
    tracks, active = [], []
    numbers = Counter()
    for index, frame in enumerate(frames):
        ms = frame["time_ms"]
        active = [t for t in active if index - t.hits[-1].index <= MAX_SAMPLE_STEP
                  and ms - t.hits[-1].time_ms <= MAX_LINK_MS]
        by_label = defaultdict(list)
        # Stable display numbers use first appearance and left-to-right box position.
        for obj in sorted(frame["objects"], key=lambda o: (o["label"], o["box"], o["id"])):
            by_label[obj["label"]].append(Sighting(index, ms, obj["id"], np.asarray(obj["box"], dtype=float)))
        for label, observations in by_label.items():
            peers = [t for t in active if t.label == label]
            linked = associate(peers, observations, ms) if peers else set()
            for j, observation in enumerate(observations):
                if j not in linked:
                    track = Track(label, numbers[label] + 1, [observation])
                    numbers[label] += 1
                    tracks.append(track)
                    active.append(track)
    return dict(sample_times_ms=sample_times, tracks=[track.summary(sample_times) for track in tracks])
