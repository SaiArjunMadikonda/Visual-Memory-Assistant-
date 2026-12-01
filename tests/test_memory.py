"""Check real detections, returned evidence, playback time, and deletion end to end."""
import http.client
import io
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from fractions import Fraction
from pathlib import Path
from urllib.parse import urlencode

import av
import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from weights import MODEL


class MemoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not MODEL.is_file():
            raise RuntimeError("Run python weights.py first, with VMA_HOME set to your model cache.")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        folder = Path(cls.tmp.name)
        (folder / "models").mkdir()
        shutil.copyfile(MODEL, folder / "models/yolov8n.onnx")
        # Open a database with the old schema and a saved observation on startup.
        db = sqlite3.connect(folder / "memory.sqlite3")
        try:
            db.executescript("""
                CREATE TABLE videos(id TEXT PRIMARY KEY,name TEXT,status TEXT,created TEXT DEFAULT CURRENT_TIMESTAMP,
                    duration_ms INTEGER DEFAULT 0,sampled INTEGER DEFAULT 0,detections INTEGER DEFAULT 0,
                    elapsed_ms INTEGER DEFAULT 0,error TEXT);
                CREATE TABLE frames(video TEXT REFERENCES videos(id) ON DELETE CASCADE,time_ms INTEGER,jpeg BLOB,
                    PRIMARY KEY(video,time_ms));
                CREATE TABLE detections(video TEXT,time_ms INTEGER,label TEXT,confidence REAL,box TEXT,
                    FOREIGN KEY(video,time_ms) REFERENCES frames(video,time_ms) ON DELETE CASCADE);
                INSERT INTO videos(id,name,status,duration_ms,sampled,detections,elapsed_ms)
                    VALUES('old','Earlier upload.mp4','Ready',1000,1,2,175);
                INSERT INTO frames VALUES('old',0,X'00');
                INSERT INTO detections VALUES('old',0,'umbrella',0.8,'[0,0,1,1]');
                INSERT INTO detections VALUES('old',0,'umbrella',0.5,'[0,0,1,1]');
            """)
        finally:
            db.close()
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            cls.port = probe.getsockname()[1]
        cls.addClassCleanup(cls.stop_server)
        cls.start_server()

    @classmethod
    def start_server(cls):
        cls.proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server:app", "--host", "127.0.0.1", "--port", str(cls.port)],
            cwd=ROOT, env=dict(os.environ, VMA_HOME=cls.tmp.name, PYTHONDONTWRITEBYTECODE="1"),
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        for _ in range(150):
            try:
                if cls.call("GET", "/api/info")[0] == 200:
                    break
            except OSError:
                pass
            time.sleep(.1)
        else:
            raise RuntimeError("Test server failed to start.")

    @classmethod
    def stop_server(cls):
        cls.proc.terminate()
        cls.proc.wait(timeout=10)

    @classmethod
    def call(cls, method, url, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", cls.port, timeout=20)
        try:
            conn.request(method, url, body=body, headers=headers or {})
            response = conn.getresponse()
            data = response.read()
            if response.getheader("Content-Type", "").startswith("application/json"):
                data = json.loads(data)
            return response.status, data
        finally:
            conn.close()

    def upload(self, name, contents, keep_source=False, metadata=None):
        boundary = "visual-memory-test-upload"
        prefix = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"'
                  '\r\nContent-Type: video/mp4\r\n\r\n').encode()
        fields = b"".join((f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"'
                           f'\r\n\r\n{value}\r\n').encode() for key,value in (metadata or {}).items())
        body = fields + prefix + contents + f"\r\n--{boundary}--\r\n".encode()
        route = "/api/videos?keep_source=true" if keep_source else "/api/videos"
        code, result = self.call("POST", route, body, {"Content-Type": "multipart/form-data; boundary="+boundary})
        self.assertEqual(code, 202, result)
        base = "/api/videos/" + result["id"]
        for _ in range(200):
            _, row = self.call("GET", base)
            if row["status"] in {"Ready", "Failed"}:
                return base, row
            time.sleep(.1)
        self.fail("Analysis exceeded test timeout.")

    def test_multiple_categories_and_evidence(self):
        status, info = self.call("GET", "/api/info")
        self.assertEqual(status, 200)
        self.assertEqual(len(set(info["labels"])), 80)
        movie = ROOT / "sample/coffee-and-cat.mp4"
        base, row = self.upload(movie.name, movie.read_bytes())
        self.assertEqual(row["status"], "Ready", row)
        self.assertEqual(row["sampled"], 7)
        self.assertFalse(row["replay_available"])
        self.assertEqual(self.call("GET", base+"/frames/0/replay")[0], 409)
        expected = [("cup", "first", [0]), ("cup", "last", [5000]), ("cup", "all", [0,1000,5000]),
                    ("cat", "all", [2000,3000,4000]), ("backpack", "last", [])]
        for label, op, times in expected:
            params = urlencode({"label":label, "operation":op})
            status, answer = self.call("GET", base + "/search?" + params)
            self.assertEqual(status, 200)
            self.assertEqual(answer["times_ms"], times)
        self.assertEqual(self.call("GET", base+"/search?label=wallet")[0], 422)
        _, timeline = self.call("GET", base+"/timeline")
        self.assertEqual(timeline[-1]["objects"], [])
        status, jpeg = self.call("GET", base+"/frames/5000")
        self.assertEqual(status, 200)
        evidence = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
        with av.open(str(movie)) as src:
            matching = next(f for f in src.decode(video=0) if f.pts * f.time_base == 5)
            original = matching.to_ndarray(format="bgr24")
        self.assertLess(np.abs(original.astype(float)-evidence).mean(), 5.0)
        self.assertEqual(self.call("DELETE", base)[0], 204)
        self.assertEqual(self.call("GET", base+"/frames/5000")[0], 404)
        self.assertEqual(self.call("GET", base+"/search?label=cat")[0], 404)

    def test_variable_playback_times(self):
        clip = Path(self.tmp.name) / "irregular.mp4"
        with av.open(str(clip), "w") as out:
            stream = out.add_stream("libx264", rate=10)
            stream.width, stream.height = 160, 120
            stream.pix_fmt = "yuv420p"
            stream.codec_context.time_base = Fraction(1,1000)
            for i, time_ms in enumerate((0, 200, 1250, 1700, 3250)):
                f = av.VideoFrame.from_ndarray(np.full((120,160,3),i*50,dtype=np.uint8), format="bgr24")
                f.pts, f.time_base = time_ms + 3000, Fraction(1,1000)
                out.mux(stream.encode(f))
            out.mux(stream.encode())
        base, row = self.upload(clip.name, clip.read_bytes(), keep_source=True)
        self.assertEqual(row["status"], "Ready", row)
        _, timeline = self.call("GET", base+"/timeline")
        self.assertEqual([x["time_ms"] for x in timeline], [0,1250,3250])
        code, clip = self.call("GET", base+"/frames/3250/replay")
        self.assertEqual(code, 200, clip[:200])
        with av.open(io.BytesIO(clip)) as replay:
            self.assertAlmostEqual(replay.duration / 1000, row["duration_ms"] - 1250, delta=1)
            frames = [f.to_ndarray(format="gray").mean() for f in replay.decode(video=0)]
        # The replay starts at 1.25 s, then shows the unsampled change at 1.70 s.
        np.testing.assert_allclose([frames[0], frames[6], frames[24]], [100, 150, 200], atol=4)

    def test_replay_retention_and_boundaries(self):
        self.assertFalse(self.call("GET", "/api/videos/old")[1]["replay_available"])
        self.assertEqual(self.call("GET", "/api/videos/old/frames/0/replay")[0], 409)
        movie = ROOT / "sample/coffee-and-cat.mp4"
        base, row = self.upload(movie.name, movie.read_bytes(), keep_source=True)
        self.assertTrue(row["replay_available"])
        self.stop_server()
        self.start_server()
        with av.open(str(movie)) as source:
            originals = [f.to_ndarray(format="bgr24") for f in source.decode(video=0)]
        for sample, first, seconds in [(0,0,2), (3000,1,4), (6000,4,3)]:
            code, data = self.call("GET", f"{base}/frames/{sample}/replay")
            self.assertEqual(code, 200, data[:200])
            with av.open(io.BytesIO(data)) as replay:
                self.assertEqual(len(replay.streams.audio), 0)
                decoded = list(replay.decode(video=0))
                self.assertEqual(len(decoded), seconds*12)
                for i, frame in enumerate(decoded):
                    source_frame = originals[first*10 + i*10//12]
                    actual = frame.to_ndarray(format="bgr24").astype(float)
                    self.assertLess(np.abs(source_frame - actual).mean(), 5)
        self.assertEqual(self.call("GET", base+"/frames/15/replay")[0], 404)
        self.assertEqual(self.call("DELETE", base)[0], 204)
        self.assertEqual(self.call("GET", base+"/frames/0/replay")[0], 404)
        with sqlite3.connect(Path(self.tmp.name)/"memory.sqlite3") as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM replay_sources WHERE video=?", (row["id"],)).fetchone()[0], 0)

    def test_evaluation_labels_and_original_predictions(self):
        movie = ROOT / "sample/coffee-and-cat.mp4"
        base, row = self.upload(movie.name, movie.read_bytes())
        self.assertEqual(row["status"], "Ready")
        self.addCleanup(self.call, "DELETE", base)
        report = base+"/evaluation?label=cup"
        headers = {"Content-Type":"application/json"}
        initial = self.call("GET", report)[1]
        self.assertEqual((initial["labeled"], initial["precision"], initial["recall"]), (0,None,None))
        self.assertEqual(len(initial["frames"]), 7)
        # Deliberately varied test labels exercise each outcome, including a missed object on a blank sample.
        for ms, present in [(0,True), (1000,False), (2000,False), (6000,True)]:
            self.assertEqual(self.call("PUT", f"{base}/frames/{ms}/labels/cup", json.dumps({"present":present}), headers)[0], 204)
        scored = self.call("GET", report)[1]
        self.assertEqual(scored["counts"], dict(tp=1,fp=1,fn=1,tn=1))
        self.assertEqual((scored["precision"],scored["recall"],scored["labeled"]), (.5,.5,4))
        self.assertEqual([f["outcome"] for f in scored["frames"]], ["tp","fp","tn",None,None,None,"fn"])
        self.assertEqual(self.call("GET",base+"/evaluation?label=cat")[1]["labeled"],0)
        key = next(o["id"] for o in self.call("GET",base+"/timeline")[1][0]["objects"] if o["label"]=="cup")
        self.assertEqual(self.call("PUT", base+"/detections/"+key+"/review", b'{"action":"dismiss"}', headers)[0], 204)
        self.stop_server()
        self.start_server()
        self.assertEqual(self.call("GET",report)[1],scored)
        self.assertEqual(self.call("DELETE", base+"/frames/6000/labels/cup")[0],204)
        self.assertEqual(self.call("PUT", base+"/frames/1000/labels/cup", b'{"present":true}',headers)[0],204)
        changed = self.call("GET",report)[1]
        self.assertEqual((changed["counts"],changed["labeled"]), (dict(tp=2,fp=0,fn=0,tn=1),3))
        self.assertEqual(self.call("PUT", base+"/frames/9/labels/cup", b'{"present":true}',headers)[0],404)
        self.assertEqual(self.call("GET",base+"/evaluation?label=wallet")[0],422)

    def test_library_filters_bookmarks_and_processing(self):
        movie = ROOT / "sample/coffee-and-cat.mp4"
        # Same file name, different content and offsets: a clock time alone cannot identify evidence.
        base_a, a = self.upload("room.mp4", movie.read_bytes())
        with av.open(str(movie)) as src:
            frames = [frame.to_ndarray(format="bgr24") for frame in src.decode(video=0)]
        other = Path(self.tmp.name) / "reordered.mp4"
        with av.open(str(other), "w") as out:
            s = out.add_stream("libx264", rate=10)
            s.width, s.height = frames[0].shape[1], frames[0].shape[0]
            s.pix_fmt = "yuv420p"
            for i in [20, 0, 10]:
                for _ in range(10):
                    out.mux(s.encode(av.VideoFrame.from_ndarray(frames[i], format="bgr24")))
            out.mux(s.encode())
        base_b, b = self.upload("room.mp4", other.read_bytes())
        self.addCleanup(self.call, "DELETE", base_a)
        self.addCleanup(self.call, "DELETE", base_b)
        self.assertEqual(a["status"], "Ready", a)
        self.assertEqual(b["status"], "Ready", b)
        self.assertEqual(a["source"]["file_bytes"], movie.stat().st_size)
        self.assertEqual((a["source"]["width"], a["source"]["height"]), (600, 400))
        self.assertTrue(a["source"]["codec"])
        self.assertGreater(a["elapsed_ms"], 0)
        def query(**filters):
            status, result = self.call("GET", "/api/search?" + urlencode({"label":"cup", **filters}))
            self.assertEqual(status, 200, result)
            return result
        last = query(operation="last")["matches"]
        self.assertEqual([(r["video_id"], r["time_ms"]) for r in last], [(b["id"],2000),(a["id"],5000)])
        for hit in last:
            self.assertEqual(self.call("GET", f"/api/videos/{hit['video_id']}/frames/{hit['time_ms']}")[0], 200)
        self.assertEqual(query(operation="first", start_ms=1000, end_ms=1999, video_id=a["id"])["matches"][0]["time_ms"], 1000)
        self.assertEqual(query(min_confidence=1)["matches"], [])
        self.assertEqual(query(video_id=b["id"], start_ms=3000)["matches"], [])
        one = query(operation="last", limit=1)
        two = query(operation="last", limit=1, offset=one["next_offset"])
        self.assertEqual(one["matches"] + two["matches"], last)
        self.assertIsNone(two["next_offset"])
        self.assertEqual(self.call("GET", "/api/search?label=cup&start_ms=2000&end_ms=10")[0], 422)
        self.assertEqual(self.call("GET", "/api/search?label=wallet")[0], 422)
        self.assertEqual(self.call("GET", "/api/search?label=cup&min_confidence=1.5")[0], 422)
        self.assertEqual(self.call("PUT", base_a+"/frames/99/bookmark")[0], 404)
        bookmark = "/frames/1000/bookmark"
        for target in [base_a, base_a, base_b]:
            self.assertEqual(self.call("PUT", target + bookmark)[0], 204)
        self.assertTrue(self.call("GET", base_a + "/timeline")[1][1]["bookmarked"])
        saved = self.call("GET", "/api/bookmarks")[1]
        self.assertEqual({(r["video_id"],r["time_ms"]) for r in saved}, {(a["id"],1000),(b["id"],1000)})
        self.assertEqual(len(saved), 2)
        self.assertEqual(self.call("DELETE", base_a)[0], 204)
        self.assertEqual([r["video_id"] for r in self.call("GET","/api/bookmarks")[1]], [b["id"]])
        self.assertEqual(self.call("DELETE", base_b+bookmark)[0], 204)
        self.assertEqual(self.call("GET", "/api/bookmarks")[1], [])

    def test_existing_import_after_upgrade(self):
        result = self.call("GET", "/api/search?label=umbrella&min_confidence=0.65")[1]
        self.assertEqual([(h["video_id"],h["time_ms"],h["confidence"]) for h in result["matches"]],
                         [("old",0,0.8)])
        self.assertIsNone(self.call("GET", "/api/videos/old")[1]["source"])
        mark = "/api/videos/old/frames/0/bookmark"
        self.assertEqual(self.call("PUT",mark)[0],204)
        self.assertTrue(self.call("GET","/api/videos/old/timeline")[1][0]["bookmarked"])
        self.assertEqual(self.call("DELETE",mark)[0],204)

    def test_questions_moments_and_reviews(self):
        movie = ROOT / "sample/coffee-and-cat.mp4"
        base, row = self.upload("Coffee and cat.mp4", movie.read_bytes())
        self.addCleanup(self.call, "DELETE", base)
        self.assertEqual(row["status"], "Ready", row)

        def search(**fields):
            status, answer = self.call("GET", "/api/search?" + urlencode(fields))
            self.assertEqual(status, 200, answer)
            return answer

        def review(target, action, label=None):
            return self.call("PUT", target, json.dumps({"action":action, "label":label}).encode(),
                             {"Content-Type":"application/json"})[0]

        answer = search(question="When was the cup last detected in the demo?")
        self.assertEqual((answer["operation"],answer["matches"][0]["time_ms"]), ("last",5000))
        pair = search(question="Show frames with a cup and a dining table", video_id=row["id"])
        self.assertEqual(pair["labels"], ["cup","dining table"])
        self.assertEqual([f["time_ms"] for f in pair["matches"]], [0,1000,5000])
        self.assertFalse(search(label="cup", also_label="cat", video_id=row["id"])["matches"])
        self.assertFalse(search(label="cup", also_label="dining table", video_id=row["id"], min_confidence=.9)["matches"])
        self.assertEqual(search(question="Show moments with cats in this video",video_id=row["id"])["matches"][0]["times_ms"],
                         [2000,3000,4000])
        moments = search(label="cup", operation="moments", video_id=row["id"], limit=1)
        self.assertEqual(moments["matches"][0]["times_ms"],[0,1000])
        self.assertEqual(search(label="cup",operation="moments",video_id=row["id"],offset=moments["next_offset"])["matches"][0]["times_ms"],[5000])
        self.assertEqual(self.call("GET","/api/search?"+urlencode({"question":"When was a red cup last seen?"}))[0],422)
        self.assertEqual(self.call("GET","/api/search?"+urlencode({"question":"Was a cup seen in this video?"}))[0],422)
        self.assertEqual(self.call("GET","/api/search?"+urlencode({"question":"Show moments with cups across all recordings",
                                                                    "video_id":row["id"]}))[0],422)

        frames = self.call("GET", base+"/timeline")[1]
        cat = frames[4]["objects"][0]
        key = cat["id"]
        route = base+"/detections/"+key+"/review"
        self.assertEqual(review("/api/videos/old/detections/"+key+"/review", "dismiss"), 404)
        self.assertEqual(review(route,"relabel","unicorn"),422)
        self.assertEqual(review(route,"relabel","dog"),204)
        self.assertEqual(search(question="When did you last see a dog?",video_id=row["id"])["matches"][0]["time_ms"],4000)
        self.assertEqual(self.call("GET",base+"/search?label=cat")[1]["times_ms"],[3000])
        edited = self.call("GET",base+"/timeline")[1][4]["objects"][0]
        self.assertEqual((edited["label"],edited["model_label"],edited["confidence"]),("dog","cat",cat["confidence"]))
        self.assertEqual(review(route,"dismiss"),204)
        self.assertFalse(search(question="Was there a dog?",video_id=row["id"])["matches"])
        hidden = self.call("GET",base+"/timeline")[1][4]
        self.assertEqual(hidden["objects"],[])
        self.assertEqual(hidden["dismissed"][0]["id"],key)
        self.assertEqual(review(route,"restore"),204)
        self.assertEqual(self.call("GET",base+"/search?label=cat")[1]["times_ms"],[4000])

    def test_saved_state_after_restart(self):
        base = "/api/videos/old"
        before = self.call("GET", base+"/timeline")[1][0]
        key = before["objects"][0]["id"]
        route = base+"/detections/"+key+"/review"
        headers = {"Content-Type":"application/json"}
        self.assertEqual(self.call("PUT",base+"/frames/0/bookmark")[0],204)
        self.assertEqual(self.call("PUT",route,b'{"action":"relabel","label":"bottle"}',headers)[0],204)
        self.stop_server()
        self.start_server()
        after = self.call("GET",base+"/timeline")[1][0]
        self.assertTrue(after["bookmarked"])
        corrected = next(o for o in after["objects"] if o["id"] == key)
        self.assertEqual((corrected["model_label"],corrected["label"]),("umbrella","bottle"))
        self.assertEqual(self.call("GET",base+"/search?label=bottle")[1]["times_ms"],[0])
        self.assertEqual(self.call("PUT",route,b'{"action":"restore"}',headers)[0],204)
        self.assertEqual(self.call("DELETE",base+"/frames/0/bookmark")[0],204)

    def test_object_tracks_use_reviewed_evidence_including_older_recordings(self):
        old_base = "/api/videos/old"
        code, old = self.call("GET", old_base+"/tracks")
        self.assertEqual(code, 200)
        self.assertEqual(sorted((t["label"],t["number"]) for t in old["tracks"]), [("umbrella",1),("umbrella",2)])
        movie = ROOT / "sample/coffee-and-cat.mp4"
        base, video = self.upload(movie.name, movie.read_bytes())
        self.addCleanup(self.call, "DELETE", base)
        self.assertFalse(video["replay_available"])
        result = self.call("GET", base+"/tracks")[1]
        cats = [t for t in result["tracks"] if t["label"] == "cat"]
        self.assertEqual(len(cats), 1)
        self.assertEqual(cats[0]["runs"], [dict(first_ms=2000,last_ms=4000,next_ms=5000,end="unmatched_sample")])
        cups = [t for t in result["tracks"] if t["label"] == "cup"]
        self.assertEqual([[h["time_ms"] for h in t["sightings"]] for t in cups], [[0,1000],[5000]])
        timeline = self.call("GET",base+"/timeline")[1]
        by_id = {o["id"]: (frame["time_ms"],o) for frame in timeline for o in frame["objects"]}
        assigned = [h for t in result["tracks"] for h in t["sightings"]]
        self.assertCountEqual([h["detection_id"] for h in assigned], list(by_id))
        for hit in assigned:
            ms, obj = by_id[hit["detection_id"]]
            self.assertEqual((hit["time_ms"], hit["box"]), (ms, obj["box"]))
        key = cats[0]["sightings"][1]["detection_id"]
        route = base+"/detections/"+key+"/review"
        headers = {"Content-Type":"application/json"}
        self.assertEqual(self.call("PUT",route,b'{"action":"dismiss"}',headers)[0],204)
        altered = self.call("GET",base+"/tracks")[1]
        cat = next(t for t in altered["tracks"] if t["label"] == "cat")
        self.assertEqual(cat["id"], cats[0]["id"])
        self.assertEqual([h["time_ms"] for h in cat["sightings"]], [2000,4000])
        self.assertEqual(cat["runs"][0]["next_ms"], 3000)
        self.assertEqual(self.call("PUT",route,b'{"action":"relabel","label":"dog"}',headers)[0],204)
        self.assertIn("dog", [t["label"] for t in self.call("GET",base+"/tracks")[1]["tracks"]])
        self.assertEqual(self.call("PUT",route,b'{"action":"restore"}',headers)[0],204)
        self.stop_server()
        self.start_server()
        self.assertEqual(self.call("GET",base+"/tracks")[1],result)
        self.assertEqual(self.call("GET",old_base+"/tracks")[1],old)
        self.assertEqual(self.call("DELETE",base)[0],204)
        self.assertEqual(self.call("GET",base+"/tracks")[0],404)

    def test_two_moving_cups_with_real_detections(self):
        clip = ROOT / "sample/two-moving-cups.mp4"
        base, row = self.upload(clip.name, clip.read_bytes())
        self.addCleanup(self.call, "DELETE", base)
        self.assertEqual(row["status"], "Ready", row)
        result = self.call("GET",base+"/tracks")[1]
        left, right = [t for t in result["tracks"] if t["label"] == "cup"]
        self.assertEqual([h["time_ms"] for h in left["sightings"]], [0,1000,2000,4000,5000,6000])
        self.assertEqual([h["time_ms"] for h in right["sightings"]], [1000,2000,3000,4000,5000])
        self.assertTrue(all(h["box"][2] < .5 for h in left["sightings"]))
        self.assertTrue(all(h["box"][0] > .5 for h in right["sightings"]))
        self.assertEqual([run["next_ms"] for run in left["runs"]], [3000,7000])
        self.assertEqual(right["runs"][0]["next_ms"], 6000)

    def test_confirmed_items_capture_order_and_manual_evidence(self):
        movie = (ROOT / "sample/coffee-and-cat.mp4").read_bytes()
        noon = 1796148000000
        # Import the later clip first. The older clip's longer frame offset must not win.
        later, later_row = self.upload("later.mp4", movie, metadata={"place":"Kitchen","captured_at_ms":noon})
        earlier, early_row = self.upload("earlier.mp4", movie, metadata={"place":"Dining room","captured_at_ms":noon-3600000})
        self.addCleanup(self.call, "DELETE", later)
        self.addCleanup(self.call, "DELETE", earlier)
        self.assertEqual((later_row["place"],later_row["captured_at_ms"]), ("Kitchen",noon))
        api_json = lambda method,path,obj: self.call(method,path,json.dumps(obj),{"Content-Type":"application/json"})
        question = "/api/search?" + urlencode({"question":"Where did I last see my mug?"})
        route = earlier+"/frames/5000/items"
        detection = next(o for o in self.call("GET",earlier+"/timeline")[1][5]["objects"] if o["label"]=="cup")
        code, item = api_json("PUT",route,{"name":"My red mug","detection_id":detection["id"]})
        self.assertEqual(code,200,item)
        self.assertEqual(api_json("PUT",later+"/frames/0/items",{"name":"My red mug","detection_id":detection["id"]})[0],404)
        manual = [.3,.2,.7,.8]
        for _ in range(2):
            self.assertEqual(api_json("PUT",later+"/frames/0/items",{"name":" my  RED mug ","box":manual})[1],item)
        answer = self.call("GET",question)[1]
        hit, = answer["matches"]
        self.assertEqual((answer["total"],hit["video_id"],hit["seen_at_ms"],hit["box"],hit["place"]),
                         (2,later_row["id"],noon,manual,"Kitchen"))
        history = "/api/items/"+item["id"]
        self.assertEqual(self.call("GET",history)[1]["sightings"][1]["box"], detection["box"])
        # Stored confirmations are independent of later detector reviews.
        api_json("PUT", earlier+"/detections/"+detection["id"]+"/review", {"action":"dismiss"})
        self.stop_server()
        self.start_server()
        self.assertEqual(self.call("GET",question)[1],answer)
        # Editing capture time changes the ranking, including when recordings overlap.
        self.assertEqual(api_json("PUT",earlier+"/context",{"place":"Desk","captured_at_ms":noon-5000})[0],204)
        tied = self.call("GET",question)[1]
        self.assertCountEqual([s["video_id"] for s in tied["matches"]], [early_row["id"],later_row["id"]])
        api_json("PUT",earlier+"/context",{"place":"Desk","captured_at_ms":noon-1000})
        hit, = self.call("GET",question)[1]["matches"]
        self.assertEqual((hit["place"],hit["seen_at_ms"],hit["time_ms"]), ("Desk",noon+4000,5000))
        api_json("PUT",earlier+"/context",{"place":"Desk","captured_at_ms":None})
        partial = self.call("GET",question)[1]
        self.assertEqual((partial["undated"],partial["matches"][0]["place"]), (1,"Kitchen"))
        api_json("PUT",later+"/context",{"place":None,"captured_at_ms":None})
        self.assertEqual(self.call("GET",question)[1]["matches"],[])
        self.assertEqual(self.call("GET",history)[1]["sightings"][0]["seen_at_ms"],None)
        self.assertEqual(self.call("GET",question+"&video_id="+later_row["id"])[1]["total"],1)
        for bad in ({"box":[0,0,2,1]}, {"box":[.5,0,.4,1]}, {}, {"box":manual,"detection_id":"invalid"}):
            self.assertEqual(api_json("PUT",route,{"name":"invalid",**bad})[0],422)
        self.assertEqual(api_json("PUT",earlier+"/frames/400/items",{"name":"invalid","box":manual})[0],404)
        second = api_json("PUT",route,{"name":"Blue mug","box":manual})[1]
        self.assertEqual(self.call("GET",question)[0],422)
        self.assertEqual(self.call("GET","/api/search?"+urlencode({"question":"Where did I last see my red mug?"}))[0],200)
        self.assertEqual(self.call("DELETE",route+"/"+second["id"])[0],204)
        self.assertEqual(self.call("DELETE",route+"/"+item["id"])[0],204)
        self.assertEqual(self.call("DELETE",later)[0],204)
        self.assertEqual(self.call("GET",history)[0],404)
        self.assertNotIn(item["id"],[i["id"] for i in self.call("GET","/api/items")[1]])
        old = self.call("GET","/api/videos/old")[1]
        self.assertIsNone(old["captured_at_ms"])
        self.assertIsNone(old["place"])

    def test_unreadable_video(self):
        base, row = self.upload("unreadable.mp4", b"no video data", keep_source=True)
        self.assertFalse(row["replay_available"])
        self.assertEqual(self.call("GET", base+"/tracks")[0], 409)
        self.assertEqual(row["status"], "Failed")
        self.assertEqual(self.call("GET", base+"/search?label=person")[0], 409)


if __name__ == "__main__":
    unittest.main()
