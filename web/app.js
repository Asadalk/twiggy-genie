/* Twiggy Genie web client: plain JS, no build step.
 * Security note: every piece of server/LLM text is inserted with textContent or passed through esc()
 * first, because restaurant/dish names are data from a database and must never become HTML. */
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ALLERGENS = ["peanut", "tree_nut", "dairy", "gluten", "soy", "egg", "shellfish", "fish"];
const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const state = { token: localStorage.getItem("twiggy_token"), me: null, history: [], busy: false, poll: null, live: null, waiting: [] };

/* ---------- helpers ---------- */
const esc = (t) => String(t).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const md = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
const inr = (p) => "₹" + (p % 100 === 0 ? p / 100 : (p / 100).toFixed(2));
const label = (a) => a.replace("_", " ");

async function api(path, opts = {}) {
  const headers = { "Content-Type": "application/json", ...(state.token ? { Authorization: "Bearer " + state.token } : {}) };
  const r = await fetch(path, { ...opts, headers });
  if (r.status === 401 && state.token && !path.startsWith("/api/auth")) { logout(); throw new Error("Session expired"); }
  const body = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = body.detail ?? body;
    throw new Error((d && (d.message || (Array.isArray(d) ? d.map((x) => x.msg).join("; ") : d.error))) || "Request failed (" + r.status + ")");
  }
  return body;
}

function chips(container, selected = []) {
  container.innerHTML = "";
  for (const a of [...ALLERGENS, ...selected.filter((s) => !ALLERGENS.includes(s))]) {   // never drop e.g. "sesame" on save
    const l = document.createElement("label");
    l.className = "chip";
    const i = document.createElement("input");
    i.type = "checkbox"; i.value = a; i.checked = selected.includes(a);
    l.append(i, document.createTextNode(label(a)));
    container.append(l);
  }
}
const picked = (container) => $$("input:checked", container).map((i) => i.value);

/* ---------- auth screen ---------- */
function initAuth() {
  for (const sel of $$('select[name="city"]')) for (const c of CITIES) sel.add(new Option(c, c));
  chips($("#allergens-guest")); chips($("#allergens-signup"));
  $$(".tab").forEach((t) => t.addEventListener("click", () => {
    $$(".tab").forEach((x) => x.classList.toggle("active", x === t));
    for (const k of ["guest", "signup", "login"]) $("#form-" + k).classList.toggle("hidden", k !== t.dataset.tab);
    $("#auth-error").textContent = "";
  }));
  const go = (fn) => async (e) => {
    e.preventDefault(); $("#auth-error").textContent = "";
    try { const { token } = await fn(e.type === "submit" ? new FormData(e.target) : null); state.token = token; localStorage.setItem("twiggy_token", token); await enter(); }
    catch (err) { $("#auth-error").textContent = err.message; }
  };
  const profile = (f, box) => ({ diet: f.get("diet"), city: f.get("city"), allergens: picked(box), budget: f.get("budget") ? Number(f.get("budget")) : null });
  $("#btn-demo").addEventListener("click", go(() => api("/api/demo", { method: "POST" })));
  $("#form-guest").addEventListener("submit", go((f) => api("/api/eval/token", { method: "POST", body: JSON.stringify(profile(f, $("#allergens-guest"))) })));
  $("#form-signup").addEventListener("submit", go((f) => api("/api/auth/signup", { method: "POST", body: JSON.stringify({
    ...profile(f, $("#allergens-signup")), email: f.get("email"), password: f.get("password"), name: f.get("name") || "", address: f.get("address") || "" }) })));
  $("#form-login").addEventListener("submit", go((f) => api("/api/auth/login", { method: "POST", body: JSON.stringify({ email: f.get("email"), password: f.get("password") }) })));
}

/* The chat survives a page reload (this tab only), so a pending "yes / no" question can still be answered. */
const saveHistory = () => sessionStorage.setItem("twiggy_chat", JSON.stringify({ user: state.me.id, history: state.history }));
function restoreHistory() {
  let saved; try { saved = JSON.parse(sessionStorage.getItem("twiggy_chat")); } catch { return; }
  if (!saved || saved.user !== state.me.id) return;
  state.history = saved.history;
  for (const m of state.history) m.role === "user" ? user(m.content) : bot(m.content);
  if (state.history.length) $("#suggest").classList.add("hidden");
}

