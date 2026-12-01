const el = (id) => document.getElementById(id);
const state = { id: "", video: null, frames: [], labels: [], selectedTime: null, version: 0, search: 0 };
let pollTimer;

function node(tag, content, className) {
  const item = document.createElement(tag);
  if (content !== undefined) item.textContent = content;
  if (className) item.className = className;
  return item;
}

async function api(path, init) {
  const res = await fetch(path, { cache: "no-store", ...init });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "The request failed. Please try again.");
  }
  return res.status === 204 ? null : res.json();
}

function showError(err) {
  el("error").hidden = false;
  el("error").textContent = err.message;
}

function clock(ms) {
  const seconds = Math.floor(ms / 1000);
  const base = [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, "0")).join(":");
  return ms % 1000 ? base + "." + String(ms % 1000).padStart(3, "0") : base;
}

function title(s) { return s.charAt(0).toUpperCase() + s.slice(1); }
function recordingName(video) { return video.name + (video.replay_available ? " · replays enabled" : ""); }
function url() { return "/api/videos/" + encodeURIComponent(state.id); }

function setReadyRecordings(picker, videos) {
  const ready = videos.filter(video => video.status === "Ready");
  const previous = picker.value;
  picker.replaceChildren(...ready.map(video => new Option(recordingName(video), video.id)));
  const chosen = ready.find(v => v.id === previous) || ready.find(v => v.id === state.id) || ready[0];
  if (chosen) picker.value = chosen.id;
}

async function library(preferred) {
  const videos = await api("/api/videos");
  updateRecordingFilter(videos);
  const list = el("library");
  list.replaceChildren(...videos.map(v => new Option(recordingName(v), v.id)));
  const selected = videos.find(v => v.id === preferred) || videos[0];
  el("empty").hidden = !!selected;
  el("active").hidden = !selected;
  if (selected) {
    list.value = selected.id;
    await selectVideo(selected.id);
  } else {
    state.version++;
    state.id = "";
    clearTimeout(pollTimer);
  }
}

async function selectVideo(id, initialMs = null) {
  clearTimeout(pollTimer);
  const version = ++state.version;
  state.search++;
  state.id = id;
  state.frames = [];
  state.selectedTime = null;
  el("saveItem").disabled = true;
  el("editContext").disabled = true;
  updateBookmarkButton();
  el("error").hidden = true;
  el("results").hidden = true;
  el("jobMessage").hidden = true;
  el("answer").replaceChildren();
  el("capture").replaceChildren();
  const base = url();

  async function refresh() {
    const v = await api(base);
    if (version !== state.version) return;
    state.video = v;
    drawRecordingContext(v);
    if (el("library").value === v.id) el("library").selectedOptions[0].text = recordingName(v);
    renderProcessingDetails(v);
    el("status").textContent = v.status;
    const duration = v.duration_ms ? "  ·  " + (v.duration_ms / 1000).toFixed(1) + "s video" : "";
    el("stats").textContent = v.sampled + " frames analyzed  ·  " + v.detections + " model detections" + duration;
    if (v.status !== "Ready") {
      el("jobMessage").hidden = false;
      el("jobMessage").textContent = v.error || (v.status === "Queued"
        ? "Waiting for the local detector." : "Reading video frames and saving detections…");
      if (v.status !== "Failed") pollTimer = setTimeout(() => refresh().catch(showError), 450);
      return;
    }
    const frames = await api(base + "/timeline");
    if (version !== state.version) return;
    state.frames = frames;
    el("jobMessage").hidden = true;
    el("results").hidden = false;
    const found = new Set(frames.flatMap(f => f.objects.map(o => o.label)));
    const select = el("label");
    select.replaceChildren();
    for (const [groupName, labels] of [
      ["Detected in this video", [...found].sort()],
      ["Other supported objects", state.labels.filter(l => !found.has(l))]
    ]) {
      if (!labels.length) continue;
      const group = node("optgroup");
      group.label = groupName;
      group.append(...labels.map(l => new Option(title(l), l)));
      select.append(group);
    }
    const first = frames.find(f => f.time_ms === initialMs) || frames.find(f => f.objects.length) || frames[0];
    if (first?.objects.length) select.value = first.objects[0].label;
    drawTimeline();
    if (first) showFrame(first.time_ms);
  }
  await refresh();
}

