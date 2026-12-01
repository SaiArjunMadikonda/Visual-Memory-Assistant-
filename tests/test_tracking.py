import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tracking import object_tracks


def detection(key, x, label="cup"):
    return {"id": key, "label": label, "box": [x, .15, x + .20, .40]}


def frame(time_ms, *objects):
    return {"time_ms": time_ms, "objects": list(objects)}


class TrackingTest(unittest.TestCase):
    def test_crossing_objects_keep_separate_tracks(self):
        frames = [frame(1000*i, detection(f"a{i}", a), detection(f"b{i}", b))
                  for i, (a, b) in enumerate([(.18,.62), (.27,.53), (.36,.44), (.45,.35), (.54,.26)])]
        frames[1]["objects"].reverse()
        result = object_tracks(frames)
        self.assertEqual(len(result["tracks"]), 2)
        for track, key in zip(result["tracks"], "ab", strict=True):
            self.assertEqual([h["detection_id"] for h in track["sightings"]], [f"{key}{i}" for i in range(5)])
            self.assertEqual(track["runs"], [dict(first_ms=0,last_ms=4000,next_ms=None,end="recording_end")])
        for item in frames:
            item["objects"].reverse()
        self.assertEqual(object_tracks(frames), result)

    def test_reacquisition_expiry_and_actual_sample_times(self):
        frames = [frame(0,detection("a",.2)), frame(1030), frame(2180,detection("b",.21)),
                  frame(3220), frame(4240), frame(5100,detection("c",.2)),
                  frame(7100,detection("d",.2)), frame(10500,detection("e",.2))]
        result = object_tracks(frames)
        self.assertEqual(result["sample_times_ms"], [f["time_ms"] for f in frames])
        first, second, third = result["tracks"]
        self.assertEqual(first["runs"], [dict(first_ms=0,last_ms=0,next_ms=1030,end="unmatched_sample"),
                                         dict(first_ms=2180,last_ms=2180,next_ms=3220,end="unmatched_sample")])
        self.assertEqual(second["runs"], [dict(first_ms=5100,last_ms=5100,next_ms=7100,end="sampling_gap"),
                                          dict(first_ms=7100,last_ms=7100,next_ms=10500,end="unmatched_sample")])
        self.assertEqual((third["id"],third["number"],third["runs"][0]["end"]), ("e",3,"recording_end"))

    def test_categories_and_distant_boxes_are_separate(self):
        result = object_tracks([frame(0,detection("a",.1)), frame(1000,detection("b",.7),detection("c",.1,"bowl"))])
        self.assertEqual([(t["label"], t["number"]) for t in result["tracks"]], [("cup",1),("bowl",1),("cup",2)])
        self.assertEqual(object_tracks([frame(0),frame(1000)]), dict(tracks=[],sample_times_ms=[0,1000]))
