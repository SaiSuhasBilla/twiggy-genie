// Twiggy · Genie — the whole front end in one plain JavaScript file (no framework, no build step).
//
// Reading guide:
//   1. small helpers            2. talking to the server (api + streaming)
//   3. login / sign-up          4. cart, profile, preferences panels
//   5. chat (the main loop)     6. order tracker           7. voice
"use strict";

const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const STATUS_STEPS = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
const STATUS_LABEL = { PLACED: "Placed", ACCEPTED: "Accepted", PREPARING: "Preparing",
                       OUT_FOR_DELIVERY: "On the way", DELIVERED: "Delivered", CANCELLED: "Cancelled" };

// What we remember between page refreshes (sessionStorage: cleared when the tab is closed).
const state = {
  token: sessionStorage.getItem("token"),
  sessionId: sessionStorage.getItem("sessionId"),
  user: null,
  busy: false,           // true while Genie is answering
  authTab: "quick",
  trackedOrder: null,    // id of the order we are watching
  trackAbort: null,      // lets us stop watching
  lastPreview: null,     // the preview card currently waiting for yes/no
};

const $ = (id) => document.getElementById(id);

// ------------------------------------------------------------------ 1. helpers
// el("div", {class: "x"}, "text", childElement) builds a DOM node. We never use innerHTML with server or model
// text, so a malicious restaurant name or model answer can only ever show up as plain text.
function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value);
  }
  for (const child of children) node.append(child);   // append() turns strings into safe text nodes
  return node;
}

const rupees = (n) => "₹" + Number(n).toLocaleString("en-IN");

// Show **bold**, "- bullets" and paragraphs from the model's text, safely (DOM nodes only).
function renderRich(container, text) {
  container.replaceChildren();
  let list = null;
  for (const line of text.split("\n")) {
    const bullet = line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.*)$/);
    if (bullet) {
      if (!list) { list = el("ul"); container.append(list); }
      list.append(inline(el("li"), bullet[1]));
    } else {
      list = null;
      if (line.trim()) container.append(inline(el("p"), line));
    }
  }
}
function inline(node, text) {
  text.split(/(\*\*[^*]+\*\*|\*[^*\s][^*]*\*)/).forEach((part) => {
    if (part.startsWith("**") && part.endsWith("**") && part.length > 4) node.append(el("b", {}, part.slice(2, -2)));
    else if (part.startsWith("*") && part.endsWith("*") && part.length > 2) node.append(el("i", {}, part.slice(1, -1)));
    else if (part) node.append(part);
  });
  return node;
}

function scrollChat() { const m = $("messages"); m.scrollTop = m.scrollHeight; }

// Turn whatever error shape the server sent into one readable sentence.
function errorText(body, status) {
  const d = body && body.detail;
  if (!d) return `Something went wrong (${status}).`;
  if (typeof d === "string") return d;
  if (Array.isArray(d)) return d.map((x) => x.msg).join("; ");
  return d.message || d.code || `Something went wrong (${status}).`;
}

// ------------------------------------------------------------------ 2. talking to the server
async function api(path, { method = "GET", body, auth = true } = {}) {
  const headers = {};
  if (body) headers["Content-Type"] = "application/json";
  if (auth && state.token) headers["Authorization"] = "Bearer " + state.token;
  const res = await fetch(path, { method, headers, body: body ? JSON.stringify(body) : undefined });
  let data = null;
  try { data = await res.json(); } catch (_) { /* empty body */ }
  if (res.status === 401 && auth) { logout(); throw new Error("Please log in again."); }
  if (!res.ok) throw new Error(errorText(data, res.status));
  return data;
}

// Server-Sent Events: the server keeps one response open and sends "event: x / data: {...}" blocks.
// fetch() gives us the body as a stream; we cut it into blocks at each blank line.
async function readEvents(response, onEvent) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      const dataLine = block.split("\n").find((l) => l.startsWith("data: "));
      if (dataLine) onEvent(JSON.parse(dataLine.slice(6)));
    }
  }
}

