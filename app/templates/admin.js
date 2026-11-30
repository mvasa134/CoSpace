(function () {
  "use strict";
  const API_BASE = String(window.COSPACE_API_BASE != null ? window.COSPACE_API_BASE : /^https?:$/.test(location.protocol) ? "" : "http://127.0.0.1:8000").replace(/\/+$/, "");
  const TOKEN_KEY = "cospace.token";
  const $ = (s) => document.querySelector(s);
  const esc = (s) =>
    String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const getTok = () => { try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; } };
  const home = () => location.replace("/");
  const dt = (s) => (s ? String(s).replace("T", " ").slice(0, 16) : "—");
  const STATUS = { Pending: "Очікує оплати", Confirmed: "Підтверджено", Completed: "Завершено", Cancelled: "Скасовано" };
  const ST_CLS = { Pending: "pending", Confirmed: "confirmed", Completed: "completed", Cancelled: "cancelled" };

  async function api(path, method, body) {
    const h = { Authorization: "Bearer " + getTok() };
    if (body !== undefined) h["Content-Type"] = "application/json";
    const r = await fetch(API_BASE + path, { method: method || "GET", headers: h, body: body !== undefined ? JSON.stringify(body) : undefined });
    if (r.status === 401) { try { localStorage.removeItem(TOKEN_KEY); } catch (e) {} home(); throw new Error("401"); }
    if (r.status === 204) return null;
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      const x = d.detail;
      const e = new Error(typeof x === "string" ? x : Array.isArray(x) ? x.map((i) => i.msg).join("; ") : "Помилка (" + r.status + ")");
      e.status = r.status;
      throw e;
    }
    return d;
  }
  function toast(msg, kind) {
    const el = document.createElement("div");
    el.className = "toast " + (kind || "");
    el.textContent = msg;
    $("#toasts").appendChild(el);
    setTimeout(() => el.remove(), 3800);
  }

  // totp: null | { busy } | { err } | { secret, uri, err? } | { codes }
  const S = { me: null, tab: "users", users: [], cos: [], bk: [], bkCo: "", log: [], ws: null, totp: null };
  const TABS = [["users", "Користувачі"], ["cos", "Коворкінги"], ["bk", "Бронювання"], ["log", "Журнал дій"]];
  const emailOf = (id) => { const u = S.users.find((x) => x.id === id); return u ? u.email : "#" + id; };

  /* ---------- data ---------- */
  async function load() {
    if (S.tab === "users" || S.tab === "cos" || S.tab === "log") S.users = await api("/users?page_size=200");
    if (S.tab === "cos" || S.tab === "bk") S.cos = await api("/coworkings?page_size=200");
    if (S.tab === "bk") {
      if (!S.bkCo && S.cos.length) S.bkCo = String(S.cos[0].id);
      S.bk = S.bkCo ? await api("/coworkings/" + S.bkCo + "/bookings") : [];
    }
    if (S.tab === "log") S.log = await api("/audit?page_size=200");
    if (S.ws) S.ws.list = await api("/coworkings/" + S.ws.co.id + "/workspaces");
  }
  async function run(fn, okMsg) {
    try {
      await fn();
      await load();
      if (okMsg) toast(okMsg, "ok");
    } catch (e) {
      if (e.message !== "401") toast(e.message, "bad");
    }
    render();
  }

  /* ---------- 2FA (TOTP) ---------- */
  async function openTotp() {
    if (S.me.is_totp_enabled === true && !confirm("2FA вже увімкнено. Згенерувати новий ключ?")) return;
    S.totp = { busy: true };
    render();
    try {
      const r = await api("/auth/totp/setup", "POST");
      S.totp = { secret: r.secret, uri: r.otpauth_uri };
    } catch (e) {
      if (e.message === "401") return;
      S.totp = { err: e.message };
    }
    render();
  }
  function vTotp() {
    const t = S.totp;
    const err = t.err ? `<div class="err" role="alert">${esc(t.err)}</div>` : "";
    let body;
    if (t.codes) {
      body = `<div class="form"><p class="hint">2FA увімкнено. Збережіть резервні коди у надійному місці — вони показуються лише один раз.</p>
        <div class="card" style="padding:.75rem;font-family:monospace;display:grid;grid-template-columns:1fr 1fr;gap:.35rem .75rem">${t.codes.map((c) => `<div>${esc(c)}</div>`).join("")}</div>
        <button class="btn primary" type="button" data-act="totp-done">Готово</button></div>`;
    } else if (t.busy) {
      body = `<div class="form"><p class="hint">Генеруємо ключ 2FA…</p></div>`;
    } else if (!t.secret) {
      body = `<div class="form">${err}<button class="btn" type="button" data-act="m-close">Закрити</button></div>`;
    } else {
      body = `<form class="form" data-form="totp-enable" novalidate>
        <p class="hint">Додайте ключ у додаток-автентифікатор (Google Authenticator тощо): «Ввести ключ вручну». Потім введіть перший 6-значний код.</p>
        <div class="field"><label>Секретний ключ</label><input type="text" readonly value="${esc(t.secret)}" onclick="this.select()"></div>
        <div class="field"><label>otpauth URI</label><input type="text" readonly value="${esc(t.uri)}" onclick="this.select()"></div>
        <div class="field"><label for="t-code">6-значний код із додатка</label><input id="t-code" name="code" type="text" inputmode="numeric" maxlength="8" autocomplete="one-time-code" placeholder="123456"></div>
        ${err}
        <button class="btn primary" type="submit">Підтвердити та увімкнути 2FA</button></form>`;
    }
    $("#modal-root").innerHTML = `<div class="scrim" data-act="m-scrim"><div class="modal" role="dialog" aria-modal="true" aria-label="Налаштування 2FA"><div class="modal-h"><h2>Налаштування 2FA (TOTP)</h2><button class="x" data-act="m-close" aria-label="Закрити">✕</button></div>${body}</div></div>`;
    const inp = $("#t-code");
    if (inp) inp.focus();
  }

  /* ---------- views ---------- */
  function vUsers() {
    return `<div class="tw"><table><thead><tr><th>ПІБ</th><th>Телефон</th><th>Email</th><th>Роль</th><th>Статус</th><th>Створено</th><th></th></tr></thead><tbody>${S.users.map((u) => {
      const self = u.id === S.me.id, adm = u.role === "PlatformAdmin";
      const role = adm || self ? `<span class="pill role">${u.role === "PlatformAdmin" ? "Адміністратор" : u.role}</span>`
        : `<select data-role="${u.id}" style="width:auto"><option value="Client" ${u.role === "Client" ? "selected" : ""}>Клієнт</option><option value="SpaceManager" ${u.role === "SpaceManager" ? "selected" : ""}>Менеджер</option></select>`;
      return `<tr><td>${esc(u.full_name || "—")}</td><td class="mono" style="white-space:nowrap">${esc(u.phone || "—")}</td>
      <td>${esc(u.email)}<span class="sub">${u.is_email_verified ? "пошту підтверджено" : "пошту не підтверджено"}</span></td><td>${role}</td>
      <td><span class="pill ${u.is_blocked ? "cancelled" : "confirmed"}">${u.is_blocked ? "Заблоковано" : "Активний"}</span></td><td class="mono">${dt(u.created_at)}</td>
      <td class="acts">${self ? "" : `<button class="btn sm" data-act="block" data-id="${u.id}" data-v="${u.is_blocked ? 0 : 1}">${u.is_blocked ? "Розблокувати" : "Заблокувати"}</button><button class="btn sm danger" data-act="del-user" data-id="${u.id}">Видалити</button>`}</td></tr>`;
    }).join("")}</tbody></table></div>`;
  }
  function vCos() {
    const mgrs = S.users.filter((u) => u.role !== "Client");
    const mname = (m) => (m.full_name ? m.full_name + " · " : "") + m.email;
    return `<form class="card form" data-form="add-co" style="margin-bottom:.875rem"><h3>Новий коворкінг</h3>
      <div class="two"><div class="field"><label for="c-name">Назва</label><input id="c-name" name="name"></div><div class="field"><label for="c-addr">Адреса (вулиця, місто)</label><input id="c-addr" name="address"></div></div>
      <div class="two"><div class="field"><label for="c-am">Зручності (wifi, кава…)</label><input id="c-am" name="amenities"></div>
      <div class="field"><label for="c-mg">Менеджер</label><select id="c-mg" name="manager_id"><option value="">—</option>${mgrs.map((m) => `<option value="${m.id}">${esc(mname(m))}</option>`).join("")}</select></div></div>
      <button class="btn primary" type="submit" style="width:fit-content">Створити</button></form>
      <div class="tw"><table><thead><tr><th>Коворкінг</th><th>Менеджер</th><th>Місць</th><th></th></tr></thead><tbody>${S.cos.map((c) =>
      `<tr><td>${esc(c.name)}<span class="sub">${esc(c.address)}</span></td>
      <td><select data-mgr="${c.id}" style="width:auto"><option value="">—</option>${mgrs.map((m) => `<option value="${m.id}" ${m.id === c.manager_id ? "selected" : ""}>${esc(mname(m))}</option>`).join("")}</select></td>
      <td class="mono">${c.workspace_count == null ? "—" : c.workspace_count}</td>
      <td class="acts"><button class="btn sm" data-act="ws" data-id="${c.id}">Місця</button><button class="btn sm danger" data-act="del-co" data-id="${c.id}">Видалити</button></td></tr>`).join("")}</tbody></table></div>`;
  }
  function vBk() {
    const rows = S.bk.slice().sort((a, b) => String(b.start_time).localeCompare(String(a.start_time)));
    return `<div class="field" style="max-width:22rem;margin-bottom:.75rem"><label for="b-co">Коворкінг</label><select id="b-co" data-bkco>${S.cos.map((c) => `<option value="${c.id}" ${String(c.id) === S.bkCo ? "selected" : ""}>${esc(c.name)}</option>`).join("")}</select></div>
      ${rows.length ? `<div class="tw"><table><thead><tr><th>№</th><th>Клієнт</th><th>Місце</th><th>Час</th><th>Статус</th><th></th></tr></thead><tbody>${rows.map((b) => {
      const open = b.status === "Pending" || b.status === "Confirmed";
      return `<tr><td class="mono">CS-${b.id}</td><td>${esc(b.email || emailOf(b.user_id))}</td><td>${esc(b.workspace_type || "")}<span class="sub">#${b.workspace_id}</span></td>
      <td class="mono">${dt(b.start_time)}<span class="sub">до ${dt(b.end_time).slice(11)}</span></td><td><span class="pill ${ST_CLS[b.status]}">${STATUS[b.status]}</span></td>
      <td class="acts">${b.status === "Pending" ? `<button class="btn sm" data-act="bk-confirm" data-id="${b.id}">Підтвердити</button>` : ""}${b.status === "Confirmed" ? `<button class="btn sm" data-act="bk-complete" data-id="${b.id}">Завершити</button>` : ""}${open ? `<button class="btn sm danger" data-act="bk-cancel" data-id="${b.id}" data-st="${b.status}">Скасувати</button>` : ""}</td></tr>`;
    }).join("")}</tbody></table></div>` : `<div class="empty card"><b>Бронювань немає</b></div>`}`;
  }
  function vLog() {
    return S.log.length ? `<div class="tw"><table><thead><tr><th>Час</th><th>Хто</th><th>Дія</th></tr></thead><tbody>${S.log.map((l) =>
      `<tr><td class="mono" style="white-space:nowrap">${dt(l.created_at)}</td><td>${esc(emailOf(l.user_id))}</td><td>${esc(l.action)}</td></tr>`).join("")}</tbody></table></div>` : `<div class="empty card"><b>Журнал порожній</b></div>`;
  }
  function vWs() {
    const { co, list } = S.ws;
    $("#modal-root").innerHTML = `<div class="scrim" data-act="m-scrim"><div class="modal wide" role="dialog" aria-modal="true"><div class="modal-h"><h2>Місця · ${esc(co.name)}</h2><button class="x" data-act="m-close" aria-label="Закрити">✕</button></div>
      <form class="form" data-form="add-ws"><div class="two"><div class="field"><label for="w-type">Тип (desk, meeting room…)</label><input id="w-type" name="type"></div><div class="field"><label for="w-price">Ціна за годину, ₴</label><input id="w-price" name="price" type="number" min="0" step="1"></div></div><button class="btn primary" type="submit" style="width:fit-content">Додати місце</button></form>
      <div class="tw" style="margin-top:.75rem"><table><thead><tr><th>№</th><th>Тип</th><th>₴/год</th><th>Запис</th><th></th></tr></thead><tbody>${list.map((w) =>
      `<tr><td class="mono">${w.id}</td><td>${esc(w.type)}</td><td class="mono">${Number(w.price_per_hour)}</td><td><span class="pill ${w.is_open_for_booking ? "confirmed" : "cancelled"}">${w.is_open_for_booking ? "Відкрито" : "Закрито"}</span></td>
      <td class="acts"><button class="btn sm" data-act="ws-open" data-id="${w.id}" data-v="${w.is_open_for_booking ? 0 : 1}">${w.is_open_for_booking ? "Закрити" : "Відкрити"}</button><button class="btn sm danger" data-act="ws-del" data-id="${w.id}">Видалити</button></td></tr>`).join("")}</tbody></table></div></div></div>`;
  }
  function render() {
    const who = S.me.full_name ? S.me.full_name + " · " + S.me.email : S.me.email;
    $("#top").innerHTML = `<span class="brand"><span><b>CoSpace</b><small>Панель адміністратора</small></span></span><span style="flex:1"></span>
      <span class="stat hide-m">${esc(who)}</span><button class="btn" data-act="totp">2FA</button><button class="btn" data-act="to-map">До карти</button><button class="btn" data-act="logout">Вийти</button>`;
    const body = { users: vUsers, cos: vCos, bk: vBk, log: vLog }[S.tab]();
    $("#main").innerHTML = `<div class="main-scroll"><div class="page-head"><h1>Панель адміністратора</h1></div>
      <div class="tabs">${TABS.map(([k, l]) => `<button class="tab ${S.tab === k ? "on" : ""}" data-act="tab" data-t="${k}">${l}</button>`).join("")}</div>${body}</div>`;
    if (S.totp) vTotp();
    else if (S.ws) vWs();
    else $("#modal-root").innerHTML = "";
  }

  /* ---------- events ---------- */
  const A = {
    tab: (t) => { S.tab = t.dataset.t; run(async () => {}); },
    "to-map": () => (location.href = "index.html"),
    logout: () => { try { localStorage.removeItem(TOKEN_KEY); } catch (e) {} home(); },
    totp: () => openTotp(),
    "totp-done": () => { S.totp = null; render(); },
    block: (t) => run(() => api("/users/" + t.dataset.id + "/blocked", "PUT", { is_blocked: t.dataset.v === "1" }), "Статус оновлено."),
    "del-user": (t) => confirm("Видалити користувача?") && run(() => api("/users/" + t.dataset.id, "DELETE"), "Користувача видалено."),
    "del-co": (t) => confirm("Видалити коворкінг?") && run(() => api("/coworkings/" + t.dataset.id, "DELETE"), "Коворкінг видалено."),
    ws: (t) => { S.ws = { co: S.cos.find((c) => String(c.id) === t.dataset.id), list: [] }; run(async () => {}); },
    "m-close": () => {
      if (S.totp) { S.totp = null; render(); }
      else { S.ws = null; run(async () => {}); }
    },
    "m-scrim": (t, e) => { if (e.target === t) A["m-close"](); },
    "ws-open": (t) => run(() => api("/workspaces/" + t.dataset.id + "/open", "PUT", { is_open_for_booking: t.dataset.v === "1" })),
    "ws-del": (t) => confirm("Видалити місце?") && run(() => api("/workspaces/" + t.dataset.id, "DELETE"), "Місце видалено."),
    "bk-confirm": (t) => run(() => api("/bookings/" + t.dataset.id + "/confirm", "POST"), "Підтверджено."),
    "bk-complete": (t) => run(() => api("/bookings/" + t.dataset.id + "/complete", "POST"), "Завершено."),
    "bk-cancel": (t) => confirm("Скасувати бронювання?") && run(async () => {
      if (t.dataset.st === "Confirmed") { try { await api("/bookings/" + t.dataset.id + "/payment/refund", "POST"); } catch (e) {} }
      await api("/bookings/" + t.dataset.id + "/cancel", "POST");
    }, "Скасовано."),
  };
  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-act]");
    if (t && A[t.dataset.act]) A[t.dataset.act](t, e);
  });
  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t.dataset.role) run(() => api("/users/" + t.dataset.role + "/role", "PUT", { role: t.value }), "Роль оновлено.");
    else if (t.dataset.mgr) {
      if (!t.value) { toast("Щоб зняти менеджера, оберіть іншого.", "bad"); return render(); }
      run(() => api("/coworkings/" + t.dataset.mgr + "/manager", "PUT", { manager_id: Number(t.value) }), "Менеджера призначено.");
    } else if (t.dataset.bkco !== undefined) { S.bkCo = t.value; run(async () => {}); }
  });
  document.addEventListener("submit", (e) => {
    e.preventDefault();
    const f = new FormData(e.target), k = e.target.dataset.form;
    if (k === "add-co") {
      const name = f.get("name").trim(), address = f.get("address").trim();
      if (!name || !address) return toast("Вкажіть назву й адресу.", "bad");
      const body = { name, address, amenities: f.get("amenities").trim() || null };
      if (f.get("manager_id")) body.manager_id = Number(f.get("manager_id"));
      run(() => api("/coworkings", "POST", body), "Коворкінг створено.");
    } else if (k === "add-ws") {
      const type = f.get("type").trim(), price = Number(f.get("price"));
      if (!type || isNaN(price) || price < 0) return toast("Вкажіть тип і ціну.", "bad");
      run(() => api("/coworkings/" + S.ws.co.id + "/workspaces", "POST", { type, price_per_hour: price, is_open_for_booking: true }), "Місце додано.");
    } else if (k === "totp-enable") {
      const code = f.get("code").trim().replace(/\s/g, "");
      if (!/^\d{6,8}$/.test(code)) { S.totp.err = "Введіть 6-значний код із додатка."; return render(); }
      api("/auth/totp/enable", "POST", { code })
        .then((r) => {
          S.totp = { codes: r.recovery_codes || [] };
          S.me.is_totp_enabled = true;
          render();
        })
        .catch((err) => {
          if (err.message === "401") return;
          if (S.totp) S.totp.err = err.message;
          render();
        });
    }
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && (S.ws || S.totp)) A["m-close"]();
  });

  /* ---------- init ---------- */
  (async function () {
    if (!getTok()) return home();
    try {
      S.me = await api("/users/me");
    } catch (e) {
      if (e.message !== "401") home();
      return;
    }
    if (S.me.role !== "PlatformAdmin") return home();
    await run(async () => {});
    if (S.me.is_totp_enabled === false) openTotp();
  })();
})();