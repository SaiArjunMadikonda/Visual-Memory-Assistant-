const views = document.querySelectorAll("[data-view]");
const queryState = { revision: 0, next: null, params: null, groups: new Map(), count: 0 };
let bookmarkListRevision = 0;

function setView(view) {
  for (const button of views) {
    const selected = button.dataset.view === view;
    button.setAttribute("aria-pressed", String(selected));
    el(button.dataset.view + "View").hidden = !selected;
  }
  el("error").hidden = true;
  if (view === "bookmarks") loadBookmarks().catch(showError);
  if (view === "evaluation") openEvaluation().catch(showError);
  if (view === "tracks") openTracks().catch(showError);
  if (view === "items") loadItems().catch(showError);
}

function addRecordingChoice(video) {
  const list = el("recordingFilter");
  if (video.status === "Ready" && !Array.from(list.options).some(option => option.value === video.id)) {
    list.add(new Option(recordingName(video), video.id));
  }
}

function updateRecordingFilter(videos) {
  const list = el("recordingFilter");
  const previous = list.value;
  list.replaceChildren(new Option("All recordings", ""));
  videos.forEach(addRecordingChoice);
  if (videos.some(v => v.id === previous && v.status === "Ready")) list.value = previous;
}

function renderProcessingDetails(video) {
  const created = new Date(video.created.replace(" ", "T") + "Z");
  const facts = [
    ["Added", created.toLocaleString()],
    ["Processing time", video.status === "Ready" ? (video.elapsed_ms / 1000).toFixed(2) + " s" : "Pending"],
    ["Detector", "YOLOv8n · CPU"],
    ["Sampling", "1 frame per second"]
  ];
  if (video.status === "Failed") facts[1][1] = "Unavailable";
  if (video.source) {
    facts.push(["Source video", video.source.width + " × " + video.source.height + " · " + video.source.codec],
      ["File size", (video.source.file_bytes / (1024 * 1024)).toFixed(2) + " MiB"]);
  }
  const list = el("processFacts");
  list.replaceChildren();
  for (const [name, value] of facts) {
    const pair = node("div");
    pair.append(node("dt", name), node("dd", value));
    list.append(pair);
  }
  addRecordingChoice(video);
}

function clearLibraryResults() {
  queryState.revision++;
  queryState.params = null;
  queryState.next = null;
  queryState.count = 0;
  queryState.groups.clear();
  el("libraryHits").replaceChildren();
  el("libraryMessage").textContent = "";
  el("moreHits").hidden = true;
  el("moreHits").disabled = false;
}

async function openEvidence(videoId, ms, label, confidence = 0, trackFocus = null) {
  setView("recording");
  if (state.id !== videoId || !state.frames.length) {
    if (Array.from(el("library").options).some(option => option.value === videoId)) {
      el("library").value = videoId;
      await selectVideo(videoId);
    } else {
      await library(videoId);
    }
  }
  if (state.id !== videoId || el("recordingView").hidden) return;
  if (label) el("label").value = Array.isArray(label) ? label[0] : label;
  el("answer").replaceChildren();
  state.search++;
  showFrame(ms, label, confidence, trackFocus);
  el("stamp").focus();
}

function appendMatches(matches, labels, confidence) {
  const labelText = labels.join(" and ");
  for (const hit of matches) {
    let buttons = queryState.groups.get(hit.video_id);
    if (!buttons) {
      const group = node("section", undefined, "matchgroup");
      buttons = node("div", undefined, "timebuttons");
      group.append(node("h3", hit.name), buttons);
      el("libraryHits").append(group);
      queryState.groups.set(hit.video_id, buttons);
    }
    let times = buttons;
    if (hit.times_ms) {
      const moment = node("details", undefined, "moment");
      const range = hit.time_ms === hit.end_ms ? clock(hit.time_ms) : clock(hit.time_ms) + " – " + clock(hit.end_ms);
      moment.append(node("summary", range + " · " + hit.times_ms.length + (hit.times_ms.length === 1 ? " frame" : " frames")));
      times = node("div", undefined, "timebuttons");
      moment.append(times);
      buttons.append(moment);
    }
    for (const ms of hit.times_ms || [hit.time_ms]) {
      const btn = node("button", clock(ms), "time");
      btn.setAttribute("aria-label", "Open " + labelText + " in " + hit.name + " at " + clock(ms));
      btn.onclick = () => openEvidence(hit.video_id, ms, labels, confidence).catch(showError);
      times.append(btn);
    }
  }
}

