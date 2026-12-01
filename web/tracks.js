const tracking = { revision: 0, recording: "", times: [], tracks: [], selected: null, hits: new Map() };

function clearTracks(message) {
  el("trackContent").hidden = true;
  el("trackStatus").textContent = message;
  for (const id of ["trackCategory", "trackPicker"]) {
    el(id).replaceChildren();
    el(id).disabled = true;
  }
}

async function openTracks() {
  const revision = ++tracking.revision;
  el("trackContent").hidden = true;
  el("trackStatus").textContent = "Loading recordings…";
  const videos = await api("/api/videos");
  if (revision !== tracking.revision) return;
  setReadyRecordings(el("trackRecording"), videos);
  await loadTracks();
}

async function loadTracks() {
  const revision = ++tracking.revision;
  const recording = el("trackRecording").value;
  const same = recording === tracking.recording;
  const previousCategory = same && el("trackCategory").value;
  const previousTrack = same && tracking.selected?.id;
  const previousTime = el("trackSample").value;
  clearTracks(recording ? "Linking sampled detections…" : "Analyze a recording to see its object tracks.");
  if (!recording) return;
  const data = await api("/api/videos/" + encodeURIComponent(recording) + "/tracks");
  if (revision !== tracking.revision) return;
  tracking.recording = recording;
  tracking.times = data.sample_times_ms;
  tracking.tracks = data.tracks;
  tracking.selected = null;
  if (!data.tracks.length) {
    el("trackStatus").textContent = "This recording has no detections available to track.";
    return;
  }
  el("trackStatus").textContent = "";
  const categories = [...new Set(data.tracks.map(track => track.label))].sort();
  const category = el("trackCategory");
  category.replaceChildren(...categories.map(label => new Option(title(label), label)));
  if (categories.includes(previousCategory)) category.value = previousCategory;
  category.disabled = false;
  selectTrackCategory(previousTrack, previousTime);
  el("trackContent").hidden = false;
}

function selectTrackCategory(preferredId, previousTime) {
  const options = tracking.tracks.filter(track => track.label === el("trackCategory").value);
  const picker = el("trackPicker");
  picker.replaceChildren(...options.map(track => new Option(
    title(track.label) + " " + track.number + " · first seen " + clock(track.sightings[0].time_ms), track.id)));
  picker.disabled = false;
  if (options.some(track => track.id === preferredId)) picker.value = preferredId;
  selectTrack(picker.value === preferredId ? previousTime : null);
}

function selectTrack(preferredTime) {
  const track = tracking.tracks.find(item => item.id === el("trackPicker").value);
  tracking.selected = track;
  tracking.hits = new Map(track.sightings.map(hit => [hit.time_ms, hit]));
  const times = tracking.times, sample = el("trackSample");
  sample.replaceChildren(...times.map(ms => new Option(clock(ms), ms)));
  const first = track.sightings[0].time_ms, last = track.sightings.at(-1).time_ms;
  sample.value = preferredTime != null && times.includes(Number(preferredTime)) ? preferredTime : first;
  el("trackName").textContent = title(track.label) + " " + track.number;
  const count = track.sightings.length;
  el("trackSummary").textContent = count + (count === 1 ? " matched sample" : " matched samples") +
    " · " + clock(first) + (last !== first ? " – " + clock(last) : "");
  const marks = times.map(ms => {
    const mark = node("span", undefined, tracking.hits.has(ms) ? "matched" : "");
    mark.style.left = (100 * (ms - times[0]) / (times.at(-1) - times[0] || 1)) + "%";
    return mark;
  });
  el("trackMarks").replaceChildren(...marks);
  el("trackScaleStart").textContent = clock(times[0]);
  el("trackScaleEnd").textContent = times.length > 1 ? clock(times.at(-1)) : "";
  const events = el("trackEvents");
  events.replaceChildren();
  function event(description, ms) {
    const row = node("li"), button = node("button", clock(ms), "textbtn time");
    button.setAttribute("aria-label", description + " at " + clock(ms));
    button.onclick = () => { sample.value = ms; drawTrackSample(); };
    row.append(node("span", description), button);
    events.append(row);
  }
  track.runs.forEach((run, i) => {
    const start = i === 0 ? "First seen" :
      (track.runs[i - 1].end === "sampling_gap" ? "Next sampled sighting" : "Seen again");
    event(start, run.first_ms);
    if (run.first_ms !== run.last_ms) event("Last seen in this interval", run.last_ms);
    if (run.end === "unmatched_sample") event("First sample without a match", run.next_ms);
    if (run.end === "recording_end") events.append(node("li", "Still matched at the final sample.", "meta"));
    if (run.end === "sampling_gap") events.append(node("li", "Sampling gap before the next sighting.", "meta"));
  });
  drawTrackSample();
}

function drawTrackSample() {
  const sample = el("trackSample"), ms = Number(sample.value);
  const hit = tracking.hits.get(ms), name = el("trackName").textContent;
  el("trackSaveItem").disabled = !hit;
  const status = hit ? "Matched in this frame" : "No match for this track";
  el("trackTime").textContent = clock(ms);
  el("trackMatch").textContent = status;
  const objects = hit ? [{ id: hit.detection_id, box: hit.box }] : [];
  renderCapture(el("trackCapture"), "/api/videos/" + encodeURIComponent(tracking.recording) + "/frames/" + ms,
    name + " at " + clock(ms) + " · " + status, objects, () => name);
  el("trackPrev").disabled = sample.selectedIndex === 0;
  el("trackNext").disabled = sample.selectedIndex === tracking.times.length - 1;
  const marks = el("trackMarks");
  marks.querySelector(".current")?.classList.remove("current");
  marks.children[sample.selectedIndex].classList.add("current");
}

el("trackRecording").onchange = () => loadTracks().catch(showError);
el("trackCategory").onchange = () => selectTrackCategory();
el("trackPicker").onchange = () => selectTrack();
el("trackSample").onchange = drawTrackSample;
el("trackSaveItem").onclick = () => {
  const ms = Number(el("trackSample").value), hit = tracking.hits.get(ms);
  if (hit) openSighting(tracking.recording, el("trackRecording").selectedOptions[0].text, ms,
    [{id: hit.detection_id, label: tracking.selected.label, box: hit.box}], hit.detection_id);
};
el("trackPrev").onclick = () => { el("trackSample").selectedIndex--; drawTrackSample(); };
el("trackNext").onclick = () => { el("trackSample").selectedIndex++; drawTrackSample(); };
el("trackEvidence").onclick = () => {
  const ms = Number(el("trackSample").value);
  const focus = { id: tracking.hits.get(ms)?.detection_id, name: el("trackName").textContent };
  openEvidence(tracking.recording, ms, tracking.selected.label, 0, focus).catch(showError);
};
