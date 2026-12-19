"use strict";
const $ = id => document.getElementById(id);
const TOKEN = document.querySelector('meta[name="token"]').content;
const CHARS_PER_SECOND = 14;            // only used to estimate sentences not yet synthesized
const AHEAD = 6;                        // sentences synthesized ahead of the playhead
const PLAY_ICON = "\u25B6\uFE0E", PAUSE_ICON = "\u23F8\uFE0E";

const saved = JSON.parse(localStorage.getItem("narratune") || "{}");
const prefs = Object.assign({ engine: "supertonic", voices: {}, emotions: true, mood: "auto", strength: 1,
  rate: 1, volume: 1, loop: "off", shuffle: false, advance: true, last: null }, saved);
const store = () => localStorage.setItem("narratune", JSON.stringify(prefs));

const THEMES = ["system", "light", "dark"];
function showTheme() {
  const theme = THEMES.includes(prefs.theme) ? prefs.theme : "system";
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  const button = document.getElementById("theme-btn");
  button.title = `Theme: ${theme} (click to change)`;
  button.setAttribute("aria-label", button.title);
}
document.getElementById("theme-btn").onclick = () => {
  prefs.theme = THEMES[(Math.max(0, THEMES.indexOf(prefs.theme)) + 1) % THEMES.length];
  store();
  showTheme();
};
showTheme();

let state = { items: [], engines: [], moods: [], dictionary: {}, jobs: [] };
let item = null;                        // the open item, with its sentences
let index = 0;                          // current sentence
let playing = false;
let request = 0;                        // bumps on every jump so stale responses are ignored
let clips = new Map();                  // sentence index -> Promise of {url, duration, mood}
let durations = [];                     // known or estimated seconds per sentence
let sleepAt = null, sleepChapter = null, lastSave = 0, seeking = false;

const players = [new Audio(), new Audio()];
let active = 0;
const audio = () => players[active];

/* ---------- server ---------- */
async function api(path, options = {}) {
  const response = await fetch(path, { ...options, headers: { "X-Narratune-Token": TOKEN, ...options.headers } });
  if (!response.ok) {
    const problem = await response.json().catch(() => ({}));
    throw new Error(problem.error || response.statusText);
  }
  return response;
}
const post = (path, body, extra = {}) =>
  api(path, { method: "POST", body: JSON.stringify(body), ...extra }).then(r => r.json());

function toast(message, ms = 4500) {
  $("toast").textContent = message;
  $("toast").classList.add("show");
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => $("toast").classList.remove("show"), ms);
}

/* ---------- voice settings ---------- */
const engine = () => state.engines.find(e => e.id === prefs.engine) || state.engines[0];

function options() {
  return { engine: engine().id, voice: $("voice").value, emotions: prefs.emotions, mood: prefs.mood,
    strength: prefs.strength };
}

function fillVoicePanel() {
  if (!state.engines.length) { $("engine-note").textContent = "No speech engine installed. Run setup first."; return; }
  $("engine").replaceChildren(...state.engines.map(e => new Option(e.name, e.id)));
  $("engine").value = engine().id;
  $("voice").replaceChildren(...engine().voices.map(v => new Option(v.name, v.id)));
  if (engine().voices.some(v => v.id === prefs.voices[engine().id])) $("voice").value = prefs.voices[engine().id];
  $("mood").replaceChildren(new Option("Auto (read from the text)", "auto"),
    ...state.moods.map(m => new Option(m[0].toUpperCase() + m.slice(1), m)));
  $("mood").value = prefs.mood;
  $("strength").value = prefs.strength;
  $("emotions").checked = prefs.emotions;
  $("mood").disabled = $("strength").disabled = !prefs.emotions;
  $("engine-note").textContent = prefs.emotions ? engine().emotionSupport : "Every sentence is read neutrally.";
}

