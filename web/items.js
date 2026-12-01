const formatSeen = new Intl.DateTimeFormat(undefined, {
  year: "numeric", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  second: "2-digit", timeZoneName: "short"
});

function localInputTime(ms) {
  if (ms == null) return "";
  const d = new Date(ms);
  return new Date(ms - d.getTimezoneOffset() * 60000).toISOString().slice(0, 23);
}

function readContext(placeId, timeId, previousMs = null) {
  const field = el(timeId);
  let ms = null;
  if (field.validity.badInput) throw new Error("Enter a complete capture date and time.");
  if (field.value) {
    // Preserve an unchanged instant during a fall-back hour, which occurs twice locally.
    ms = previousMs !== null && field.valueAsNumber === Date.parse(localInputTime(previousMs) + "Z")
      ? previousMs : new Date(field.value).getTime();
    if (!Number.isFinite(ms) || field.valueAsNumber !== ms - new Date(ms).getTimezoneOffset() * 60000)
      throw new Error("Choose a capture time that exists in your local time zone.");
  }
  return { place: el(placeId).value.trim() || null, captured_at_ms: ms };
}

function drawRecordingContext(v) {
  el("editContext").disabled = false;
  el("contextSummary").textContent = (v.place || "Place unknown") + " · " +
    (v.captured_at_ms == null ? "Capture time unknown" : "Filmed " + formatSeen.format(v.captured_at_ms));
}

let editingRecording;
el("editContext").onclick = () => {
  editingRecording = state.video;
  el("contextRecording").textContent = editingRecording.name;
  el("contextPlace").value = editingRecording.place || "";
  el("contextCaptured").value = localInputTime(editingRecording.captured_at_ms);
  el("contextError").textContent = "";
  el("contextDialog").showModal();
};
el("cancelContext").onclick = () => el("contextDialog").close();
el("contextForm").onsubmit = async event => {
  event.preventDefault();
  const v = editingRecording;
  el("saveContext").disabled = true;
  try {
    const data = readContext("contextPlace", "contextCaptured", v.captured_at_ms);
    await api("/api/videos/" + encodeURIComponent(v.id) + "/context", {
      method: "PUT", headers: {"Content-Type":"application/json"}, body: JSON.stringify(data)
    });
    if (state.video?.id === v.id) {
      Object.assign(state.video, data);
      drawRecordingContext(state.video);
    }
    clearLibraryResults();
    el("contextDialog").close();
  } catch (err) { el("contextError").textContent = err.message; }
  finally { el("saveContext").disabled = false; }
};

let marking = null;

function startFrameSighting(detectionId) {
  const frame = state.frames.find(f => f.time_ms === state.selectedTime);
  if (frame) openSighting(state.id, state.video.name, frame.time_ms, frame.objects, detectionId);
}
el("saveItem").onclick = () => startFrameSighting();

function openSighting(videoId, name, ms, objects, detectionId) {
  const target = { videoId, ms, objects, manualBox: null, anchor: null, pointer: null };
  marking = target;
  el("sightingForm").reset();
  el("sightingError").textContent = "";
  el("sightingSource").textContent = name + " · " + clock(ms);
  const region = el("sightingRegion");
  region.replaceChildren(...objects.map((o, i) => new Option(title(o.label) + " · box " + (i+1), o.id)),
    new Option("Draw a box", "manual"));
  region.value = detectionId || objects[0]?.id || "manual";
  el("sightingImage").src = "/api/videos/" + encodeURIComponent(videoId) + "/frames/" + ms;
  el("knownItems").replaceChildren();
  api("/api/items").then(items => {
    if (marking === target) el("knownItems").replaceChildren(...items.map(item => new Option(item.name, item.name)));
  }).catch(err => { if (marking === target) el("sightingError").textContent = err.message; });
  updateRegion();
  el("sightingDialog").showModal();
}