async function searchPage() {
  const revision = queryState.revision;
  const params = new URLSearchParams(queryState.params);
  params.set("offset", queryState.next || 0);
  el("moreHits").disabled = true;
  try {
    const result = await api("/api/search?" + params);
    if (revision !== queryState.revision) return;
    if (result.kind === "item") {
      showItemAnswer(result);
      return;
    }
    appendMatches(result.matches, result.labels, Number(params.get("min_confidence")));
    queryState.next = result.next_offset;
    queryState.count += result.matches.length;
    const unit = result.operation === "moments" ? "moment" : "frame";
    const subjects = result.labels.join(" and ");
    let message = "No saved frames match " + subjects + " with these filters.";
    if (queryState.count) {
      message = "Showing " + queryState.count + " matching " + unit + (queryState.count === 1 ? "" : "s") + " for " + subjects + ".";
      if (result.operation === "first" || result.operation === "last") {
        const hit = result.matches[0];
        message = queryState.count === 1 && hit
          ? title(subjects) + " · " + result.operation + " match in " + hit.name + " at " + clock(hit.time_ms) + "."
          : title(subjects) + " · " + result.operation + " match in each recording shown.";
      }
    }
    el("libraryMessage").textContent = message;
    el("moreHits").hidden = queryState.next === null;
  } catch (err) {
    if (revision === queryState.revision) el("libraryMessage").textContent = err.message;
  } finally {
    if (revision === queryState.revision) el("moreHits").disabled = false;
  }
}

async function runLibrarySearch(event) {
  event.preventDefault();
  clearLibraryResults();
  el("error").hidden = true;
  const params = new URLSearchParams({min_confidence: el("confidence").value});
  if (el("objectFields").hidden) {
    params.set("question", el("questionText").value.trim());
  } else {
    params.set("label", el("globalLabel").value);
    params.set("operation", el("globalOperation").value);
    if (el("alsoLabel").value) params.set("also_label", el("alsoLabel").value);
  }
  if (el("recordingFilter").value) params.set("video_id", el("recordingFilter").value);
  for (const [input, key] of [["fromTime", "start_ms"], ["toTime", "end_ms"]]) {
    if (el(input).value !== "") params.set(key, Math.round(el(input).valueAsNumber * 1000));
  }
  if (params.has("end_ms") && Number(params.get("end_ms")) < Number(params.get("start_ms"))) {
    el("libraryMessage").textContent = "End time must be at or after start time.";
    el("toTime").focus();
    return;
  }
  queryState.params = params;
  el("libraryMessage").textContent = "Searching…";
  await searchPage();
}

function updateBookmarkButton() {
  const frame = state.frames.find(f => f.time_ms === state.selectedTime);
  const btn = el("saveFrame");
  btn.disabled = !frame || !!frame.saving;
  btn.setAttribute("aria-pressed", String(!!frame?.bookmarked));
  btn.textContent = frame?.bookmarked ? "Remove bookmark" : "Bookmark frame";
}

function bookmarkUrl(videoId, ms) {
  return "/api/videos/" + encodeURIComponent(videoId) + "/frames/" + ms + "/bookmark";
}

function searchMode(question) {
  clearLibraryResults();
  el("error").hidden = true;
  el("objectFields").hidden = question;
  el("questionFields").hidden = !question;
  el("questionText").required = question;
  el("globalLabel").required = !question;
  el("askQuestion").setAttribute("aria-pressed", String(question));
  el("chooseObjects").setAttribute("aria-pressed", String(!question));
  el(question ? "questionText" : "globalLabel").focus();
}

let reviewTarget;

function drawReview(frame) {
  const list = el("reviewList");
  list.replaceChildren();
  const predictions = [...frame.objects, ...(frame.dismissed || [])];
  el("reviewPanel").hidden = !predictions.length;
  for (const prediction of predictions) {
    const row = node("div", undefined, "reviewrow");
    const score = Math.round(prediction.confidence * 100) + "%";
    let description = title(prediction.model_label) + " · " + score;
    if (prediction.corrected) description += prediction.label ? " → " + title(prediction.label) : " · dismissed";
    const edit = node("button", "Edit");
    edit.setAttribute("aria-label", "Edit " + description);
    edit.onclick = () => {
      reviewTarget = { videoId: state.id, ms: frame.time_ms, key: prediction.id };
      el("originalPrediction").textContent = state.video.name + " at " + clock(frame.time_ms)
        + " · Model prediction: " + prediction.model_label + " (" + score + ").";
      const choice = el("reviewChoice");
      choice.replaceChildren(new Option("Use original prediction", "@original"), new Option("Dismiss this detection", "@dismiss"));
      const group = node("optgroup");
      group.label = "Change category";
      group.append(...state.labels.filter(l => l !== prediction.model_label).map(l => new Option(title(l),l)));
      choice.append(group);
      choice.value = prediction.corrected ? (prediction.label || "@dismiss") : "@original";
      el("reviewError").textContent = "";
      el("reviewDialog").showModal();
    };
    row.append(node("span", description), edit);
    list.append(row);
  }
}

