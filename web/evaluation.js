let replayRequest, replayUrl;

el("playReplay").onclick = async () => {
  const ms = state.selectedTime;
  const start = Math.max(0, ms - 2000), end = Math.min(state.video.duration_ms, ms + 2000);
  const controller = new AbortController();
  replayRequest = controller;
  el("replayRange").textContent = state.video.name + " · " + clock(start) + " – " + clock(end) + " · Silent replay";
  el("replayStatus").textContent = "Preparing clip…";
  el("replayVideo").hidden = true;
  el("replayDialog").showModal();
  try {
    const response = await fetch(url() + "/frames/" + ms + "/replay", { signal: controller.signal, cache: "no-store" });
    if (!response.ok) throw new Error((await response.json()).detail || "Could not load this replay.");
    const clip = await response.blob();
    if (controller.signal.aborted) return;
    replayUrl = URL.createObjectURL(clip);
    const video = el("replayVideo");
    video.src = replayUrl;
    video.hidden = false;
    el("replayStatus").textContent = "";
    video.play().catch(() => {});
  } catch (error) {
    if (!controller.signal.aborted) el("replayStatus").textContent = error.message;
  }
};
el("replayVideo").onerror = () => {
  if (replayUrl) el("replayStatus").textContent = "The browser could not play this MP4 clip.";
};
el("closeReplay").onclick = () => el("replayDialog").close();
el("replayDialog").onclose = () => {
  replayRequest?.abort();
  const video = el("replayVideo");
  video.pause();
  video.removeAttribute("src");
  video.load();
  if (replayUrl) URL.revokeObjectURL(replayUrl);
  replayUrl = null;
};

let evalRevision = 0, evalIndex = 0, evalData = null;
const outcomeNames = { tp: "Correct detection", tn: "Correct absence", fp: "False alarm", fn: "Missed object" };

async function openEvaluation() {
  const revision = ++evalRevision;
  el("evalContent").hidden = true;
  el("evalStatus").textContent = "Loading recordings…";
  const videos = await api("/api/videos");
  if (revision !== evalRevision) return;
  const picker = el("evalRecording");
  const previous = picker.value;
  setReadyRecordings(picker, videos);
  await loadEvaluation(picker.value === previous ? evalIndex : 0);
}

async function loadEvaluation(index = 0) {
  const revision = ++evalRevision;
  const id = el("evalRecording").value, label = el("evalObject").value;
  evalData = null;
  el("evalContent").hidden = true;
  if (!id || !label) {
    el("evalStatus").textContent = "Add a video and finish analysis to start labeling frames.";
    return;
  }
  el("evalStatus").textContent = "Loading sampled frames…";
  const data = await api("/api/videos/" + encodeURIComponent(id) + "/evaluation?" + new URLSearchParams({ label }));
  if (revision !== evalRevision) return;
  evalData = data;
  evalIndex = Math.min(index, data.frames.length - 1);
  el("evalStatus").textContent = data.frames.length ? "" : "This recording has no sampled frames.";
  if (!data.frames.length) return;
  el("evalContent").hidden = false;
  drawEvaluationFrame();
  el("evalCoverage").textContent = data.labeled + " of " + data.frames.length + " frames labeled. Only labeled frames count.";
  const percent = value => value === null ? "—" : Math.round(100 * value) + "%";
  const metrics = [
    ["Precision", percent(data.precision), "Of labeled frames with a detection, the share marked present"],
    ["Recall", percent(data.recall), "Of frames marked present, the share with a detection"],
    ["Correct detections", data.counts.tp], ["Missed objects", data.counts.fn],
    ["False alarms", data.counts.fp], ["Correct absences", data.counts.tn]
  ];
  el("evalMetrics").replaceChildren(...metrics.map(([name, value, hint]) => {
    const item = node("div");
    item.append(node("dt", name), node("dd", value));
    if (hint) item.title = hint;
    return item;
  }));
  drawExamples();
}

function drawEvaluationFrame() {
  const frame = evalData.frames[evalIndex], label = el("evalObject").value;
  const image = el("evalImage");
  const path = "/api/videos/" + encodeURIComponent(el("evalRecording").value) + "/frames/" + frame.time_ms;
  el("evalTime").textContent = clock(frame.time_ms);
  el("evalPosition").textContent = "Frame " + (evalIndex + 1) + " of " + evalData.frames.length;
  el("evalPrev").disabled = evalIndex === 0;
  el("evalNext").disabled = evalIndex === evalData.frames.length - 1;
  el("evalPrompt").textContent = "Is “" + label + "” visible in this frame?";
  el("evalPresent").setAttribute("aria-pressed", String(frame.present === true));
  el("evalAbsent").setAttribute("aria-pressed", String(frame.present === false));
  el("evalClear").disabled = frame.present === null;
  el("evalVerdict").textContent = frame.present === null ? "Awaiting your label." :
    "Your label reads " + (frame.present ? "present" : "absent") + ". Model result · " + outcomeNames[frame.outcome];
  image.alt = "Reference frame at " + clock(frame.time_ms);
  const allowLabel = enabled => {
    el("evalPresent").disabled = el("evalAbsent").disabled = !enabled;
  };
  image.onload = () => allowLabel(true);
  image.onerror = () => { allowLabel(false); el("evalVerdict").textContent = "The frame image could not be loaded."; };
  if (image.getAttribute("src") !== path) {
    allowLabel(false);
    image.src = path;
  } else allowLabel(image.complete && image.naturalWidth > 0);
}

function drawExamples() {
  const filter = el("evalOutcome").value, items = [];
  evalData?.frames.forEach((frame, index) => {
    if (!(filter === "errors" ? ["fp", "fn"].includes(frame.outcome) : frame.outcome === filter)) return;
    const button = node("button", clock(frame.time_ms) + " · " + outcomeNames[frame.outcome]);
    button.onclick = () => { evalIndex = index; drawEvaluationFrame(); el("evalPrompt").scrollIntoView({block: "nearest"}); };
    items.push(button);
  });
  if (!items.length) items.push(node("span", "No labeled frames in this group.", "meta"));
  el("evalExamples").replaceChildren(...items);
}

async function saveFrameLabel(present) {
  const revision = ++evalRevision;
  const index = evalIndex;
  const time = evalData.frames[index].time_ms;
  const id = encodeURIComponent(el("evalRecording").value), label = encodeURIComponent(el("evalObject").value);
  for (const key of ["Present", "Absent", "Clear", "Prev", "Next"]) el("eval" + key).disabled = true;
  el("evalExamples").inert = true;
  try {
    const options = present === null ? { method: "DELETE" } : {
      method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ present })
    };
    await api("/api/videos/" + id + "/frames/" + time + "/labels/" + label, options);
    if (revision === evalRevision) await loadEvaluation(index);
  } catch (error) {
    if (revision === evalRevision && evalData) drawEvaluationFrame();
    throw error;
  } finally {
    el("evalExamples").inert = false;
  }
}

el("evalRecording").onchange = el("evalObject").onchange = () => loadEvaluation().catch(showError);
el("evalPrev").onclick = () => { evalIndex--; drawEvaluationFrame(); };
el("evalNext").onclick = () => { evalIndex++; drawEvaluationFrame(); };
el("evalPresent").onclick = () => saveFrameLabel(true).catch(showError);
el("evalAbsent").onclick = () => saveFrameLabel(false).catch(showError);
el("evalClear").onclick = () => saveFrameLabel(null).catch(showError);
el("evalOutcome").onchange = drawExamples;