function drawBox(box) {
  const mark = el("sightingBox");
  mark.hidden = !box;
  if (box) Object.assign(mark.style, { left: box[0]*100+"%", top: box[1]*100+"%",
    width: (box[2]-box[0])*100+"%", height: (box[3]-box[1])*100+"%" });
}
function updateRegion() {
  const id = el("sightingRegion").value;
  marking.anchor = marking.pointer = null;
  el("drawHint").hidden = id !== "manual";
  el("sightingCanvas").classList.toggle("drawing", id === "manual");
  drawBox(id === "manual" ? marking.manualBox : marking.objects.find(o => o.id === id)?.box);
}
el("sightingRegion").onchange = updateRegion;

const drawing = el("sightingCanvas");
function point(event) {
  const bounds = el("sightingImage").getBoundingClientRect();
  const clamp = v => Math.max(0, Math.min(1, v));
  return [clamp((event.clientX-bounds.left)/bounds.width), clamp((event.clientY-bounds.top)/bounds.height)];
}
function rectangle(a, b) {
  return [Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])];
}
drawing.onpointerdown = event => {
  if (!marking || el("sightingRegion").value !== "manual" || marking.pointer !== null ||
      event.button !== 0 || !el("sightingImage").naturalWidth) return;
  const position = point(event);
  marking.anchor = marking.anchor || position;
  marking.pointer = event.pointerId;
  marking.manualBox = null;
  drawing.setPointerCapture(event.pointerId);
  drawBox(rectangle(marking.anchor, position));
};
drawing.onpointermove = event => {
  if (marking?.anchor && (marking.pointer === null || marking.pointer === event.pointerId))
    drawBox(rectangle(marking.anchor, point(event)));
};
drawing.onpointerup = event => {
  if (!marking || marking.pointer !== event.pointerId) return;
  const box = rectangle(marking.anchor, point(event));
  marking.pointer = null;
  if (box[2]-box[0] > 0.002 && box[3]-box[1] > 0.002) {
    marking.manualBox = box;
    marking.anchor = null;
    el("sightingError").textContent = "";
  }
  drawBox(box);
};
drawing.onpointercancel = () => { if (marking) updateRegion(); };
el("sightingDialog").onclose = () => { marking = null; };
el("closeSighting").onclick = el("cancelSighting").onclick = () => el("sightingDialog").close();

el("sightingForm").onsubmit = async event => {
  event.preventDefault();
  const target = marking, id = el("sightingRegion").value, name = el("sightingName").value.trim();
  if (!name || (id === "manual" && !target.manualBox)) {
    el("sightingError").textContent = !name ? "Enter an item name." : "Mark two opposite corners of the item.";
    return;
  }
  el("confirmSighting").disabled = true;
  try {
    const data = id === "manual" ? { name, box: target.manualBox } : { name, detection_id: id };
    const result = await api("/api/videos/" + encodeURIComponent(target.videoId) + "/frames/" + target.ms + "/items", {
      method: "PUT", headers: {"Content-Type":"application/json"}, body: JSON.stringify(data)
    });
    clearLibraryResults();
    if (marking === target) {
      el("sightingDialog").close();
      selectedItemId = result.id;
      setView("items");
    }
  } catch (err) { if (marking === target) el("sightingError").textContent = err.message; }
  finally { el("confirmSighting").disabled = false; }
};

let itemsRevision = 0, selectedItemId = "";

function sightingText(s) {
  return (s.place || "Place unknown") + " · " +
    (s.seen_at_ms == null ? "Capture time unknown" : formatSeen.format(s.seen_at_ms));
}

function itemPreview(panel, item, s, heading) {
  const head = node("div", undefined, "cardhead");
  head.append(node("h3",heading), node("span",clock(s.time_ms),"stamp"));
  const stage = node("div", undefined, "stage"), capture = node("div",undefined,"capture");
  stage.append(capture);
  const annotation = {id:item.id, name:item.name, box:s.box};
  renderCapture(capture, "/api/videos/" + encodeURIComponent(s.video_id) + "/frames/" + s.time_ms,
    item.name + " in " + s.recording + " at " + clock(s.time_ms), [annotation], () => item.name);
  const foot = node("div",undefined,"framefoot"), text = node("div");
  text.append(node("strong",sightingText(s)), node("p",s.recording,"meta"));
  const open = node("button","Open evidence");
  open.onclick = () => openEvidence(s.video_id, s.time_ms, null, 0, annotation).catch(showError);
  foot.append(text,open);
  panel.replaceChildren(head,stage,foot);
}