async function saveReview(event) {
  event.preventDefault();
  const { videoId, ms, key } = reviewTarget;
  const choice = el("reviewChoice").value;
  const action = choice === "@original" ? "restore" : choice === "@dismiss" ? "dismiss" : "relabel";
  el("saveReview").disabled = true;
  try {
    await api("/api/videos/" + encodeURIComponent(videoId) + "/detections/" + encodeURIComponent(key) + "/review", {
      method: "PUT", headers: {"Content-Type":"application/json"},
      body: JSON.stringify({action, label: action === "relabel" ? choice : null})
    });
    el("reviewDialog").close();
    clearLibraryResults();
    if (state.id === videoId && state.selectedTime === ms) await selectVideo(videoId, ms);
  } catch (err) {
    if (el("reviewDialog").open) el("reviewError").textContent = err.message;
    else showError(err);
  } finally {
    el("saveReview").disabled = false;
  }
}

async function toggleBookmark() {
  const frame = state.frames.find(f => f.time_ms === state.selectedTime);
  if (!frame || frame.saving) return;
  const id = state.id;
  const save = !frame.bookmarked;
  frame.saving = true;
  updateBookmarkButton();
  try {
    await api(bookmarkUrl(id, frame.time_ms), { method: save ? "PUT" : "DELETE" });
    if (state.id === id) {
      const current = state.frames.find(f => f.time_ms === frame.time_ms);
      if (current) current.bookmarked = save;
    }
    if (!el("bookmarksView").hidden) await loadBookmarks();
  } finally {
    frame.saving = false;
    updateBookmarkButton();
  }
}

async function loadBookmarks() {
  const revision = ++bookmarkListRevision;
  const items = await api("/api/bookmarks");
  if (revision !== bookmarkListRevision) return;
  const list = el("bookmarkList");
  list.replaceChildren();
  el("bookmarkMessage").textContent = items.length
    ? items.length + (items.length === 1 ? " saved frame" : " saved frames")
    : "Open an evidence frame and choose Bookmark frame to save it here.";
  for (const item of items) {
    const row = node("div", undefined, "bookmarkrow");
    const description = node("div");
    description.append(node("h3", item.name), node("p", clock(item.time_ms) + " · " + (item.labels || "No detections"), "meta"));
    const actions = node("div", undefined, "rowactions");
    const open = node("button", "Open frame");
    open.onclick = () => openEvidence(item.video_id, item.time_ms).catch(showError);
    const remove = node("button", "Remove", "textbtn");
    remove.setAttribute("aria-label", "Remove bookmark for " + item.name + " at " + clock(item.time_ms));
    remove.onclick = async () => {
      remove.disabled = true;
      try {
        await api(bookmarkUrl(item.video_id, item.time_ms), { method: "DELETE" });
        if (state.id === item.video_id) {
          const frame = state.frames.find(f => f.time_ms === item.time_ms);
          if (frame) frame.bookmarked = false;
          updateBookmarkButton();
        }
        await loadBookmarks();
      } catch (error) {
        remove.disabled = false;
        showError(error);
      }
    };
    actions.append(open, remove);
    row.append(description, actions);
    list.append(row);
  }
}

for (const button of views) button.onclick = () => setView(button.dataset.view);
el("libraryQuery").onsubmit = event => runLibrarySearch(event).catch(err => {
  el("libraryMessage").textContent = err.message;
});
el("libraryQuery").oninput = clearLibraryResults;
el("moreHits").onclick = () => searchPage().catch(showError);
el("saveFrame").onclick = () => toggleBookmark().catch(showError);
el("chooseObjects").onclick = () => searchMode(false);
el("askQuestion").onclick = () => searchMode(true);
el("reviewForm").onsubmit = saveReview;
el("cancelReview").onclick = () => el("reviewDialog").close();