/* ---------- synthesis ---------- */
function clip(i) {
  if (!clips.has(i)) {
    const o = options();
    const query = new URLSearchParams({ item: item.id, i, ...o, emotions: o.emotions ? 1 : 0 });
    const promise = api("/api/audio?" + query).then(async response => {
      const blob = await response.blob();
      const url = URL.createObjectURL(blob);
      // 16-bit mono WAV: the sample rate sits at byte 24 of the header.
      const rate = new DataView(await blob.slice(24, 28).arrayBuffer()).getUint32(0, true);
      const duration = (blob.size - 44) / 2 / rate;
      return { url, duration, mood: response.headers.get("X-Mood"), intensity: +response.headers.get("X-Intensity") };
    });
    promise.catch(() => clips.delete(i));
    clips.set(i, promise);
  }
  return clips.get(i);
}

function dropClips(keep = () => false) {
  for (const [i, promise] of clips) {
    if (keep(i)) continue;
    promise.then(c => URL.revokeObjectURL(c.url), () => {});
    clips.delete(i);
  }
}

async function readAhead(mine) {
  for (let i = index + 1; i <= index + AHEAD && item && i < item.count; i++) {
    const got = await clip(i).catch(() => null);
    if (mine !== request || !got) return;
    durations[i] = got.duration;
    if (i === index + 1) load(players[1 - active], got);   // standby player: no gap at the join
  }
}

function load(player, got) {
  if (player.dataset.url === got.url) return;
  player.dataset.url = got.url;
  player.src = got.url;
  player.defaultPlaybackRate = player.playbackRate = prefs.rate;
  player.preservesPitch = true;
  player.volume = prefs.volume;
}

/* ---------- transport ---------- */
async function go(i, offset = 0, autoplay = playing) {
  if (!item) return;
  const mine = ++request;
  index = Math.max(0, Math.min(i, item.count - 1));
  playing = autoplay;
  players.forEach(p => p.pause());
  dropClips(k => k >= index - 2 && k <= index + AHEAD);
  highlight();
  setBusy(true);
  let got;
  try { got = await clip(index); }
  catch (error) { if (mine === request) { setBusy(false); stop(); toast(error.message); } return; }
  if (mine !== request) return;
  durations[index] = got.duration;
  if (players[1 - active].dataset.url === got.url) active = 1 - active;
  load(audio(), got);
  audio().currentTime = Math.min(offset, Math.max(0, got.duration - 0.1));
  setBusy(false);
  showMood(got);
  if (playing) await audio().play().catch(() => stop());
  updateSession();
  paint();
  readAhead(mine);
}

function setBusy(busy) {
  document.body.classList.toggle("busy", busy);
  $("play").innerHTML = playing ? PAUSE_ICON : PLAY_ICON;
  $("play").setAttribute("aria-label", playing ? "Pause" : "Play");
  document.body.classList.toggle("playing", playing);
}

function toggle() {
  if (!item) { if (state.items.length) open(state.items[0].id, true); return; }
  if (playing) return stop();
  playing = true;
  if (audio().dataset.url && !audio().ended && !document.body.classList.contains("busy")) {
    audio().play().catch(() => stop());
    setBusy(false);
    updateSession();
  } else go(index, 0, true);
}

function stop() {
  playing = false;
  audio().pause();
  setBusy(document.body.classList.contains("busy"));
  updateSession();
  savePosition();
}

players.forEach((player, n) => {
  player.addEventListener("ended", () => { if (n === active) finished(); });
  player.addEventListener("timeupdate", () => { if (n === active) paint(); });
});

function finished() {
  const endOfChapter = item.chapters.some(c => c.start === index + 1) || index + 1 >= item.count;
  if (sleepChapter && endOfChapter) { setSleep("0"); if (index + 1 < item.count) go(index + 1, 0, false); return stop(); }
  if (index + 1 < item.count) return go(index + 1, 0, true);
  if (prefs.loop === "one") return go(0, 0, true);
  // Finished: the next visit to this item starts from the top.
  index = 0;
  audio().currentTime = 0;
  savePosition();
  if (!prefs.advance) { playing = false; go(0, 0, false); return; }
  if (!step(1, true)) { playing = false; go(0, 0, false); }
}

