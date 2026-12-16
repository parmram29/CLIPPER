/* CLIPPER app. Plain JavaScript, no libraries. Everything shown from the video or the AI goes in as
   text (never as HTML), so a hostile video title can't run anything in the page. */
(() => {
  "use strict";

  const view = document.getElementById("view");
  const busyBar = document.getElementById("busy");
  const setupDot = document.getElementById("setup-dot");
  const toastEl = document.getElementById("toast");
  const OPTIONS_KEY = "clipper.options";
  const DEFAULT_TOP = 3;

  const STYLES = [
    ["drama", "Drama & fights", "Arguments, call-outs, confessions, walk-outs. Most clips must be real drama."],
    ["wild", "Funny & wild", "Reactions, chaos, fails and punchlines. No drama rule."],
    ["podcast", "Podcasts & interviews", "Strong takes and stories from long conversations."],
  ];

  let info = null; // the latest /api/state
  let routeToken = 0;
  let dispose = null;

  // ---------------------------------------------------------------------------------------------
  // small helpers

  function h(tag, props, ...children) {
    const el = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === "class") el.className = value;
      else if (key.startsWith("on") && typeof value === "function") el.addEventListener(key.slice(2), value);
      else if (value === true) el.setAttribute(key, "");
      else el.setAttribute(key, String(value));
    }
    for (const child of children.flat(Infinity)) {
      if (child === null || child === undefined || child === false) continue;
      el.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
    return el;
  }

  // Replaces what is inside an element. A missing child (null, false) is skipped: the browser's own replaceChildren would write it as the
  // word "null".
  function fill(parent, ...children) {
    parent.replaceChildren(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  }

  class ApiError extends Error {
    constructor(status, message, data) {
      super(message);
      this.status = status;
      this.data = data || null; // the whole answer, for the few places that need more than the message
    }
  }

  async function request(method, path, body) {
    const init = { method, credentials: "same-origin", headers: { "X-Requested-With": "clipper" } };
    if (body !== undefined) {
      init.headers["Content-Type"] = "application/json";
      init.body = JSON.stringify(body);
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (e) {
      throw new ApiError(0, "I can't reach CLIPPER. Is its Terminal window still open?");
    }
    let data = null;
    try {
      data = await response.json();
    } catch (e) {
      /* not JSON */
    }
    if (!response.ok) throw new ApiError(response.status, (data && data.error) || `Something went wrong (${response.status}).`, data);
    return data;
  }
  const api = { get: (path) => request("GET", path), post: (path, body) => request("POST", path, body || {}) };

  let toastTimer = null;
  function toast(message) {
    toastEl.textContent = message;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 2200);
  }

  async function copyText(text, message) {
    try {
      await navigator.clipboard.writeText(text);
    } catch (e) {
      const area = h("textarea", { class: "offscreen", "aria-hidden": "true" });
      area.value = text;
      document.body.append(area);
      area.select();
      try {
        document.execCommand("copy");
      } catch (e2) {
        /* nothing else to try */
      }
      area.remove();
    }
    toast(message || "Copied");
  }

  function loadOptions() {
    try {
      return JSON.parse(localStorage.getItem(OPTIONS_KEY)) || {};
    } catch (e) {
      return {};
    }
  }
  function saveOptions(options) {
    try {
      localStorage.setItem(OPTIONS_KEY, JSON.stringify(options));
    } catch (e) {
      /* private mode: just don't remember */
    }
  }

  function fmtDate(iso) {
    const date = new Date(iso);
    if (!iso || Number.isNaN(date.getTime())) return "";
    return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
  }
  function trendSummary(t) {
    if (!t) return "";
    if (!t.enabled) return "Live trends are switched off (CLIPPER_LIVE_TRENDS=0 in the .env file).";
    if (t.updated === null) return "Not read yet. CLIPPER reads what's trending by itself the first time you make clips, then every few hours.";
    const hours = t.age_hours;
    const age = hours < 1 ? "just now" : hours < 48 ? `${Math.round(hours)} hours ago` : `${Math.round(hours / 24)} days ago`;
    return `Read ${age} from ${t.sources} ${t.sources === 1 ? "source" : "sources"}.`;
  }
  const isYouTube = (url) => typeof url === "string" && /^https:\/\/www\.youtube\.com\//.test(url);
  const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

  // ---------------------------------------------------------------------------------------------
  // the strip at the top: setup warning dot, "busy" banner

  async function refreshChrome() {
    try {
      info = await api.get("/api/state");
    } catch (e) {
      busyBar.hidden = false;
      busyBar.textContent = e.message;
      return;
    }
    const problem = !info.ai.configured || !info.cookies.found;
    setupDot.hidden = !problem;
    setupDot.className = "dot" + (!info.ai.configured ? " bad" : "");
    if (info.busy && !location.hash.startsWith("#/job/")) {
      busyBar.hidden = false;
      fill(busyBar, "CLIPPER is working on a video. ", h("a", { href: `#/job/${info.busy}` }, "See how it's going"));
    } else {
      busyBar.hidden = true;
    }
  }

  function markNav(hash) {
    const key = hash.startsWith("#/setup") ? "setup" : hash.startsWith("#/plan") ? "plan" : hash.startsWith("#/session") ? "sessions" : hash === "#/" || hash === "#" || hash.startsWith("#/job") ? "home" : "";
    for (const link of document.querySelectorAll("[data-nav]")) {
      if (link.dataset.nav === key) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
  }

  // ---------------------------------------------------------------------------------------------
  // home: where the video comes from (a link, a video file on this computer, or Google Drive)

  const SOURCES = [
    ["link", "Link"],
    ["file", "Video file"],
    ["drive", "Google Drive"],
  ];
  const ACCEPT = ".mp4,.mov,.mkv,.webm,.avi,.flv,.ts,.m4v,.mpg,.mpeg,.wmv,.mts,.m2ts,video/*";

  function fmtSize(bytes) {
    if (!Number.isFinite(bytes) || bytes < 0) return "";
    if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
    if (bytes >= 1e6) return `${Math.round(bytes / 1e6)} MB`;
    return `${Math.max(1, Math.round(bytes / 1e3))} KB`;
  }
  function fmtLength(seconds) {
    if (!Number.isFinite(seconds) || seconds <= 0) return "";
    const total = Math.round(seconds);
    const hrs = Math.floor(total / 3600);
    const mins = Math.floor((total % 3600) / 60);
    if (hrs) return `${hrs} h ${String(mins).padStart(2, "0")} min`;
    return mins ? `${mins} min` : `${total} s`;
  }
  const videoFacts = (v) => [fmtLength(v.duration), v.width && v.height ? `${v.width}×${v.height}` : "", fmtSize(v.size)].filter(Boolean).join(" · ");

  // A video file goes to CLIPPER as the body of one request, a piece at a time, so a very long stream is never held in memory.
  function sendFile(file, onProgress) {
    const xhr = new XMLHttpRequest();
    const done = new Promise((resolve, reject) => {
      xhr.open("POST", "/api/uploads");
      xhr.setRequestHeader("X-Requested-With", "clipper");
      xhr.setRequestHeader("Content-Type", "application/octet-stream");
      xhr.setRequestHeader("X-Filename", encodeURIComponent(file.name));
      xhr.upload.onprogress = (event) => {
        if (event.lengthComputable) onProgress(event.loaded, event.total);
      };
      xhr.onload = () => {
        let data = null;
        try {
          data = JSON.parse(xhr.responseText);
        } catch (e) {
          /* not JSON */
        }
        if (xhr.status >= 200 && xhr.status < 300 && data) resolve(data);
        else reject(new ApiError(xhr.status, (data && data.error) || `The upload failed (${xhr.status}).`, data));
      };
      xhr.onerror = () => reject(new ApiError(0, "The upload was cut off. The usual reason is that this computer's disk is too full for the video. Otherwise check that CLIPPER's Terminal window is still open."));
      xhr.onabort = () => reject(new ApiError(0, "Upload cancelled."));
      xhr.send(file);
    });
    return { done, cancel: () => xhr.abort() };
  }

  // Google's sign-in opens in its own window (opened here, inside the click, so the browser allows it) and this page waits for the
  // connection to show up. If the browser blocks the window, this tab goes to Google and Google's answer comes back to CLIPPER.
  // Returns the new status, null if it never finished, or undefined if this tab went to Google. `service` is "google" (Google Drive) or
  // "youtube": each has its own connect and status address, and its own saved sign-in.
  async function connectGoogle(active, service = "google") {
    const popup = window.open("", "clipper-google");
    if (popup) popup.opener = null;
    let address;
    try {
      address = (await api.post(`/api/${service}/connect`)).url;
    } catch (e) {
      if (popup) popup.close();
      throw e;
    }
    if (!popup) {
      location.href = address;
      return undefined;
    }
    popup.location.href = address;
    for (let waited = 0; waited < 300 && active(); waited += 2) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (!active()) break;
      try {
        const status = await api.get(`/api/${service}/status`);
        if (status.connected) return status;
      } catch (e) {
        /* try again */
      }
    }
    return null;
  }

  // The Google Drive tab: set up, connect, then a searchable list of the account's videos.
  function driveChooser(onPick, pickedId) {
    const box = h("div", { class: "drive" });
    const list = h("ul", { class: "files" });
    const more = h("div", { class: "actions mt-s" });
    const state = { alive: true, waiting: false, mode: "", query: "", next: "", files: [], timer: null };

    function drawSetup() {
      state.mode = "setup";
      fill(box,
        h("div", { class: "notice warn" }, h("strong", {}, "Google Drive isn't set up yet"),
          "Connecting your Drive needs a one-time Google setup, about five minutes. ", h("a", { href: "#/setup" }, "Open Setup")));
    }

    function drawConnect(message) {
      state.mode = "connect";
      state.waiting = false;
      fill(box,
        message ? h("div", { class: "notice bad" }, message) : null,
        h("p", {}, "Pick a long video straight from your Google Drive. CLIPPER can only ", h("strong", {}, "view"), " your files. It can't change or delete anything, and you can disconnect any time."),
        h("div", { class: "actions" }, h("button", { class: "btn primary", type: "button", onclick: connect }, "Connect Google Drive")));
    }

    function drawWaiting() {
      state.mode = "waiting";
      fill(box,
        h("p", {}, "Finish signing in in the Google window that just opened. This page updates by itself."),
        h("div", { class: "actions" }, h("button", { class: "btn", type: "button", onclick: () => drawConnect() }, "Cancel")));
    }

    async function connect() {
      state.waiting = true;
      drawWaiting();
      try {
        const status = await connectGoogle(() => state.alive && state.waiting);
        if (status === undefined || !state.alive || !state.waiting) return;
        if (status) {
          info.google = status;
          drawConnected();
        } else {
          drawConnect("That didn't finish. Try connecting again.");
        }
      } catch (e) {
        if (state.alive) drawConnect(e.message);
      }
    }

    async function disconnect() {
      try {
        const result = await api.post("/api/google/disconnect");
        info.google = result.status;
        toast(result.message || "Disconnected");
      } catch (e) {
        toast(e.message);
        return;
      }
      state.files = [];
      drawConnect();
    }

    function drawList() {
      const chosen = pickedId();
      fill(list, ...(state.files.length
        ? state.files.map((f) => h("li", { class: "file" + (chosen === f.id ? " picked" : "") },
            h("div", { class: "file-main" }, h("strong", {}, f.name),
              h("span", { class: "muted small" }, [videoFacts(f), f.modified ? `modified ${f.modified}` : ""].filter(Boolean).join(" · "))),
            h("button", { class: "btn small" + (chosen === f.id ? "" : " primary"), type: "button",
              onclick: () => { onPick({ id: f.id, name: f.name, facts: videoFacts(f) }); drawList(); } }, chosen === f.id ? "Chosen" : "Use this video")))
        : [h("li", { class: "muted" }, state.query ? "No videos match that search." : "No videos found in your Drive.")]));
      fill(more, state.next ? h("button", { class: "btn small", type: "button", onclick: () => load(true) }, "Show more") : null);
    }

    async function load(append) {
      const params = new URLSearchParams();
      if (state.query) params.set("search", state.query);
      if (append && state.next) params.set("page", state.next);
      const text = params.toString();
      try {
        const data = await api.get(`/api/google/files${text ? `?${text}` : ""}`);
        if (!state.alive) return;
        state.files = append ? state.files.concat(data.files) : data.files;
        state.next = data.next || "";
        drawList();
      } catch (e) {
        if (!state.alive) return;
        if (e.data && e.data.signed_out) {
          info.google = Object.assign({}, info.google, { connected: false });
          drawConnect(e.message);
        } else {
          fill(list, h("li", { class: "notice bad" }, e.message));
          fill(more);
        }
      }
    }

    function drawConnected() {
      state.mode = "connected";
      state.query = "";
      const run = () => {
        state.query = search.value.trim();
        load(false);
      };
      const search = h("input", {
        type: "search", class: "searchfield", placeholder: "Search your Drive videos", maxlength: "100", "aria-label": "Search your Drive videos",
        onkeydown: (event) => {
          if (event.key !== "Enter") return;
          event.preventDefault(); // Enter must not send the whole form
          clearTimeout(state.timer);
          run();
        },
        oninput: () => {
          clearTimeout(state.timer);
          state.timer = setTimeout(run, 400);
        },
      });
      fill(box,
        h("div", { class: "drive-head" },
          h("span", { class: "chip good" }, info.google.email ? `Connected as ${info.google.email}` : "Connected"),
          h("button", { class: "btn small", type: "button", onclick: disconnect }, "Disconnect")),
        search, list, more);
      fill(list, h("li", { class: "muted" }, "Looking in your Drive…"));
      fill(more);
      load(false);
    }

    return {
      element: box,
      redraw: () => {
        if (state.mode === "connected") drawList();
      },
      show() {
        const google = (info && info.google) || {};
        const mode = !google.configured ? "setup" : !google.connected ? "connect" : "connected";
        if (state.mode === "waiting" || state.mode === mode) return;
        if (mode === "setup") drawSetup();
        else if (mode === "connect") drawConnect();
        else drawConnected();
      },
      dispose() {
        state.alive = false;
        clearTimeout(state.timer);
      },
    };
  }

  function sessionCard(s) {
    const title = s.title || s.url || "Untitled video";
    const where = s.source && s.source.kind === "drive" ? "Google Drive" : s.source && s.source.kind === "file" ? "Video file" : "";
    return h(
      "a",
      { class: "session-card", href: `#/session/${s.id}` },
      h("h3", {}, title),
      h(
        "div",
        { class: "chips" },
        s.channel ? h("span", { class: "chip plain" }, s.channel) : null,
        where ? h("span", { class: "chip plain" }, where) : null,
        h("span", { class: "chip plain" }, fmtDate(s.created)),
        h("span", { class: "chip" }, plural(s.picks, "moment")),
        s.made ? h("span", { class: "chip good" }, `${plural(s.made, "clip")} made`) : h("span", { class: "chip warn" }, "no clips made yet"),
      ),
    );
  }

  async function homeView(isCurrent) {
    const saved = loadOptions();
    const mine = (info && info.creator) || {};
    const fromProfile = STYLES.some(([k]) => k === mine.style) ? mine.style : "drama"; // what suits the niche they chose, until they pick one themselves
    const chosenStyle = STYLES.some(([k]) => k === saved.style) ? saved.style : fromProfile;
    let tab = SOURCES.some(([k]) => k === saved.source) ? saved.source : "link";
    const picked = { file: null, drive: null }; // the video chosen on each tab: {id, name, facts}
    let sending = null; // the upload under way, if any

    const urlInput = h("input", {
      type: "url", id: "url", class: "bigfield", placeholder: "Paste a YouTube or Google Drive link", autocomplete: "off",
      spellcheck: "false", "aria-label": "Video link", value: saved.lastUrl || "",
    });
    const errorText = h("p", { class: "error-text", role: "alert", hidden: true });
    const goButton = h("button", { class: "btn primary", type: "submit" }, "Find clips");

    const styleCards = STYLES.map(([key, title, desc]) =>
      h("label", { class: "style-card" },
        h("input", { type: "radio", name: "style", value: key, checked: key === chosenStyle }),
        h("strong", {}, title), h("span", {}, desc)),
    );
    const topSelect = h("select", { id: "top", "aria-label": "How many clips" },
      [1, 2, 3, 4, 5, 6, 8, 10].map((n) => h("option", { value: n, selected: n === (saved.top || DEFAULT_TOP) }, String(n))));
    const chooseBox = h("input", { type: "checkbox", id: "choose", checked: !!saved.pickMyself });
    const nicheInput = h("input", { type: "text", id: "niche", placeholder: (info && info.niche) || "e.g. reality TV drama", value: saved.niche || "", maxlength: "100" });
    const directionInput = h("input", { type: "text", id: "direction", placeholder: "e.g. skip the intro, focus on the argument", value: saved.direction || "", maxlength: "500" });
    const captionsBox = h("input", { type: "checkbox", id: "captions", checked: saved.captions !== false });
    const hookBox = h("input", { type: "checkbox", id: "hook", checked: saved.hook !== false });
    const exportBox = h("input", { type: "checkbox", id: "export", checked: saved.export !== false });
    const backgroundSelect = h("select", { id: "background", "aria-label": "Background" },
      [["blurred", "Blurred copy of the video"], ["black", "Plain black"]].map(([v, t]) => h("option", { value: v, selected: v === (saved.background || "blurred") }, t)));

    function showError(message) {
      errorText.textContent = message;
      errorText.hidden = !message;
    }

    // --- the Video file tab: choose or drop a file; it is copied to this computer while a bar shows how far it is
    const fileInput = h("input", {
      type: "file", id: "file", class: "pick-input", accept: ACCEPT,
      onchange: () => {
        const file = fileInput.files[0];
        fileInput.value = "";
        if (file) startUpload(file);
      },
    });
    const dropZone = h("label", {
      class: "drop", for: "file",
      ondragover: (event) => { event.preventDefault(); dropZone.classList.add("over"); },
      ondragleave: () => dropZone.classList.remove("over"),
      ondrop: (event) => {
        event.preventDefault();
        dropZone.classList.remove("over");
        const file = event.dataTransfer && event.dataTransfer.files[0];
        if (file) startUpload(file);
      },
    },
      h("span", { class: "glyph", "aria-hidden": "true" }, "⬆"),
      h("strong", {}, "Drop a video here, or click to choose one"),
      h("span", { class: "muted" }, "MP4, MOV, MKV, WebM and more. Long streams are fine. The video stays on this computer."),
      fileInput);
    const uploadName = h("div", { class: "name" });
    const uploadFill = h("div", { class: "fill" });
    const uploadBar = h("div", { class: "bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-label": "Upload progress" }, uploadFill);
    const uploadText = h("div", { class: "small muted mt-s" });
    const uploadBox = h("div", { class: "upload", hidden: true },
      h("div", { class: "actions spread" }, uploadName, h("button", { class: "btn small danger", type: "button", onclick: () => sending && sending.cancel() }, "Cancel")),
      uploadBar, uploadText);
    const previous = h("div", {});
    const chosenBox = h("div", { class: "chosen", hidden: true });

    function clearChoice() {
      picked[tab] = null;
      drawChosen();
      if (tab === "file") drawPrevious();
      else drive.redraw();
    }

    function drawChosen() {
      const item = tab === "link" ? null : picked[tab];
      chosenBox.hidden = !item;
      goButton.disabled = tab !== "link" && (!item || !!sending);
      if (!item) return;
      fill(chosenBox,
        h("span", { class: "chip good" }, "Ready"),
        h("div", { class: "what" }, h("span", { class: "name" }, item.name), item.facts ? h("span", { class: "muted small" }, item.facts) : null),
        h("button", { class: "btn small", type: "button", onclick: clearChoice }, "Choose another"));
    }

    async function startUpload(file) {
      if (sending) return;
      showError("");
      picked.file = null;
      uploadBox.hidden = false;
      uploadName.textContent = file.name;
      uploadFill.style.width = "0%";
      uploadBar.setAttribute("aria-valuenow", "0");
      uploadText.textContent = `Copying ${fmtSize(file.size)} to this computer…`;
      sending = sendFile(file, (loaded, total) => {
        const percent = Math.min(100, Math.round((loaded / total) * 100));
        uploadFill.style.width = `${percent}%`;
        uploadBar.setAttribute("aria-valuenow", String(percent));
        uploadText.textContent = `${percent}% · ${fmtSize(loaded)} of ${fmtSize(total)}`;
      });
      drawChosen();
      try {
        const done = await sending.done;
        picked.file = { id: done.id, name: done.name, facts: videoFacts(done) };
      } catch (e) {
        if (e.message !== "Upload cancelled.") showError(e.message);
      }
      sending = null;
      uploadBox.hidden = true;
      drawChosen();
      drawPrevious();
    }

    let earlier = [];
    async function drawPrevious() {
      try {
        earlier = (await api.get("/api/uploads")).uploads.filter((u) => u.kind === "upload");
      } catch (e) {
        /* the list is only a convenience */
      }
      const chosen = picked.file && picked.file.id;
      fill(previous, earlier.length
        ? h("div", { class: "mt" }, h("h3", {}, "Already on this computer"),
            h("ul", { class: "files" }, earlier.slice(0, 5).map((u) => h("li", { class: "file" + (chosen === u.id ? " picked" : "") },
              h("div", { class: "file-main" }, h("strong", {}, u.name),
                h("span", { class: "muted small" }, [fmtSize(u.size), `added ${u.added}`, u.sessions.length ? `${plural(u.sessions.length, "set")} of clips made` : ""].filter(Boolean).join(" · "))),
              chosen === u.id ? h("span", { class: "chip good" }, "Chosen")
                : h("button", { class: "btn small", type: "button", onclick: () => { picked.file = { id: u.id, name: u.name, facts: fmtSize(u.size) }; drawChosen(); drawPrevious(); } }, "Use this one")))))
        : null);
    }

    // --- the Google Drive tab
    const drive = driveChooser((file) => { picked.drive = file; drawChosen(); }, () => picked.drive && picked.drive.id);

    // --- the tabs
    const tabButtons = new Map(SOURCES.map(([key, label]) =>
      [key, h("button", { class: "tab", type: "button", role: "tab", onclick: () => showTab(key) }, label)]));
    const tabs = h("div", { class: "tabs", role: "tablist", "aria-label": "Where the video is" }, [...tabButtons.values()]);
    const panel = h("div", { role: "tabpanel" });
    const listenNotice = () => (info && info.stt && !info.stt.ok
      ? h("div", { class: "notice warn" }, h("strong", {}, "CLIPPER can't listen to videos yet"),
          "A video that isn't on YouTube has no captions, so CLIPPER has to listen to it. ", h("a", { href: "#/setup" }, "Set that up in Setup"), " (about a minute).")
      : null);

    function showTab(key) {
      tab = key;
      for (const [name, button] of tabButtons) button.setAttribute("aria-selected", String(name === key));
      showError("");
      if (key === "link") fill(panel, h("div", { class: "linkrow" }, urlInput, goButton));
      else if (key === "file") fill(panel, listenNotice(), dropZone, uploadBox, chosenBox, h("div", { class: "actions mt" }, goButton), previous);
      else fill(panel, listenNotice(), chosenBox, h("div", { class: "actions mt mb" }, goButton), drive.element);
      if (key === "drive") drive.show();
      if (key === "file") drawPrevious();
      drawChosen();
    }

    async function submit(event) {
      event.preventDefault();
      showError("");
      if (sending) return showError("Wait for the upload to finish first.");
      const style = (view.querySelector("input[name=style]:checked") || {}).value || "drama";
      const options = {
        source: tab, lastUrl: urlInput.value.trim(), style, top: Number(topSelect.value), pickMyself: chooseBox.checked,
        niche: nicheInput.value.trim(), direction: directionInput.value.trim(), captions: captionsBox.checked,
        hook: hookBox.checked, export: exportBox.checked, background: backgroundSelect.value,
      };
      let source;
      if (tab === "link") {
        if (!options.lastUrl) return showError("Paste a link first.");
        source = { type: "link", url: options.lastUrl };
      } else if (picked[tab]) {
        source = { type: tab === "file" ? "upload" : "drive", id: picked[tab].id };
      } else {
        return showError(tab === "file" ? "Choose a video file first." : "Pick a video from your Google Drive first.");
      }
      goButton.disabled = true;
      goButton.textContent = "Starting…";
      try {
        const { id } = await api.post("/api/jobs", {
          kind: options.pickMyself ? "find" : "run", source, style, top: options.top, niche: options.niche,
          direction: options.direction, captions: options.captions, hook: options.hook, export: options.export, background: options.background,
        });
        saveOptions(options);
        location.hash = `#/job/${id}`;
      } catch (e) {
        showError(e.message);
        goButton.textContent = "Find clips";
        drawChosen();
      }
    }

    const notices = [];
    if (info && info.creator && !info.creator.saved) {
      notices.push(
        h("div", { class: "notice" }, h("strong", {}, "Make it fit you"),
          "Tell CLIPPER what you make, once, and the captions, hashtags and trends fit you, with a plan to follow. ",
          h("a", { href: "#/plan" }, "Set up My plan"), " (about a minute)."),
      );
    }
    if (info && (!info.ai.configured || !info.cookies.found)) {
      notices.push(
        h("div", { class: "notice warn" }, h("strong", {}, "Almost ready"),
          !info.ai.configured ? "CLIPPER needs your Claude key. " : "CLIPPER needs your YouTube cookies file (only for YouTube links). ",
          h("a", { href: "#/setup" }, "Open Setup to fix it")),
      );
    }

    const form = h("form", { class: "card", onsubmit: submit, novalidate: true },
      tabs, panel, errorText,
      h("div", { class: "styles", role: "radiogroup", "aria-label": "What kind of clips" }, styleCards),
      h("div", { class: "field-row" },
        h("div", {}, h("label", { class: "field", for: "top" }, "How many clips do you want?"), topSelect),
        h("div", {}, h("label", { class: "field", for: "niche" }, "Your account's topic (for captions)"), nicheInput)),
      h("div", { class: "mt" }, h("label", { class: "check" }, chooseBox, h("span", {}, "Let me choose the moments myself ", h("span", { class: "muted" }, "(I'll show you everything it found first)")))),
      h("details", { class: "more" }, h("summary", {}, "More options"),
        h("div", { class: "field-row" },
          h("div", {}, h("label", { class: "field", for: "direction" }, "Anything specific to look for?"), directionInput,
            mine.direction ? h("button", { class: "btn small mt-s", type: "button", onclick: () => { directionInput.value = mine.direction; directionInput.focus(); } },
              "Fill in from my niche") : null),
          h("div", {}, h("label", { class: "field", for: "background" }, "Behind the video"), backgroundSelect)),
        h("div", { class: "field-row" },
          h("label", { class: "check" }, captionsBox, h("span", {}, "Burn captions into the video")),
          h("label", { class: "check" }, hookBox, h("span", {}, "Show the hook text at the start")),
          h("label", { class: "check" }, exportBox, h("span", {}, "Also copy clips to a Desktop folder (for AirDrop)")))),
    );

    const recent = h("section", { "aria-label": "Recent" });
    const trendNote = info && info.trends
      ? h("p", { class: "small muted" }, "Hashtags use what's trending right now, read on its own. ", trendSummary(info.trends), " ", h("a", { href: "#/setup" }, "Details"))
      : null;
    const page = h("div", {},
      h("div", { class: "hero" },
        h("h1", {}, "Turn a long video into ", h("span", { class: "grad" }, "TikTok clips")),
        h("p", {}, "Paste a link, drop in a video file, or pick one from your Google Drive. CLIPPER finds the best moments, cuts them vertical, adds captions, and writes the titles and hashtags.")),
      notices, form, trendNote, recent);

    if (!isCurrent()) return undefined;
    fill(view, page);
    showTab(tab);
    if (tab === "link") urlInput.focus();

    api.get("/api/sessions").then(({ sessions }) => {
      if (!isCurrent() || !sessions.length) return;
      fill(recent, h("h2", {}, "Recent"), h("div", { class: "session-list" }, sessions.slice(0, 4).map(sessionCard)),
        sessions.length > 4 ? h("p", { class: "small" }, h("a", { href: "#/sessions" }, `See all ${sessions.length}`)) : null);
    }).catch(() => {});
    return () => drive.dispose();
  }

  // ---------------------------------------------------------------------------------------------
  // a job in progress

  function jobView(id, isCurrent) {
    let since = 0;
    let timer = null;
    let stopped = false;

    const title = h("h2", {}, "Working on it…");
    const headline = h("div", { class: "headline", "aria-live": "polite" }, "Starting…");
    const barFill = h("div", { class: "fill" });
    const bar = h("div", { class: "bar", role: "progressbar", "aria-valuemin": "0", "aria-valuemax": "100", "aria-label": "Progress" }, barFill);
    const steps = h("ul", { class: "steps" });
    const live = h("div", { class: "live" });
    const log = h("pre", { class: "log" });
    const details = h("details", { class: "more" }, h("summary", {}, "Show details"), log);
    const cancelButton = h("button", { class: "btn danger small", type: "button", onclick: cancel }, "Cancel");
    const outcome = h("div", {});
    const card = h("div", { class: "card" }, h("div", { class: "actions spread" }, title, cancelButton), headline, bar, steps, live, outcome, details);
    fill(view, card);

    async function cancel() {
      cancelButton.disabled = true;
      try {
        await api.post(`/api/jobs/${id}/cancel`);
      } catch (e) {
        toast(e.message);
      }
    }

    function drawProgress(snap) {
      const p = snap.progress;
      headline.textContent = p.headline;
      barFill.style.width = `${p.percent}%`;
      barFill.classList.toggle("pulse", snap.status === "running");
      bar.setAttribute("aria-valuenow", String(p.percent));
      fill(steps, ...p.steps.map((s) =>
        h("li", { class: s.state }, h("span", { class: "mark", "aria-hidden": "true" }, s.state === "done" ? "✓" : s.state === "active" ? "•" : ""), s.label)));
      live.textContent = snap.live || "";
    }

    function drawLog(lines) {
      if (!lines.length) return;
      const nearBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
      log.append(lines.join("\n") + "\n");
      if (nearBottom) log.scrollTop = log.scrollHeight;
    }

    function finish(snap) {
      cancelButton.hidden = true;
      live.textContent = "";
      if (snap.status === "done") {
        if (snap.kind === "export" && snap.session) {
          api.post("/api/open", { what: "export", session: snap.session }).catch(() => {});
        }
        if (snap.session) {
          if (snap.kind === "youtube") toast("Sent to YouTube. The link is under the clip.");
          location.replace(`#/session/${snap.session}`);
          return;
        }
        title.textContent = "Finished";
        barFill.style.width = "100%";
        return;
      }
      if (snap.status === "cancelled") {
        title.textContent = "Stopped";
        headline.textContent = "You stopped it. Nothing was lost: anything already made is kept.";
        fill(outcome, h("div", { class: "actions" },
          snap.session ? h("a", { class: "btn", href: `#/session/${snap.session}` }, "See what was made") : null,
          h("a", { class: "btn", href: "#/" }, "Back")));
        return;
      }
      title.textContent = "That didn't work";
      headline.textContent = "";
      details.open = true;
      const stuck = steps.querySelector("li.active");
      if (stuck) {
        stuck.classList.replace("active", "failed");
        stuck.querySelector(".mark").textContent = "!";
      }
      fill(outcome,
        h("div", { class: "notice bad" }, h("strong", {}, snap.error || "Something went wrong."),
          snap.error ? "The details below show exactly what happened." : "The details below show exactly what happened. Copying them to me helps."),
        h("div", { class: "actions" },
          snap.session ? h("a", { class: "btn", href: `#/session/${snap.session}` }, "See what was made") : null,
          h("a", { class: "btn primary", href: "#/" }, "Try again"),
          h("button", { class: "btn", type: "button", onclick: () => copyText(log.textContent, "Details copied") }, "Copy details")));
    }

    async function tick() {
      if (stopped) return;
      let snap;
      try {
        snap = await api.get(`/api/jobs/${id}?since=${since}`);
      } catch (e) {
        if (e.status === 404) {
          title.textContent = "I lost track of that one";
          headline.textContent = "CLIPPER was restarted while it was working. Anything it finished is under My clips.";
          cancelButton.hidden = true;
          fill(outcome, h("a", { class: "btn", href: "#/sessions" }, "My clips"));
          return;
        }
        timer = setTimeout(tick, 2000);
        return;
      }
      if (stopped || !isCurrent()) return;
      since = snap.next;
      drawLog(snap.lines);
      drawProgress(snap);
      if (snap.status === "running") timer = setTimeout(tick, 1000);
      else finish(snap);
    }

    tick();
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }

  // ---------------------------------------------------------------------------------------------
  // lists of sessions

  async function sessionsView(isCurrent) {
    const { sessions } = await api.get("/api/sessions");
    if (!isCurrent()) return;
    fill(view, h("div", {},
      h("h1", {}, "My clips"),
      sessions.length
        ? h("div", { class: "session-list" }, sessions.map(sessionCard))
        : h("div", { class: "card" }, h("p", {}, "Nothing here yet."), h("a", { class: "btn primary", href: "#/" }, "Make your first clips"))));
  }

  // ---------------------------------------------------------------------------------------------
  // one session: the moments it found and the clips made from them

  function copyRow(label, text, buttonText) {
    return h("div", { class: "copyrow" },
      h("div", { class: "text" }, h("span", { class: "lbl" }, label), text),
      h("button", { class: "btn small", type: "button", onclick: () => copyText(text, `${label} copied`) }, buttonText || "Copy"));
  }

  const TAG_ROLES = {
    brand: "Your own tag",
    niche: "A broad tag for your niche",
    trend: "From the live trend sources: it is being talked about right now",
    clip: "About what happens in this clip",
  };
  function tagChip(tag, copy) {
    const role = (copy.tag_roles && copy.tag_roles[tag]) || (copy.trend_tags.includes(tag) ? "trend" : "");
    return h("span", { class: "chip" + (role === "trend" ? " good" : ""), title: TAG_ROLES[role] || null }, `#${tag}`);
  }

  // The words CLIPPER would send to YouTube for this clip: shown here to copy, and sent only by the button under them.
  function shortsRows(post) {
    return h("div", {},
      h("div", { class: "group" }, "For YouTube Shorts"),
      copyRow("Shorts title", post.title),
      copyRow("Shorts description", post.description),
      post.tags.length ? copyRow("Shorts tags", post.tags.join(", ")) : null);
  }

  const PRIVACY_CHOICES = [
    ["private", "Private: only you"],
    ["unlisted", "Unlisted: anyone with the link"],
    ["public", "Public: everyone"],
  ];
  const PRIVACY_NOTES = {
    private: "Only you can watch it until you change that in YouTube Studio. Your subscribers aren't sent a notification.",
    unlisted: "Anyone who has the link can watch it. It isn't shown on your channel. Your subscribers aren't sent a notification.",
    public: "Everyone can watch it straight away, so read the title and description above first. Your subscribers aren't sent a notification.",
  };

  // "Publish to YouTube" under a made clip. Private unless the person picks otherwise (the choice is never remembered), public takes a
  // second click, and a clip that is already on the channel needs an explicit "send another copy".
  function publishBlock(pick, sessionId) {
    const youtube = (info && info.youtube) || {};
    const sent = pick.youtube;
    const heading = h("div", { class: "group" }, "Publish to YouTube");
    if (!youtube.connected) {
      return h("div", { class: "mt" }, heading, h("p", { class: "small muted" },
        youtube.configured ? "YouTube isn't connected yet. " : "YouTube isn't set up yet. ", h("a", { href: "#/setup" }, "Open Setup"),
        " to connect it, and clips can be sent to your channel from here."));
    }
    const select = h("select", { id: `privacy-${pick.number}`, class: "compact", "aria-label": "Who can watch it on YouTube" },
      PRIVACY_CHOICES.map(([value, text]) => h("option", { value }, text)));
    const note = h("p", { class: "small muted mt-s" }, PRIVACY_NOTES.private);
    const slot = h("span", {});
    async function send(privacy) {
      const body = { kind: "youtube", session: sessionId, clip: pick.number, privacy };
      if (privacy === "public") body.confirm_public = true; // only ever set here, by the second click on a button that says "publicly"
      if (sent) body.again = true;
      try {
        const { id } = await api.post("/api/jobs", body);
        location.hash = `#/job/${id}`;
      } catch (e) {
        toast(e.message);
      }
    }
    function drawButton() {
      const privacy = select.value;
      note.textContent = PRIVACY_NOTES[privacy];
      const button = sent || privacy === "public"
        ? twoStep(sent ? "Send another copy" : "Post publicly", privacy === "public" ? "Click again to post publicly" : "Click again to send another copy", () => send(privacy))
        : h("button", { class: "btn primary small", type: "button", onclick: () => send(privacy) }, "Send to YouTube");
      if (info && info.busy) {
        button.disabled = true;
        button.title = "Another job is running. Wait for it to finish.";
      }
      fill(slot, button);
    }
    select.addEventListener("change", drawButton);
    drawButton();
    return h("div", { class: "mt" }, heading,
      sent ? h("div", { class: "notice good" },
        h("strong", {}, sent.privacy ? `On your channel as ${sent.privacy}` : "On your channel"),
        sent.uploaded_at ? `Sent ${fmtDate(sent.uploaded_at)}. ` : "",
        h("a", { href: sent.url, target: "_blank", rel: "noopener noreferrer" }, "Watch it ↗"), " · ",
        h("a", { href: sent.studio_url, target: "_blank", rel: "noopener noreferrer" }, "Edit it in YouTube Studio ↗")) : null,
      sent ? h("p", { class: "small muted" }, "Sending it again puts a second copy on your channel.") : null,
      h("div", { class: "actions" }, h("label", { class: "small", for: select.id }, "Who can watch it"), select, slot),
      note);
  }

  function socialBlock(pick) {
    const copy = pick.social;
    if (!copy) return h("div", {}, h("p", { class: "muted small" }, "No caption written for this clip yet."), pick.shorts ? shortsRows(pick.shorts) : null);
    const tags = copy.hashtags.map((t) => `#${t}`);
    const tagLine = tags.join(" ");
    const variants = copy.variants.length ? copy.variants : copy.caption ? [{ style: "caption", caption: copy.caption }] : [];
    const label = (v, i) => (v.style ? v.style.charAt(0).toUpperCase() + v.style.slice(1) : `Caption ${i + 1}`);
    return h("div", {},
      variants.map((v, i) => copyRow(label(v, i), `${v.caption} ${tagLine}`.trim(), "Copy caption + hashtags")),
      tags.length ? h("div", { class: "copyrow" },
        h("div", { class: "text" }, h("span", { class: "lbl" }, "Hashtags"), h("div", { class: "hashtags" }, copy.hashtags.map((t) => tagChip(t, copy)))),
        h("button", { class: "btn small", type: "button", onclick: () => copyText(tagLine, "Hashtags copied") }, "Copy hashtags")) : null,
      copy.pinned_comment ? copyRow("Pinned comment", copy.pinned_comment) : null,
      copy.keywords.length ? h("p", { class: "small muted" }, "Search words: ", copy.keywords.join(", ")) : null,
      pick.shorts ? shortsRows(pick.shorts) : null);
  }

  function pickCard(pick, rank, selection, onSelect, publish) {
    const chips = h("div", { class: "chips" },
      pick.category ? h("span", { class: "chip" }, pick.category) : null,
      pick.drama !== null ? h("span", { class: "chip " + (pick.drama >= 6 ? "good" : "plain"), title: pick.drama_why || "" }, `drama ${pick.drama}/10`) : null,
      pick.promise === 0 ? h("span", { class: "chip warn", title: "Its title or hook says more than the clip shows. Post it under a different title, or pick another moment." }, "may over-promise") : null,
      pick.promise === 2 ? h("span", { class: "chip good", title: "The clip shows what its title and hook say, and ends on the payoff." }, "keeps its promise") : null,
      pick.virality !== null ? h("span", { class: "chip plain" }, `score ${pick.virality}/10`) : null,
      h("span", { class: "chip plain" }, `${pick.start} – ${pick.end}${pick.seconds ? ` · ${Math.round(pick.seconds)} s` : ""}`));
    const checkbox = h("input", { type: "checkbox", checked: selection.has(pick.number), onchange: (e) => onSelect(pick.number, e.target.checked) });
    const body = h("div", {},
      h("div", { class: "head" },
        h("div", {}, h("h3", {}, h("span", { class: "rank" }, `#${rank}`), pick.social && pick.social.title ? pick.social.title : pick.title),
          pick.hook ? h("div", { class: "hook" }, `“${pick.hook}”`) : null),
        pick.rendered ? h("span", { class: "chip good" }, "made") : h("label", { class: "check" }, checkbox, h("span", {}, "Make this one"))),
      chips,
      pick.rendered ? h("div", {}, socialBlock(pick), publish ? publish(pick) : null) : h("p", { class: "muted small mt-s" }, pick.description || ""));
    const card = h("article", { class: "card pick" + (pick.rendered ? " has-video" : "") });
    if (pick.rendered) card.append(h("video", { class: "clip", controls: true, preload: "metadata", playsinline: true, src: pick.video, "aria-label": `Clip: ${pick.title}` }));
    card.append(body);
    return card;
  }

  async function sessionView(id, isCurrent) {
    const data = await api.get(`/api/sessions/${id}`);
    if (!isCurrent()) return;
    const made = data.picks.filter((p) => p.rendered).length;
    const selection = new Set(made === 0 ? data.ranking.slice(0, DEFAULT_TOP).map((i) => data.picks[i].number) : []);
    const makeButton = h("button", { class: "btn primary", type: "button" }, "Make clips");

    makeButton.hidden = data.picks.every((p) => p.rendered); // nothing left to make

    function refreshMakeButton() {
      const n = selection.size;
      makeButton.className = "btn" + (n ? " primary" : "");
      makeButton.textContent = n ? `Make ${plural(n, "clip")}` : made ? "Make more: tick moments below" : "Tick the moments you want";
      makeButton.disabled = n === 0 || !!(info && info.busy);
    }
    makeButton.addEventListener("click", async () => {
      makeButton.disabled = true;
      try {
        const { id: jobId } = await api.post("/api/jobs", {
          kind: "process", session: id, picks: [...selection].sort((a, b) => a - b),
          niche: loadOptions().niche || "", captions: loadOptions().captions !== false, hook: loadOptions().hook !== false,
          background: loadOptions().background || "blurred", export: loadOptions().export !== false,
        });
        location.hash = `#/job/${jobId}`;
      } catch (e) {
        toast(e.message);
        refreshMakeButton();
      }
    });
    refreshMakeButton();

    async function openFolder(what) {
      try {
        const result = await api.post("/api/open", { what, session: id });
        if (!result.opened) toast(`It's here: ${result.path}`);
      } catch (e) {
        toast(e.message);
      }
    }
    async function exportNow() {
      try {
        const { id: jobId } = await api.post("/api/jobs", { kind: "export", session: id });
        location.hash = `#/job/${jobId}`;
      } catch (e) {
        toast(e.message);
      }
    }

    const title = data.video.title || data.url || "Your video";
    const drama = data.drama;
    const picksList = h("div", {}, data.ranking.map((index, position) => {
      const pick = data.picks[index];
      return pickCard(pick, position + 1, selection, (number, on) => {
        if (on) selection.add(number);
        else selection.delete(number);
        refreshMakeButton();
      }, (clip) => publishBlock(clip, id));
    }));

    fill(view, h("div", {},
      h("p", { class: "small" }, h("a", { href: "#/sessions" }, "← My clips")),
      h("div", { class: "card" },
        h("h1", {}, title),
        h("div", { class: "chips" },
          data.video.channel ? h("span", { class: "chip plain" }, data.video.channel) : null,
          h("span", { class: "chip plain" }, fmtDate(data.created)),
          h("span", { class: "chip" }, plural(data.picks.length, "moment")),
          h("span", { class: "chip " + (made ? "good" : "warn") }, `${plural(made, "clip")} made`),
          drama.judged ? h("span", { class: "chip " + (drama.scenes / Math.max(1, drama.total) >= 0.75 ? "good" : "warn") }, `${drama.scenes} of ${drama.total} are drama scenes`) : null,
          data.source && data.source.kind === "drive" ? h("span", { class: "chip plain" }, "From Google Drive") : null,
          data.source && data.source.kind === "file" ? h("span", { class: "chip plain" }, "From a video file") : null,
          isYouTube(data.url) ? h("a", { class: "small", href: data.url, target: "_blank", rel: "noopener noreferrer" }, "Open on YouTube ↗") : null),
        h("div", { class: "actions mt" },
          makeButton,
          made ? h("button", { class: "btn", type: "button", onclick: () => openFolder("clips") }, "Show clips in Finder") : null,
          made ? h("button", { class: "btn", type: "button", onclick: exportNow }, data.exported ? "Update Desktop folder" : "Copy to Desktop folder") : null,
          data.exported ? h("button", { class: "btn", type: "button", onclick: () => openFolder("export") }, `Open Desktop folder (${data.exported})`) : null)),
      data.picks.length ? picksList : h("div", { class: "card" }, "This session didn't find any moments.")));
  }

  // ---------------------------------------------------------------------------------------------
  // my plan: who you are, and what to do about it

  function planCard(plan) {
    return h("div", { class: "card", id: "plan" },
      h("h2", {}, plan.headline),
      plan.sections.map((section) => h("section", { class: "plan-section" },
        h("h3", { class: "sub" }, section.title),
        section.intro ? h("p", { class: "muted" }, section.intro) : null,
        h("ul", { class: "plan-list" }, section.items.map((item) => h("li", {},
          h("span", {}, item.text),
          h("span", { class: "chip plain" }, item.basis_label),
          item.url ? h("a", { class: "small", href: item.url, target: "_blank", rel: "noopener noreferrer" }, `${item.source} ↗`) : null))))),
      h("h3", { class: "sub" }, "How sure is this?"),
      h("p", { class: "muted" }, plan.note),
      h("ul", { class: "plan-list" }, plan.sources.map((source) => h("li", {},
        h("a", { href: source.url, target: "_blank", rel: "noopener noreferrer" }, `${source.name} ↗`),
        h("span", { class: "says small muted" }, source.says)))),
      plan.reports && plan.reports.length ? h("div", {},
        h("h3", { class: "sub" }, "Reports and interviews, and how far to trust them"),
        h("ul", { class: "plan-list" }, plan.reports.map((report) => h("li", {},
          h("a", { href: report.url, target: "_blank", rel: "noopener noreferrer" }, `${report.name} ↗`),
          h("span", { class: "says small muted" }, `${report.kind}. ${report.says}`),
          h("span", { class: "says small muted" }, `How far to trust it: ${report.quality}`),
          h("span", { class: "says small muted" }, report.opened
            ? `Opened and read in full on ${report.checked}.`
            : `Read on ${report.checked} through a web search's summary, because the page could not be opened.`))))) : null);
  }

  const HASHTAG_CHOICES = [
    [3, "Three", "Tight: only what fits best."],
    [4, "Four", "CLIPPER's usual mix."],
    [5, "Five", "The most a clip can have."],
  ];

  async function planView(isCurrent) {
    const data = await api.get("/api/creator");
    if (!isCurrent()) return undefined;
    const me = data.creator;
    const limits = data.limits;
    const problem = problemLine();
    const text = (id, label, value, placeholder, max, hint) => h("div", {},
      h("label", { class: "field", for: id }, label),
      h("input", { type: "text", id, class: "wide", value: value || "", placeholder, maxlength: String(max), autocomplete: "off" }),
      hint ? h("p", { class: "small muted" }, hint) : null);

    // The niches, in groups, each group a small label above its own grid of cards.
    const groups = h("div", {});
    let grid = null;
    let lastGroup = "";
    for (const niche of data.niches) {
      if (niche.group !== lastGroup) {
        lastGroup = niche.group;
        grid = h("div", { class: "styles" });
        groups.append(h("div", { class: "group" }, niche.group), grid);
      }
      grid.append(h("label", { class: "style-card" },
        h("input", { type: "checkbox", name: "niche", value: niche.id, checked: me.niches.includes(niche.id) }),
        h("strong", {}, niche.label), h("span", {}, niche.blurb)));
    }
    groups.addEventListener("change", (event) => {
      const boxes = [...groups.querySelectorAll("input[name=niche]:checked")];
      if (boxes.length > limits.niches) {
        event.target.checked = false;
        problem.textContent = `Pick at most ${limits.niches} niches.`;
        problem.hidden = false;
      } else {
        problem.hidden = true;
      }
    });

    const about = text("about", "In your own words (optional)", me.about, "e.g. GTA 6 and Fortnite, funny and chaotic", limits.about);
    const topics = text("topics", "What do you cover? Games, shows, people", me.topics.join(", "), "e.g. GTA 6, Fortnite", limits.topics * 20,
      `Up to ${limits.topics}, separated by commas. CLIPPER asks the news and search sources about these, not only about the video's title.`);
    const region = text("region", "Your country", me.region, "e.g. United States", limits.region, "Used to read what's trending where you are. Empty means the United States.");
    const brand = text("brand", "Your own hashtag (optional)", me.brand_tag, "e.g. mystreamname", limits.brand_tag, "Goes on every clip, and counts toward the number below.");
    const voice = text("voice", "How you talk (optional)", me.voice, "e.g. dry, a bit sarcastic, never shouting", limits.voice, "Captions are written to sound like you.");
    const avoid = text("avoid", "Words or tags to never use (optional)", me.avoid.join(", "), "e.g. cringe, giveaway", limits.avoid * 30);
    const cta = text("cta", "What should your pinned comment point to? (optional)", me.call_to_action, "e.g. Full stream on my channel", limits.call_to_action);

    const platforms = h("div", { class: "checks" }, Object.entries(data.platforms).map(([key, name]) =>
      h("label", { class: "check" }, h("input", { type: "checkbox", name: "platform", value: key, checked: me.platforms.includes(key) }), h("span", {}, name))));
    const counts = h("div", { class: "styles", role: "radiogroup", "aria-label": "Hashtags per clip" }, HASHTAG_CHOICES.map(([n, title, note]) =>
      h("label", { class: "style-card" }, h("input", { type: "radio", name: "hashtags", value: n, checked: n === me.hashtags }), h("strong", {}, title), h("span", {}, note))));
    const weekChoices = [...new Set([1, 2, 3, 4, 5, 7, 10, 14, 21, me.posts_per_week])].sort((a, b) => a - b);
    const week = h("select", { id: "week", "aria-label": "Clips per week" },
      weekChoices.map((n) => h("option", { value: n, selected: n === me.posts_per_week }, String(n))));

    const planHost = h("div", {}, planCard(data.plan));
    const save = h("button", { class: "btn primary", type: "submit" }, "Save and update my plan");

    async function onSubmit(event) {
      event.preventDefault();
      problem.hidden = true;
      const checked = (name) => [...view.querySelectorAll(`input[name=${name}]:checked`)].map((i) => i.value);
      const body = {
        niches: checked("niche"), about: view.querySelector("#about").value, topics: view.querySelector("#topics").value,
        region: view.querySelector("#region").value, platforms: checked("platform"), hashtags: Number(checked("hashtags")[0]),
        brand_tag: view.querySelector("#brand").value, voice: view.querySelector("#voice").value, avoid: view.querySelector("#avoid").value,
        call_to_action: view.querySelector("#cta").value, posts_per_week: Number(week.value),
      };
      save.disabled = true;
      try {
        const answer = await api.post("/api/creator", body);
        if (!isCurrent()) return;
        fill(planHost, planCard(answer.plan));
        await refreshChrome();
        toast("Saved. Your plan is updated below.");
        planHost.scrollIntoView({ behavior: "smooth", block: "start" });
      } catch (e) {
        problem.textContent = e.message;
        problem.hidden = false;
      } finally {
        save.disabled = false;
      }
    }

    const form = h("form", { class: "card", onsubmit: onSubmit, novalidate: true },
      h("h2", {}, "About you"),
      h("p", { class: "muted" }, "Everything here is optional, and stays on this computer. The more you fill in, the more specific your captions, hashtags, trends and plan get."),
      h("h3", { class: "sub" }, `What do you make? Pick up to ${limits.niches}`),
      groups,
      h("div", { class: "field-row" }, about, topics),
      h("div", { class: "field-row" }, region, brand),
      h("div", { class: "field-row" }, voice, avoid),
      h("div", { class: "field-row" }, cta,
        h("div", {}, h("label", { class: "field", for: "week" }, "Clips you want to post a week"), week)),
      h("h3", { class: "sub" }, "Where do you post?"), platforms,
      h("h3", { class: "sub" }, "Hashtags on each clip"), counts,
      problem,
      h("div", { class: "actions mt" }, save));

    const page = h("div", {},
      h("div", { class: "hero" },
        h("h1", {}, "My ", h("span", { class: "grad" }, "plan")),
        h("p", {}, "Tell CLIPPER what you make, once. Captions, hashtags, trends and the moments it looks for then fit you, and you get a plan to follow.")),
      form, planHost);
    fill(view, page);
    return undefined;
  }

  // ---------------------------------------------------------------------------------------------
  // setup: your own keys, Google Drive, and the videos kept on this computer

  const MODELS = {
    "claude-opus-5-5": ["Opus 5.5", "The most capable. Highest price. CLIPPER's default."],
    "claude-sonnet-5-5": ["Sonnet 5.5", "About half of Opus's price."],
    "claude-haiku-5-5": ["Haiku 5.5", "The cheapest, about 1/40 of Opus's price. Not tried yet on finding moments, so test it on one video first."],
  };
  const LISTENERS = { openai: "OpenAI", groq: "Groq" };

  const knownKey = (name) => ((info && info.keys) || {})[name] || { set: false, hint: "", from_computer: false };
  const problemLine = () => h("p", { class: "error-text", role: "alert", hidden: true });
  const secretInput = (id, label, name, placeholder) => h("input", {
    type: "password", id, class: "keyfield", autocomplete: "off", spellcheck: "false", "aria-label": label,
    placeholder: knownKey(name).set ? "Saved. Paste a new one to replace it" : placeholder,
  });
  const savedChip = (name) => {
    const key = knownKey(name);
    return key.set ? h("span", { class: "chip good" }, key.hint && key.hint !== "set" ? `Saved ${key.hint}` : "Saved") : h("span", { class: "chip warn" }, "Not set");
  };
  const fromComputerNote = (name) => (knownKey(name).from_computer
    ? h("p", { class: "small muted" }, "This one is also set in your computer's own settings, and those win over what's saved here.") : null);

  // Writes keys and choices to the .env file through the app. The answer never contains a key, only whether it is set.
  async function saveSettings(changes, problem, button, said) {
    problem.hidden = true;
    if (!Object.keys(changes).length) {
      problem.textContent = "There's nothing new to save yet: type or choose something first.";
      problem.hidden = false;
      return false;
    }
    button.disabled = true;
    try {
      const result = await api.post("/api/settings", { changes });
      toast(result.shadowed.length ? "Saved, but your computer's own settings win for that one." : said || "Saved");
      return true;
    } catch (e) {
      problem.textContent = e.message;
      problem.hidden = false;
      return false;
    } finally {
      button.disabled = false;
    }
  }

  // A button that wants a second click before it does something that can't be undone.
  function twoStep(label, sure, action) {
    const button = h("button", { class: "btn small danger", type: "button" }, label);
    let timer = null;
    button.addEventListener("click", () => {
      if (timer) {
        clearTimeout(timer);
        timer = null;
        button.textContent = label;
        action();
        return;
      }
      button.textContent = sure;
      timer = setTimeout(() => {
        timer = null;
        button.textContent = label;
      }, 4000);
    });
    return button;
  }

  function claudeCard(refresh) {
    const problem = problemLine();
    const keyInput = secretInput("claude-key", "Claude API key", "CLIPPER_API_KEY", "sk-ant-…");
    const offered = (info && info.presets && info.presets.models) || [];
    const modelNow = (info && info.ai && info.ai.model) || offered[0] || "";
    const models = offered.map((model) => h("label", { class: "style-card" },
      h("input", { type: "radio", name: "model", value: model, checked: model === modelNow }),
      h("strong", {}, (MODELS[model] || [model, ""])[0]), h("span", {}, (MODELS[model] || [model, ""])[1])));
    const save = h("button", { class: "btn primary", type: "button" }, "Save");
    save.addEventListener("click", async () => {
      const changes = {};
      if (keyInput.value.trim()) changes.CLIPPER_API_KEY = keyInput.value.trim();
      const model = (view.querySelector("input[name=model]:checked") || {}).value;
      if (model && model !== modelNow) changes.CLIPPER_MODEL = model;
      if (await saveSettings(changes, problem, save)) refresh();
    });
    return h("div", { class: "card" },
      h("div", { class: "actions spread" }, h("h2", {}, "Your Claude key"), savedChip("CLIPPER_API_KEY")),
      h("p", { class: "muted" }, "CLIPPER uses Claude to find the moments and write the captions. Use your own key from platform.claude.com (Settings, API keys): you pay Anthropic directly for what you use, and your key never leaves this computer except to go to Anthropic. A Claude.ai subscription does not pay for API use."),
      h("label", { class: "field", for: "claude-key" }, "Claude API key"), keyInput, fromComputerNote("CLIPPER_API_KEY"),
      h("h3", { class: "sub" }, "Which Claude to use"),
      h("div", { class: "styles" }, models),
      h("p", { class: "small muted mt-s" }, "Rough cost of finding the moments in a 3-hour stream, worked out from Anthropic's published prices (December 2026) and a made-up transcript of that length: Opus $1.60 to $4.80, Sonnet $0.80 to $2.40, Haiku $0.04 to $0.12. Listening to the video is billed separately by its own service. An estimate, not a bill."),
      problem,
      h("div", { class: "actions mt" }, save,
        knownKey("CLIPPER_API_KEY").set && !knownKey("CLIPPER_API_KEY").from_computer
          ? twoStep("Remove my key", "Click again to remove", async () => {
              if (await saveSettings({ CLIPPER_API_KEY: "" }, problem, save, "Key removed")) refresh();
            }) : null));
  }

  function listeningCard(refresh) {
    const problem = problemLine();
    const presets = (info && info.presets && info.presets.stt) || {};
    const keyInput = secretInput("stt-key", "Speech-to-text key", "CLIPPER_STT_API_KEY", "Paste the key");
    const base = knownKey("CLIPPER_STT_BASE_URL").hint;
    let choice = knownKey("CLIPPER_STT").hint === "local" ? "local"
      : Object.keys(presets).find((name) => presets[name].CLIPPER_STT_BASE_URL === base) || (base ? "custom" : "openai");
    const choices = new Map([...Object.keys(presets), "local"].map((name) => [name, h("button", {
      class: "btn small", type: "button", "aria-pressed": String(name === choice),
      onclick: () => {
        choice = name;
        for (const [other, button] of choices) button.setAttribute("aria-pressed", String(other === choice));
      },
    }, name === "local" ? "On this computer (free, slower)" : LISTENERS[name] || name)]));
    const stt = (info && info.stt) || { ok: false, message: "" };
    const save = h("button", { class: "btn primary", type: "button" }, "Save");
    save.addEventListener("click", async () => {
      const changes = {};
      if (choice === "local") changes.CLIPPER_STT = "local";
      else if (presets[choice]) Object.assign(changes, presets[choice], { CLIPPER_STT: "api" });
      if (keyInput.value.trim()) changes.CLIPPER_STT_API_KEY = keyInput.value.trim();
      if (await saveSettings(changes, problem, save)) refresh();
    });
    return h("div", { class: "card" },
      h("div", { class: "actions spread" }, h("h2", {}, "Listening to videos"), h("span", { class: "chip " + (stt.ok ? "good" : "warn") }, stt.ok ? "Ready" : "Needs setup")),
      h("p", { class: "muted" }, "A video that isn't on YouTube has no captions, so CLIPPER listens to it and writes them itself (speech-to-text). Pick who listens:"),
      h("div", { class: "actions", role: "group", "aria-label": "Who listens" }, [...choices.values()]),
      h("p", { class: "small muted mt-s" }, "OpenAI and Groq listen over the internet and bill the key's owner. “On this computer” is free but slower, and needs one extra install in the Terminal: pip install faster-whisper."),
      h("label", { class: "field mt", for: "stt-key" }, "Key for OpenAI or Groq (not needed for “On this computer”)"),
      keyInput, fromComputerNote("CLIPPER_STT_API_KEY"),
      h("p", { class: "small mt-s" }, stt.message),
      problem,
      h("div", { class: "actions mt" }, save));
  }

  // The Connect button of a Google card: opens Google's sign-in, waits for it, then says so and redraws the page.
  // `service` is "google" (Google Drive) or "youtube"; `problem` is the card's line for what went wrong.
  function connectButton(service, label, connectedText, problem, refresh) {
    const button = h("button", { class: "btn primary", type: "button" }, label);
    button.addEventListener("click", async () => {
      button.disabled = true;
      button.textContent = "Finish in the Google window…";
      let waiting = true;
      const stop = () => { waiting = false; };
      window.addEventListener("hashchange", stop, { once: true });
      try {
        const status = await connectGoogle(() => waiting, service);
        if (status === undefined) return;
        if (status) {
          toast(connectedText);
          refresh();
          return;
        }
        problem.textContent = "That didn't finish. Try connecting again.";
        problem.hidden = false;
      } catch (e) {
        problem.textContent = e.message;
        problem.hidden = false;
      }
      button.disabled = false;
      button.textContent = label;
    });
    return button;
  }

  function disconnectButton(service, refresh) {
    const button = h("button", { class: "btn", type: "button" }, "Disconnect");
    button.addEventListener("click", async () => {
      try {
        const result = await api.post(`/api/${service}/disconnect`);
        toast(result.message || "Disconnected");
        refresh();
      } catch (e) {
        toast(e.message);
      }
    });
    return button;
  }

  // Where the one-time setup happens. A link, because "go to Google Cloud" does not say where that is.
  function cloudConsoleLink() {
    return h("a", { href: "https://console.cloud.google.com/", target: "_blank", rel: "noopener noreferrer" }, "console.cloud.google.com ↗");
  }

  function googleCard(refresh) {
    const problem = problemLine();
    const connectProblem = problemLine();
    const google = (info && info.google) || {};
    const idInput = h("input", {
      type: "text", id: "g-id", class: "keyfield", autocomplete: "off", spellcheck: "false", "aria-label": "Google client ID",
      placeholder: "1234567890-abc….apps.googleusercontent.com", value: knownKey("CLIPPER_GOOGLE_CLIENT_ID").hint || "",
    });
    const secretField = secretInput("g-secret", "Google client secret", "CLIPPER_GOOGLE_CLIENT_SECRET", "GOCSPX-…");
    const save = h("button", { class: "btn", type: "button" }, "Save");
    save.addEventListener("click", async () => {
      const changes = {};
      if (idInput.value.trim() !== knownKey("CLIPPER_GOOGLE_CLIENT_ID").hint) changes.CLIPPER_GOOGLE_CLIENT_ID = idInput.value.trim();
      if (secretField.value.trim()) changes.CLIPPER_GOOGLE_CLIENT_SECRET = secretField.value.trim();
      if (await saveSettings(changes, problem, save)) refresh();
    });
    const connect = connectButton("google", "Connect Google Drive", "Google Drive is connected", connectProblem, refresh);
    const disconnect = disconnectButton("google", refresh);
    return h("div", { class: "card" },
      h("div", { class: "actions spread" }, h("h2", {}, "Google Drive"),
        google.connected ? h("span", { class: "chip good" }, google.email ? `Connected as ${google.email}` : "Connected")
          : h("span", { class: "chip warn" }, google.configured ? "Not connected" : "Not set up")),
      h("p", { class: "muted" }, "Pick long videos from your Google Drive instead of uploading them. CLIPPER only asks to view your files: it can't change or delete anything. It talks to Google from this computer, and the sign-in is kept in a private file in the CLIPPER folder."),
      h("div", { class: "actions" }, google.connected ? disconnect : google.configured ? connect : null),
      connectProblem,
      h("details", { class: "more", open: !google.configured },
        h("summary", {}, google.configured ? "My Google client ID and secret" : "One-time setup (about five minutes)"),
        h("p", { class: "small muted" }, "Why you need this: Google lets a program sign in to an account only if the program is registered with Google first. CLIPPER runs on your own computer, so you register your own private copy, and these steps do that. The same setup serves Google Drive and YouTube. CLIPPER never sees your Google password."),
        h("ol", { class: "steps-list" },
          h("li", {}, "Go to ", cloudConsoleLink(), ", sign in with your Google account, and make a project (any name)."),
          h("li", {}, "Open APIs & Services, then Library, and turn on “Google Drive API” (to pick videos from Drive) and “YouTube Data API v3” (to send clips to YouTube). Turn on only the one you want if you only want one."),
          h("li", {}, "Open the OAuth consent screen. Choose “External”, fill in the app name and your email, and under “Test users” add your own Google address (and a friend's, if they'll use it too)."),
          h("li", {}, "Open Credentials, then Create credentials, then OAuth client ID. For the type choose “Desktop app”."),
          h("li", {}, "Copy the client ID and the client secret into the boxes below."),
          h("li", {}, "Press Connect. Google will say the app isn't verified, which is expected for your own app: choose Advanced, then Continue.")),
        h("label", { class: "field mt", for: "g-id" }, "Client ID"), idInput,
        h("label", { class: "field mt-s", for: "g-secret" }, "Client secret"), secretField, fromComputerNote("CLIPPER_GOOGLE_CLIENT_SECRET"),
        problem,
        h("div", { class: "actions mt" }, save)));
  }

  // Publishing to the person's own YouTube channel. It shares the Google Drive card's client ID and secret (one Google Cloud project),
  // but has its own permission and its own sign-in, so each can be connected and removed on its own.
  function youtubeCard(refresh) {
    const connectProblem = problemLine();
    const youtube = (info && info.youtube) || {};
    const google = (info && info.google) || {};
    const connect = connectButton("youtube", "Connect YouTube", "YouTube is connected", connectProblem, refresh);
    const disconnect = disconnectButton("youtube", refresh);
    return h("div", { class: "card" },
      h("div", { class: "actions spread" }, h("h2", {}, "YouTube Shorts"),
        youtube.connected ? h("span", { class: "chip good" }, "Connected")
          : h("span", { class: "chip warn" }, youtube.configured ? "Not connected" : "Not set up")),
      h("p", { class: "muted" }, "Send a finished clip to your own YouTube channel from the clip's page. Nothing is posted until you press the button on a clip, and it goes up as Private unless you choose otherwise, so you can look it over in YouTube Studio first. CLIPPER asks only for the permission to upload. Google's page words that as “Manage your YouTube videos”, and CLIPPER uses it for nothing but sending the clip you pick. The sign-in is kept in a private file in the CLIPPER folder."),
      h("div", { class: "actions" }, youtube.connected ? disconnect : youtube.configured ? connect : null),
      connectProblem,
      !youtube.configured ? h("div", { class: "notice warn mt-s" }, h("strong", {}, "Set up Google first"),
        "YouTube uses the same Client ID and secret as Google Drive, so there is one setup for both. Follow the steps on the Google Drive card above (you only need “YouTube Data API v3” in its step 2), then come back here.") : null,
      h("details", { class: "more", open: !youtube.connected && !!google.configured },
        h("summary", {}, "One-time setup (a few minutes)"),
        h("ol", { class: "steps-list" },
          h("li", {}, "In the Google project you made for the Client ID (", cloudConsoleLink(), "), open APIs & Services, then Library, and turn on “YouTube Data API v3”."),
          h("li", {}, "Open the OAuth consent screen and check that the Google account that owns your channel is listed under “Test users”."),
          h("li", {}, "Nothing to copy: the Client ID and secret on the Google Drive card are used."),
          h("li", {}, "Press Connect YouTube and allow the upload permission. Google will say the app isn't verified, which is expected for your own app: choose Advanced, then Continue.")),
        h("p", { class: "small muted" }, "Google lets a project upload up to 100 videos a day by default, which is plenty. If YouTube refuses an upload, CLIPPER shows the reason in plain words.")));
  }

  function videosCard(refresh) {
    const body = h("p", { class: "muted" }, "Looking…");
    api.get("/api/uploads").then(({ uploads }) => {
      if (!uploads.length) return fill(body, "Nothing here yet. Videos you upload or take from Google Drive are kept here so you can use them again.");
      const total = uploads.reduce((sum, u) => sum + u.size, 0);
      return fill(body,
        h("p", { class: "small" }, `${plural(uploads.length, "video")}, ${fmtSize(total)} in all.`),
        h("ul", { class: "files" }, uploads.map((u) => h("li", { class: "file" },
          h("div", { class: "file-main" }, h("strong", {}, u.name),
            h("span", { class: "muted small" }, [u.kind === "drive" ? "From Google Drive" : "Uploaded", fmtSize(u.size), `added ${u.added}`, u.sessions.length ? `used for ${plural(u.sessions.length, "set")} of clips` : ""].filter(Boolean).join(" · "))),
          twoStep("Delete", "Click again to delete", async () => {
            try {
              await api.post("/api/uploads/delete", { id: u.id });
              refresh();
            } catch (e) {
              toast(e.message);
            }
          })))));
    }).catch((e) => fill(body, e.message));
    return h("div", { class: "card" },
      h("h2", {}, "Videos kept on this computer"),
      h("p", { class: "muted" }, "Clips you already made are never deleted. Without the video, though, CLIPPER can't make more clips from it until you add it again."),
      body);
  }

  // ---------------------------------------------------------------------------------------------
  // setup check

  async function setupView(isCurrent) {
    const refresh = async () => {
      const place = window.scrollY;
      await route();
      window.scrollTo(0, place);
    };
    const rows = h("div", { class: "rows", "aria-live": "polite" }, h("p", { class: "muted" }, "Checking…"));
    const runButton = h("button", { class: "btn primary", type: "button" }, "Run the check");
    const aiButton = h("button", { class: "btn", type: "button" }, "Test the AI connection");

    async function check(ai) {
      runButton.disabled = aiButton.disabled = true;
      fill(rows, h("p", { class: "muted" }, ai ? "Asking the AI a tiny question…" : "Checking…"));
      try {
        const result = await api.post("/api/doctor", { ai });
        if (!isCurrent()) return;
        fill(rows, ...(result.rows.length
          ? result.rows.map((r) => h("div", { class: "row " + (r.level === "ok" ? "" : r.level) },
              h("span", { class: "chip badge " + (r.level === "ok" ? "good" : r.level === "warn" ? "warn" : "bad") }, r.level === "ok" ? "OK" : r.level === "warn" ? "Check" : "Fix"),
              h("span", {}, r.message)))
          : [h("pre", { class: "log" }, result.output || "No output.")]));
        await refreshChrome();
      } catch (e) {
        fill(rows, h("div", { class: "notice bad" }, e.message));
      } finally {
        runButton.disabled = aiButton.disabled = false;
      }
    }
    runButton.addEventListener("click", () => check(false));
    aiButton.addEventListener("click", () => check(true));

    const trendBox = h("div", { class: "rows", "aria-live": "polite" });
    const trendButton = h("button", { class: "btn", type: "button" }, "Check the trend sources");
    function drawTrends(t, lines) {
      const rowsOut = [];
      if (t && t.failure) rowsOut.push(h("div", { class: "row warn" }, h("span", { class: "chip badge warn" }, "Check"), h("span", {}, `The last read had a problem (${t.failure}). It tries again within the hour.`)));
      for (const line of lines || (t && t.notes) || []) {
        const bad = line.includes("FAILED");
        const skipped = line.includes("skipped");
        rowsOut.push(h("div", { class: "row " + (bad ? "fail" : skipped ? "warn" : "") },
          h("span", { class: "chip badge " + (bad ? "bad" : skipped ? "warn" : "good") }, bad ? "Failed" : skipped ? "Skipped" : "OK"),
          h("span", {}, line.replace(": FAILED, ", ": ").replace(/: skipped: /, ": "))));
      }
      if (t && t.hot && t.hot.length) rowsOut.push(h("p", { class: "small" }, h("strong", {}, "Hot and relevant: "), t.hot.join(", ")));
      if (t && t.tags && t.tags.length) rowsOut.push(h("div", { class: "hashtags" }, t.tags.map((tag) => h("span", { class: "chip" }, `#${tag}`))));
      fill(trendBox, ...rowsOut);
    }
    drawTrends(info && info.trends, null);
    trendButton.addEventListener("click", async () => {
      trendButton.disabled = true;
      fill(trendBox, h("p", { class: "muted" }, "Reading the sources… this takes up to half a minute."));
      try {
        const result = await api.post("/api/trends/check");
        if (!isCurrent()) return;
        drawTrends(result.status, null);
        if (!result.ok) trendBox.prepend(h("div", { class: "notice warn" }, "Nothing could be read. Check your internet connection."));
        await refreshChrome();
      } catch (e) {
        fill(trendBox, h("div", { class: "notice bad" }, e.message));
      } finally {
        trendButton.disabled = false;
      }
    });
    const trendCard = h("div", { class: "card" },
      h("h2", {}, "Hashtags: what's trending now"),
      h("p", { class: "muted" }, "CLIPPER reads public sources on its own (search trends, Wikipedia, news, social topics, and what people search for about your video) and uses what fits each clip. This is not TikTok's own data: TikTok offers no feed for that. ", trendSummary(info && info.trends)),
      h("div", { class: "actions" }, trendButton), trendBox);

    fill(view, h("div", {},
      h("h1", {}, "Is everything ready?"),
      h("div", { class: "card" },
        h("div", { class: "actions" }, runButton, aiButton,
          h("button", { class: "btn", type: "button", onclick: () => api.post("/api/open", { what: "project" }).catch((e) => toast(e.message)) }, "Open the CLIPPER folder")),
        rows),
      claudeCard(refresh),
      listeningCard(refresh),
      googleCard(refresh),
      youtubeCard(refresh),
      videosCard(refresh),
      trendCard,
      h("div", { class: "card help" },
        h("h2", {}, "If something needs fixing"),
        h("h3", {}, "AI key"),
        h("p", {}, "CLIPPER uses Claude. Make a key at platform.claude.com (Settings, API keys); it starts with ", h("code", {}, "sk-ant-"), ". Add a few dollars of credit there too, then paste the key into “Your Claude key” above."),
        h("p", {}, "Advanced: the keys are saved in the file named ", h("code", {}, ".env"), " in the CLIPPER folder, and you can edit that file by hand instead. If the check says it ignored an old address or model, you can delete those lines."),
        h("h3", {}, "YouTube cookies"),
        h("p", {}, "While logged in to YouTube, use the “Get cookies.txt LOCALLY” browser extension to export cookies for youtube.com only. Save the file as ", h("code", {}, "cookies.txt"), " inside the CLIPPER folder."),
        h("h3", {}, "ffmpeg"),
        h("p", {}, "ffmpeg cuts and captions the video. If the check says it's missing, the README's setup section shows how to install it."))));
    check(false);
  }

  // ---------------------------------------------------------------------------------------------
  // router

  const routes = [
    [/^#\/?$/, homeView],
    [/^#\/job\/([A-Za-z0-9_-]+)$/, jobView],
    [/^#\/sessions$/, sessionsView],
    [/^#\/session\/([0-9]{8}_[0-9]{6})$/, sessionView],
    [/^#\/setup$/, setupView],
    [/^#\/plan$/, planView],
  ];

  async function route() {
    if (dispose) {
      dispose();
      dispose = null;
    }
    const token = ++routeToken;
    const isCurrent = () => token === routeToken;
    const hash = location.hash || "#/";
    markNav(hash);
    await refreshChrome();
    if (!isCurrent()) return;
    for (const [pattern, handler] of routes) {
      const match = hash.match(pattern);
      if (!match) continue;
      try {
        const result = await handler(...match.slice(1), isCurrent);
        if (isCurrent() && typeof result === "function") dispose = result;
        else if (typeof result === "function") result();
      } catch (e) {
        if (isCurrent()) {
          fill(view, h("div", { class: "notice bad" }, h("strong", {}, "That didn't load."), e.message, " ", h("a", { href: "#/" }, "Back to the start")));
        }
      }
      if (isCurrent()) {
        window.scrollTo(0, 0);
      }
      return;
    }
    location.hash = "#/";
  }

  window.addEventListener("hashchange", route);
  route();
})();
