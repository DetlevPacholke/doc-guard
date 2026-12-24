"use strict";
const $ = s => document.querySelector(s);
const view = $("#view"), msg = $("#msg");
let me = {}, timer = null, tab = "offen", page = 0, turn = 0, filter = {}, logText = "";
const chosen = new Set();
const ROLES = { leser: "Leser", pruefer: "Prüfer", admin: "Administrator" };
const STATES = { wartet: "Wartet", laeuft: "Wird geprüft …", quarantaene: "Quarantäne", freigegeben: "Freigegeben", abgelehnt: "Abgelehnt" };
const TABS = [["offen", "Zu entscheiden"], ["pruefung", "In Prüfung"], ["freigegeben", "Freigegeben"], ["abgelehnt", "Abgelehnt"], ["alle", "Alle"]];

function say(text) { msg.textContent = text; msg.hidden = !text; if (text) msg.scrollIntoView({ block: "nearest" }); }
const when = t => t ? new Date(t).toLocaleString("de-DE", { dateStyle: "short", timeStyle: "short" }) : "–";

function el(tag, text, props = {}) { const e = document.createElement(tag); e.textContent = text; Object.assign(e, props); return e; }
function row(body, ...cells) { const tr = body.insertRow(); for (const c of cells) tr.insertCell().append(c); return tr; }

async function call(url, method = "GET", data) {
  const opt = { method, headers: { "X-CSRF": me.csrf || "" } };
  if (data instanceof FormData) opt.body = data;
  else if (data) { opt.body = JSON.stringify(data); opt.headers["Content-Type"] = "application/json"; }
  let r;
  try { r = await fetch(url, opt); } catch { throw new Error("Die Schleuse antwortet nicht. Läuft das Programm noch?"); }
  const out = await r.json().catch(() => ({}));
  if (r.status === 401 && me.name) { location.reload(); }
  if (!r.ok) throw new Error(typeof out.detail === "string" ? out.detail : "Bitte Eingaben prüfen (Fehler " + r.status + ").");
  return out;
}

// Verhindert Doppelklicks und zeigt Fehler an
async function act(button, fn) {
  say(""); if (button) button.disabled = true;
  try { await fn(); } catch (e) { say(e.message); } finally { if (button) button.disabled = false; }
}
function onSubmit(form, fn) {
  form.addEventListener("submit", e => { e.preventDefault(); act(form.querySelector("button"), () => fn(Object.fromEntries(new FormData(form)))); });
}
function show(id, target = view) { target.replaceChildren($("#t-" + id).content.cloneNode(true)); rights(); }
function rights() {
  const may = { admin: me.rolle === "admin", pruefer: me.rolle === "admin" || me.rolle === "pruefer", own: !me.portal };
  for (const [name, on] of Object.entries(may)) for (const e of document.querySelectorAll("." + name)) e.hidden = !on;
}
const split = (text, by) => text.split(by).map(x => x.trim()).filter(Boolean);
const size = n => n < 1048576 ? Math.ceil(n / 1024) + " KB" : n < 1073741824 ? (n / 1048576).toFixed(1).replace(".", ",") + " MB" : (n / 1073741824).toFixed(1).replace(".", ",") + " GB";
function button(text, cls, fn) { const b = el("button", text, { type: "button", className: cls }); b.onclick = () => act(b, fn); return b; }
function opened(n) { document.title = (n ? "(" + n + ") " : "") + "Schleuse"; }