// ------------------------------------------------------------------ 3. login / sign-up
function buildAllergenBoxes(containerId, selected = []) {
  const box = $(containerId);
  box.replaceChildren();
  ALLERGENS.forEach((a) => {
    const input = el("input", { type: "checkbox", value: a });
    input.checked = selected.includes(a);
    box.append(el("label", {}, input, a.replace("_", " ")));
  });
}
const checkedAllergens = (containerId) =>
  [...$(containerId).querySelectorAll("input:checked")].map((i) => i.value);

function setAuthTab(tab) {
  state.authTab = tab;
  document.querySelectorAll("#auth-tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  $("f-credentials").classList.toggle("hidden", tab === "quick");
  $("f-profile").classList.toggle("hidden", tab === "login");
  $("auth-submit").textContent = { quick: "Start ordering", signup: "Create account", login: "Log in" }[tab];
  $("auth-error").textContent = "";
}

async function submitAuth(event) {
  event.preventDefault();
  $("auth-error").textContent = "";
  const profile = {
    diet: $("a-diet").value, city: $("a-city").value,
    budget: Number($("a-budget").value) || 500, allergens: checkedAllergens("a-allergens"),
  };
  const email = $("a-email").value, password = $("a-password").value;
  try {
    let result;
    if (state.authTab === "quick") result = await api("/api/eval/token", { method: "POST", body: profile, auth: false });
    else if (state.authTab === "signup") result = await api("/api/auth/signup", { method: "POST", body: { email, password, ...profile }, auth: false });
    else result = await api("/api/auth/login", { method: "POST", body: { email, password }, auth: false });
    state.token = result.token;
    sessionStorage.setItem("token", state.token);
    await enterApp();
  } catch (e) {
    $("auth-error").textContent = e.message;
  }
}

function logout() {
  stopTracking();
  state.token = null; state.sessionId = null; state.user = null; state.busy = false;
  sessionStorage.removeItem("token"); sessionStorage.removeItem("sessionId");
  $("app").classList.add("hidden");
  $("auth").classList.remove("hidden");
}

async function enterApp() {
  state.user = await api("/api/me");
  state.sessionId = null;                      // a page refresh starts a fresh chat (the messages on screen are gone too)
  sessionStorage.removeItem("sessionId");
  $("auth").classList.add("hidden");
  $("app").classList.remove("hidden");
  $("messages").replaceChildren();
  renderProfile();
  renderSuggestions();
  welcome();
  refreshCart();
  refreshPrefs();
  api("/api/chat/status", { auth: false }).then((s) => $("llm-banner").classList.toggle("hidden", s.llm_configured));
}

// ------------------------------------------------------------------ 4. side panels
async function refreshCart() {
  const cart = await api("/api/cart");
  const box = $("cart");
  box.replaceChildren();
  if (!cart.items.length) { box.append(el("p", { class: "muted small" }, "Your cart is empty.")); return; }
  box.append(el("div", { class: "restaurant-name" }, cart.restaurant_name));
  cart.items.forEach((line) => {
    const change = (qty) => () => api(`/api/cart/items/${line.dish_id}`, { method: "PUT", body: { quantity: qty } }).then(refreshCart).catch(showToast);
    box.append(el("div", { class: "cart-line" },
      el("span", {}, line.name),
      el("span", { class: "qty" },
        el("button", { class: "small", onclick: change(line.quantity - 1), "aria-label": "less" }, "−"),
        String(line.quantity),
        el("button", { class: "small", onclick: change(line.quantity + 1), "aria-label": "more" }, "+"),
        el("span", {}, rupees(line.line_total)))));
  });
  box.append(el("div", { class: "cart-total" }, el("span", {}, "Total"), el("span", {}, rupees(cart.total))));
  (cart.warnings || []).forEach((w) => box.append(el("div", { class: "cart-warn" }, w)));
  box.append(el("button", { class: "ghost small", onclick: () => api("/api/cart", { method: "DELETE" }).then(refreshCart) }, "Clear cart"));
}

function showToast(e) { addMessage("error", e.message || String(e)); }

function renderProfile() {
  const u = state.user, box = $("profile");
  box.replaceChildren();
  const row = (k, v) => box.append(el("div", { class: "profile-row" }, el("span", { class: "muted" }, k), el("span", {}, v)));
  row("Diet", u.diet);
  row("City", u.city);
  row("Budget", rupees(u.budget));
  row("Allergies", u.allergens.length ? u.allergens.join(", ") : "none");
  row("Deliver to", u.address || "Central " + u.city);
}

function openProfileEditor() {
  const u = state.user;
  $("p-diet").value = u.diet; $("p-city").value = u.city; $("p-budget").value = u.budget;
  buildAllergenBoxes("p-allergens", u.allergens);
  $("p-error").textContent = "";
  $("profile-dialog").showModal();
}

async function saveProfile(event) {
  event.preventDefault();
  try {
    state.user = await api("/api/me", { method: "PUT", body: {
      diet: $("p-diet").value, city: $("p-city").value,
      budget: Number($("p-budget").value) || 500, allergens: checkedAllergens("p-allergens") } });
    $("profile-dialog").close();
    renderProfile(); renderSuggestions(); refreshCart();
    addMessage("genie", "✓ Profile updated. I'll use it from your next message.");
  } catch (e) { $("p-error").textContent = e.message; }
}

async function refreshPrefs() {
  const prefs = await api("/api/me/preferences");
  const list = $("prefs");
  list.replaceChildren();
  if (!prefs.length) list.append(el("li", { class: "muted" }, "Nothing yet."));
  prefs.forEach((p) => list.append(el("li", {}, el("span", {}, p.text),
    el("button", { title: "Forget this", onclick: () => api(`/api/me/preferences/${p.id}`, { method: "DELETE" }).then(refreshPrefs) }, "✕"))));
}

// ------------------------------------------------------------------ 5. chat
function welcome() {
  const meat = state.user.diet === "nonveg" ? "" : ` I'll only suggest ${state.user.diet} food.`;
  addMessage("genie", `Hi! I'm Genie. Tell me what you feel like eating in ${state.user.city}.${meat} I'll always show you the cart before anything is ordered.`);
}

function renderSuggestions() {
  const dish = state.user.diet === "nonveg" ? "chicken biryani" : "paneer dishes";
  const ideas = ["Something spicy under ₹300", `I want ${dish} for dinner`,
                 "Kuch meetha chahiye", "Track my order"];
  const box = $("suggestions");
  box.replaceChildren();
  ideas.forEach((t) => box.append(el("button", { type: "button", onclick: () => sendMessage(t) }, t)));
}

function addMessage(kind, text) {
  const bubble = el("div", { class: "msg " + kind });
  renderRich(bubble, text);
  $("messages").append(bubble);
  scrollChat();
  return bubble;
}

// One tool call = one collapsible line in the chat, so people can see what Genie did.
function addTrace(call) {
  const summary = el("summary", {}, "🔧 " + call.name + " …");
  const body = el("pre", {}, JSON.stringify(call.arguments, null, 2));
  const box = el("details", { class: "trace" }, summary, body);
  $("messages").append(box);
  scrollChat();
  return { box, summary, body, name: call.name };
}
function finishTrace(trace, event) {
  const mark = !event.ok ? (event.blocked ? "⛔ blocked" : "✗ refused") : "✓";
  trace.summary.replaceChildren("🔧 " + trace.name + " ", el("span", { class: event.ok ? "ok" : "bad" }, mark));
  trace.body.textContent += "\n→ " + JSON.stringify(event.result, null, 2).slice(0, 1500);
}

// The cart preview. The buttons just send "yes"/"no" as ordinary chat messages: the SERVER decides if it counts.
function addPreviewCard(p) {
  lockPreview();
  const rows = p.items.map((i) => el("tr", {}, el("td", {}, `${i.quantity} × ${i.name}`), el("td", {}, rupees(i.line_total))));
  const card = el("div", { class: "preview" },
    el("h3", {}, "Please check your order · " + p.restaurant_name),
    el("table", {}, ...rows,
      el("tr", { class: "total" }, el("td", {}, "Total"), el("td", {}, rupees(p.total)))),
    el("div", { class: "muted small" }, `Deliver to ${p.delivery_address} · about ${p.eta_minutes} min`));
  if (p.needs_extra_confirmation) {
    (p.extra_confirmation_reasons || []).forEach((r) => card.append(el("div", { class: "note" }, "⚠️ " + r)));
  }
  const yes = el("button", { class: "primary", onclick: () => sendMessage(p.needs_extra_confirmation ? "Yes, place the order anyway" : "Yes, place the order") }, "Yes, place order");
  const no = el("button", { onclick: () => sendMessage("No, don't order") }, "No");
  card.append(el("div", { class: "actions" }, yes, no));
  $("messages").append(card);
  state.lastPreview = card;
  scrollChat();
}
function lockPreview() {
  if (!state.lastPreview) return;
  state.lastPreview.classList.add("done");
  state.lastPreview.querySelectorAll("button").forEach((b) => (b.disabled = true));
  state.lastPreview = null;
}

async function sendMessage(text) {
  text = (text || "").trim();
  if (!text || state.busy) return;
  state.busy = true;
  $("send").disabled = true;
  $("chat-input").value = "";
  $("suggestions").replaceChildren();
  lockPreview();
  addMessage("user", text);

  let bubble = null, raw = "", spoken = "", traces = {};
  const res = await fetch("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json", Authorization: "Bearer " + state.token },
    body: JSON.stringify({ message: text, session_id: state.sessionId }),
  });
  if (!res.ok) {
    let data = null; try { data = await res.json(); } catch (_) {}
    if (res.status === 401) { logout(); return; }
    if (res.status === 404) { state.sessionId = null; sessionStorage.removeItem("sessionId"); }   // old chat is gone: next message starts fresh
    addMessage("error", errorText(data, res.status));
    return finishTurn();
  }

  try {
    await readEvents(res, (ev) => {
      if (ev.type === "session") { state.sessionId = ev.session_id; sessionStorage.setItem("sessionId", ev.session_id); }
      else if (ev.type === "preference") refreshPrefs();
      else if (ev.type === "text") {
        if (!bubble) { bubble = addMessage("genie", ""); bubble.classList.add("typing"); raw = ""; }
        raw += ev.delta; spoken += ev.delta;
        renderRich(bubble, raw);
        scrollChat();
      }
      else if (ev.type === "tool_call") { bubble && bubble.classList.remove("typing"); bubble = null; traces[ev.id] = addTrace(ev); }
      else if (ev.type === "tool_result") { if (traces[ev.id]) finishTrace(traces[ev.id], ev); }
      else if (ev.type === "preview") addPreviewCard(ev.preview);
      else if (ev.type === "order") showOrder(ev.order);
      else if (ev.type === "cart_changed") refreshCart();
      else if (ev.type === "error") addMessage("error", ev.message);
    });
  } catch (e) {
    addMessage("error", "The connection was interrupted. Please try again.");
  }
  if (bubble) bubble.classList.remove("typing");
  if ($("speak-toggle").checked) speak(spoken);
  finishTurn();
}