/* Move through the playlist. Returns false when there is nowhere to go. */
function step(direction, autoplay = playing) {
  const list = state.items;
  if (!list.length) return false;
  const at = item ? list.findIndex(x => x.id === item.id) : -1;
  let next = at + direction;
  if (prefs.shuffle && list.length > 1) {
    do next = Math.floor(Math.random() * list.length); while (next === at);
  } else if (next < 0 || next >= list.length) {
    if (prefs.loop !== "all") return false;
    next = (next + list.length) % list.length;
  }
  open(list[next].id, autoplay, true);
  return true;
}

const total = () => durations.reduce((a, b) => a + b, 0);
const position = () => durations.slice(0, index).reduce((a, b) => a + b, 0) + (audio().currentTime || 0);

function seekTo(seconds) {
  if (!item) return;
  let left = Math.max(0, seconds), i = 0;
  while (i < item.count - 1 && left >= durations[i]) left -= durations[i++];
  if (i === index && audio().dataset.url && !document.body.classList.contains("busy")) {
    audio().currentTime = left;
    paint();
  } else go(i, left);
}

/* ---------- items ---------- */
async function open(id, autoplay = false, fromStart = false) {
  if (item) savePosition();
  const mine = ++request;
  players.forEach(p => { p.pause(); p.removeAttribute("src"); delete p.dataset.url; });
  dropClips();
  const next = await api("/api/item?id=" + id).then(r => r.json()).catch(e => { toast(e.message); return null; });
  if (!next || mine !== request) return;
  item = next;
  prefs.last = id;
  store();
  durations = item.sentences.map(s => s.t.length / CHARS_PER_SECOND + 0.3);
  renderText();
  renderPlaylist();
  const resume = fromStart ? { sentence: 0, offset: 0 } : item.position;
  go(resume.sentence, resume.offset, autoplay);
}

function close() {
  request++;
  item = null; playing = false;
  players.forEach(p => { p.pause(); p.removeAttribute("src"); delete p.dataset.url; });
  dropClips();
  durations = [];
  renderText();
  setBusy(false);
  paint();
}

function savePosition(keepalive = false) {
  if (!item) return;
  const offset = document.body.classList.contains("busy") ? 0 : audio().currentTime || 0;
  item.position = { sentence: index, offset };
  const listed = state.items.find(x => x.id === item.id);
  if (listed) listed.position = item.position;
  lastSave = Date.now();
  post("/api/position", { id: item.id, sentence: index, offset }, { keepalive }).catch(() => {});
}

/* ---------- drawing ---------- */
const clock = s => {
  s = Math.max(0, Math.round(s));
  const h = Math.floor(s / 3600), m = Math.floor(s / 60) % 60, pad = n => String(n).padStart(2, "0");
  return h ? `${h}:${pad(m)}:${pad(s % 60)}` : `${m}:${pad(s % 60)}`;
};
const hue = id => parseInt(id.slice(0, 4), 16) % 360;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function renderText() {
  const box = $("text");
  box.replaceChildren();
  const has = Boolean(item);
  for (const id of ["bookmark", "export"]) $(id).hidden = !has;
  $("chapter").hidden = !has || item.chapters.length < 2;
  $("title").textContent = has ? item.title : "Your reading, on air";
  $("subtitle").textContent = has ? item.source : "Everything is synthesized on this computer.";
  if (!has) { $("bookmarks").hidden = $("mood-badge").hidden = true; return; }
  document.documentElement.style.setProperty("--item-hue", hue(item.id));
  const headings = new Set(item.chapters.map(c => c.start));
  let paragraph = null, last = -1;
  item.sentences.forEach((s, i) => {
    if (s.p !== last) { paragraph = el("p"); box.append(paragraph); last = s.p; }
    if (headings.has(i)) paragraph.classList.add("chapter-start");
    const span = el("span", { textContent: s.t + " ", className: "s" });
    span.dataset.i = i;
    paragraph.append(span);
  });
  $("chapter").replaceChildren(...item.chapters.map(c => new Option(c.title, c.start)));
  renderBookmarks();
}