const pages = {
  setup() { show("setup"); onSubmit(view.querySelector("form"), async d => { await call("api/einrichten", "POST", d); await start(); }); },
  login() { show("login"); onSubmit(view.querySelector("form"), async d => { await call("api/anmelden", "POST", d); await start(); }); },
  passwort() { show("passwort"); onSubmit(view.querySelector("form"), async d => { await call("api/passwort", "POST", d); location.hash = ""; location.reload(); }); },

  async uebersicht() {
    const mine = turn, d = await call("api/uebersicht");
    if (mine !== turn) return;
    show("uebersicht");
    const z = d.zustaende, open = z.quarantaene || 0;
    opened(open);
    for (const [name, value, note, view] of [["Zu entscheiden", open, d.aeltestes ? "ältestes vom " + when(d.aeltestes) : "nichts offen", "offen"], ["In Prüfung", (z.wartet || 0) + (z.laeuft || 0), "", "pruefung"],
      ["Freigegeben", z.freigegeben || 0, "", "freigegeben"], ["Abgelehnt", z.abgelehnt || 0, "", "abgelehnt"]]) {
      const a = el("a", "", { href: "#dokumente", className: "kpi" });
      a.append(el("span", name), el("strong", value.toLocaleString("de-DE")), el("span", note, { className: "mut" }));
      a.onclick = () => { tab = view; page = 0; filter = {}; };
      $("#kpis").append(a);
    }
    chart(d.tage);
    const top = Math.max(1, ...d.merkmale.map(m => m.anzahl));
    for (const m of d.merkmale) {
      const line = el("div", "", { className: "mark" }), bar = el("i", "");
      bar.style.width = m.anzahl / top * 100 + "%";
      const track = el("div", "", { className: "track" }); track.append(bar);
      line.append(el("span", m.name), el("span", m.anzahl), track);
      $("#marks").append(line);
    }
    if (!d.merkmale.length) $("#marks").append(el("p", "Keine Befunde.", { className: "mut" }));
    for (const x of d.bereiche) row($("#areas"), x.bereich, x.anzahl, x.offen);
  },

  async dokumente() {
    show("dokumente");
    chosen.clear();
    for (const [id, text] of TABS) {
      const b = el("button", text, { type: "button", className: "plain small" });
      b.dataset.tab = id; b.dataset.text = text;
      b.onclick = () => { tab = id; page = 0; chosen.clear(); list(); };
      $("#tabs").append(b);
    }
    // Wer auf Bereiche begrenzt ist, wählt aus. Alle anderen dürfen neue Bereiche eintippen.
    const area = el(me.nurBereiche ? "select" : "input", "", { id: "area" });
    if (me.nurBereiche) for (const a of me.bereiche) area.append(new Option(a));
    else { area.value = "Allgemein"; area.maxLength = 60; area.setAttribute("list", "arealist"); const l = el("datalist", "", { id: "arealist" }); for (const a of me.bereiche) l.append(new Option(a)); $("#areabox").append(l); }
    $("#areabox").prepend(area);
    $("#files").accept = me.typen.join(",");
    $("#limits").textContent = "Erlaubt: " + me.typen.map(t => t.slice(1).toUpperCase()).join(", ") + " bis " + me.maxMb + " MB.";
    $("#pick").onclick = () => $("#files").click();
    $("#files").onchange = e => { send([...e.target.files]); e.target.value = ""; };
    const f = $("#filter");
    for (const a of me.bereiche) f.bereich.append(new Option(a));
    for (const [k, v] of Object.entries(filter)) f[k].value = v;
    onSubmit(f, async x => { filter = x; page = 0; chosen.clear(); await list(); });
    f.onchange = e => { if (e.target.name !== "suche") f.requestSubmit(); };
    $("#all").onchange = e => { for (const c of document.querySelectorAll("#list tbody input")) { c.checked = e.target.checked; c.onchange(); } };
    const many = (text, action, cls) => button(text, cls, async () => {
      if (action === "loeschen" && !confirm(chosen.size + " Dokumente samt Bericht endgültig löschen?")) return;
      const r = await call("api/sammel", "POST", { ids: [...chosen], aktion: action, begruendung: $("#bulkreason").value });
      chosen.clear(); $("#bulkreason").value = "";
      await list();
      if (r.fehler.length) say(r.erledigt + " erledigt, " + r.fehler.length + " nicht: " + [...new Set(r.fehler.map(x => x.grund))].join(" "));
    });
    $("#bulkbuttons").append(many("Ablehnen", "ablehnen", "warn"), many("Erneut prüfen", "neu", "plain"));
    if (me.rolle === "admin") $("#bulkbuttons").append(many("Löschen", "loeschen", "warn"));
    await list();
  },

  async dokument(id) {
    const mine = turn, d = await call("api/dokumente/" + id);
    if (mine !== turn) return;
    show("dokument");
    $("#name").textContent = d.name;
    $("#meta").textContent = [STATES[d.zustand] + (d.ergebnis ? ", Prüfung: " + d.ergebnis : ""), "Bereich " + d.bereich, "eingereicht " + when(d.eingang) + " von " + d.quelle,
      d.entschieden_von ? "entschieden von " + d.entschieden_von : ""].filter(Boolean).join(" · ");
    $("#text").textContent = d.text || "(kein lesbarer Text)";
    if (me.rolle === "leser") { $("#meta").textContent = "Bereich " + d.bereich + " · eingereicht " + when(d.eingang); return; }
    $("#full").href = "bericht/" + id; $("#orig").href = "api/dokumente/" + id + "/original";
    $("#full").hidden = !d.ergebnis;
    if (d.hinweis) { $("#why").textContent = d.hinweis; $("#why").hidden = false; }
    if (d.gleiche.length) {
      $("#twins").append("Dieselbe Datei liegt schon vor: ");
      d.gleiche.forEach((t, i) => $("#twins").append(i ? ", " : "", el("a", t.name, { href: "#dokument/" + t.id }), " (" + STATES[t.zustand] + ")"));
      $("#twins").hidden = false;
    }
    const busy = d.zustand === "wartet" || d.zustand === "laeuft";
    if (d.ergebnis) $("#report").src = "bericht/" + id; else $("#report").hidden = true;
    for (const h of d.verlauf) row($("#history"), when(h.zeit), h.wer, h.aktion, h.einzelheit);
    const add = (text, action, cls, need = true) => {
      const b = el("button", text, { type: "button", className: cls });
      b.onclick = () => act(b, async () => {
        const r = await call("api/dokumente/" + id + "/" + action, "POST", { begruendung: need ? $("#reason").value : "" });
        if (action === "neu" || (action === "freigeben" && r.zustand !== "freigegeben")) route(); else location.hash = "#dokumente";
      });
      $("#buttons").append(b);
    };
    $("#hint").textContent = {
      quarantaene: "Lesen Sie den Bericht und den Text unten. Bei einer Freigabe erhält die KI nur den sichtbaren Text, nicht die Datei.",
      freigegeben: "Eine Rücknahme sperrt den Text sofort. Bereits abgerufene Texte lassen sich nicht zurückholen.",
      abgelehnt: "Das Dokument bleibt gesperrt. Sie können es nachträglich freigeben."
    }[d.zustand] || "Die Prüfung läuft noch.";
    if (busy) { $("#reason").hidden = true; view.querySelector("label[for=reason]").hidden = true; timer = setTimeout(route, 1500); }
    if (d.erst_von) $("#hint").textContent = "Erste Freigabe durch " + d.erst_von + ": „" + d.erst_grund + "“. Eine zweite Person muss zustimmen.";
    if (d.text && (d.zustand === "quarantaene" || d.zustand === "abgelehnt")) add(!d.vierAugen ? "Text freigeben" : d.erst_von ? "Zweite Freigabe erteilen" : "Erste Freigabe erteilen", "freigeben", "");
    if (d.zustand === "quarantaene") {
      add("Ablehnen", "ablehnen", "warn");
      if (!d.text) $("#hint").textContent = "Es gibt keinen lesbaren Text zum Freigeben. Fordern Sie eine lesbare Fassung an oder lehnen Sie ab.";
    }
    if (d.zustand === "freigegeben") add("Freigabe zurücknehmen", "zuruecknehmen", "warn");
    if (!busy) add("Erneut prüfen", "neu", "plain", false);
    if (me.rolle === "admin") {
      const b = el("button", "Löschen", { type: "button", className: "warn" });
      b.onclick = () => confirm("„" + d.name + "“ samt Bericht endgültig löschen?") && act(b, async () => { await call("api/dokumente/" + id, "DELETE"); location.hash = "#dokumente"; });
      $("#buttons").append(b);
    }
  },

  async textpruefung() {
    show("textpruefung");
    onSubmit($("#f-text"), async x => {
      const d = await call("api/textpruefung", "POST", x), out = $("#found");
      out.replaceChildren();
      const all = [...d.treffer.map(t => ["Anweisung", t.regel, t.stelle]), ...d.unsichtbar.map(t => ["Unsichtbar", t.regel, t.stelle]), ...d.begriffe.map(t => ["Eigener Begriff", t, ""])];
      out.append(el("p", all.length ? all.length + " Treffer. Ein Treffer ist ein Verdacht, kein Beweis." : "Nichts gefunden. Das ist keine Garantie.", { className: all.length ? "bad" : "good" }));
      if (!all.length) return;
      const t = el("table", ""), body = t.createTBody();
      for (const c of all) row(body, ...c);
      out.append(t);
    });
  },

  async verwaltung(part) {
    if (!PARTS[part]) part = "benutzer";
    const mine = turn, d = await call(part === "system" ? "api/system" : "api/verwaltung");
    if (mine !== turn) return;
    show("verwaltung");
    for (const [id, [text]] of Object.entries(PARTS)) {
      const a = el("a", text, { href: "#verwaltung/" + id });
      if (id === part) a.setAttribute("aria-current", "page");
      $("#sub").append(a);
    }
    show(part, $("#part"));
    PARTS[part][1](d);
  },

  async protokoll() {
    const mine = turn, url = "api/protokoll?suche=" + encodeURIComponent(logText);
    let d = await call(url);
    if (mine !== turn) return;
    show("protokoll");
    $("#intact").textContent = d.unversehrt ? "Keine nachträglichen Änderungen an den Einträgen gefunden." : "Achtung: Das Protokoll wurde verändert oder ist unvollständig.";
    $("#intact").className = d.unversehrt ? "good" : "bad";
    $("#f-log").suche.value = logText;
    $("#logcsv").href = "api/export/protokoll.csv?suche=" + encodeURIComponent(logText);
    onSubmit($("#f-log"), async x => { logText = x.suche; await route(); });
    const fill = () => {
      for (const e of d.eintraege) row($("#log"), when(e.zeit), e.wer, e.aktion, [e.dokument.slice(0, 8), e.einzelheit].filter(Boolean).join(" · "));
      $("#more").replaceChildren(...(d.eintraege.length ? [] : ["Keine Einträge."]));
      const last = d.eintraege.at(-1);
      if (d.eintraege.length === 200) $("#more").append(button("Ältere anzeigen", "plain small", async () => { d = await call(url + "&vor=" + last.nr); fill(); }));
    };
    fill();
  }
};