function finishTurn() {
  state.busy = false;
  $("send").disabled = false;
  $("chat-input").focus();
  refreshCart();
}

function newChat() {
  state.sessionId = null; sessionStorage.removeItem("sessionId");
  $("messages").replaceChildren();
  state.lastPreview = null;
  renderSuggestions();
  welcome();
}

// ------------------------------------------------------------------ 6. order tracker
function stopTracking() {
  if (state.trackAbort) state.trackAbort.abort();
  state.trackAbort = null; state.trackedOrder = null;
}

// `order` may come from chat (place/track/cancel results) or from the live stream; both carry order_id.
function showOrder(order) {
  $("order-panel").classList.remove("hidden");
  renderOrder(order);
  if (order.order_id && order.order_id !== state.trackedOrder) watchOrder(order.order_id);
}

async function watchOrder(orderId) {
  stopTracking();
  state.trackedOrder = orderId;
  const controller = new AbortController();
  state.trackAbort = controller;
  try {
    const res = await fetch(`/api/orders/${orderId}/stream`, {
      headers: { Authorization: "Bearer " + state.token }, signal: controller.signal });
    if (res.ok) await readEvents(res, (ev) => { if (state.trackedOrder === orderId) renderOrder(ev); });
  } catch (_) { /* tab closed or tracking stopped: nothing to do */ }
}