async function enter() {
  state.me = await api("/api/me");
  $("#auth").classList.add("hidden"); $("#app").classList.remove("hidden");
  renderProfileLine();
  if (!$("#messages").children.length) restoreHistory();
  if (!$("#messages").children.length) bot("Hi, I'm Genie. Tell me what you feel like eating. I already know your diet and allergies, so I'll only suggest food that's safe for you.");
  await Promise.all([refreshCart(), refreshOrder(), suggestUsual(), suggestTime()]);
  $("#input").focus();
}

/* One suggestion from the user's own past orders, only when a chat opens. The server sends nothing if it cannot be ordered now. */
async function suggestUsual() {
  $("#btn-usual")?.remove();
  if (state.history.length) return;
  let u; try { u = (await api("/api/me/usual")).usual; } catch { return; }
  if (!u || state.history.length || $("#btn-usual")) return;
  const b = document.createElement("button"); b.id = "btn-usual";
  b.textContent = `my usual: ${u.dish} from ${u.restaurant} (${inr(u.price_paise)})`;
  b.onclick = () => send("my usual");
  $("#suggest").prepend(b);
}

/* Dishes for this time of day, only when a chat opens and in their own row under "my usual". The server has checked them against the
   profile. Nothing is added by showing them: a click sends the dish as a message, like typing it. */
async function suggestTime() {
  const row = $("#suggest-time"), chat = state.history, me = state.me;
  row.replaceChildren();
  if (chat.length) return;
  let s; try { s = await api("/api/me/suggestions"); } catch { return; }
  if (!s.dishes.length || chat.length || state.history !== chat || state.me !== me) return;      // too late: chat started, new chat, other profile
  row.replaceChildren(s.title + ":", ...s.dishes.map((d) => {
    const b = document.createElement("button");
    b.textContent = `${d.dish} from ${d.restaurant} (${inr(d.price_paise)})`;
    b.onclick = () => send(`${d.dish} from ${d.restaurant}`);
    return b;
  }));
}

/* Food rules said in a chat can only be added there; this is the one way to clear them. They live in state.history and nowhere else.
   A reply that is still coming belongs to the old chat: it is stopped, and send() drops whatever still arrives. */
function dropChat() {
  state.reply?.abort(); state.reply = null; state.history = []; state.busy = false; $("#send").disabled = false;
  $("#messages").innerHTML = ""; $("#suggest").classList.remove("hidden");
}
function newChat() {
  dropChat(); saveHistory();
  bot("New chat. I cleared the allergies and diet you mentioned in the last one; your profile still applies. What would you like to eat?");
  suggestUsual(); suggestTime(); $("#input").focus();
}

function logout() {
  localStorage.removeItem("twiggy_token"); sessionStorage.removeItem("twiggy_chat"); state.token = null; state.me = null;
  stopLive(); dropChat(); $("#btn-usual")?.remove(); $("#suggest-time").replaceChildren();
  $("#app").classList.add("hidden"); $("#auth").classList.remove("hidden");
}

function renderProfileLine() {
  const m = state.me, al = m.allergens.length ? m.allergens.map(label).join(", ") : "none";
  $("#profile-line").textContent = (m.shared ? "Shared demo account, sample data · " : m.demo ? "Demo account, sample data · " : "") + `${m.diet} · allergies: ${al} · ${m.city}` + (m.budget ? ` · budget ₹${m.budget}` : "");
}

/* ---------- chat rendering ---------- */
const box = () => $("#messages");
function scroll() { box().scrollTop = box().scrollHeight; }
function bot(text, cls = "") {
  const d = document.createElement("div"); d.className = "msg bot " + cls; d.innerHTML = md(text); box().append(d); scroll(); return d;
}
function user(text) { const d = document.createElement("div"); d.className = "msg user"; d.textContent = text; box().append(d); scroll(); }