const PARTS = {
  benutzer: ["Benutzer", d => {
    $("#portalnote").hidden = !d.portal;
    for (const u of d.benutzer) {
      const lock = button(u.aktiv ? "Sperren" : "Entsperren", "plain small", async () => { await call("api/benutzer/" + u.id + "/aktiv", "POST", { aktiv: !u.aktiv }); route(); });
      lock.setAttribute("aria-label", u.name + (u.aktiv ? " sperren" : " entsperren"));
      const edit = button("Bearbeiten", "plain small", async () => editUser(u));
      edit.setAttribute("aria-label", u.name + " bearbeiten");
      const cell = el("span", "", { className: "acts" }); cell.append(edit, lock);
      row($("#users"), u.name, ROLES[u.rolle] + (u.portal ? " (Portal)" : ""), u.bereiche.join(", ") || "alle", u.aktiv ? "aktiv" : "gesperrt", cell);
    }
    onSubmit($("#f-user"), async x => { await call("api/benutzer", "POST", { ...x, bereiche: split(x.bereiche, ",") }); route(); });
  }],
  zugaenge: ["Zugänge", d => {
    for (const c of d.zugaenge) {
      const b = button("Sperren", "warn small", async () => {
        if (!confirm("Zugang „" + c.name + "“ sperren? Das lässt sich nicht rückgängig machen.")) return;
        await call("api/zugaenge/" + c.id, "DELETE"); route();
      });
      b.setAttribute("aria-label", "Zugang " + c.name + " sperren");
      const over = c.ablauf && new Date(c.ablauf) < new Date();
      row($("#clients"), c.name, c.recht === "lesen" ? "Lesen" : "Einreichen", c.bereich, when(c.zuletzt), !c.ablauf ? "unbegrenzt" : over ? "abgelaufen" : when(c.ablauf), c.aktiv ? b : "gesperrt");
    }
    onSubmit($("#f-client"), async x => {
      const r = await call("api/zugaenge", "POST", { ...x, tage: Number(x.tage) });
      await pages.verwaltung("zugaenge");
      $("#keytext").textContent = r.schluessel; $("#key").hidden = false; $("#key").scrollIntoView({ block: "center" });
      $("#copy").onclick = () => act(null, async () => { await navigator.clipboard.writeText(r.schluessel); $("#copy").textContent = "Kopiert"; });
    });
  }],
  optionen: ["Regeln und Optionen", d => {
    const f = $("#f-options"), o = d.optionen;
    f.vier_augen.checked = o.vier_augen; f.max_mb.value = o.max_mb; f.aufbewahrung_tage.value = o.aufbewahrung_tage;
    f.begriffe.value = o.begriffe.join("\n"); f.manuelle_bereiche.value = o.manuelle_bereiche.join("\n");
    for (const t of d.alleTypen) {
      const l = el("label", "", { className: "check" });
      l.append(el("input", "", { type: "checkbox", name: "typen", value: t, checked: o.typen.includes(t) }), " " + t.slice(1).toUpperCase());
      $("#types").append(l);
    }
    onSubmit(f, async () => {
      const days = Number(f.aufbewahrung_tage.value);
      if (days && days !== o.aufbewahrung_tage && !confirm("Freigegebene und abgelehnte Dokumente, deren Entscheidung älter als " + days + " Tage ist, werden sofort und künftig automatisch gelöscht. Fortfahren?")) return;
      const r = await call("api/optionen", "POST", { werte: { vier_augen: f.vier_augen.checked, max_mb: Number(f.max_mb.value), aufbewahrung_tage: days,
        begriffe: split(f.begriffe.value, "\n"), manuelle_bereiche: split(f.manuelle_bereiche.value, "\n"), typen: [...f.querySelectorAll("[name=typen]:checked")].map(x => x.value) } });
      o.aufbewahrung_tage = days;
      me = await call("api/ich");
      $("#saved").textContent = "Gespeichert." + (r.geloescht ? " " + r.geloescht + " alte Dokumente gelöscht." : "");
    });
  }],
  system: ["System", d => {
    const h = Math.floor(d.seit / 3600);
    for (const [k, v] of [["Version", d.version + ", Regeln " + d.regeln], ["Texterkennung", d.ocr ? "verfügbar" : "fehlt: Scans und Bilder gelten als nicht prüfbar"], ["Läuft seit", h ? h + " Stunden" : Math.floor(d.seit / 60) + " Minuten"],
      ["Warteschlange", d.warteschlange], ["Größe der Ablage", size(d.ablage)], ["Freier Speicher", size(d.frei)], ["Zeitgrenze je Datei", d.zeitgrenze + " Minuten"], ["Seitengrenze je Datei", d.seiten],
      ["Anmeldung über Portal", d.portal ? "eingerichtet" : "nicht eingerichtet"], ["Umgebung", "Python " + d.python + ", " + d.system]]) row($("#sys"), k, v);
    $("#selftest").onclick = () => act($("#selftest"), async () => {
      $("#selftest").textContent = "Läuft …";
      try {
        const r = await call("api/system/selbsttest", "POST");
        if (!$("#tests")) return;
        $("#tests").replaceChildren(); $("#testtable").hidden = false;
        for (const t of r.ergebnisse) row($("#tests"), el("span", t.ok ? "in Ordnung" : "Fehler", { className: t.ok ? "good" : "bad" }), t.name, t.einzelheit);
      } finally { if ($("#selftest")) $("#selftest").textContent = "Selbsttest starten"; }
    });
  }]
};