function unknownTimes(count) {
  return count ? count + (count === 1 ? " sighting has" : " sightings have") + " no capture time." : "";
}

async function loadItems() {
  const rev = ++itemsRevision;
  el("itemsContent").hidden = true;
  el("itemsStatus").textContent = "Loading items…";
  const all = await api("/api/items");
  if (rev !== itemsRevision) return;
  const picker = el("personalItem");
  picker.replaceChildren(...all.map(i => new Option(i.name + " (" + i.sightings + ")", i.id)));
  if (all.some(i => i.id === selectedItemId)) picker.value = selectedItemId;
  picker.disabled = !all.length;
  if (!all.length) {
    selectedItemId = "";
    el("itemsStatus").textContent = "Open a recording and select Save item sighting to name an object.";
    return;
  }
  await loadHistory();
}

async function loadHistory() {
  const rev = ++itemsRevision, id = el("personalItem").value;
  selectedItemId = id;
  el("itemsContent").hidden = true;
  el("itemsStatus").textContent = "Loading sightings…";
  const item = await api("/api/items/" + id);
  if (rev !== itemsRevision) return;
  el("itemsStatus").textContent = "";
  const rows = item.sightings, first = rows[0];
  if (!first) return;
  el("itemsContent").hidden = false;
  const unknown = rows.filter(s => s.seen_at_ms == null).length;
  const tied = first.seen_at_ms != null && rows[1]?.seen_at_ms === first.seen_at_ms;
  el("itemChronology").textContent = [tied ? "Multiple sightings share the latest capture time." : "",
    unknownTimes(unknown)].filter(Boolean).join(" ");
  const list = el("itemHistory");
  list.replaceChildren();
  for (const s of rows) {
    const row = node("div",undefined,"item-row"), choose = node("button",undefined,"item-choice");
    choose.append(node("strong",sightingText(s)), node("span",s.recording + " · " + clock(s.time_ms),"meta"));
    choose.setAttribute("aria-pressed", "false");
    choose.onclick = () => {
      for (const b of list.querySelectorAll(".item-choice")) b.setAttribute("aria-pressed", String(choose === b));
      let heading = "Confirmed sighting";
      if (s.seen_at_ms != null && s.seen_at_ms === first.seen_at_ms)
        heading = unknown ? "Latest dated sighting" : "Last seen";
      itemPreview(el("itemPreview"), item, s, heading);
    };
    const remove = node("button","Remove","textbtn danger");
    remove.setAttribute("aria-label", "Remove sighting in " + s.recording + " at " + clock(s.time_ms));
    remove.onclick = async () => {
      remove.disabled = true;
      try {
        await api("/api/videos/" + s.video_id + "/frames/" + s.time_ms + "/items/" + id, {method:"DELETE"});
        clearLibraryResults();
        if (rev === itemsRevision) await loadItems();
      } catch (err) { remove.disabled = false; showError(err); }
    };
    row.append(choose,remove);
    list.append(row);
  }
  list.querySelector(".item-choice").click();
}
el("personalItem").onchange = () => loadHistory().catch(showError);

function showItemAnswer(result) {
  const item = result.item, panel = el("libraryHits");
  panel.replaceChildren();
  const lines = [];
  if (result.matches.length) {
    lines.push((result.undated ? "Latest dated sighting of " : "Last confirmed sighting of ") + item.name + ".");
    if (result.matches.length > 1) lines.push("These sightings share the latest capture time.");
    for (const s of result.matches) {
      const card = node("section",undefined,"eval-sample answer-sighting");
      itemPreview(card,item,s,item.name);
      panel.append(card);
    }
  } else lines.push(result.total ? "Add a recording capture time to determine the latest sighting." :
    "No confirmed sightings of " + item.name + " match these filters.");
  if (result.undated) lines.push(unknownTimes(result.undated));
  el("libraryMessage").textContent = lines.join(" ");
  const history = node("button", "View item history", "textbtn");
  history.onclick = () => { selectedItemId = item.id; setView("items"); };
  panel.append(history);
  el("moreHits").hidden = true;
}