function drawTimeline() {
  const tbody = el("timeline");
  tbody.replaceChildren();
  for (const frame of state.frames) {
    const row = node("tr");
    row.dataset.time = frame.time_ms;
    row.append(node("td", clock(frame.time_ms), "time"));
    const names = node("td");
    const counts = new Map();
    for (const o of frame.objects) counts.set(o.label, (counts.get(o.label) || 0) + 1);
    if (!counts.size) names.append(node("span", "No detections", "meta"));
    for (const [label, n] of counts) names.append(node("span", title(label) + (n > 1 ? " ×" + n : ""), "tag"));
    const cell = node("td");
    const view = node("button", "View", "textbtn");
    view.setAttribute("aria-label", "View frame at " + clock(frame.time_ms));
    view.onclick = () => showFrame(frame.time_ms);
    cell.append(view);
    row.append(names, cell);
    tbody.append(row);
  }
}

function showFrame(ms, focusLabel, minConfidence = 0, trackFocus = null) {
  const frame = state.frames.find(f => f.time_ms === ms);
  if (!frame) return;
  state.selectedTime = ms;
  el("saveItem").disabled = false;
  el("replayTools").hidden = false;
  el("playReplay").hidden = !state.video.replay_available;
  el("replayHint").textContent = state.video.replay_available ? "Up to 2 seconds on either side of this frame." :
    "Frames only. To replay footage, add the original again and choose to keep it.";
  updateBookmarkButton();
  drawReview(frame);
  el("stamp").textContent = clock(ms);
  el("caption").textContent = state.video.name + "  ·  " + frame.objects.length +
    (frame.objects.length === 1 ? " detection" : " detections");
  const focus = new Set(Array.isArray(focusLabel) ? focusLabel : [focusLabel]);
  let objects = frame.objects.filter(o => (!focusLabel || focus.has(o.label)) && o.confidence >= minConfidence);
  if (trackFocus) objects = trackFocus.box ? [trackFocus] : objects.filter(o => o.id === trackFocus.id);
  const alt = "Frame at " + clock(ms) + (objects.length ? " showing " +
    (trackFocus?.name || [...new Set(objects.map(o => o.label))].join(", ")) : " with no qualifying detections");
  if (trackFocus) {
    el("caption").textContent = state.video.name + " · " + trackFocus.name +
      (trackFocus.box ? " · confirmed sighting" : objects.length ? " matched" : " unmatched at this sample");
  }
  renderCapture(el("capture"), url() + "/frames/" + ms, alt, objects, o => trackFocus ? trackFocus.name :
    title(o.label) + (o.corrected ? " · reviewed" : " " + Math.round(o.confidence * 100) + "%"),
    trackFocus?.box ? null : o => startFrameSighting(o.id));
  for (const row of el("timeline").rows) row.classList.toggle("selected", Number(row.dataset.time) === ms);
}

function renderCapture(capture, src, alt, objects, describe, selectObject = null) {
  const image = node("img");
  image.alt = alt;
  image.onload = () => {
    if (capture.firstChild !== image) return;
    for (const o of objects) {
      const [x1, y1, x2, y2] = o.box;
      const box = node(selectObject ? "button" : "div", undefined, "box");
      if (selectObject) {
        box.type = "button";
        box.setAttribute("aria-label", "Name this object · " + describe(o));
        box.style.zIndex = 1 + Math.round(100 * (1 - (x2-x1)*(y2-y1)));
        box.onclick = () => selectObject(o);
      }
      Object.assign(box.style, { left: x1*100+"%", top: y1*100+"%",
        width: (x2-x1)*100+"%", height: (y2-y1)*100+"%" });
      box.dataset.detection = o.id;
      box.append(node("span", describe(o)));
      capture.append(box);
    }
  };
  capture.replaceChildren(image);
  image.src = src;
}