function renderBookmarks() {
  $("bookmarks").hidden = !item.bookmarks.length;
  $("bookmarks").replaceChildren(new Option(`Bookmarks (${item.bookmarks.length})`, ""),
    ...item.bookmarks.map(i => new Option(item.sentences[i].t.slice(0, 50), i)));
  $("text").querySelectorAll(".s").forEach((n, i) => n.classList.toggle("marked", item.bookmarks.includes(i)));
}

function highlight() {
  const box = $("text");
  box.querySelector(".current")?.classList.remove("current");
  const node = box.querySelector(`[data-i="${index}"]`);
  if (node) {
    node.classList.add("current");
    const top = node.offsetTop - box.offsetTop;
    if (top < box.scrollTop + 40 || top > box.scrollTop + box.clientHeight - 100)
      box.scrollTo({ top: top - box.clientHeight / 3, behavior: "smooth" });
  }
  const chapter = [...item.chapters].reverse().find(c => c.start <= index);
  if (chapter) $("chapter").value = chapter.start;
}

function showMood(got) {
  const badge = $("mood-badge");
  badge.hidden = !prefs.emotions;
  badge.textContent = got.mood === "neutral" ? "neutral" : `${got.mood} ${Math.round(got.intensity * 100)}%`;
  badge.dataset.mood = got.mood;
  document.body.dataset.mood = prefs.emotions ? got.mood : "neutral";
}

function paint() {
  const now = item ? position() : 0, all = item ? total() : 0;
  $("elapsed").textContent = clock(now / prefs.rate);
  $("duration").textContent = clock(all / prefs.rate);
  if (!seeking) $("seek").value = all ? Math.round(1000 * now / all) : 0;
  $("seek").style.setProperty("--done", $("seek").value / 10 + "%");
  if (playing && Date.now() - lastSave > 5000) savePosition();
}

function renderPlaylist() {
  const list = $("playlist");
  list.replaceChildren(...state.items.map((x, n) => {
    const seconds = x.chars / CHARS_PER_SECOND / prefs.rate;
    const done = x.position.sentence ? ` \u00b7 ${Math.round(100 * x.position.sentence / x.count)}%` : "";
    const art = el("span", { className: "art", textContent: x.kind.slice(0, 4) });
    art.style.setProperty("--item-hue", hue(x.id));
    const main = el("button", { className: "open" }, art,
      el("span", { className: "meta" }, el("b", { textContent: x.title }),
        el("small", { textContent: `about ${Math.max(1, Math.round(seconds / 60))} min${done}` })));
    main.onclick = () => open(x.id, true);
    const small = (label, text, action) => {
      const button = el("button", { className: "mini", textContent: text, title: label });
      button.setAttribute("aria-label", `${label}: ${x.title}`);
      button.onclick = action;
      return button;
    };
    const row = el("li", { draggable: true, className: item && x.id === item.id ? "selected" : "" }, main,
      el("span", { className: "row-tools" }, small("Move up", "\u2191", () => move(n, n - 1)),
        small("Move down", "\u2193", () => move(n, n + 1)), small("Remove", "\u2715", () => remove([x.id]))));
    row.ondragstart = e => e.dataTransfer.setData("text/x-row", n);
    row.ondragover = e => { if (e.dataTransfer.types.includes("text/x-row")) e.preventDefault(); };
    row.ondrop = e => { e.preventDefault(); e.stopPropagation(); move(+e.dataTransfer.getData("text/x-row"), n); };
    return row;
  }));
  $("empty").hidden = state.items.length > 0;
  const chars = state.items.reduce((a, x) => a + x.chars, 0);
  $("total-time").textContent = chars ? clock(chars / CHARS_PER_SECOND / prefs.rate) : "";
}

