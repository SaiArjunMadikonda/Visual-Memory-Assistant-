# Visual Memory Assistant

Upload a prerecorded video and retrieve the frames that match an object search. Search one recording or the entire local library. Each result opens the saved frame at its playback time.

## Run on Windows

Double-click **Start.cmd**. It opens [the local workspace](http://127.0.0.1:8731). This workspace has a prepared Python environment and model. If you copy the project to another computer, install 64-bit Python 3.12 with the Windows Python launcher first. The first start there installs the dependencies and downloads the verified 12.8 MB detector. Video analysis runs locally on the CPU.

Use **Add video** to analyze a recording or choose **Try sample clip**. Choose an object and select **Find evidence**. The object list puts the categories detected in the selected video first, followed by the other supported categories.

## Search and review

- **Search library** groups matches by recording. Filter by category, a second category in the same sampled frame, playback time, or minimum original model score. First and last apply separately to each recording.
- **Ask a question** supports English questions about recorded objects. Try “When was the cup last detected in the demo?”, “Show frames with a cup and a dining table”, or “Show moments with cats”. It translates the supported wording into the same database query as the object selectors. Unsupported objects and questions produce an explanation.
- **Visual moments** groups consecutive matching timestamps that are at most 1.5 seconds apart within one recording. Expand a moment to open any of its actual frames. The interval describes the grouped samples.
- **Bookmark frame** saves the current evidence frame to **Bookmarks**. Bookmarks survive restarts and are removed with their recording.
- **Review detections in this frame** lets you change a predicted category, dismiss a false detection, or restore the original prediction. Searches, timelines and bookmark labels reflect the review. The original score still belongs to the model prediction. Review edits existing predictions.
- **Processing details** shows when the recording was added, processing time, the detector and the sampling rate. New uploads also save codec, image dimensions and file size. Existing recordings are searchable without reanalysis.

## My Items

Enter a place and the local time filming began when adding a video, or use **Edit place and capture time** on an existing recording. Both fields are optional. The app leaves them blank for older recordings until you supply them.

Click a detection in an evidence frame, or use **Save item sighting** on a frame or object track. Select the object or choose **Draw a box** and drag around it. Name the item, for example **My red mug**, and confirm. Use the same name on other recordings to add to its history. Each confirmation applies to the selected frame. You can remove a sighting from **My Items**.

In **Search library → Ask a question**, enter “Where did I last see my red mug?” The app displays the latest confirmed frame, its marked object, place and time. Sightings are ordered by recording start plus playback offset. Tied results appear together. Undated sightings remain available in the history and are flagged in answers. Editing the recording details updates this ordering.

## Object tracking

Open **Object tracks**, choose a recording and category, then select a numbered track. The highlighted box follows one estimated object. Step through the samples or click an event time to inspect its evidence. **Open evidence** takes you to that frame for bookmarking or replay. The appearance timeline shows the first and last matched samples, the first later sample without a match, and any subsequent sighting linked to that track. A track still visible in the last sample has an open end.

Tracking uses saved bounding boxes and playback times. At each sample it pairs same-category boxes one-to-one using overlap, relative size and estimated motion. It can bridge one missed sample within 2.5 seconds. Longer gaps start another track. The view marks missed samples and gaps between samples explicitly. A disappearance time is bounded by the samples, and similar objects that cross or move quickly can switch track numbers. Tracks are local to each recording and are recomputed from reviewed detections, including for existing recordings saved as frames only.

The eight-second [two moving cups sample](sample/two-moving-cups.mp4) moves two copies of the coffee photograph independently. Choose **Cup 1** to see its last match at 00:02, a missed sample at 00:03 and the next match at 00:04. **Cup 2** stays matched throughout that gap.

## Replays and evaluation

In **Add video**, select **Keep the original video on this computer for short replays** before analyzing an upload or the sample. Open a result and choose **Play short replay** to see up to two seconds of footage on either side of that frame. Replays use the original frame timing, rendered at 12 fps as a silent MP4, and stop at the recording boundaries. Earlier recordings saved as frames only need the original video uploaded again with retention enabled.

In **Evaluation**, choose a recording and any supported category. Look at the unmarked reference frame and select **Present** or **Absent**. Step through the frames to label more, or clear a label to exclude that frame. The report scores each labeled frame once against the original saved detector output, including frames that had no detections. It shows correct detections, correct absences, false alarms and missed objects. Choose a result group to inspect its timestamps. Precision is the proportion of predicted positives that are correct. Recall is the proportion of labeled positives detected. A dash means there are no qualifying frames for that metric. Object counts and box placement within a frame are outside this evaluation.

## Try the included sample

The seven-second photo sequence has a coffee cup at seconds 0, 1 and 5, a cat at seconds 2, 3 and 4, and a neutral frame at second 6. Its results were computed by the detector.

| Search | Verified result |
|---|---|
| Last cat detection | 00:04 |
| First cup detection | 00:00 |
| All cup detections | 00:00, 00:01, 00:05 |
| Last backpack detection in this sample | No qualifying detection |

The model supports the 80 COCO categories, including backpacks, handbags, people, chairs, laptops, bottles, cups, cats, dogs, bicycles, buses and cars. The detector labels object categories. Its answers describe the sampled frames, and it can miss or mislabel objects.

## Implementation

FastAPI handles uploads, status, search, evidence and deletion. A single background worker samples the first decoded frame at or after each whole video second. PyAV reads the frame's actual presentation timestamp relative to the first video frame. A late frame keeps its playback time, including for variable-frame-rate clips.

The CPU ONNX detector uses the YOLOv8 preprocessing and decoding code from dsh-vision, with class-aware suppression. SQLite stores each sample's timestamp, evidence JPEG, labels, confidence scores and normalized bounding boxes. Only completed analyses can be searched. Confidence is displayed as the detector's score. The timeline counts individual predictions, so an object can count again at the next sampled second.

By default the original upload is discarded after analysis. Opting in to replays keeps a local copy of the source in SQLite. **Delete video** removes the recording and its retained footage, saved evidence, bookmarks, corrections and evaluation labels from the library. The desktop launcher stores the current workspace's analysis data under `work/visual-memory-runtime`. A standalone installation uses `.runtime` inside the project. You can override the data directory with `VMA_HOME` for direct Python commands. Run one server per data directory.

The prototype accepts MP4, M4V, MOV, WebM, MKV and AVI, up to 10 minutes and 200 MiB. Codec support depends on the bundled decoder.

## Developer setup

Run the following in the project folder on a fresh installation.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe weights.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe launch.py
```

Tests use an isolated temporary database and the real model. They exercise uploads, multiple categories, first/last/all queries, a missing and an unsupported category, JPEG evidence against the source frame, deletion, an unreadable file and irregular frame timestamps. For the prepared workspace, use `..\..\work\venv\Scripts\python.exe` with `VMA_HOME` set to `..\..\work\visual-memory-runtime`.

Code, model and photograph credits are in [NOTICE.md](NOTICE.md).