function editUser(u) {
  const box = $("#edit"), f = box.querySelector("form");
  $("#editname").textContent = u.name; $("#editmsg").textContent = "";
  f.rolle.value = u.rolle; f.bereiche.value = u.bereiche.join(", "); f.passwort.value = "";
  $("#editrole").hidden = $("#editpw").hidden = u.portal;
  $("#cancel").onclick = () => box.close();
  f.onsubmit = async e => {
    e.preventDefault();
    try {
      await call("api/benutzer/" + u.id, "POST", { rolle: f.rolle.value, bereiche: split(f.bereiche.value, ",") });
      if (f.passwort.value) await call("api/benutzer/" + u.id + "/passwort", "POST", { passwort: f.passwort.value });
      box.close(); await start();
    } catch (x) { $("#editmsg").textContent = x.message; }
  };
  box.showModal();
}

const KINDS = [["unauffaellig", "Unauffällig"], ["auffaellig", "Auffällig"], ["nicht_pruefbar", "Nicht prüfbar"]];
function svg(tag, attrs, text) { const e = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; }

function chart(days) {
  const box = $("#chart"), day = t => new Date(t + "T12:00").toLocaleDateString("de-DE", { day: "2-digit", month: "2-digit" });
  for (const [k, name] of KINDS) { const s = el("span", ""); s.append(el("i", "", { className: "key " + k }), name); $("#legend").append(s); }
  for (const d of [...days].reverse()) if (KINDS.some(([k]) => d[k])) row($("#days"), day(d.tag), ...KINDS.map(([k]) => d[k]));
  const sum = d => KINDS.reduce((n, [k]) => n + d[k], 0), most = Math.max(...days.map(sum));
  if (!most) { box.append(el("p", "Noch keine geprüften Dokumente in diesem Zeitraum.", { className: "mut" })); view.querySelector("details").hidden = $("#legend").hidden = true; return; }
  const step = [1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000].find(s => most / s <= 4) || most, top = Math.ceil(most / step) * step;
  const draw = () => {
    const W = box.clientWidth, H = 200, L = 36, B = 24, T = 8, y = n => T + (H - T - B) * (1 - n / top), w = (W - L) / days.length, bar = Math.min(24, w - 2);
    const s = svg("svg", { width: W, height: H, role: "img", "aria-label": "Balken je Tag, höchster Tag " + most + " Dokumente. Werte stehen in der Tabelle darunter." });
    for (let n = 0; n <= top; n += step) s.append(svg("line", { x1: L, x2: W, y1: y(n), y2: y(n), class: "grid" }), svg("text", { x: L - 8, y: y(n) + 4, "text-anchor": "end" }, n));
    days.forEach((d, i) => {
      const x = L + i * w, g = svg("g", { class: "day" });
      let from = 0;
      const used = KINDS.filter(([k]) => d[k]);
      used.forEach(([k], n) => {
        const y0 = y(from) - (n ? 2 : 0), y1 = Math.min(y(from + d[k]), y0 - 1), X = x + (w - bar) / 2, r = n === used.length - 1 ? Math.min(4, bar / 2, y0 - y1) : 0;
        g.append(svg("path", { class: k, d: `M${X} ${y0}V${y1 + r}Q${X} ${y1} ${X + r} ${y1}H${X + bar - r}Q${X + bar} ${y1} ${X + bar} ${y1 + r}V${y0}Z` }));
        from += d[k];
      });
      g.append(svg("rect", { x, y: T, width: w, height: H - T - B, class: "hit" }));
      g.onpointerenter = () => {
        tip.replaceChildren(el("strong", day(d.tag)), ...KINDS.map(([k, name]) => { const p = el("span", ""); p.append(el("i", "", { className: "key " + k }), name + ": " + d[k]); return p; }));
        tip.hidden = false; tip.style.left = Math.max(0, Math.min(W - tip.offsetWidth, x + w / 2 - tip.offsetWidth / 2)) + "px";
      };
      g.onpointerleave = () => { tip.hidden = true; };
      s.append(g);
      const every = W < 500 ? 7 : 5;
      if ((days.length - 1 - i) % every === 0) s.append(svg("text", { x: Math.min(x + w / 2, W - 16), y: H - 6, "text-anchor": "middle" }, day(d.tag)));
    });
    box.replaceChildren(s, tip);
  };
  const tip = el("div", "", { id: "tip", hidden: true });
  let last = 0;
  new ResizeObserver(() => { if (box.clientWidth && box.clientWidth !== last) { last = box.clientWidth; draw(); } }).observe(box);
}

