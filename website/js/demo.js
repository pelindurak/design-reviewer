// Simulated Design Reviewer chat. All replies come from js/data.js; nothing leaves the browser.
(function () {
  const D = window.DR_DATA, R = D.replies;
  const $ = id => document.getElementById(id);
  const thread = $("thread"), msgs = $("msgs"), chips = $("chips"), input = $("input");
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const wait = ms => new Promise(r => setTimeout(r, reduceMotion ? Math.min(ms, 200) : ms));

  const STEPS = [
    { id: "attach", title: "Attach a screenshot", hint: "Pick a sample screen" },
    { id: "review", title: "Get the review", hint: "Verdict, top 3 fixes, notes" },
    { id: "follow", title: "Ask a follow-up", hint: "Tap a suggested question" },
    { id: "brand", title: "Save your brand", hint: "Colors and fonts" },
    { id: "export", title: "Export in your brand", hint: "PDF and zip action list" },
  ];

  let st;
  function reset() {
    st = { sample: null, attached: null, reviewed: false, brand: false,
           exportAsked: false, brandExported: false, busy: false, done: new Set(), used: new Set() };
    thread.innerHTML = "";
    clearAttachment();
    input.value = "";
    renderEmpty();
    renderSteps();
    renderChips();
  }

  // ---------- Steps ----------
  function markDone(id) { st.done.add(id); renderSteps(); }
  function renderSteps() {
    const cur = STEPS.find(s => !st.done.has(s.id));
    $("steps").innerHTML = STEPS.map((s, i) =>
      `<li class="${st.done.has(s.id) ? "done" : (cur && cur.id === s.id ? "current" : "")}">
        <span class="dot"><span>${i + 1}</span></span><div>${s.title}<small>${s.hint}</small></div></li>`).join("");
    const n = cur ? STEPS.indexOf(cur) + 1 : STEPS.length;
    $("mobile-step").textContent = cur ? `Demo step ${n} of ${STEPS.length}: ${cur.title}` : "All steps done. Try another sample or the real agent.";
  }

  // ---------- Rendering ----------
  function scrollDown() { requestAnimationFrame(() => { msgs.scrollTop = msgs.scrollHeight; }); }
  function add(el) { $("empty")?.remove(); thread.appendChild(el); scrollDown(); return el; }

  function userMsg(text, img) {
    const el = document.createElement("div");
    el.className = "msg user";
    el.innerHTML = `<div class="bubble">${img ? `<img class="att" src="${img.src}" alt="${DR.esc(img.alt)}">` : ""}<p></p></div>`;
    el.querySelector("p").textContent = text || "";
    return add(el);
  }
  function agentMsg(html) {
    const el = document.createElement("div");
    el.className = "msg agent";
    el.innerHTML = `<img class="av" src="assets/avatar.png" alt=""><div class="bubble"><div class="meta">Design Reviewer</div><div class="body">${html}</div></div>`;
    return add(el);
  }
  function note(html) {
    const el = document.createElement("div");
    el.className = "note";
    el.innerHTML = html;
    return add(el);
  }
  async function think(lines, ms) {
    const el = agentMsg(`<div class="thinking"><span class="dots"><i></i><i></i><i></i></span><div><span class="tl">${lines[0]}</span></div></div>`);
    const tl = el.querySelector(".tl");
    const step = ms / lines.length;
    for (let i = 1; i < lines.length; i++) { await wait(step); tl.textContent = lines[i]; }
    await wait(step);
    el.remove();
  }
  async function reply(mdText, opts = {}) {
    await think(opts.thinking || ["Thinking…"], opts.ms || 900);
    return agentMsg(DR.md(mdText));
  }

  function renderEmpty() {
    const el = document.createElement("div");
    el.className = "empty"; el.id = "empty";
    el.innerHTML = `
      <img src="assets/avatar.png" alt="">
      <h1>Design Reviewer</h1>
      <p>Send a screenshot of a landing page or app screen and get your top 3 fixes, exactly how to make them, and what's already working.</p>
      <h2>Start with a sample screenshot</h2>
      <div class="samples">${sampleCards()}</div>
      <h2>Starter prompts</h2>
      <div class="starters">
        <button class="starter" type="button" data-starter="landing">I'll attach a landing page screenshot for you to review</button>
        <button class="starter" type="button" data-starter="caps">What can you do?</button>
        <button class="starter" type="button" data-starter="brand">Brand rules: ${D.brandRules}</button>
        <button class="starter" type="button" data-starter="signup">I'll attach my mobile signup screen. The goal is more signups</button>
      </div>`;
    thread.appendChild(el);
    el.querySelectorAll("[data-sample]").forEach(b => b.addEventListener("click", () => attachSample(b.dataset.sample, true)));
    el.querySelectorAll("[data-starter]").forEach(b => b.addEventListener("click", () => starter(b.dataset.starter)));
  }
  function sampleCards() {
    return D.samples.map(s => `
      <button class="sample" type="button" data-sample="${s.id}">
        <div class="thumb ${s.id === "signup" ? "" : "wide"}"><img src="assets/samples/${s.id}-before.png" alt=""></div>
        <b>${s.title}</b><small>${s.subtitle} · "${s.note}"</small>
      </button>`).join("");
  }

  // ---------- Chips ----------
  function renderChips() {
    const list = [];
    if (st.busy || ($("empty") && !st.attached)) { chips.innerHTML = ""; return; }
    if (!st.reviewed) {
      if (st.attached) list.push({ t: "Send for review", primary: true, act: () => send() });
      else {
        list.push({ t: "📎 Pick a sample screenshot", primary: true, act: openPicker });
        if (!st.used.has("caps")) list.push({ t: "What can you do?" });
        if (!st.brand) list.push({ t: "Brand rules: " + D.brandRules, brandChip: true });
      }
    } else {
      const s = st.sample;
      const followDone = st.done.has("follow");
      if (st.attached) list.push({ t: "Send for review", primary: true, act: () => send() });
      if (st.exportAsked) list.push({ t: "Yes, export it", primary: true });
      else list.push({ t: "Export this for my designer", primary: followDone && st.brand && !st.brandExported });
      let first = true;
      s.chips.forEach(c => { if (!st.used.has(s.id + c)) { list.push({ t: c, key: s.id + c, primary: !followDone && first }); first = false; } });
      if (!st.brand) list.push({ t: "Brand rules: " + D.brandRules, brandChip: true, primary: followDone });
      if (!st.attached) list.push({ t: "Review another sample", act: openPicker });
    }
    let seen = false;
    list.forEach(c => { if (c.primary) { if (seen) c.primary = false; seen = true; } });
    chips.innerHTML = "";
    list.forEach(c => {
      const b = document.createElement("button");
      b.type = "button"; b.className = "chip" + (c.primary ? " primary pulse" : "");
      b.textContent = c.brandChip ? "🎨 Save brand rules" : c.t;
      if (c.brandChip) b.title = c.t;
      b.addEventListener("click", () => c.act ? c.act() : send(c.t, c.key));
      chips.appendChild(b);
    });
  }

  // ---------- Attachments ----------
  function attachSample(id, fromEmpty) {
    const s = D.samples.find(x => x.id === id);
    st.attached = { sample: s, src: `assets/samples/${s.id}-before.png`, name: s.file };
    $("attached-img").src = st.attached.src;
    $("attached-name").textContent = s.file;
    $("attached").classList.add("on");
    if (!input.value.trim()) input.value = s.note;
    if ($("picker").open) $("picker").close();
    markDone("attach");
    renderChips();
    input.focus();
    if (fromEmpty) scrollDown();
  }
  function clearAttachment() {
    st && (st.attached = null);
    $("attached").classList.remove("on");
    $("attached-img").removeAttribute("src");
  }
  function openPicker() {
    $("picker-samples").innerHTML = sampleCards();
    $("picker-samples").querySelectorAll("[data-sample]").forEach(b => b.addEventListener("click", () => attachSample(b.dataset.sample)));
    $("picker").showModal();
  }

  // ---------- Conversation ----------
  function primary() { return st.brand ? "#0F766E (your brand color)" : st.sample.default_primary; }
  function fill(t) { return t.split("{{primary}}").join(primary()); }

  async function starter(kind) {
    if (kind === "caps") return send("What can you do?");
    if (kind === "brand") return send("Brand rules: " + D.brandRules);
    attachSample(kind);
    input.value = kind === "signup" ? "I'll attach my mobile signup screen. The goal is more signups" : "I'll attach a landing page screenshot for you to review";
    send();
  }

  async function send(text, key) {
    if (st.busy) return;
    text = (text ?? input.value).trim();
    const att = st.attached;
    if (!text && !att) { openPicker(); return; }
    if (key) st.used.add(key);
    input.value = ""; autosize();
    userMsg(text, att ? { src: att.src, alt: "Attached screenshot: " + att.name } : null);
    clearAttachment();
    st.busy = true; renderChips();
    try {
      if (att && att.own) await ownUpload();
      else if (att) await review(att.sample);
      else await route(text);
    } finally {
      st.busy = false; renderChips();
    }
  }

  async function review(s) {
    st.sample = s; st.reviewed = true; st.exportAsked = false;
    await think(["Reading the screenshot…", "Checking the 9-point list…", "Writing your top 3 fixes…"], 2400);
    const p = t => fill(t);
    const lines = [
      `**Verdict:** ${p(s.verdict)}`, "", "**Top 3 fixes**",
      ...s.fixes.map((f, i) => `${i + 1}. **${p(f.el)}:** ${p(f.problem)} **Fix:** ${p(f.fix)}`), "",
      ...Object.entries(s.notes).flatMap(([k, v]) => [`**${k}:** ${p(v)}`, ""]),
      `**What works:** ${p(s.works)}`,
    ];
    const el = agentMsg(DR.md(lines.join("\n")) + `<div class="ending">${DR.md(R.endingAsk)}</div>`);
    markDone("review");
    if (st.brand) note("This review follows your saved brand rules: the fixes use #0F766E.");
    el.scrollIntoView({ block: "start", behavior: reduceMotion ? "auto" : "smooth" });
  }

  async function ownUpload() {
    await wait(400);
    note(`${DR.esc(R.upload)} Your file stayed in your browser and wasn't uploaded. <a target="_blank" rel="noopener" href="${D.asiOneUrl}">Open the real agent ↗</a>`);
  }

  async function route(text) {
    const t = text.toLowerCase();
    const s = st.sample;
    let m;
    if (/^brand rules?\s*:/.test(t) || /\bmy brand\b.*(color|font|#)/.test(t)) {
      st.brand = true; st.used.add("brand"); markDone("brand");
      return reply(R.brandSaved, { thinking: ["Saving your brand rules…"] });
    }
    if (/clear (my )?brand/.test(t)) { st.brand = false; st.brandExported = false; st.done.delete("brand"); renderSteps(); return reply(R.brandCleared); }
    if (/what are my brand|my brand rules\??$|show .*brand/.test(t)) return reply(st.brand ? R.brandShow : R.brandNone);
    if (/what can you do|^help\b|how does this work/.test(t)) { st.used.add("caps"); return reply(R.capabilities); }
    if (/^(hi|hello|hey|merhaba)\b/.test(t)) return reply(R.greeting);

    if (st.exportAsked && /^(yes|yep|sure|ok|okay|go ahead|do it)\b/.test(t)) return doExport();
    if (/export|pdf|zip|action list|designer|coding agent|hand.?off/.test(t)) {
      if (!s) return reply(R.exportNone);
      st.exportAsked = true;
      return reply(R.exportConfirm);
    }
    if (!s) {
      if (/review|landing|screen|page|signup|pricing/.test(t)) {
        await reply(R.noImage);
        openPickerSoon();
        return;
      }
      return fallback();
    }
    if ((m = t.match(/(?:\bfix|\bnumber|#|\bno\.?)\s*(?:number\s*)?([123])\b/))) { markDone("follow"); return reply(fill(s.fix_details[m[1]]), { thinking: ["Working out the details…"], ms: 1200 }); }
    if (/rewrite|headline|heading|title|copy options/.test(t)) { markDone("follow"); return reply(s.rewrite, { thinking: ["Writing options…"], ms: 1200 }); }
    if (/^why|weak|badge|only 2|really need|fields/.test(t)) { markDone("follow"); return reply(fill(s.why), { thinking: ["Thinking…"], ms: 1100 }); }
    return fallback();
  }

  function openPickerSoon() { setTimeout(() => { if (!st.attached) openPicker(); }, reduceMotion ? 0 : 600); }

  function fallback() {
    note(`${DR.esc(R.fallback)} <a target="_blank" rel="noopener" href="${D.asiOneUrl}">Open the real agent ↗</a>`);
    return Promise.resolve();
  }

  async function doExport() {
    const s = st.sample;
    st.exportAsked = false;
    await reply(R.exportMaking, { thinking: ["Thinking…"], ms: 700 });
    st.busy = true; renderChips();
    await think(["Collecting your screenshots and reviews…", "Writing the action list…", "Packing the files…"], 2600);
    const el = agentMsg(DR.md(R.exportReady));
    const styled = st.brand ? "-brand" : "";
    const links = document.createElement("div");
    links.className = "file-links";
    links.innerHTML = `
      <a class="file-link" href="assets/exports/${s.id}-action-list${styled}.pdf" target="_blank" rel="noopener"><span class="ext">PDF</span><span>Action list for designers<small>${s.id}-action-list${styled}.pdf</small></span></a>
      <a class="file-link" href="assets/exports/${s.id}-for-coding-agents${styled}.zip" download><span class="ext zip">ZIP</span><span>For coding agents<small>Markdown + screenshot</small></span></a>`;
    el.querySelector(".body").appendChild(links);
    slidePreview(s);
    note("These are sample files built from this demo's review. The real export is generated from your own chat.");
    if (st.brand) { st.brandExported = true; markDone("export"); }
  }

  // The demo's own look inside the PDF: real slides from the sample files, so the brand is visible without opening them.
  function slidePreview(s) {
    const row = (suffix, label) => `<figcaption>${label}</figcaption><div class="slides">${["Cover", "Section", "Action"].map((name, i) =>
      `<img src="assets/exports/${s.id}-slide-${i + 1}${suffix}.jpg" alt="${name} slide, ${label}">`).join("")}</div>`;
    const b = D.brand;
    const swatches = ["primary", "background", "text"].map(k => `<span class="swatch"><i style="background:${b[k]}"></i>${b[k]}</span>`).join("");
    const el = document.createElement("figure");
    el.className = "brand-preview";
    el.innerHTML = st.brand
      ? `<b>Inside the PDF: your brand identity</b>
         <div class="swatches">${swatches}<span class="swatch">${b.heading_font} + ${b.body_font}</span></div>
         ${row("-brand", "With your brand rules")}<div class="compare">${row("", "Without brand rules, for comparison")}</div>`
      : `<b>Inside the PDF: default style</b>${row("", "No brand rules saved")}
         <p>Save your brand rules and export again to get the slides in your colors and fonts.</p>`;
    add(el);
    el.scrollIntoView({ block: "nearest", behavior: reduceMotion ? "auto" : "smooth" });
  }

  // ---------- Composer ----------
  function autosize() { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; }
  input.addEventListener("input", autosize);
  input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
  $("composer").addEventListener("submit", e => { e.preventDefault(); send(); });
  $("attach").addEventListener("click", openPicker);
  $("attached-remove").addEventListener("click", () => { clearAttachment(); renderChips(); });
  $("picker-close").addEventListener("click", () => $("picker").close());
  $("picker").addEventListener("click", e => { if (e.target === $("picker")) $("picker").close(); });
  $("own-file").addEventListener("change", e => {
    const f = e.target.files[0];
    if (!f) return;
    st.attached = { own: true, src: URL.createObjectURL(f), name: f.name };
    $("attached-img").src = st.attached.src;
    $("attached-name").textContent = f.name;
    $("attached").classList.add("on");
    $("picker").close();
    e.target.value = "";
    renderChips();
    input.focus();
  });
  $("restart").addEventListener("click", reset);
  $("new-chat").addEventListener("click", reset);

  document.querySelectorAll("[data-agentverse]").forEach(a => a.href = D.agentverseUrl);
  document.querySelectorAll("[data-asi-one]").forEach(a => a.href = D.asiOneUrl);
  const a = D.agentAddress;
  document.querySelector("[data-address-short]").textContent = `Agent · ${a.slice(0, 10)}…${a.slice(-6)}`;

  reset();
})();