async function move(from, to) {
  if (to < 0 || to >= state.items.length || from === to) return;
  state.items.splice(to, 0, state.items.splice(from, 1)[0]);
  renderPlaylist();
  await post("/api/order", { ids: state.items.map(x => x.id) }).catch(e => toast(e.message));
}

async function remove(ids) {
  if (item && ids.includes(item.id)) close();
  await post("/api/remove", { ids }).catch(e => toast(e.message));
  state.items = state.items.filter(x => !ids.includes(x.id));
  renderPlaylist();
}

/* ---------- adding ---------- */
function added(entry) {
  state.items.push(entry);
  renderPlaylist();
  if (!item) open(entry.id, false);
}

async function addFiles(files) {
  for (const file of files) {
    toast(`Reading ${file.name}\u2026`, 60000);
    try {
      const response = await api("/api/upload", { method: "POST", body: file,
        headers: { "X-Filename": encodeURIComponent(file.name) } });
      added(await response.json());
      toast(`Added ${file.name}`, 2000);
    } catch (error) { toast(`${file.name}: ${error.message}`, 7000); }
  }
}

async function addUrls(text) {
  for (const url of text.split(/\s+/).filter(Boolean)) {
    toast(`Fetching ${url}\u2026`, 60000);
    try { added(await post("/api/add", { url })); toast("Added", 1500); }
    catch (error) { toast(`${url}: ${error.message}`, 7000); }
  }
}

/* ---------- export ---------- */
async function pollJobs() {
  const fresh = await api("/api/state").then(r => r.json()).catch(() => null);
  if (!fresh) return;
  state.jobs = fresh.jobs;
  renderJobs();
  if (state.jobs.some(j => j.state === "running")) setTimeout(pollJobs, 1500);
}

function renderJobs() {
  $("jobs").replaceChildren(...state.jobs.filter(j => j.state !== "cancelled").map(j => {
    const line = el("div", { className: "job" }, el("span", { textContent:
      j.state === "failed" ? `Export failed: ${j.error}` : `${j.title}: ${j.done}/${j.total} sentences` }));
    if (j.state === "running") {
      const cancel = el("button", { className: "link", textContent: "Cancel" });
      cancel.onclick = () => post("/api/cancel", { job: j.id }).then(pollJobs);
      line.append(cancel);
    }
    if (j.state === "done") {
      const save = el("button", { className: "link", textContent: "Save MP3" });
      save.onclick = async () => {
        const blob = await api("/api/export-file?id=" + j.id).then(r => r.blob());
        const link = el("a", { href: URL.createObjectURL(blob), download: j.title.replace(/[^\w -]/g, "") + ".mp3" });
        link.click();
      };
      line.append(save);
    }
    return line;
  }));
}

/* ---------- settings and controls ---------- */
function revoice() {
  store();
  fillVoicePanel();
  if (!item) return;
  const offset = 0, was = playing;
  request++;
  players.forEach(p => { p.pause(); p.removeAttribute("src"); delete p.dataset.url; });
  dropClips();
  durations = item.sentences.map(s => s.t.length / CHARS_PER_SECOND + 0.3);
  go(index, offset, was);
}

function setRate(rate) {
  prefs.rate = rate;
  players.forEach(p => { p.defaultPlaybackRate = p.playbackRate = rate; });
  $("rate").value = String(rate);
  store(); paint(); renderPlaylist(); updateSession();
}

function setVolume(v) {
  prefs.volume = Math.max(0, Math.min(1, v));
  players.forEach(p => p.volume = prefs.volume);
  $("volume").value = prefs.volume;
  store();
}

