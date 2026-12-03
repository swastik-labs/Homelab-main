// Homelab dashboard: hash-routed pages; each page is an HTML fragment from /panel/<id>,
// re-fetched every few seconds and swapped in place (no page reloads, no framework).
// Extra routes: #performance?range=7d, #incidents?show=open&range=7d (remembered), #incidents/<id> (that incident
// expanded), #logs-<container> (current logs).
(() => {
  const MDI = (n) => `https://cdn.jsdelivr.net/npm/@mdi/svg@7.4.47/svg/${n}.svg`;
  const SECTIONS = [
    { id: "home", name: "Home", icon: "home-outline", pages: [["home", "Home", 15]] },
    { id: "apps", name: "Apps", icon: "view-grid-outline", sub: "Everything that runs on your server.",
      pages: [["apps", "All apps", 30], ["docker", "Containers", 20], ["immich", "Immich", 30], ["bots", "Bots", 20], ["minecraft", "Minecraft", 20]] },
    { id: "server", name: "Server", icon: "server", sub: "How the machine itself is doing.",
      pages: [["server", "Overview", 15], ["performance", "Performance", 10], ["storage", "Storage", 30], ["network", "Network", 10],
              ["power", "Power", 30], ["updates", "Updates", 30]] },
    { id: "incidents", name: "Incidents", icon: "bell-outline", sub: "What broke, when and why.", pages: [["incidents", "Incidents", 20]] },
    { id: "access", name: "Access", icon: "shield-check-outline", sub: "Who can open your apps at home.",
      pages: [["access", "Devices", 10], ["security", "Security", 30]] },
  ];
  const ALIAS = { health: "server", traffic: "network", links: "apps" };  // addresses from version 1
  const byId = {};
  SECTIONS.forEach((sec) => sec.pages.forEach(([id, name, every]) => { byId[id] = { id, name, every, sec }; }));
  const $ = (id) => document.getElementById(id);
  const nav = $("nav"), view = $("view"), head = $("head"), stamp = $("stamp"), dlg = $("dlg");
  const phone = matchMedia("(max-width: 760px)");
  let current = null, route = null, timer = null, lastOk = 0, seq = 0, devFilter = "all";

  const mask = (n, size) => `<span class="ic" style="width:${size}px;height:${size}px;background:currentColor;` +
    `-webkit-mask-image:url(${MDI(n)});mask-image:url(${MDI(n)})"></span>`;
  nav.innerHTML = SECTIONS.map((t) => `<a href="#${t.id}" data-id="${t.id}">${mask(t.icon, 20)}${t.name}</a>`).join("");

  const clock = (d) => d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit", second: "2-digit" });

  // Discovered app links carry only a port; the address is whatever this page was opened with,
  // so the same links work on the LAN and over a VPN such as Tailscale.
  function fillLinks(root) {
    const host = location.hostname;
    root.querySelectorAll("a[data-port]").forEach((a) => {
      const scheme = a.dataset.scheme === "https" ? "https" : "http";
      const path = (a.dataset.path || "/").startsWith("/") ? a.dataset.path || "/" : "/";
      a.href = `${scheme}://${host}:${a.dataset.port}${path}`;
      a.querySelectorAll("[data-hostport]").forEach((s) => { s.textContent = `${host}:${a.dataset.port}`; });
    });
  }

  // Incident filters live in the hash and are remembered, so "#incidents" reopens the last view.
  const store = { get(k) { try { return localStorage.getItem(k); } catch (e) { return null; } },
                  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* private mode */ } } };
  function incFilters(qs) {
    const p = new URLSearchParams(qs || store.get("incidents.filters") || "");
    const f = new URLSearchParams({ show: p.get("show") || "all", range: p.get("range") || "7d" });
    if (qs) store.set("incidents.filters", f.toString());
    return f.toString();
  }

  // "#incidents/12" (or the older "#incident-12") -> the list with incident 12 expanded
  function resolve(hash) {
    const [raw, qs] = (hash || "home").split("?");
    const id = ALIAS[raw] || raw;
    let m;
    if ((m = id.match(/^incidents?[/-](\d+)$/))) {
      return { tab: byId.incidents, path: `/panel/incidents?${incFilters(qs)}&open=${m[1]}`, focus: `inc-${m[1]}` };
    }
    if ((m = id.match(/^logs-([A-Za-z0-9_.-]{1,128})$/))) return { tab: byId.incidents, path: `/panel/logs/${m[1]}` };
    const tab = byId[id] || byId.home;
    if (tab.id === "performance") return { tab, path: `/panel/performance?range=${new URLSearchParams(qs || "").get("range") || "24h"}` };
    if (tab.id === "incidents") return { tab, path: `/panel/incidents?${incFilters(qs)}` };
    return { tab, path: `/panel/${tab.id}` };
  }

  function setShowAll(btn, on) {
    const pre = document.getElementById(btn.dataset.showall);
    if (!pre) return;
    pre.classList.toggle("clip", !on);
    btn.textContent = on ? "Show fewer lines" : `Show all ${btn.dataset.n} lines`;
  }

  async function load(first) {
    const r0 = route, my = ++seq;
    try {
      const sep = r0.path.includes("?") ? "&" : "?";
      const r = await fetch(`${r0.path}${sep}_=${Date.now()}${phone.matches ? "&vw=s" : ""}`, { cache: "no-store" });
      if (r.status === 401) { location.reload(); return; }  // signed out: the server now answers with the login page
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      const html = await r.text();
      if (my !== seq || r0 !== route) return;  // user switched page meanwhile
      // keep opened log sections open and the scroll position of log boxes across refreshes
      const opened = [...view.querySelectorAll("details[data-keep][open]")].map((d) => d.id);
      const unclipped = [...view.querySelectorAll("pre.logs[id]:not(.clip)")].map((p) => p.id);
      const scrolls = Object.fromEntries([...view.querySelectorAll("pre.logs[id]")].map((p) => [p.id, p.scrollTop]));
      view.innerHTML = html;
      opened.forEach((id) => { const d = document.getElementById(id); if (d) d.open = true; });
      unclipped.forEach((id) => { const b = view.querySelector(`[data-showall="${id}"]`); if (b) setShowAll(b, true); });
      Object.entries(scrolls).forEach(([id, top]) => { const p = document.getElementById(id); if (p) p.scrollTop = top; });
      if (first && r0.focus) {  // deep link: bring the incident into view once
        const el = document.getElementById(r0.focus);
        if (el) el.scrollIntoView({ block: "start" });
      }
      fillLinks(view);
      filterDevices();
      badge(+r.headers.get("X-Open-Incidents") || 0);
      lastOk = Date.now();
      stamp.textContent = `Live, ${clock(new Date())}`;
      document.body.classList.remove("stale");
    } catch (e) {
      document.body.classList.add("stale");
      stamp.textContent = `No answer${lastOk ? ` since ${clock(new Date(lastOk))}` : ""}`;
      if (first) view.innerHTML = `<p class="empty">Couldn't load this page (${e.message}). Trying again.</p>`;
    }
  }

  function show() {
    const hash = (location.hash || "#home").slice(1);
    const next = resolve(hash);
    if (route && next.path === route.path) return;
    const tabChanged = next.tab !== current;
    current = next.tab;
    route = next;
    const sec = current.sec;
    nav.querySelectorAll("a").forEach((a) => {
      if (a.dataset.id === sec.id) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    head.innerHTML = sec.id === "home" ? "" : `<div class="ph"><h1>${sec.name}</h1><p>${sec.sub}</p></div>` +
      (sec.pages.length > 1 ? `<nav class="seg" aria-label="${sec.name} pages">${sec.pages.map(([id, name]) =>
        `<a href="#${id}"${id === current.id ? ' aria-current="page"' : ""}>${name}</a>`).join("")}</nav>` : "");
    if (tabChanged || !route.path.startsWith("/panel/incidents")) {
      view.innerHTML = `<p class="empty">Loading</p>`;
      window.scrollTo({ top: 0 });
    }
    clearInterval(timer);
    load(true);
    if (current.every) timer = setInterval(() => { if (!document.hidden && !busy()) load(false); }, current.every * 1000);
  }

  document.addEventListener("click", (ev) => {
    const btn = ev.target.closest("[data-showall]");
    if (btn) setShowAll(btn, document.getElementById(btn.dataset.showall)?.classList.contains("clip"));
  });

  // ---- Ignore / mute (write actions; the server checks the PIN cookie and this custom header)
  async function api(path, body) {
    const r = await fetch(path, { method: "POST", credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-Dashboard": "1" }, body: JSON.stringify(body || {}) });
    let data = {};
    try { data = await r.json(); } catch (e) { /* empty */ }
    if (r.status === 401 && data.error === "Sign in first") location.reload();
    if (!r.ok) throw new Error(data.error || `HTTP ${r.status}`);
    return data;
  }
  const busy = () => !!view.querySelector("details.imenu[open]") ||
    (document.activeElement && view.contains(document.activeElement) && document.activeElement.tagName === "INPUT");

  document.addEventListener("click", async (ev) => {
    const add = ev.target.closest("[data-rule]");
    const del = ev.target.closest("[data-unrule]");
    if (!add && !del) return;
    ev.preventDefault();
    const b = add || del;
    b.disabled = true;
    try {
      if (add) await api("/api/rules", { incident: +add.dataset.incident, kind: add.dataset.rule, hours: add.dataset.hours ? +add.dataset.hours : null });
      else await api("/api/rules/delete", { rule: +del.dataset.unrule });
      view.querySelectorAll("details.imenu[open]").forEach((d) => { d.open = false; });
      load(false);
    } catch (e) {
      b.disabled = false;
      toast(e.message === "PIN required" ? "Your PIN ran out. Open the menu again to unlock." : `Couldn't do that: ${e.message}`);
      load(false);
    }
  });

  document.addEventListener("submit", async (ev) => {
    const form = ev.target.closest("form[data-pin]");
    if (!form) return;
    ev.preventDefault();
    const msg = form.querySelector(".pinmsg");
    const input = form.querySelector("input[name=pin]");
    try {
      await api("/api/login", { pin: input.value });
      input.value = "";
      input.blur();
      load(false);  // the menus now show the actions (remembered for 30 days)
    } catch (e) {
      msg.textContent = e.message;
      input.select();
    }
  });

  // Copy buttons (logs). navigator.clipboard needs https or localhost, so fall back to a hidden textarea.
  document.addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-copy]");
    if (!btn) return;
    const src = document.getElementById(btn.dataset.copy);
    if (!src) return;
    const lines = src.querySelectorAll(":scope > span");  // logs: one span per line
    const text = lines.length ? [...lines].map((s) => s.textContent).join("\n") : src.textContent;
    let done = false;
    try { if (navigator.clipboard && window.isSecureContext) { await navigator.clipboard.writeText(text); done = true; } } catch (e) { /* fall back */ }
    if (!done) {
      const ta = document.createElement("textarea");
      ta.value = text; ta.setAttribute("readonly", ""); ta.style.position = "fixed"; ta.style.opacity = "0";
      document.body.appendChild(ta); ta.select();
      try { done = document.execCommand("copy"); } catch (e) { done = false; }
      ta.remove();
    }
    if (!done) {  // last resort: show every line and select it, so Ctrl+C / long-press copy works
      const more = view.querySelector(`[data-showall="${src.id}"]`);
      if (more) setShowAll(more, true);
      const range = document.createRange();
      range.selectNodeContents(src);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
    }
    btn.textContent = done ? "Copied" : "Selected: press Ctrl+C";
    setTimeout(() => { btn.textContent = "Copy"; }, 2000);
  });

  // ---- menu badge, messages, theme, log out
  function badge(n) {
    const a = nav.querySelector('[data-id="incidents"]');
    a.querySelector(".badge")?.remove();
    if (n) a.insertAdjacentHTML("beforeend", `<span class="badge" aria-label="${n} open">${n}</span>`);
  }
  let toastTimer;
  function toast(text) {
    $("toast").textContent = text;
    $("toast").style.display = "block";
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { $("toast").style.display = "none"; }, 4000);
  }
  $("theme").innerHTML = mask("theme-light-dark", 20);
  $("theme").addEventListener("click", () => {
    const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = t;
    store.set("theme", t);
  });
  $("signout").hidden = document.documentElement.dataset.login !== "on";
  $("signout").addEventListener("click", () => api("/api/signout").then(() => location.reload(), (e) => toast(e.message)));

  // A question in a dialog. Resolves to the typed name (or true), or null when cancelled.
  function ask({ title, text, ok, label, value }) {
    return new Promise((done) => {
      dlg.innerHTML = `<form><h2></h2><p class="mut"></p>${label ? '<label for="dname"></label><input id="dname" type="text" maxlength="40" required autocomplete="off">' : ""}` +
        '<div class="acts"><button type="button" class="btn" data-cancel>Cancel</button><button type="submit" class="btn pri"></button></div></form>';
      dlg.querySelector("h2").textContent = title;
      dlg.querySelector("p").textContent = text;
      dlg.querySelector("[type=submit]").textContent = ok;
      const input = dlg.querySelector("input");
      if (input) { dlg.querySelector("label").textContent = label; input.value = value || ""; }
      let answer = null;
      dlg.querySelector("form").onsubmit = (ev) => { ev.preventDefault(); answer = input ? input.value.trim() : true; if (answer) dlg.close(); };
      dlg.querySelector("[data-cancel]").onclick = () => dlg.close();
      dlg.onclose = () => done(answer);
      dlg.showModal();
    });
  }

  // ---- Access page
  function filterDevices() {
    view.querySelectorAll("[data-devf]").forEach((b) => {
      b.classList.toggle("on", b.dataset.devf === devFilter);
      b.setAttribute("aria-pressed", b.dataset.devf === devFilter);
    });
    view.querySelectorAll("[data-kinds]").forEach((d) => { d.hidden = devFilter !== "all" && !d.dataset.kinds.split(" ").includes(devFilter); });
  }
  document.addEventListener("click", async (ev) => {
    const f = ev.target.closest("[data-devf]");
    if (f) { devFilter = f.dataset.devf; filterDevices(); return; }
    if (ev.target.closest("[data-signout-all]")) {
      if (await ask({ title: "Sign out every device?", text: "Everyone, you too, has to enter the password again. Saved PINs are forgotten as well.", ok: "Sign out" })) {
        api("/api/signout-all").then(() => location.reload(), (e) => toast(e.message));
      }
      return;
    }
    const b = ev.target.closest("[data-access]");
    if (!b) return;
    const { access: what, mac, name } = b.dataset, who = name || "this device";
    const answer = what === "allow"
      ? await ask({ title: "Allow this device?", text: "It will be able to open your apps. Give it a name so you know it later.", ok: "Allow", label: "Name", value: name })
      : await ask({ title: `Block ${who}?`, ok: "Block", text: "you" in b.dataset
        ? "This is the device you are using now. You would lose this page and need SSH or another allowed device to undo it."
        : "It keeps its internet, but can't open your apps. Pages it already has open may work a little longer." });
    if (!answer) return;
    try {
      await api("/api/access", { do: what, mac, name: what === "allow" ? answer : "" });
      toast(what === "allow" ? `Allowing ${answer}` : `Blocking ${who}`);
      setTimeout(() => load(false), 2500);
    } catch (e) { toast(e.message); }
    load(false);
  });

  // ---- chart values on hover or touch
  const tip = $("tip");
  document.addEventListener("pointermove", (ev) => {
    const el = ev.target.closest?.("[data-tip]");
    if (!el) { tip.style.display = "none"; return; }
    tip.textContent = el.dataset.tip;
    tip.style.display = "block";
    tip.style.left = `${Math.max(8, Math.min(ev.clientX + 12, innerWidth - tip.offsetWidth - 8))}px`;
    tip.style.top = `${Math.max(8, ev.clientY - tip.offsetHeight - 12)}px`;
  });
  document.addEventListener("pointerdown", (ev) => { if (!ev.target.closest?.("[data-tip]")) tip.style.display = "none"; });

  phone.addEventListener("change", () => load(false));
  document.addEventListener("visibilitychange", () => { if (!document.hidden && current?.every) load(false); });
  window.addEventListener("hashchange", show);
  show();
})();