async function list() {
  clearTimeout(timer);
  const mine = turn, wanted = tab + page;
  const query = new URLSearchParams({ sicht: tab, ...filter });
  const d = await call("api/dokumente?" + query + "&ab=" + page * 100).catch(e => { say(e.message); return null; });
  if (!d || mine !== turn || wanted !== tab + page || !$("#list")) return;
  for (const b of $("#tabs").children) {
    b.setAttribute("aria-pressed", b.dataset.tab === tab);
    b.textContent = b.dataset.text + ({ offen: " (" + d.offen + ")", pruefung: " (" + d.pruefung + ")" }[b.dataset.tab] || "");
  }
  opened(d.offen);
  $("#csv").href = "api/export/dokumente.csv?" + query;
  const body = $("#list tbody"), reader = me.rolle === "leser";
  const here = new Set(d.dokumente.map(x => x.id));
  for (const id of chosen) if (!here.has(id)) chosen.delete(id);
  const count = () => { $("#bulk").hidden = !chosen.size; $("#picked").textContent = chosen.size + " ausgewählt."; $("#all").checked = here.size > 0 && chosen.size === here.size; };
  body.replaceChildren();
  for (const x of d.dokumente) {
    const held = x.zustand === "quarantaene";
    const box = el("input", "", { type: "checkbox", checked: chosen.has(x.id) });
    box.setAttribute("aria-label", x.name + " auswählen");
    box.onchange = () => { chosen[box.checked ? "add" : "delete"](x.id); count(); };
    const tr = row(body, box, el("a", x.name, { href: "#dokument/" + x.id }), x.bereich,
      el("span", held ? x.ergebnis : STATES[x.zustand], { className: "b " + (held ? { freigabe: "hinweis" }[x.status] || x.status : x.zustand) }), when(x.eingang));
    tr.cells[0].className = "sel"; tr.cells[0].hidden = reader; tr.cells[2].className = tr.cells[4].className = "opt";
  }
  count();
  $("#list").hidden = !d.dokumente.length; $("#empty").hidden = !!d.dokumente.length;
  $("#empty").textContent = Object.values(filter).some(Boolean) ? "Kein Dokument passt zum Filter." : reader ? "Keine freigegebenen Dokumente." : tab === "offen" ? "Nichts zu entscheiden." : "Keine Dokumente in dieser Ansicht.";
  $("#pages").replaceChildren();
  for (const [text, step, on] of [["Neuere", -1, page > 0], ["Ältere", 1, d.mehr]]) if (on) {
    const b = el("button", text, { type: "button", className: "plain small" });
    b.onclick = () => { page += step; chosen.clear(); list(); };
    $("#pages").append(b, " ");
  }
  if (d.pruefung) timer = setTimeout(list, 1000);
}

