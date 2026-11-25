/* Мини-магазин — фронтенд (без сборки, чистый JS). Все запросы идут только в API Gateway (/api/...).
   Страницы: #/ каталог · #/product/:id · #/cart · #/login · #/orders · #/orders/:id · #/profile · #/mail · #/admin */
"use strict";

const API = window.SHOP_API || "";            // nginx проксирует /api на gateway; для локальной отладки — полный URL
const $view = document.getElementById("view");
const money = (v, c = "MDL") => `${Number(v).toLocaleString("ru-RU", { minimumFractionDigits: 2 })} ${c}`;
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
const STATUS = { pending_payment: "ожидает оплаты", paid: "оплачен", shipped: "отправлен", delivered: "доставлен",
  cancelled: "отменён", pending: "ожидает", succeeded: "успешно", failed: "отклонён" };
const REASON = { customer: "отменён покупателем", payment_failed: "оплата не прошла" };

// ── хранилище (только удобства этого браузера) ───────────────────────────────────────────────────────
const store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v ? JSON.parse(v) : d; } catch { return d; } },
  set(k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch { /* приватный режим */ } },
  del(k) { try { localStorage.removeItem(k); } catch { /* */ } },
};
let session = store.get("session", null);        // {access, refresh, email, role, user_id}
let cart = store.get("cart", {});                 // product_id → {id, name, price, currency, qty}

// ── API ──────────────────────────────────────────────────────────────────────────────────────────────
class ApiError extends Error {
  constructor(status, body) {
    const e = (body && body.error) || {};
    super(e.message || `HTTP ${status}`);
    this.status = status; this.code = e.code || "error"; this.details = e.details; this.requestId = e.request_id;
  }
}

function decodeJwt(t) {
  try { return JSON.parse(atob(t.split(".")[1].replace(/-/g, "+").replace(/_/g, "/"))); } catch { return {}; }
}

function setSession(tokens, email) {
  const c = decodeJwt(tokens.access_token);
  session = { access: tokens.access_token, refresh: tokens.refresh_token, email: email || c.email, role: c.role, user_id: c.sub };
  store.set("session", session);
}

function logout(silent) {
  if (session?.refresh) fetch(API + "/api/auth/logout", { method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ refresh_token: session.refresh }) }).catch(() => {});
  session = null; store.del("session");
  if (!silent) toast("Вы вышли из аккаунта");
  location.hash = "#/";
}

async function api(method, path, body, retried) {
  const headers = { "Content-Type": "application/json" };
  if (session) headers.Authorization = `Bearer ${session.access}`;
  let r;
  try {
    r = await fetch(API + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, { error: { code: "network_error", message: "API Gateway недоступен" } });
  }
  const data = r.status === 204 ? null : await r.json().catch(() => null);
  if (r.status === 401 && data?.error?.code === "token_expired" && session?.refresh && !retried) {
    const rr = await fetch(API + "/api/auth/refresh", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: session.refresh }) });
    if (rr.ok) { setSession(await rr.json(), session.email); return api(method, path, body, true); }
    logout(true); toast("Сессия истекла — войдите снова", "bad"); throw new ApiError(401, data);
  }
  if (!r.ok) throw new ApiError(r.status, data);
  return data;
}

function toast(text, kind = "", err) {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.innerHTML = esc(text) + (err ? `<br><code>${err.status} ${esc(err.code)}${err.requestId ? " · request_id " + esc(err.requestId.slice(0, 8)) : ""}</code>` : "");
  const box = document.getElementById("toasts");
  box.appendChild(el);
  while (box.children.length > 3) box.firstChild.remove();       // не больше трёх сообщений сразу
  setTimeout(() => el.remove(), kind === "bad" ? 6000 : 3500);
}
const fail = (e) => toast(e.message, "bad", e);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

// ── корзина ──────────────────────────────────────────────────────────────────────────────────────────
function saveCart() { store.set("cart", cart); renderNav(); }
function addToCart(p) {
  const it = cart[p.id] || { id: p.id, name: p.name, price: p.price, currency: p.currency, stock: p.stock, qty: 0 };
  if (it.qty + 1 > p.stock) return toast("Больше нет на складе", "bad");
  it.qty += 1; it.stock = p.stock; cart[p.id] = it; saveCart(); toast(`«${p.name}» в корзине`, "ok");
}
const cartCount = () => Object.values(cart).reduce((s, i) => s + i.qty, 0);