function toolEl(ev) {
  const d = document.createElement("details"); d.className = "tool run"; d.dataset.id = ev.id;
  const args = JSON.stringify(ev.args);
  d.innerHTML = `<summary><span class="st">…</span><span class="name">${esc(ev.name)}</span><span class="args">${esc(args === "{}" ? "" : args)}</span><span class="ms"></span></summary><pre></pre>`;
  $("pre", d).textContent = JSON.stringify(ev.args, null, 2);
  return d;
}
function toolDone(ev) {
  const d = $(`.tool[data-id="${CSS.escape(ev.id)}"]`); if (!d) return;
  d.classList.remove("run"); d.classList.add(ev.ok ? "ok" : "fail");
  $(".st", d).textContent = ev.ok ? "✓" : "✗ " + (ev.error || "");
  $(".ms", d).textContent = ev.ms + " ms";
  if (!ev.ok && ev.data) { $("pre", d).textContent += "\n→ " + ev.data.message; d.open = true; }
}

function previewCard(p) {
  const c = document.createElement("div"); c.className = "card"; c.dataset.cid = p.confirmation_id;
  const lines = p.lines.map((l) => `<div class="line"><span>${l.quantity} × ${esc(l.name)}</span><span>${inr(l.line_total_paise)}</span></div>`).join("");
  c.innerHTML = `<h4>Order preview · ${esc(p.restaurant_name)}</h4>${lines}
    <div class="line"><span>Delivery fee</span><span>${inr(p.fees_paise)}</span></div>
    <div class="line tot"><span>Total</span><span>${inr(p.total_paise)}</span></div>
    <div class="line"><span>Arrives in ~${p.eta_minutes} min</span><span>to ${esc(p.delivery_address)}</span></div>
    ${p.requires_extra_confirmation ? `<div class="warn">⚠ ${esc(p.extra_confirmation_reason)}: I'll ask you to confirm twice.</div>` : ""}
    <div class="row"><button class="ok">Yes, place order</button><button class="no">No / change</button></div>`;
  $(".ok", c).onclick = () => { if (!state.busy) send("yes"); };
  $(".no", c).onclick = () => { if (!state.busy) send("no"); };
  box().append(c); scroll();
}
function staleCards() { $$(".card:not(.placed) .row").forEach((r) => r.remove()); }

/* ---------- streaming chat ---------- */
const SEND_LAST = 30;
// Send only the end of a long chat. Never cut after the newest reply that carries Genie's memory (spending limit, what the
// user said about their food): messages after it are not in that memory yet, e.g. when some calls failed.
function toSend(history) {
  const remembered = history.map((m) => Boolean(m.memory)).lastIndexOf(true);
  return history.slice(Math.max(0, Math.min(history.length - SEND_LAST, remembered)));
}
async function send(text) {
  text = text.trim(); if (!text || state.busy) return;
  const chat = state.history, reply = state.reply = new AbortController(), left = () => state.history !== chat;      // left: "New chat" or logout meanwhile
  state.busy = true; $("#send").disabled = true; $("#suggest").classList.add("hidden");
  staleCards(); user(text); chat.push({ role: "user", content: text });
  $("#input").value = ""; $("#input").placeholder = "Tell Genie what you feel like eating…";
  let cur = null, trace = null, final = "", cid = null, memory = null;
  const thinking = document.createElement("div"); thinking.className = "msg bot"; thinking.innerHTML = '<span class="dots"><span></span><span></span><span></span></span>'; box().append(thinking); scroll();
  const ensureBot = () => { if (!cur) { thinking.remove(); cur = bot(""); cur.textContent = ""; } return cur; };
  try {
    const r = await fetch("/api/chat", { method: "POST", signal: reply.signal, headers: { "Content-Type": "application/json", Authorization: "Bearer " + state.token }, body: JSON.stringify({ messages: toSend(chat) }) });
    if (left()) return;
    if (r.status === 401) { logout(); return; }
    if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail?.message || "Genie is unavailable (" + r.status + ")");
    const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await rd.read(); if (left()) return; if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 2);
        if (!line.startsWith("data:")) continue;
        const ev = JSON.parse(line.slice(5));
        switch (ev.type) {
          case "token":
            if (ev.block) break;                       // server-rendered preview text: shown as a card instead
            { const b = ensureBot(); b.dataset.raw = (b.dataset.raw || "") + ev.text; b.innerHTML = md(b.dataset.raw); scroll(); } break;
          case "retract":                              // the reply was rejected by the server's fact check
            if (cur) { cur.remove(); cur = null; } box().append(thinking); break;
          case "tool_call":
            thinking.remove(); cur = null;
            if (!trace || trace.nextSibling) { trace = document.createElement("div"); trace.className = "trace"; box().append(trace); }
            trace.append(toolEl(ev)); scroll(); break;
          case "tool_result": toolDone(ev); break;
          case "cart": renderCart(ev.data); break;
          case "preview": thinking.remove(); previewCard(ev.data); break;
          case "order": refreshOrder(); break;
          case "error": thinking.remove(); bot("Sorry: " + ev.message, "err"); break;
          case "done": final = ev.text; cid = ev.confirmation_id; memory = ev.memory; break;
        }
      }
    }
    thinking.remove();
    // the id goes back with the next message: "yes" places exactly the preview shown here, never a newer one
    if (final) {
      for (const m of chat) delete m.memory;          // only the newest one counts
      chat.push({ role: "assistant", content: final, confirmation_id: cid, memory });
    }
    else if (cur) chat.push({ role: "assistant", content: cur.dataset.raw || "" });
    saveHistory();
  } catch (e) {                                      // keep the user's message: a "no" must not vanish because a call failed
    if (left()) return;
    thinking.remove(); bot("Sorry: " + e.message, "err"); saveHistory();
  }
  finally { if (!left()) { state.busy = false; $("#send").disabled = false; $("#input").focus(); sayWaiting(); } if (state.token) await Promise.all([refreshCart(), refreshOrder()]); }
}

/* ---------- side panels ---------- */
function renderCart(c) {
  const body = $("#cart-body"); $("#cart-restaurant").textContent = "";
  if (c.empty) { body.className = "empty"; body.textContent = "Empty. Ask Genie for something."; return; }
  body.className = ""; $("#cart-restaurant").textContent = c.restaurant_name;
  body.innerHTML = c.lines.map((l) => `<div class="line"><span>${l.quantity} × ${esc(l.name)}</span><span>${inr(l.line_total_paise)}</span></div>`).join("")
    + `<div class="line"><span>Delivery fee</span><span>${inr(c.fees_paise)}</span></div>`
    + `<div class="line tot"><span>Total</span><span>${inr(c.total_paise)}</span></div>`
    + `<div class="line"><span>ETA</span><span>${c.eta_minutes == null ? "Not deliverable" : `~${c.eta_minutes} min`}</span></div>`
    + c.warnings.map((w) => `<div class="warn">⚠ ${esc(w)}</div>`).join("");
}
async function refreshCart() { try { renderCart(await api("/api/cart")); } catch { /* ignore */ } }

const FINAL = ["DELIVERED", "CANCELLED"];
async function refreshOrder() {
  let o; try { o = (await api("/api/orders/latest")).order; } catch { stopLive(); $("#order-body").className = "empty"; $("#order-body").textContent = "No orders yet."; return; }
  renderOrder(o); follow(o);
}
function renderOrder(o) {
  const body = $("#order-body"), idx = STAGES.indexOf(o.status);
  body.className = "";
  body.innerHTML = `<div class="line"><span>${esc(o.restaurant_name)}</span><span class="badge ${esc(o.status)}">${esc(o.status.replaceAll("_", " "))}</span></div>`
    + `<div class="steps">${STAGES.map((s, i) => `<div class="step ${o.status === "CANCELLED" ? "" : i < idx ? "done" : i === idx ? "on" : ""}"></div>`).join("")}</div>`
    + o.lines.map((l) => `<div class="line"><span>${l.quantity} × ${esc(l.name)}</span><span>${inr(l.line_total_paise)}</span></div>`).join("")
    + `<div class="line tot"><span>Total</span><span>${inr(o.total_paise)}</span></div>`
    + (FINAL.includes(o.status) ? "" : `<div class="line"><span>Arriving in</span><span>~${o.eta_remaining_minutes} min</span></div>`
      + (o.cancellable ? `<div class="line"><button class="ghost" id="btn-cancel">Cancel order</button></div>` : ""));
  const cancel = $("#btn-cancel"); if (cancel) cancel.onclick = () => { if (!state.busy) send("cancel my order"); };
}

/* ---------- live tracking (G3): the server pushes each status change of the latest order ----------
 * live = { id, seen: last status the user knows, abort }. If the stream cannot be opened or breaks, the panel is refreshed every
 * 4 s as before and the stream is tried again; the first event is always the current status, so nothing is lost or said twice. */
function stopLive() { clearTimeout(state.poll); state.live?.abort.abort(); state.live = null; state.waiting = []; }
function follow(o) {
  if (state.live?.id === o.order_id) {
    if (FINAL.includes(o.status)) stopLive();                     // e.g. cancelled in this chat: Genie has just said so
    return;
  }
  stopLive();
  if (FINAL.includes(o.status)) return;
  state.live = { id: o.order_id, seen: o.status, abort: new AbortController() };
  listen(state.live);
}
async function listen(live) {
  const mine = () => state.live === live;
  try {
    const r = await fetch(`/api/orders/${live.id}/events`, { headers: { Authorization: "Bearer " + state.token }, signal: live.abort.signal });
    if (!r.ok) throw new Error("no stream");
    const rd = r.body.getReader(), dec = new TextDecoder(); let buf = "";
    for (;;) {
      const { value, done } = await rd.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const line = buf.slice(0, i).trim(); buf = buf.slice(i + 2);
        if (line.startsWith("data:") && mine()) onStatus(live, JSON.parse(line.slice(5)));
      }
    }
  } catch { /* fall back below */ }
  if (!mine()) return;
  state.poll = setTimeout(async () => {
    if (!mine()) return;
    try { const o = (await api("/api/orders/" + live.id)).order; if (mine()) renderOrder(o); } catch { /* try again */ }
    if (mine()) listen(live);
  }, 4000);
}
function onStatus(live, ev) {
  renderOrder(ev.order);
  if (ev.order.status !== live.seen) { live.seen = ev.order.status; announce(ev.text); }
  if (FINAL.includes(ev.order.status)) { state.live = null; }
}
/* Shown in the chat but NOT added to state.history: "yes" must keep answering Genie's last question, not a status line.
 * While a reply is streaming the line waits, so it never lands in the middle of a sentence. */
function announce(text) { if (state.busy) state.waiting.push(text); else bot(text, "update"); }
function sayWaiting() { for (const t of state.waiting.splice(0)) bot(t, "update"); }

/* ---------- profile dialog ---------- */
function initProfile() {
  const dlg = $("#dlg-profile"), f = $("#form-profile");
  for (const c of CITIES) f.city.add(new Option(c, c));
  $("#btn-profile").onclick = () => {
    const m = state.me; f.diet.value = m.diet; f.city.value = m.city; f.budget.value = m.budget || ""; f.address.value = m.address || "";
    chips($("#allergens-profile"), m.allergens); dlg.showModal();
  };
  $("#btn-save-profile").onclick = async (e) => {
    e.preventDefault();
    try {
      state.me = await api("/api/me", { method: "PATCH", body: JSON.stringify({ diet: f.diet.value, city: f.city.value, address: f.address.value, budget: f.budget.value ? Number(f.budget.value) : null, allergens: picked($("#allergens-profile")) }) });
      renderProfileLine(); dlg.close(); staleCards(); suggestUsual(); suggestTime(); await refreshCart();
      bot(`Profile updated. I'll use it from now on. Delivering to: ${state.me.address}. If an order was waiting for your yes, ask me to preview it again.`);
    } catch (err) { alert(err.message); }
  };
}

/* ---------- wire up ---------- */
initAuth(); initProfile();
$("#composer").addEventListener("submit", (e) => { e.preventDefault(); send($("#input").value); });
$$("#suggest button").forEach((b) => b.addEventListener("click", () => send(b.textContent)));
$("#btn-logout").onclick = logout;
$("#btn-new").onclick = newChat;
if (state.token) enter().catch(logout);