function showModes() {
  $("loop").setAttribute("aria-label", `Loop: ${prefs.loop}`);
  $("loop").setAttribute("aria-pressed", prefs.loop !== "off");
  $("loop").querySelector("sup").textContent = prefs.loop === "off" ? "" : prefs.loop === "one" ? "1" : "all";
  $("shuffle").setAttribute("aria-pressed", prefs.shuffle);
  $("advance").checked = prefs.advance;
}
const cycleLoop = () => { prefs.loop = { off: "all", all: "one", one: "off" }[prefs.loop]; store(); showModes(); };
const toggleShuffle = () => { prefs.shuffle = !prefs.shuffle; store(); showModes(); };

function setSleep(value) {
  $("sleep").value = value;
  sleepChapter = value === "chapter";
  sleepAt = +value ? Date.now() + value * 60000 : null;
  $("sleep-left").textContent = sleepChapter ? "Stops at the end of this chapter." : "";
}
setInterval(() => {
  if (!sleepAt) return;
  const left = (sleepAt - Date.now()) / 1000;
  $("sleep-left").textContent = `Stops in ${clock(left)}`;
  if (left <= 0) { setSleep("0"); stop(); }
}, 1000);

async function bookmark() {
  if (!item) return;
  const reply = await post("/api/bookmark", { id: item.id, sentence: index }).catch(e => toast(e.message));
  if (reply) { item.bookmarks = reply.bookmarks; renderBookmarks(); }
}

$("play").onclick = toggle;
$("prev").onclick = () => step(-1);
$("next").onclick = () => step(1);
$("prev-s").onclick = () => go(index - 1);
$("next-s").onclick = () => go(index + 1);
$("back").onclick = () => seekTo(position() - 15);
$("fwd").onclick = () => seekTo(position() + 15);
$("seek").oninput = () => { seeking = true; $("seek").style.setProperty("--done", $("seek").value / 10 + "%"); };
$("seek").onchange = () => { seeking = false; seekTo(total() * $("seek").value / 1000); };
$("rate").onchange = () => setRate(+$("rate").value);
$("volume").oninput = () => setVolume(+$("volume").value);
$("loop").onclick = cycleLoop;
$("shuffle").onclick = toggleShuffle;
$("advance").onchange = () => { prefs.advance = $("advance").checked; store(); };
$("sleep").onchange = () => setSleep($("sleep").value);
$("engine").onchange = () => { prefs.engine = $("engine").value; revoice(); };
$("voice").onchange = () => { prefs.voices[engine().id] = $("voice").value; revoice(); };
$("emotions").onchange = () => { prefs.emotions = $("emotions").checked; revoice(); };
$("mood").onchange = () => { prefs.mood = $("mood").value; revoice(); };
$("strength").onchange = () => { prefs.strength = +$("strength").value; revoice(); };
$("chapter").onchange = () => go(+$("chapter").value);
$("bookmarks").onchange = () => { if ($("bookmarks").value) go(+$("bookmarks").value); $("bookmarks").selectedIndex = 0; };
$("bookmark").onclick = bookmark;
$("export").onclick = async () => {
  try { await post("/api/export", { id: item.id, options: options() }); pollJobs(); }
  catch (error) { toast(error.message); }
};
$("text").onclick = e => { if (e.target.classList.contains("s")) go(+e.target.dataset.i, 0, true); };
$("clear").onclick = () => { if (state.items.length && confirm("Remove every item from the playlist?")) remove(state.items.map(x => x.id)); };
$("add-form").onsubmit = e => { e.preventDefault(); const text = $("url").value; $("url").value = ""; addUrls(text); };
$("files").onchange = () => { addFiles([...$("files").files]); $("files").value = ""; };
$("file-label").onkeydown = e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.stopPropagation(); $("files").click(); } };
$("drawer").onclick = () => document.body.classList.toggle("drawer-open");
$("voice-btn").onclick = () => $("voice-btn").setAttribute("aria-expanded", document.body.classList.toggle("voice-open"));
$("help-btn").onclick = () => $("help").showModal();
$("dict-btn").onclick = () => {
  $("dict-text").value = Object.entries(state.dictionary).map(([k, v]) => `${k} = ${v}`).join("\n");
  $("dict").returnValue = "";
  $("dict").showModal();
};
$("dict").onclose = async () => {
  if ($("dict").returnValue !== "save") return;
  const entries = $("dict-text").value.split("\n").map(l => l.split("=")).filter(p => p.length > 1)
    .map(([k, ...v]) => [k.trim(), v.join("=").trim()]);
  state.dictionary = Object.fromEntries(entries);
  await post("/api/dictionary", { dictionary: state.dictionary }).catch(e => toast(e.message));
  revoice();
};