async function find(event) {
  event.preventDefault();
  const ticket = ++state.search;
  const label = el("label").value;
  const operation = el("operation").value;
  const params = new URLSearchParams({ label, operation });
  const result = await api(url() + "/search?" + params);
  if (state.search !== ticket) return;
  const panel = node("div", undefined, "answerbox");
  const times = result.times_ms;
  if (!times.length) {
    panel.append(node("p", "No " + label + " was detected in the analyzed frames."));
    state.selectedTime = null;
    el("saveItem").disabled = true;
    el("replayTools").hidden = true;
    updateBookmarkButton();
    el("reviewPanel").hidden = true;
    el("capture").replaceChildren(node("span", "No matching evidence frame", "noimage"));
    el("stamp").textContent = "";
    el("caption").textContent = state.video.name;
    for (const row of el("timeline").rows) row.classList.remove("selected");
  } else {
    const message = operation === "all"
      ? title(label) + " was detected in " + times.length + (times.length === 1 ? " sampled frame." : " sampled frames.")
      : title(label) + " was " + operation + " detected at " + clock(times[0]) + ".";
    panel.append(node("p", message));
    for (const ms of times) {
      const btn = node("button", clock(ms));
      btn.setAttribute("aria-label", "Show " + label + " evidence at " + clock(ms));
      btn.onclick = () => showFrame(ms, label);
      panel.append(btn);
    }
    showFrame(times[0], label);
  }
  el("answer").replaceChildren(panel);
}

function openUpload() {
  el("uploadForm").reset();
  el("uploadError").textContent = "";
  el("uploadDialog").showModal();
}

async function addVideo(isDemo) {
  const file = el("videoFile").files[0];
  if (!isDemo && !file) return;
  const buttons = ["analyze", "useDemo", "dialogDemo"];
  buttons.forEach(id => el(id).disabled = true);
  try {
    const data = new FormData();
    const details = readContext("uploadPlace", "uploadCaptured");
    if (details.place) data.set("place", details.place);
    if (details.captured_at_ms !== null) data.set("captured_at_ms", details.captured_at_ms);
    if (!isDemo) data.set("file", file);
    const keep = el("uploadDialog").open && el("keepSource").checked;
    const endpoint = (isDemo ? "/api/demo" : "/api/videos") + "?keep_source=" + keep;
    const result = await api(endpoint, { method: "POST", body: data });
    if (el("uploadDialog").open) el("uploadDialog").close();
    setView("recording");
    clearLibraryResults();
    await library(result.id);
  } catch (err) {
    if (el("uploadDialog").open) el("uploadError").textContent = err.message;
    else showError(err);
  } finally {
    buttons.forEach(id => el(id).disabled = false);
  }
}

el("openUpload").onclick = el("emptyUpload").onclick = openUpload;
el("closeUpload").onclick = () => el("uploadDialog").close();
el("useDemo").onclick = () => { openUpload(); el("dialogDemo").focus(); };
el("dialogDemo").onclick = () => addVideo(true);
el("uploadForm").onsubmit = event => { event.preventDefault(); addVideo(false); };
el("library").onchange = event => selectVideo(event.target.value).catch(showError);
el("query").onsubmit = event => find(event).catch(showError);
el("label").onchange = el("operation").onchange = () => { state.search++; el("answer").replaceChildren(); };
el("remove").onclick = () => {
  el("deleteText").textContent = 'Remove “' + el("library").selectedOptions[0].text + '” from this library, including its frames, detections, labels and any retained footage?';
  el("deleteDialog").showModal();
};
el("keep").onclick = () => el("deleteDialog").close();
el("confirmDelete").onclick = async () => {
  try {
    await api(url(), { method: "DELETE" });
    el("deleteDialog").close();
    clearLibraryResults();
    await library();
  } catch (err) {
    el("deleteDialog").close();
    showError(err);
  }
};

async function start() {
  const info = await api("/api/info");
  state.labels = info.labels;
  el("evalObject").replaceChildren(...info.labels.map(label => new Option(title(label), label)));
  el("evalObject").value = "cup";
  el("globalLabel").replaceChildren(...info.labels.map(label => new Option(title(label), label)));
  el("alsoLabel").append(...info.labels.map(label => new Option(title(label), label)));
  el("globalLabel").value = "cup";
  await library();
}
document.addEventListener("DOMContentLoaded", () => start().catch(showError));