async function send(files) {
  say("");
  const errors = [], area = $("#area").value;
  for (const f of files) {
    const form = new FormData();
    form.append("bereich", area); form.append("file", f, f.name);
    try { await call("api/dokumente", "POST", form); } catch (e) { errors.push(f.name + ": " + e.message); say(errors.join(" ")); }
    if ($("#list")) list();
  }
}

async function route() {
  clearTimeout(timer); turn++;
  if (me.einrichten) return pages.setup();
  if (!me.name) return pages.login();
  let [name, id] = location.hash.slice(1).split("/");
  const allowed = { leser: ["dokumente", "dokument"], pruefer: ["uebersicht", "dokumente", "dokument", "textpruefung"], admin: ["uebersicht", "dokumente", "dokument", "textpruefung", "verwaltung", "protokoll"] }[me.rolle];
  if (!me.portal) allowed.push("passwort");
  if (!allowed.includes(name) || (name === "dokument" && !/^[0-9a-f]{32}$/.test(id))) name = allowed[0];
  for (const a of document.querySelectorAll("nav a")) a.toggleAttribute("aria-current", a.hash === "#" + name);
  try { await pages[name](id); } catch (e) { view.replaceChildren(); say(e.message); }
}

async function start() {
  me = await call("api/ich");
  $("#nav").hidden = !me.name;
  if (me.name) $("#who").textContent = me.name;
  $("#home").hidden = !me.portalSeite; $("#home").href = me.portalSeite; // DOCGUARD_PORTAL_HOME
  rights();
  await route();
}

$("#logout").onclick = () => act(null, async () => { await call("api/abmelden", "POST"); location.hash = ""; location.reload(); });
addEventListener("hashchange", () => { say(""); route(); });
addEventListener("dragover", e => { e.preventDefault(); $("#drop")?.classList.add("over"); });
addEventListener("dragleave", e => { if (!e.relatedTarget) $("#drop")?.classList.remove("over"); });
addEventListener("drop", e => { e.preventDefault(); $("#drop")?.classList.remove("over"); if ($("#drop") && me.rolle !== "leser") send([...e.dataTransfer.files]); });
start().catch(e => say(e.message));