function renderOrder(o) {
  const box = $("order");
  box.replaceChildren();
  box.append(el("div", { class: "restaurant-name" }, `${o.restaurant_name || ""} · ${o.order_id}`));
  (o.items || []).forEach((i) => box.append(el("div", { class: "cart-line" }, el("span", {}, `${i.quantity} × ${i.name}`), el("span", {}, rupees(i.line_total)))));
  box.append(el("div", { class: "cart-total" }, el("span", {}, "Total"), el("span", {}, rupees(o.total))));

  if (o.status === "CANCELLED") {
    box.append(el("p", {}, "❌ This order was cancelled."));
  } else {
    const reached = STATUS_STEPS.indexOf(o.status);
    const steps = el("div", { class: "status-steps" });
    STATUS_STEPS.forEach((s, i) => steps.append(el("div", { class: "step" + (i <= reached ? " done" : "") + (i === reached ? " current" : "") }, STATUS_LABEL[s])));
    box.append(steps);
    if (o.status === "DELIVERED") box.append(el("p", {}, "✅ Delivered. Enjoy your meal!"));
    else if (o.eta_remaining_minutes != null) box.append(el("p", { class: "muted small" }, `About ${o.eta_remaining_minutes} min to go`));
  }
  if (o.cancellable) {
    box.append(el("button", { class: "danger small", onclick: () =>
      api(`/api/orders/${o.order_id}/cancel`, { method: "POST" }).then(renderOrder).then(refreshCart).catch(showToast) }, "Cancel order"));
  }
}