let dragDepth = 0;
const hasFiles = e => e.dataTransfer.types.includes("Files");
addEventListener("dragenter", e => { if (hasFiles(e)) { dragDepth++; $("drop").hidden = false; } });
addEventListener("dragleave", e => { if (hasFiles(e) && --dragDepth <= 0) $("drop").hidden = true; });
addEventListener("dragover", e => e.preventDefault());
addEventListener("drop", e => {
  e.preventDefault(); dragDepth = 0; $("drop").hidden = true;
  if (e.dataTransfer.files.length) addFiles([...e.dataTransfer.files]);
  else { const link = e.dataTransfer.getData("text/uri-list"); if (link) addUrls(link); }
});

addEventListener("keydown", e => {
  if (e.ctrlKey || e.metaKey || e.altKey || document.querySelector("dialog[open]")) return;
  if (e.target.matches("input[type=text], textarea, select, input[type=range]")) return;
  if (e.key === " " && e.target.matches("button, input, label")) return;   // let the control act
  const actions = {
    " ": toggle,
    ArrowLeft: () => e.shiftKey ? go(index - 1) : seekTo(position() - 15),
    ArrowRight: () => e.shiftKey ? go(index + 1) : seekTo(position() + 15),
    ArrowUp: () => setVolume(prefs.volume + 0.1), ArrowDown: () => setVolume(prefs.volume - 0.1),
    n: () => step(1), p: () => step(-1), l: cycleLoop, s: toggleShuffle, b: bookmark,
    e: () => { prefs.emotions = !prefs.emotions; revoice(); },
    m: () => players.forEach(p => p.muted = !p.muted),
    "[": () => setRate(Math.max(0.5, Math.round((prefs.rate - 0.1) * 100) / 100)),
    "]": () => setRate(Math.min(3, Math.round((prefs.rate + 0.1) * 100) / 100)),
    "?": () => $("help").showModal(),
  };
  const action = actions[e.key.length === 1 ? e.key.toLowerCase() : e.key];
  if (action) { e.preventDefault(); action(); }
});

/* ---------- OS media keys and lock screen ---------- */
function updateSession() {
  if (!("mediaSession" in navigator) || !item) return;
  const chapter = [...item.chapters].reverse().find(c => c.start <= index);
  navigator.mediaSession.metadata = new MediaMetadata({ title: item.title, artist: chapter?.title || "", album: "Narratune" });
  navigator.mediaSession.playbackState = playing ? "playing" : "paused";
}
if ("mediaSession" in navigator) {
  const handlers = { play: () => playing || toggle(), pause: stop, previoustrack: () => step(-1),
    nexttrack: () => step(1), seekbackward: () => seekTo(position() - 15), seekforward: () => seekTo(position() + 15),
    seekto: d => seekTo(d.seekTime) };
  for (const [name, handler] of Object.entries(handlers)) {
    try { navigator.mediaSession.setActionHandler(name, handler); } catch { /* unsupported action */ }
  }
}

addEventListener("pagehide", () => savePosition(true));

(async function start() {
  try { state = await api("/api/state").then(r => r.json()); }
  catch (error) { return toast(error.message, 60000); }
  fillVoicePanel();
  showModes();
  $("rate").value = String(prefs.rate);
  $("volume").value = prefs.volume;
  renderPlaylist();
  renderJobs();
  if (state.jobs.some(j => j.state === "running")) pollJobs();
  const last = state.items.find(x => x.id === prefs.last) || state.items[0];
  if (last) open(last.id, false);
})();