// ── навигация ────────────────────────────────────────────────────────────────────────────────────────
function renderNav() {
  const h = location.hash || "#/";
  const link = (href, label) => `<a href="${href}" class="${h === href || (href !== "#/" && h.startsWith(href)) ? "active" : ""}">${label}</a>`;
  let html = link("#/", "Каталог") + link("#/cart", `Корзина${cartCount() ? `<span class="badge">${cartCount()}</span>` : ""}`);
  if (session) {
    html += link("#/orders", "Заказы") + link("#/mail", "Уведомления") + link("#/profile", "Профиль");
    if (session.role === "admin") html += link("#/admin", "Админка");
    html += `<a href="#/logout" title="${esc(session.email)}">Выйти <span class="role">${esc(session.role)}</span></a>`;
  } else {
    html += link("#/login", "Войти");
  }
  document.getElementById("nav").innerHTML = html;
}

const routes = [
  [/^#?\/?$/, catalog], [/^#\/product\/(.+)$/, productPage], [/^#\/cart$/, cartPage], [/^#\/login$/, loginPage],
  [/^#\/orders$/, ordersPage], [/^#\/orders\/(.+)$/, orderPage], [/^#\/profile$/, profilePage],
  [/^#\/mail$/, mailPage], [/^#\/admin$/, adminPage], [/^#\/logout$/, () => logout()],
];
let routeToken = 0;
async function route() {
  renderNav();
  const h = location.hash || "#/";
  const my = ++routeToken;
  for (const [rx, fn] of routes) {
    const m = h.match(rx);
    if (m) {
      try { await fn(m[1], () => my === routeToken); }
      catch (e) { if (e instanceof ApiError) { $view.innerHTML = `<div class="empty">Ошибка: ${esc(e.message)}</div>`; fail(e); } else throw e; }
      return;
    }
  }
  $view.innerHTML = `<div class="empty">Страница не найдена</div>`;
}
window.addEventListener("hashchange", route);

function needLogin() {
  if (session) return false;
  $view.innerHTML = `<div class="panel narrow"><p>Нужно войти в аккаунт.</p><a class="btn primary" href="#/login">Войти</a></div>`;
  return true;
}

// ── каталог ──────────────────────────────────────────────────────────────────────────────────────────
let filters = { category: "", search: "", in_stock: false };
document.getElementById("search-form").addEventListener("submit", (e) => {
  e.preventDefault(); filters.search = document.getElementById("search").value.trim();
  if (location.hash !== "#/" && location.hash !== "") location.hash = "#/"; else catalog();
});

async function catalog() {
  const qs = new URLSearchParams({ limit: 100 });
  if (filters.category) qs.set("category", filters.category);
  if (filters.search) qs.set("search", filters.search);
  if (filters.in_stock) qs.set("in_stock", "true");
  const [cats, page] = await Promise.all([api("GET", "/api/categories"), api("GET", "/api/products?" + qs)]);
  const chip = (slug, name) => `<button class="chip ${filters.category === slug ? "on" : ""}" data-cat="${slug}">${esc(name)}</button>`;
  $view.innerHTML = `
    <h1>${filters.search ? `Поиск: «${esc(filters.search)}»` : "Каталог"} <span class="muted">${page.total} товаров</span></h1>
    <div class="chips">${chip("", "Все")}${cats.map((c) => chip(c.slug, c.name)).join("")}
      <label><input type="checkbox" id="instock" ${filters.in_stock ? "checked" : ""}> только в наличии</label></div>
    ${page.items.length ? `<div class="grid">${page.items.map(productCard).join("")}</div>` : `<div class="empty">Ничего не найдено</div>`}`;
  $view.querySelectorAll("[data-cat]").forEach((b) => b.onclick = () => { filters.category = b.dataset.cat; catalog(); });
  $view.querySelector("#instock").onchange = (e) => { filters.in_stock = e.target.checked; catalog(); };
  $view.querySelectorAll("[data-add]").forEach((b) => b.onclick = () => addToCart(page.items.find((p) => p.id === b.dataset.add)));
}

function productCard(p) {
  return `<div class="card">
    <span class="cat">${esc(p.category?.name || "")}</span>
    <a class="name" href="#/product/${p.id}">${esc(p.name)}</a>
    <span class="desc">${esc(p.description)}</span>
    <span class="stock ${p.stock ? "" : "out"}">${p.stock ? `в наличии: ${p.stock}` : "нет в наличии"}</span>
    <div class="row"><span class="price">${money(p.price, p.currency)}</span>
      <button class="btn primary small" data-add="${p.id}" ${p.stock ? "" : "disabled"}>В корзину</button></div>
  </div>`;
}

async function productPage(id) {
  const p = await api("GET", `/api/products/${id}`);
  $view.innerHTML = `<p><a href="#/">← каталог</a></p><div class="panel">
    <span class="muted">${esc(p.category?.name || "")} · артикул ${esc(p.sku)}</span>
    <h1>${esc(p.name)}</h1><p>${esc(p.description)}</p>
    <p class="price">${money(p.price, p.currency)}</p>
    <p class="stock ${p.stock ? "" : "out"}">${p.stock ? `в наличии: ${p.stock}` : "нет в наличии"}</p>
    <button class="btn primary" id="add" ${p.stock ? "" : "disabled"}>В корзину</button></div>`;
  document.getElementById("add").onclick = () => addToCart(p);
}

// ── корзина и оформление ─────────────────────────────────────────────────────────────────────────────
function cartPage() {
  const items = Object.values(cart);
  if (!items.length) { $view.innerHTML = `<h1>Корзина</h1><div class="empty">Корзина пуста. <a href="#/">В каталог</a></div>`; return; }
  const total = items.reduce((s, i) => s + i.qty * Number(i.price), 0);
  $view.innerHTML = `<h1>Корзина</h1><div class="panel"><table>
    <tr><th>Товар</th><th class="num">Цена</th><th class="num">Кол-во</th><th class="num">Сумма</th><th></th></tr>
    ${items.map((i) => `<tr><td>${esc(i.name)}</td><td class="num">${money(i.price, i.currency)}</td>
      <td class="num"><span class="qty"><button data-dec="${i.id}">−</button>${i.qty}<button data-inc="${i.id}">+</button></span></td>
      <td class="num">${money(i.qty * Number(i.price), i.currency)}</td><td class="num"><button class="btn small danger" data-del="${i.id}">убрать</button></td></tr>`).join("")}
    <tr><td colspan="3"><b>Итого</b></td><td class="num"><b>${money(total)}</b></td><td></td></tr></table>
    <div class="note">Окончательную цену и наличие проверяет сервер: order-service резервирует товары в product-service.
      Если товара не хватит — заказ не создастся (409 insufficient_stock).</div>
    <button class="btn primary" id="checkout">Оформить заказ</button> <span id="co-err" class="err"></span></div>`;
  $view.querySelectorAll("[data-inc]").forEach((b) => b.onclick = () => { cart[b.dataset.inc].qty++; saveCart(); cartPage(); });
  $view.querySelectorAll("[data-dec]").forEach((b) => b.onclick = () => { const i = cart[b.dataset.dec]; i.qty--; if (!i.qty) delete cart[i.id]; saveCart(); cartPage(); });
  $view.querySelectorAll("[data-del]").forEach((b) => b.onclick = () => { delete cart[b.dataset.del]; saveCart(); cartPage(); });
  document.getElementById("checkout").onclick = checkout;
}

async function checkout() {
  if (!session) { toast("Войдите, чтобы оформить заказ"); location.hash = "#/login"; return; }
  const btn = document.getElementById("checkout"); btn.disabled = true;
  try {
    const order = await api("POST", "/api/orders", { items: Object.values(cart).map((i) => ({ product_id: i.id, quantity: i.qty })) });
    cart = {}; saveCart(); toast("Заказ оформлен", "ok");
    location.hash = `#/orders/${order.id}`;
  } catch (e) {
    btn.disabled = false;
    if (e.code === "address_required") { toast("Сначала укажите адрес доставки", "bad", e); location.hash = "#/profile"; return; }
    if (e.code === "insufficient_stock") {
      const names = (e.details || []).map((d) => `${cart[d.product_id]?.name}: есть ${d.available}`).join("; ");
      document.getElementById("co-err").textContent = "Недостаточно товара — " + names;
    }
    fail(e);
  }
}

// ── вход / регистрация ───────────────────────────────────────────────────────────────────────────────
function loginPage() {
  if (session) { location.hash = "#/"; return; }
  let mode = "login";
  const draw = () => {
    $view.innerHTML = `<div class="panel narrow">
      <div class="tabs"><button class="btn ${mode === "login" ? "primary" : ""}" data-m="login">Вход</button>
        <button class="btn ${mode === "register" ? "primary" : ""}" data-m="register">Регистрация</button></div>
      <form class="form" id="f">
        ${mode === "register" ? `<label>Имя<input name="full_name" required maxlength="120"></label>` : ""}
        <label>Email<input name="email" type="email" required></label>
        <label>Пароль<input name="password" type="password" required minlength="${mode === "register" ? 8 : 1}"></label>
        <button class="btn primary">${mode === "login" ? "Войти" : "Создать аккаунт"}</button>
        <div id="ferr" class="err"></div>
      </form>
      <p class="muted">Администратор: admin@example.com / Admin123!</p></div>`;
    $view.querySelectorAll("[data-m]").forEach((b) => b.onclick = () => { mode = b.dataset.m; draw(); });
    document.getElementById("f").onsubmit = async (ev) => {
      ev.preventDefault();
      const d = Object.fromEntries(new FormData(ev.target));
      try {
        if (mode === "register") { await api("POST", "/api/auth/register", d); toast("Аккаунт создан", "ok"); }
        setSession(await api("POST", "/api/auth/login", { email: d.email, password: d.password }), d.email);
        toast(`Добро пожаловать, ${session.email}`, "ok");
        location.hash = mode === "register" ? "#/profile" : "#/";
      } catch (e) {
        document.getElementById("ferr").textContent = e.details?.map?.((x) => `${x.field}: ${x.message}`).join("; ") || e.message;
        fail(e);
      }
    };
  };
  draw();
}

// ── профиль ──────────────────────────────────────────────────────────────────────────────────────────
async function profilePage(_, alive) {
  if (needLogin()) return;
  let p = null;
  for (let i = 0; i < 10 && !p; i++) {                    // профиль создаётся асинхронно по событию user.registered
    try { p = await api("GET", "/api/users/me"); }
    catch (e) {
      if (e.code !== "profile_not_found") throw e;
      $view.innerHTML = `<div class="wait"><span class="spin"></span>Профиль создаётся (событие user.registered → user-service)…</div>`;
      await sleep(500); if (!alive()) return;
    }
  }
  if (!p) throw new ApiError(404, { error: { code: "profile_not_found", message: "Профиль ещё не создан" } });
  const a = p.address || {};
  $view.innerHTML = `<h1>Профиль</h1><div class="panel narrow"><form class="form" id="pf">
    <label>Email<input value="${esc(p.email)}" disabled></label>
    <label>Имя<input name="full_name" value="${esc(p.full_name)}" required></label>
    <label>Телефон<input name="phone" value="${esc(p.phone || "")}" placeholder="+373 69 123456"></label>
    <h2>Адрес доставки</h2>
    <div class="two"><label>Страна<input name="country" value="${esc(a.country || "")}" required></label>
      <label>Город<input name="city" value="${esc(a.city || "")}" required></label></div>
    <label>Улица, дом<input name="street" value="${esc(a.street || "")}" required></label>
    <label>Индекс<input name="postal_code" value="${esc(a.postal_code || "")}"></label>
    <button class="btn primary">Сохранить</button><div id="perr" class="err"></div></form></div>`;
  document.getElementById("pf").onsubmit = async (ev) => {
    ev.preventDefault();
    const d = Object.fromEntries(new FormData(ev.target));
    const body = { full_name: d.full_name, address: { country: d.country, city: d.city, street: d.street, postal_code: d.postal_code || null } };
    if (d.phone) body.phone = d.phone;
    try { await api("PATCH", "/api/users/me", body); toast("Профиль сохранён", "ok"); if (cartCount()) location.hash = "#/cart"; }
    catch (e) { document.getElementById("perr").textContent = e.details?.map?.((x) => `${x.field}: ${x.message}`).join("; ") || e.message; fail(e); }
  };
}

// ── заказы ───────────────────────────────────────────────────────────────────────────────────────────
async function ordersPage() {
  if (needLogin()) return;
  const orders = await api("GET", "/api/orders?limit=50");
  $view.innerHTML = `<h1>Мои заказы</h1>${orders.length ? `<div class="panel"><table>
    <tr><th>Заказ</th><th>Дата</th><th>Товары</th><th class="num">Сумма</th><th>Статус</th></tr>
    ${orders.map((o) => `<tr><td><a href="#/orders/${o.id}">${o.id.slice(0, 8)}</a></td>
      <td>${new Date(o.created_at).toLocaleString("ru-RU")}</td>
      <td>${o.items.map((i) => `${esc(i.name)} × ${i.quantity}`).join(", ")}</td>
      <td class="num">${money(o.total, o.currency)}</td><td>${pill(o.status)}</td></tr>`).join("")}</table></div>`
    : `<div class="empty">Заказов пока нет. <a href="#/">В каталог</a></div>`}`;
}

const pill = (s) => `<span class="pill ${s}">${STATUS[s] || s}</span>`;

function steps(o) {
  const flow = ["pending_payment", "paid", "shipped", "delivered"];
  if (o.status === "cancelled") return `<div class="steps"><div class="done">оформлен</div><div class="bad">отменён</div></div>`;
  const at = flow.indexOf(o.status);
  return `<div class="steps">${["оформлен", "оплачен", "отправлен", "доставлен"].map((l, i) => `<div class="${i <= at ? "done" : ""}">${l}</div>`).join("")}</div>`;
}

async function orderPage(id, alive) {
  if (needLogin()) return;
  const s = await api("GET", `/api/orders/${id}/summary`);      // aggregation в gateway: заказ + платёж
  const o = s.order, pay = s.payment;
  const addr = o.shipping_address || {};
  $view.innerHTML = `<p><a href="#/orders">← мои заказы</a></p>
    <div class="panel"><h1>Заказ ${o.id.slice(0, 8)} ${pill(o.status)}</h1>${steps(o)}
      ${o.cancel_reason ? `<p class="err">Причина отмены: ${REASON[o.cancel_reason] || esc(o.cancel_reason)}</p>` : ""}
      <table><tr><th>Товар</th><th class="num">Цена</th><th class="num">Кол-во</th><th class="num">Сумма</th></tr>
      ${o.items.map((i) => `<tr><td>${esc(i.name)}</td><td class="num">${money(i.unit_price, o.currency)}</td><td class="num">${i.quantity}</td>
        <td class="num">${money(i.unit_price * i.quantity, o.currency)}</td></tr>`).join("")}
      <tr><td colspan="3"><b>Итого</b></td><td class="num"><b>${money(o.total, o.currency)}</b></td></tr></table>
      <p class="muted">Доставка: ${esc([addr.country, addr.city, addr.street, addr.postal_code].filter(Boolean).join(", "))}</p></div>
    <div class="panel" id="paybox"></div>`;
  const box = document.getElementById("paybox");
  const warn = s.warnings?.length ? `<div class="note">${s.warnings.map(esc).join("<br>")}</div>` : "";

  if (o.status === "pending_payment") {
    if (!pay) {
      box.innerHTML = `${warn}<div class="wait"><span class="spin"></span>Платёж создаётся (событие order.created → payment-service)…</div>`;
      await sleep(700); if (alive()) orderPage(id, alive); return;
    }
    box.innerHTML = `<h2>Оплата ${pill(pay.status)}</h2>
      <div class="note">Тестовый платёжный провайдер: номер карты не вводится, выберите тестовую карту.</div>
      <div class="cards-tok">
        <label><input type="radio" name="tok" value="tok_visa" checked> Visa •••• 4242 — <b>успешная оплата</b></label>
        <label><input type="radio" name="tok" value="tok_declined"> Карта, которую банк отклонит — <b>отказ</b></label>
        <label><input type="radio" name="tok" value="tok_insufficient_funds"> Карта без денег — <b>недостаточно средств</b></label>
        <label><input type="radio" name="tok" value="tok_timeout"> Провайдер не отвечает — <b>таймаут (3 с)</b></label></div>
      <button class="btn primary" id="paybtn">Оплатить ${money(o.total, o.currency)}</button>
      <button class="btn danger" id="cancelbtn">Отменить заказ</button><div id="payres"></div>`;
    document.getElementById("paybtn").onclick = async (ev) => {
      ev.target.disabled = true;
      const tok = box.querySelector("input[name=tok]:checked").value;
      const res = document.getElementById("payres");
      res.innerHTML = `<div class="wait"><span class="spin"></span>Связь с платёжным провайдером…</div>`;
      try { await api("POST", `/api/payments/${o.id}/pay`, { card_token: tok }); toast("Оплата прошла", "ok"); }
      catch (e) {
        fail(e);
        if (e.code === "provider_timeout") { res.innerHTML = `<p class="err">Провайдер не ответил — платёж остался «ожидает», можно повторить.</p>`; ev.target.disabled = false; return; }
      }
      await waitStatus(o.id, alive, res);
    };
    document.getElementById("cancelbtn").onclick = async () => {
      try { await api("POST", `/api/orders/${o.id}/cancel`); toast("Заказ отменён, товары возвращаются на склад", "ok"); orderPage(id, alive); }
      catch (e) { fail(e); }
    };
  } else {
    box.innerHTML = `<h2>Оплата ${pay ? pill(pay.status) : ""}</h2>${warn}${pay ? `<p class="muted">
      ${pay.provider_ref ? `Транзакция ${esc(pay.provider_ref)}` : ""} ${pay.failure_reason ? `Причина: ${esc(pay.failure_reason)}` : ""}
      ${pay.paid_at ? ` · ${new Date(pay.paid_at).toLocaleString("ru-RU")}` : ""}</p>` : ""}`;
  }
}

async function waitStatus(id, alive, res) {
  // статус заказа меняет order-service, когда получит событие payment.succeeded / payment.failed
  res.innerHTML = `<div class="wait"><span class="spin"></span>Ждём подтверждения: payment.* → RabbitMQ → order-service…</div>`;
  for (let i = 0; i < 30; i++) {
    await sleep(400); if (!alive()) return;
    const o = await api("GET", `/api/orders/${id}`);
    if (o.status !== "pending_payment") return orderPage(id, alive);
  }
  res.innerHTML = `<p class="err">Статус пока не изменился — обновите страницу позже.</p>`;
}

// ── уведомления ──────────────────────────────────────────────────────────────────────────────────────
async function mailPage() {
  if (needLogin()) return;
  const list = await api("GET", "/api/notifications?limit=50");
  $view.innerHTML = `<h1>Уведомления</h1><p class="muted">Письма отправляет notification-service по событиям из RabbitMQ.
    Полностью их видно в почтовом ящике Mailpit: <a href="http://localhost:8025" target="_blank">localhost:8025</a></p>
    <div class="panel">${list.length ? list.map((n) => `<div class="mail"><span class="pill">${esc(n.type)}</span>
      <span class="muted">${new Date(n.created_at).toLocaleString("ru-RU")}</span>
      <div class="subj">${esc(n.subject)}</div><div class="body">${esc(n.body)}</div></div>`).join("") : `<div class="empty">Пока пусто</div>`}</div>`;
}

// ── админка ──────────────────────────────────────────────────────────────────────────────────────────
async function adminPage() {
  if (needLogin()) return;
  if (session.role !== "admin") { $view.innerHTML = `<div class="empty">Только для администратора (403)</div>`; return; }
  const [page, cats, orders] = await Promise.all([api("GET", "/api/products?limit=100"), api("GET", "/api/categories"),
    api("GET", "/api/orders?all=true&limit=50")]);
  $view.innerHTML = `<h1>Админка</h1>
    <div class="panel"><h2 style="margin-top:0">Заказы всех покупателей</h2>${orders.length ? `<table>
      <tr><th>Заказ</th><th>Покупатель</th><th class="num">Сумма</th><th>Статус</th><th></th></tr>
      ${orders.map((o) => `<tr><td><a href="#/orders/${o.id}">${o.id.slice(0, 8)}</a></td><td>${esc(o.shipping_address?.city || "")} · ${o.user_id.slice(0, 8)}</td>
        <td class="num">${money(o.total, o.currency)}</td><td>${pill(o.status)}</td><td class="num">
        ${o.status === "paid" ? `<button class="btn small" data-ship="${o.id}">Отгрузить</button>` : ""}
        ${o.status === "shipped" ? `<button class="btn small" data-deliver="${o.id}">Доставлен</button>` : ""}</td></tr>`).join("")}</table>`
      : `<div class="empty">Заказов нет</div>`}</div>
    <div class="panel"><h2 style="margin-top:0">Товары</h2><table>
      <tr><th>Артикул</th><th>Название</th><th class="num">Цена</th><th class="num">Остаток</th><th></th></tr>
      ${page.items.map((p) => `<tr><td>${esc(p.sku)}</td><td>${esc(p.name)}</td>
        <td class="num"><input type="number" step="0.01" min="0" value="${p.price}" data-price="${p.id}"></td>
        <td class="num"><input type="number" min="0" value="${p.stock}" data-stock="${p.id}"></td>
        <td class="num"><button class="btn small" data-save="${p.id}">Сохранить</button>
          <button class="btn small danger" data-off="${p.id}">Снять</button></td></tr>`).join("")}</table>
      <h2>Новый товар</h2><form class="form" id="np"><div class="two">
        <label>Артикул<input name="sku" required maxlength="40"></label><label>Название<input name="name" required></label>
        <label>Цена, MDL<input name="price" type="number" step="0.01" min="0" required></label>
        <label>Остаток<input name="stock" type="number" min="0" value="10"></label></div>
        <label>Категория<select name="category_id">${cats.map((c) => `<option value="${c.id}">${esc(c.name)}</option>`).join("")}</select></label>
        <label>Описание<textarea name="description" rows="2"></textarea></label>
        <button class="btn primary">Добавить</button></form></div>`;
  const status = async (id, s) => { try { await api("PATCH", `/api/orders/${id}/status`, { status: s }); toast(`Заказ ${id.slice(0, 8)}: ${STATUS[s]}`, "ok"); adminPage(); } catch (e) { fail(e); } };
  $view.querySelectorAll("[data-ship]").forEach((b) => b.onclick = () => status(b.dataset.ship, "shipped"));
  $view.querySelectorAll("[data-deliver]").forEach((b) => b.onclick = () => status(b.dataset.deliver, "delivered"));
  $view.querySelectorAll("[data-save]").forEach((b) => b.onclick = async () => {
    const id = b.dataset.save;
    try {
      await api("PATCH", `/api/products/${id}`, { price: $view.querySelector(`[data-price="${id}"]`).value,
        stock: Number($view.querySelector(`[data-stock="${id}"]`).value) });
      toast("Товар обновлён", "ok");
    } catch (e) { fail(e); }
  });
  $view.querySelectorAll("[data-off]").forEach((b) => b.onclick = async () => {
    try { await api("DELETE", `/api/products/${b.dataset.off}`); toast("Товар снят с продажи", "ok"); adminPage(); } catch (e) { fail(e); }
  });
  document.getElementById("np").onsubmit = async (ev) => {
    ev.preventDefault();
    const d = Object.fromEntries(new FormData(ev.target));
    try {
      await api("POST", "/api/products", { ...d, stock: Number(d.stock || 0), category_id: Number(d.category_id) });
      toast("Товар добавлен", "ok"); adminPage();
    } catch (e) { fail(e); }
  };
}

// ── состояние сервисов ───────────────────────────────────────────────────────────────────────────────
async function checkStatus() {
  const dot = document.getElementById("status-dot"), txt = document.getElementById("status-text");
  try {
    const r = await fetch(API + "/api/status");
    const s = await r.json();
    const svc = Object.entries(s.services);
    const up = svc.filter(([, v]) => v.status === "ready").length;
    dot.className = "dot " + (up === svc.length ? "ok" : "bad");
    txt.textContent = `сервисы: ${up}/${svc.length} готовы`;
    document.getElementById("status-btn").title = svc.map(([n, v]) => `${n}: ${v.status}`).join("\n");
  } catch { dot.className = "dot bad"; txt.textContent = "API Gateway недоступен"; }
}
document.getElementById("status-btn").onclick = () => { checkStatus(); toast(document.getElementById("status-btn").title || "проверка…"); };

checkStatus(); setInterval(checkStatus, 15000);
route();