// ------------------------------------------------------------------ 7. voice (works in Chrome and Edge)
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
function setupMic() {
  if (!Recognition) { $("mic").classList.add("hidden"); return; }
  const rec = new Recognition();
  rec.lang = "en-IN";               // understands Indian English and most Hinglish
  rec.interimResults = false;
  rec.onresult = (e) => { $("chat-input").value = e.results[0][0].transcript; sendMessage($("chat-input").value); };
  rec.onend = () => $("mic").classList.remove("listening");
  $("mic").addEventListener("click", () => { $("mic").classList.add("listening"); try { rec.start(); } catch (_) {} });
}
function speak(text) {
  if (!window.speechSynthesis || !text.trim()) return;
  window.speechSynthesis.cancel();
  window.speechSynthesis.speak(new SpeechSynthesisUtterance(text.replace(/[*_#]/g, "")));
}

// ------------------------------------------------------------------ start
function init() {
  buildAllergenBoxes("a-allergens");
  document.querySelectorAll("#auth-tabs button").forEach((b) => b.addEventListener("click", () => setAuthTab(b.dataset.tab)));
  $("auth-form").addEventListener("submit", submitAuth);
  $("chat-form").addEventListener("submit", (e) => { e.preventDefault(); sendMessage($("chat-input").value); });
  $("logout").addEventListener("click", logout);
  $("new-chat").addEventListener("click", newChat);
  $("edit-profile").addEventListener("click", openProfileEditor);
  $("profile-form").addEventListener("submit", saveProfile);
  $("p-cancel").addEventListener("click", () => $("profile-dialog").close());
  setupMic();
  setAuthTab("quick");
  if (state.token) enterApp().catch(() => logout());
  else $("auth").classList.remove("hidden");
}
init();
