(function () {
  "use strict";
  const API_BASE = String(
    window.COSPACE_API_BASE != null
      ? window.COSPACE_API_BASE
      : /^https?:$/.test(location.protocol)
        ? ""
        : "http://127.0.0.1:8000",
  ).replace(/\/+$/, "");
  const TOKEN_KEY = "cospace.token";
  const $ = (s) => document.querySelector(s);
  const esc = (s) =>
    String(s == null ? "" : s).replace(
      /[&<>"']/g,
      (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
    );
  const getTok = () => {
    try {
      return localStorage.getItem(TOKEN_KEY) || "";
    } catch (e) {
      return "";
    }
  };
  const home = () => location.replace("/");
  const dt = (s) => (s ? String(s).replace("T", " ").slice(0, 16) : "—");
  const money = (n) => Number(n || 0).toLocaleString("uk-UA", { maximumFractionDigits: 2 }) + " ₴";
  const STATUS = {
    Pending: "Очікує оплати",
    Confirmed: "Підтверджено",
    Completed: "Завершено",
    Cancelled: "Скасовано",
  };
  const ST_CLS = {
    Pending: "pending",
    Confirmed: "confirmed",
    Completed: "completed",
    Cancelled: "cancelled",
  };
  const isRoomType = (t) => /meet|room|перегов|conf|кабинет|кабінет/i.test(String(t || ""));
  const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
  const snap = (v) => Math.round(v / 2) * 2;

  function bkHours(b) {
    const ms = new Date(b.end_time) - new Date(b.start_time);
    return Math.max(1, Math.round(ms / 3600000) || 1);
  }
  function bkTotal(b) {
    const w = S.ws.find((x) => Number(x.id) === Number(b.workspace_id));
    const pph = Number(b.price_per_hour || (w && w.price_per_hour) || 0);
    return Math.round(pph * bkHours(b) * 100) / 100;
  }
  function recommendedRefundPct(b) {
    if (b.status !== "Confirmed") return 0;
    const h = (new Date(b.start_time).getTime() - Date.now()) / 3600000;
    return h >= 24 ? 100 : h >= 12 ? 50 : 0;
  }

  async function api(path, method, body) {
    const h = { Authorization: "Bearer " + getTok() };
    if (body !== undefined) h["Content-Type"] = "application/json";
    const r = await fetch(API_BASE + path, {
      method: method || "GET",
      headers: h,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    if (r.status === 401) {
      try {
        localStorage.removeItem(TOKEN_KEY);
      } catch (e) {}
      home();
      throw new Error("401");
    }
    if (r.status === 403 && r.headers.get("X-Auth-Step") === "totp_setup_required") {
      if (S.me) S.me.is_totp_enabled = false;
      openTotp(true);
      render();
      throw new Error("2FA");
    }
    if (r.status === 204) return null;
    const d = await r.json().catch(() => ({}));
    if (!r.ok) {
      const x = d.detail;
      const e = new Error(
        typeof x === "string" ? x : Array.isArray(x) ? x.map((i) => i.msg).join("; ") : "Помилка (" + r.status + ")",
      );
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

  const S = {
    me: null,
    tab: "bk",
    bkFilter: "all", // all | req
    co: null,
    cos: [],
    bk: [],
    ws: [],
    settings: null,
    layout: [],
    shapes: [],
    hall: "Основний зал",
    tool: "seat",
    selSeat: null,
    selShape: null,
    dirty: false,
    totp: null,
    modal: null, // null | { kind: 'cancel', bk, total, pct, amount, checked, err, busy } | { kind: 'manual', err, busy }
  };

  const TABS = [
    ["bk", "Бронювання"],
    ["ws", "Місця"],
    ["plan", "План залу"],
    ["co", "Коворкінг"],
  ];

  function pickManagedCo(list) {
    if (!Array.isArray(list) || !list.length) return null;
    if (S.co) {
      const kept = list.find((c) => String(c.id) === String(S.co.id));
      if (kept) return kept;
    }
    return list[0];
  }

  function hallNames() {
    const set = new Set();
    S.layout.forEach((l) => l.hall && set.add(l.hall));
    S.shapes.forEach((s) => s.hall && set.add(s.hall));
    if (S.hall) set.add(S.hall);
    if (!set.size) set.add("Основний зал");
    return [...set];
  }

  /* ---------- data ---------- */
  async function load() {
    const allCos = await api("/coworkings?page_size=200");
    S.cos =
      S.me && S.me.role === "PlatformAdmin"
        ? allCos
        : allCos.filter((c) => String(c.manager_id) === String(S.me && S.me.id));
    S.co = pickManagedCo(S.cos);
    if (!S.co) {
      S.bk = [];
      S.ws = [];
      S.settings = null;
      S.layout = [];
      S.shapes = [];
      return;
    }
    if (S.tab === "bk") {
      const [bks, wss] = await Promise.all([
        api("/coworkings/" + S.co.id + "/bookings"),
        api("/coworkings/" + S.co.id + "/workspaces").catch(() => []),
      ]);
      S.bk = bks;
      S.ws = wss;
    }
    if (S.tab === "ws" || S.tab === "plan") {
      S.ws = await api("/coworkings/" + S.co.id + "/workspaces");
    }
    if (S.tab === "plan") {
      const [lay, shp] = await Promise.all([
        api("/coworkings/" + S.co.id + "/layout").catch(() => []),
        api("/coworkings/" + S.co.id + "/shapes").catch(() => []),
      ]);
      const wsIds = new Set(S.ws.map((w) => Number(w.id)));
      S.layout = (lay || [])
        .filter((l) => wsIds.has(Number(l.workspace_id)))
        .map((l) => ({
          workspace_id: Number(l.workspace_id),
          x: Number(l.x),
          y: Number(l.y),
          code: l.code || "",
          features: l.features || "s",
          capacity: Number(l.capacity) || 1,
          hall: l.hall || "Основний зал",
        }));
      S.shapes = (shp || []).map((s) => ({
        kind: s.kind,
        hall: s.hall || "Основний зал",
        x1: Number(s.x1),
        y1: Number(s.y1),
        x2: Number(s.x2),
        y2: Number(s.y2),
        label: s.label || "",
      }));
      const halls = hallNames();
      if (!halls.includes(S.hall)) S.hall = halls[0];
      S.selSeat = null;
      S.selShape = null;
      S.dirty = false;
    }
    if (S.tab === "co") {
      S.settings = await api("/coworkings/" + S.co.id + "/settings").catch(() => ({
        open_hour: 10,
        close_hour: 22,
        max_desk_hours: 3,
        max_room_hours: 12,
      }));
    }
  }

  async function run(fn, okMsg) {
    try {
      await fn();
      await load();
      if (okMsg) toast(okMsg, "ok");
    } catch (e) {
      if (e.message !== "401" && e.message !== "2FA") toast(e.message, "bad");
    }
    render();
  }

  /* ---------- 2FA (TOTP) ---------- */
  async function openTotp(forced) {
    if (S.me && S.me.is_totp_enabled === true && !forced) return toast("2FA вже увімкнено.", "ok");
    const f = !!forced || (S.me && S.me.is_totp_enabled === false);
    S.totp = { busy: true, forced: f };
    render();
    try {
      const r = await api("/auth/totp/setup", "POST");
      S.totp = { secret: r.secret, uri: r.otpauth_uri, forced: f };
    } catch (e) {
      if (e.message === "401" || e.message === "2FA") return;
      S.totp = { err: e.message, forced: f };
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
      body = `<div class="form">${err}${t.forced ? `<button class="btn" type="button" data-act="totp-retry">Спробувати ще раз</button>` : `<button class="btn" type="button" data-act="m-close">Закрити</button>`}</div>`;
    } else {
      const qrUrl = t.uri
        ? "https://api.qrserver.com/v1/create-qr-code/?size=180x180&data=" + encodeURIComponent(t.uri)
        : "";
      body = `<form class="form" data-form="totp-enable" novalidate>
        <p class="hint">Скануйте QR-код у додатку-автентифікаторі (Google Authenticator тощо) або введіть ключ вручну. Потім введіть перший 6-значний код.</p>
        ${qrUrl ? `<div style="text-align:center;margin:.25rem 0"><img src="${esc(qrUrl)}" alt="QR-код 2FA" width="180" height="180" style="border-radius:8px;background:#fff;padding:6px"></div>` : ""}
        <div class="field"><label>Секретний ключ</label><input type="text" readonly value="${esc(t.secret)}" onclick="this.select()"></div>
        <div class="field"><label>otpauth URI</label><input type="text" readonly value="${esc(t.uri)}" onclick="this.select()"></div>
        <div class="field"><label for="t-code">6-значний код із додатка</label><input id="t-code" name="code" type="text" inputmode="numeric" maxlength="8" autocomplete="one-time-code" placeholder="123456"></div>
        ${err}
        <button class="btn primary" type="submit">Підтвердити та увімкнути 2FA</button></form>`;
    }
    $("#modal-root").innerHTML = `<div class="scrim" data-act="m-scrim"><div class="modal" role="dialog" aria-modal="true" aria-label="Налаштування 2FA"><div class="modal-h"><h2>Налаштування 2FA (TOTP)</h2>${t.forced ? "" : `<button class="x" data-act="m-close" aria-label="Закрити">✕</button>`}</div>${t.forced ? `<p class="hint" style="margin:0 0 .5rem">Для ролі менеджера 2FA обов’язкова. Без неї панель недоступна.</p>` : ""}${body}</div></div>`;
    const inp = $("#t-code");
    if (inp) inp.focus();
  }

  /* ---------- modals: cancel & refund / manual booking ---------- */
  function openCancelModal(bookingId) {
    const b = S.bk.find((x) => String(x.id) === String(bookingId));
    if (!b) return;
    const total = bkTotal(b);
    const pct = recommendedRefundPct(b);
    const amount = Math.round((total * pct) / 100);
    S.modal = {
      kind: "cancel",
      bk: b,
      total,
      pct,
      amount,
      checked: false,
      err: "",
      busy: false,
    };
    renderModal();
  }

  function openManualModal() {
    const now = new Date();
    const pad = (n) => String(n).padStart(2, "0");
    const today = now.getFullYear() + "-" + pad(now.getMonth() + 1) + "-" + pad(now.getDate());
    S.modal = {
      kind: "manual",
      date: today,
      start: Math.max(10, Math.min(20, now.getHours() + 1)),
      dur: 2,
      err: "",
      busy: false,
    };
    renderModal();
  }

  function renderModal() {
    if (S.totp) return vTotp();
    const m = S.modal;
    if (!m) {
      $("#modal-root").innerHTML = "";
      return;
    }

    if (m.kind === "cancel") {
      const b = m.bk;
      const paid = b.status === "Confirmed";
      const clientName = b.full_name || (b.email ? b.email.split("@")[0] : "Гість");
      const phone = b.phone || "—";
      $("#modal-root").innerHTML = `<div class="scrim" data-act="m-scrim"><div class="modal" role="dialog" aria-modal="true" aria-label="Скасування бронювання">
        <div class="modal-h"><h2>Скасування CS-${b.id}</h2><button class="x" data-act="m-close" aria-label="Закрити">✕</button></div>
        <div class="form">
          <div class="note">
            <b>${esc(clientName)}</b> · <a href="tel:${esc(phone)}" style="color:inherit;text-decoration:underline">${esc(phone)}</a>${b.email ? ` · ${esc(b.email)}` : ""}
            <br><span class="hint">${esc(b.workspace_type || "Місце")} #${b.workspace_id} · ${dt(b.start_time)}–${dt(b.end_time).slice(11)}</span>
            ${b.cancel_reason ? `<br><span style="color:var(--warn)">Причина клієнта: ${esc(b.cancel_reason)}</span>` : ""}
          </div>
          ${
            paid
              ? `<div class="card" style="padding:.75rem;display:grid;gap:.6rem">
                  <div style="display:flex;justify-content:space-between;font-size:.9rem">
                    <span>Сплачено клієнтом:</span><b>${money(m.total)}</b>
                  </div>
                  <div style="display:flex;gap:.35rem;flex-wrap:wrap">
                    <button type="button" class="chip ${m.pct === 100 ? "on" : ""}" data-act="ref-preset" data-p="100">100% (${money(m.total)})</button>
                    <button type="button" class="chip ${m.pct === 50 ? "on" : ""}" data-act="ref-preset" data-p="50">50% (${money(Math.round(m.total * 0.5))})</button>
                    <button type="button" class="chip ${m.pct === 0 ? "on" : ""}" data-act="ref-preset" data-p="0">0% (0 ₴)</button>
                  </div>
                  <div class="two">
                    <div class="field"><label for="ref-amt">Сума повернення, ₴</label><input id="ref-amt" type="number" min="0" max="${m.total}" step="1" value="${m.amount}"></div>
                    <div class="field"><label for="ref-pct">Відсоток повернення, %</label><input id="ref-pct" type="number" min="0" max="100" step="1" value="${m.pct}"></div>
                  </div>
                  <p class="hint" style="margin:0">Рекомендовано за правилами: <b>${recommendedRefundPct(b)}%</b> (100% за ≥24 год, 50% за 12–24 год, 0% пізніше).</p>
                </div>`
              : `<p class="hint">Бронювання ще не оплачене, повернення коштів не потрібне.</p>`
          }
          ${
            b.user_id || b.cancel_requested
              ? `<label class="checks" for="c-called"><input type="checkbox" id="c-called" ${m.checked ? "checked" : ""}><span>Я зателефонував клієнтові (${esc(phone)}) та узгодив скасування</span></label>`
              : ""
          }
          ${m.err ? `<div class="err" role="alert">${esc(m.err)}</div>` : ""}
          <div style="display:flex;gap:.5rem;justify-content:flex-end">
            <button type="button" class="btn" data-act="m-close">Назад</button>
            <button type="button" class="btn danger" data-act="do-cancel-refund" ${m.busy ? "disabled" : ""}>${m.busy ? "Виконується…" : paid ? "Повернути " + money(m.amount) + " і скасувати" : "Скасувати бронювання"}</button>
          </div>
        </div>
      </div></div>`;
      return;
    }

    if (m.kind === "manual") {
      const wsOpts = S.ws
        .map(
          (w) =>
            `<option value="${w.id}">#${w.id} · ${esc(w.type)} (${Number(w.price_per_hour)} ₴/год)${w.is_open_for_booking ? "" : " — закрито"}</option>`,
        )
        .join("");
      let hourOpts = "";
      for (let h = 8; h <= 22; h++) {
        hourOpts += `<option value="${h}" ${h === m.start ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`;
      }
      let durOpts = "";
      for (let d = 1; d <= 12; d++) {
        durOpts += `<option value="${d}" ${d === m.dur ? "selected" : ""}>${d} год</option>`;
      }
      $("#modal-root").innerHTML = `<div class="scrim" data-act="m-scrim"><div class="modal" role="dialog" aria-modal="true" aria-label="Фіксація бронювання">
        <div class="modal-h"><h2>Зафіксувати бронювання</h2><button class="x" data-act="m-close" aria-label="Закрити">✕</button></div>
        <form class="form" data-form="manual-bk" novalidate>
          <p class="hint">Ручний запис клієнта (по телефону або на рецепції). Бронь одразу підтверджується.</p>
          <div class="two">
            <div class="field"><label for="mb-name">ПІБ клієнта *</label><input id="mb-name" name="guest_name" type="text" placeholder="Іваненко Іван"></div>
            <div class="field"><label for="mb-phone">Номер телефону *</label><input id="mb-phone" name="guest_phone" type="tel" placeholder="+380 67 000 00 00"></div>
          </div>
          <div class="field"><label for="mb-email">Email (необов’язково)</label><input id="mb-email" name="guest_email" type="email" placeholder="client@example.com"></div>
          <div class="field"><label for="mb-ws">Робоче місце</label><select id="mb-ws" name="workspace_id">${wsOpts}</select></div>
          <div class="field"><label for="mb-date">Дата</label><input id="mb-date" name="date" type="date" value="${esc(m.date)}"></div>
          <div class="two">
            <div class="field"><label for="mb-start">Початок</label><select id="mb-start" name="start">${hourOpts}</select></div>
            <div class="field"><label for="mb-dur">Тривалість</label><select id="mb-dur" name="dur">${durOpts}</select></div>
          </div>
          ${m.err ? `<div class="err" role="alert">${esc(m.err)}</div>` : ""}
          <div style="display:flex;gap:.5rem;justify-content:flex-end">
            <button type="button" class="btn" data-act="m-close">Скасувати</button>
            <button type="submit" class="btn primary" ${m.busy ? "disabled" : ""}>${m.busy ? "Збереження…" : "Зафіксувати"}</button>
          </div>
        </form>
      </div></div>`;
    }
  }

  /* ---------- views ---------- */
  function vBk() {
    if (!S.co) return `<div class="empty card"><b>Коворкінг не призначено</b><span>Зверніться до адміністратора платформи.</span></div>`;
    const sorted = S.bk.slice().sort((a, b) => String(b.start_time).localeCompare(String(a.start_time)));
    const reqs = sorted.filter((b) => b.cancel_requested && (b.status === "Pending" || b.status === "Confirmed"));
    const rows = S.bkFilter === "req" ? reqs : sorted;

    const toolbar = `<div style="display:flex;gap:.5rem;flex-wrap:wrap;align-items:center;margin-bottom:.75rem">
      <button type="button" class="chip ${S.bkFilter === "all" ? "on" : ""}" data-act="bk-filter" data-f="all">Усі бронювання (${sorted.length})</button>
      <button type="button" class="chip ${S.bkFilter === "req" ? "on" : ""}" data-act="bk-filter" data-f="req">Запити на скасування${reqs.length ? ` (${reqs.length})` : ""}</button>
      <span style="flex:1"></span>
      <button type="button" class="btn primary sm" data-act="open-manual">+ Зафіксувати бронювання</button>
    </div>`;

    if (!rows.length) {
      return toolbar + `<div class="empty card"><b>${S.bkFilter === "req" ? "Запитів на скасування немає" : "Бронювань немає"}</b></div>`;
    }

    return (
      toolbar +
      `<div class="tw"><table><thead><tr><th>№</th><th>Клієнт</th><th>Місце</th><th>Час</th><th>Сума</th><th>Статус</th><th></th></tr></thead><tbody>${rows
        .map((b) => {
          const open = b.status === "Pending" || b.status === "Confirmed";
          const total = bkTotal(b);
          const cname = b.full_name || (b.email ? b.email.split("@")[0] : b.user_id ? "Клієнт #" + b.user_id : "Гість");
          const phone = b.phone || "—";
          return `<tr>
            <td class="mono">CS-${b.id}</td>
            <td>
              <b>${esc(cname)}</b>
              <span class="sub"><a href="tel:${esc(phone)}" style="color:inherit">${esc(phone)}</a>${b.email ? " · " + esc(b.email) : ""}</span>
            </td>
            <td>${esc(b.workspace_type || "")}<span class="sub">#${b.workspace_id}</span></td>
            <td class="mono">${dt(b.start_time)}<span class="sub">до ${dt(b.end_time).slice(11)} (${bkHours(b)} год)</span></td>
            <td class="mono">
              ${money(total)}
              ${b.status === "Cancelled" && b.refund_amount != null ? `<span class="sub" style="color:var(--warn)">Повернено: ${money(b.refund_amount)}${b.refund_percent != null ? ` (${b.refund_percent}%)` : ""}</span>` : ""}
            </td>
            <td>
              <span class="pill ${ST_CLS[b.status]}">${STATUS[b.status]}</span>
              ${b.cancel_requested && open ? `<br><span class="pill req" style="margin-top:.25rem">Запит на скасування</span>` : ""}
              ${b.cancel_reason && open ? `<span class="sub">${esc(b.cancel_reason)}</span>` : ""}
            </td>
            <td class="acts">
              ${b.status === "Pending" ? `<button class="btn sm" data-act="bk-confirm" data-id="${b.id}">Підтвердити</button>` : ""}
              ${b.status === "Confirmed" ? `<button class="btn sm" data-act="bk-complete" data-id="${b.id}">Завершити</button>` : ""}
              ${b.cancel_requested && open ? `<button class="btn sm" data-act="bk-dismiss-cancel" data-id="${b.id}" title="Клієнт передумав скасовувати">Відхилити запит</button>` : ""}
              ${open ? `<button class="btn sm danger" data-act="bk-cancel" data-id="${b.id}">Скасувати</button>` : ""}
            </td>
          </tr>`;
        })
        .join("")}</tbody></table></div>`
    );
  }

  function vWs() {
    if (!S.co) return `<div class="empty card"><b>Коворкінг не призначено</b></div>`;
    return `<form class="card form" data-form="add-ws" style="margin-bottom:.875rem"><h3>Нове місце · ${esc(S.co.name)}</h3>
      <div class="two"><div class="field"><label for="w-type">Тип (desk, meeting room…)</label><input id="w-type" name="type"></div><div class="field"><label for="w-price">Ціна за годину, ₴</label><input id="w-price" name="price" type="number" min="0" step="1"></div></div>
      <button class="btn primary" type="submit" style="width:fit-content">Додати місце</button></form>
      <div class="tw"><table><thead><tr><th>№</th><th>Тип</th><th>₴/год</th><th>Запис</th><th></th></tr></thead><tbody>${S.ws
        .map(
          (w) =>
            `<tr><td class="mono">${w.id}</td><td>${esc(w.type)}</td><td class="mono">${Number(w.price_per_hour)}</td><td><span class="pill ${w.is_open_for_booking ? "confirmed" : "cancelled"}">${w.is_open_for_booking ? "Відкрито" : "Закрито"}</span></td>
      <td class="acts"><button class="btn sm" data-act="ws-open" data-id="${w.id}" data-v="${w.is_open_for_booking ? 0 : 1}">${w.is_open_for_booking ? "Закрити" : "Відкрити"}</button><button class="btn sm danger" data-act="ws-del" data-id="${w.id}">Видалити</button></td></tr>`,
        )
        .join("")}</tbody></table></div>`;
  }

  function shapeSvg(s, idx, draft) {
    const sel = !draft && idx === S.selShape;
    const col = sel ? "var(--accent)" : s.kind === "door" ? "var(--warn)" : "var(--line-2)";
    const attr = draft ? "" : ` data-shape-idx="${idx}" style="cursor:pointer;pointer-events:all"`;
    if (s.kind === "zone") {
      return `<rect${attr} x="${Math.min(s.x1, s.x2)}" y="${Math.min(s.y1, s.y2)}" width="${Math.abs(s.x2 - s.x1)}" height="${Math.abs(s.y2 - s.y1)}" fill="var(--panel-2)" fill-opacity=".55" stroke="${col}" stroke-width="${sel ? 2.5 : 1.5}" stroke-dasharray="5 4" vector-effect="non-scaling-stroke"/>`;
    }
    return `<line${attr} x1="${s.x1}" y1="${s.y1}" x2="${s.x2}" y2="${s.y2}" stroke="${col}" stroke-width="${s.kind === "door" ? 4 : 6}" stroke-linecap="round" ${s.kind === "door" ? 'stroke-dasharray="6 4"' : ""} vector-effect="non-scaling-stroke"/>`;
  }

  function vPlan() {
    if (!S.co) return `<div class="empty card"><b>Коворкінг не призначено</b></div>`;
    const halls = hallNames();
    const wsMap = {};
    S.ws.forEach((w) => (wsMap[Number(w.id)] = w));
    const placedIds = new Set(S.layout.map((l) => Number(l.workspace_id)));
    const unplaced = S.ws.filter((w) => !placedIds.has(Number(w.id)));
    const hallSeats = S.layout.filter((l) => l.hall === S.hall);
    const hallShapes = S.shapes.map((s, i) => [i, s]).filter(([, s]) => s.hall === S.hall);

    const svgLines = hallShapes.map(([i, s]) => shapeSvg(s, i, false)).join("");
    const shapeLabels = hallShapes
      .filter(([, s]) => s.label && s.kind !== "wall")
      .map(
        ([, s]) =>
          `<div style="position:absolute;left:${(s.x1 + s.x2) / 2}%;top:${(s.y1 + s.y2) / 2}%;transform:translate(-50%,-50%);font-size:.7rem;color:var(--dim);pointer-events:none;white-space:nowrap">${esc(s.label)}</div>`,
      )
      .join("");

    const seatsHtml = hallSeats
      .map((l) => {
        const w = wsMap[l.workspace_id] || {};
        const room = isRoomType(w.type);
        const sel = Number(S.selSeat) === Number(l.workspace_id);
        const code = l.code || (w.type || "WS").slice(0, 8) + "-" + l.workspace_id;
        return `<button type="button" class="seat ${room ? "room" : ""} free" data-drag-seat="${l.workspace_id}"
          style="left:${l.x}%;top:${l.y}%;cursor:grab;${sel ? "outline:2px solid var(--accent);outline-offset:3px;z-index:5;" : ""}">
          <span>${esc(code)}${room ? `<small>${l.capacity} осіб</small>` : ""}</span>
        </button>`;
      })
      .join("");

    const curSeat = S.selSeat != null ? S.layout.find((l) => Number(l.workspace_id) === Number(S.selSeat)) : null;
    const curShape = S.selShape != null ? S.shapes[S.selShape] : null;
    const curWs = curSeat ? wsMap[curSeat.workspace_id] : null;

    let inspector = `<p class="hint">Натисніть на стіл або елемент плану, щоб змінити параметри, або перетягуйте столи мишею.</p>`;
    if (curSeat) {
      const f = curSeat.features || "";
      const room = curWs && isRoomType(curWs.type);
      inspector = `<div class="form">
        <b>Місце #${curSeat.workspace_id} (${esc((curWs && curWs.type) || "")})</b>
        <div class="field"><label for="pl-code">Код на плані</label><input id="pl-code" data-seat-prop="code" maxlength="20" value="${esc(curSeat.code)}"></div>
        <div class="field"><label>Оснащення</label>
          <div style="display:flex;gap:.35rem;flex-wrap:wrap">
            <button type="button" class="chip ${f.includes("s") ? "on" : ""}" data-act="toggle-feat" data-k="s">Розетка 220V</button>
            <button type="button" class="chip ${f.includes("w") ? "on" : ""}" data-act="toggle-feat" data-k="w">Біля вікна</button>
            <button type="button" class="chip ${f.includes("p") ? "on" : ""}" data-act="toggle-feat" data-k="p">ПК місце</button>
          </div>
        </div>
        ${room ? `<div class="field"><label for="pl-cap">Місткість (осіб)</label><input id="pl-cap" data-seat-prop="capacity" type="number" min="1" max="50" value="${curSeat.capacity}"></div>` : ""}
        <div class="two">
          <div class="field"><label for="pl-x">X (%)</label><input id="pl-x" data-seat-prop="x" type="number" min="0" max="100" step="1" value="${Math.round(curSeat.x)}"></div>
          <div class="field"><label for="pl-y">Y (%)</label><input id="pl-y" data-seat-prop="y" type="number" min="0" max="100" step="1" value="${Math.round(curSeat.y)}"></div>
        </div>
        <button type="button" class="btn sm danger" data-act="unplace-seat">Прибрати з плану</button>
      </div>`;
    } else if (curShape) {
      const kindName = { wall: "Стіна", door: "Двері", zone: "Зона" }[curShape.kind] || curShape.kind;
      inspector = `<div class="form">
        <b>Елемент: ${kindName}</b>
        ${curShape.kind !== "wall" ? `<div class="field"><label for="sh-lbl">Підпис</label><input id="sh-lbl" data-shape-prop="label" maxlength="40" value="${esc(curShape.label || "")}"></div>` : ""}
        <button type="button" class="btn sm danger" data-act="del-shape">Видалити елемент</button>
      </div>`;
    }

    const tools = [
      ["seat", "Столи (переміщення)"],
      ["wall", "Стіна"],
      ["door", "Двері"],
      ["zone", "Зона"],
    ];

    return `<div style="display:grid;gap:.75rem">
      <div class="slotbar" style="margin:0;flex-wrap:wrap;gap:.5rem;align-items:center">
        <span>Зал:</span>
        ${halls.map((h) => `<button type="button" class="hall-btn ${h === S.hall ? "on" : ""}" data-act="pick-hall" data-h="${esc(h)}">${esc(h)}</button>`).join("")}
        <button type="button" class="btn sm" data-act="add-hall">+ Новий зал</button>
        <span style="flex:1"></span>
        <button type="button" class="btn primary" data-act="save-plan">${S.dirty ? "Зберегти план *" : "Зберегти план"}</button>
      </div>

      <div style="display:flex;gap:.4rem;flex-wrap:wrap;align-items:center">
        <span class="hint" style="margin-right:.25rem">Інструмент:</span>
        ${tools.map(([k, l]) => `<button type="button" class="chip ${S.tool === k ? "on" : ""}" data-act="set-tool" data-t="${k}">${l}</button>`).join("")}
      </div>

      <div class="cols" style="grid-template-columns:1fr 18.5rem;align-items:start">
        <div class="plan" id="plan-canvas" style="user-select:none;touch-action:none;cursor:${S.tool === "seat" ? "default" : "crosshair"}">
          <svg id="plan-svg" viewBox="0 0 100 100" preserveAspectRatio="none" style="position:absolute;inset:0;width:100%;height:100%;overflow:visible">
            ${svgLines}
            <g id="plan-draft"></g>
          </svg>
          ${shapeLabels}
          ${seatsHtml}
        </div>

        <div style="display:grid;gap:.75rem">
          <div class="card" style="padding:.75rem">${inspector}</div>
          <div class="card" style="padding:.75rem">
            <h3 style="margin-bottom:.4rem">Нерозміщені місця (${unplaced.length})</h3>
            ${
              unplaced.length
                ? `<div style="display:grid;gap:.35rem;max-height:15rem;overflow:auto">${unplaced
                    .map(
                      (w) =>
                        `<div style="display:flex;justify-content:space-between;align-items:center;gap:.5rem;font-size:.85rem">
                          <span>#${w.id} · ${esc(w.type)}</span>
                          <button type="button" class="btn sm" data-act="place-seat" data-id="${w.id}">На план</button>
                        </div>`,
                    )
                    .join("")}</div>`
                : `<p class="hint">Усі робочі місця розміщено на плані.</p>`
            }
          </div>
        </div>
      </div>
    </div>`;
  }

  function vCo() {
    if (!S.co) return `<div class="empty card"><b>Коворкінг не призначено</b><span>Зверніться до адміністратора платформи.</span></div>`;
    const st = S.settings || { open_hour: 10, close_hour: 22, max_desk_hours: 3, max_room_hours: 12 };
    const hourOpts = (from, to, cur) => {
      let out = "";
      for (let h = from; h <= to; h++) {
        out += `<option value="${h}" ${Number(cur) === h ? "selected" : ""}>${String(h).padStart(2, "0")}:00</option>`;
      }
      return out;
    };
    return `<div style="display:grid;gap:.875rem">
      <form class="card form" data-form="edit-co">
        <h3>Основна інформація</h3>
        <div class="two">
          <div class="field"><label for="co-name">Назва</label><input id="co-name" name="name" value="${esc(S.co.name)}"></div>
          <div class="field"><label for="co-addr">Адреса (вулиця, місто)</label><input id="co-addr" name="address" value="${esc(S.co.address)}"></div>
        </div>
        <div class="field"><label for="co-amen">Зручності (wifi, кухня, кава, принтер, паркінг…)</label><input id="co-amen" name="amenities" value="${esc(S.co.amenities || "")}"></div>
        <button class="btn primary" type="submit" style="width:fit-content">Зберегти інформацію</button>
      </form>
      <form class="card form" data-form="edit-settings">
        <h3>Графік роботи та ліміти бронювання</h3>
        <div class="two">
          <div class="field"><label for="st-open">Відкриття</label><select id="st-open" name="open_hour">${hourOpts(0, 23, st.open_hour)}</select></div>
          <div class="field"><label for="st-close">Закриття</label><select id="st-close" name="close_hour">${hourOpts(1, 24, st.close_hour)}</select></div>
        </div>
        <div class="two">
          <div class="field"><label for="st-desk">Макс. тривалість для столу (год)</label><input id="st-desk" name="max_desk_hours" type="number" min="1" max="24" value="${Number(st.max_desk_hours)}"></div>
          <div class="field"><label for="st-room">Макс. тривалість для переговорної (год)</label><input id="st-room" name="max_room_hours" type="number" min="1" max="24" value="${Number(st.max_room_hours)}"></div>
        </div>
        <button class="btn primary" type="submit" style="width:fit-content">Зберегти налаштування</button>
      </form>
    </div>`;
  }

  function render() {
    $("#top").style.flexWrap = "wrap";
    $("#top").style.gap = ".5rem";
    const meObj = S.me || { email: "" };
    const who = meObj.full_name ? meObj.full_name + " · " + meObj.email : meObj.email;
    const coTitle = S.co ? " · " + S.co.name : "";
    const reqCount = S.bk.filter((b) => b.cancel_requested && (b.status === "Pending" || b.status === "Confirmed")).length;
    const coSwitcher =
      S.cos.length > 1
        ? `<div class="field" style="min-width:15rem;margin-left:auto"><select aria-label="Оберіть коворкінг" data-co-switch>${S.cos
            .map((c) => `<option value="${c.id}" ${S.co && String(c.id) === String(S.co.id) ? "selected" : ""}>${esc(c.name)}</option>`)
            .join("")}</select></div>`
        : "";
    $("#top").innerHTML = `<span class="brand"><span><b>CoSpace</b><small>Панель менеджера${esc(coTitle)}</small></span></span><span style="flex:1"></span>
      <span class="stat hide-m">${esc(who)}</span><button class="btn" data-act="totp">2FA</button><button class="btn" data-act="to-map">До карти</button><button class="btn" data-act="logout">Вийти</button>`;
    const body = { bk: vBk, ws: vWs, plan: vPlan, co: vCo }[S.tab]();
    $("#main").innerHTML = `<div class="main-scroll"><div class="page-head"><h1>Панель менеджера${esc(coTitle)}</h1>${coSwitcher}</div>
      <div class="tabs">${TABS.map(([k, l]) => `<button class="tab ${S.tab === k ? "on" : ""}" data-act="tab" data-t="${k}">${l}${k === "bk" && reqCount ? `<span class="badge-n">${reqCount}</span>` : ""}</button>`).join("")}</div>${body}</div>`;
    renderModal();
  }

  /* ---------- plan pointer interactions ---------- */
  let drag = null;

  function canvasPct(e) {
    const box = $("#plan-canvas").getBoundingClientRect();
    const x = clamp(((e.clientX - box.left) / box.width) * 100, 0, 100);
    const y = clamp(((e.clientY - box.top) / box.height) * 100, 0, 100);
    return { x: snap(x), y: snap(y) };
  }

  document.addEventListener("pointerdown", (e) => {
    if (S.tab !== "plan") return;
    const seatBtn = e.target.closest("[data-drag-seat]");
    if (seatBtn) {
      e.preventDefault();
      const id = Number(seatBtn.dataset.dragSeat);
      S.selSeat = id;
      S.selShape = null;
      drag = { mode: "seat", id, el: seatBtn, moved: false };
      seatBtn.setPointerCapture(e.pointerId);
      return;
    }
    const shapeEl = e.target.closest("[data-shape-idx]");
    if (shapeEl && S.tool === "seat") {
      S.selShape = Number(shapeEl.dataset.shapeIdx);
      S.selSeat = null;
      render();
      return;
    }
    const canvas = e.target.closest("#plan-canvas");
    if (canvas && S.tool !== "seat") {
      e.preventDefault();
      const p = canvasPct(e);
      drag = { mode: "draw", kind: S.tool, x1: p.x, y1: p.y, x2: p.x, y2: p.y };
      canvas.setPointerCapture(e.pointerId);
    } else if (canvas && S.tool === "seat" && (S.selSeat != null || S.selShape != null)) {
      S.selSeat = null;
      S.selShape = null;
      render();
    }
  });

  document.addEventListener("pointermove", (e) => {
    if (!drag || !$("#plan-canvas")) return;
    const p = canvasPct(e);
    if (drag.mode === "seat") {
      const item = S.layout.find((l) => Number(l.workspace_id) === drag.id);
      if (!item) return;
      if (item.x !== p.x || item.y !== p.y) {
        item.x = clamp(p.x, 4, 96);
        item.y = clamp(p.y, 4, 96);
        drag.el.style.left = item.x + "%";
        drag.el.style.top = item.y + "%";
        drag.moved = true;
        S.dirty = true;
      }
    } else if (drag.mode === "draw") {
      drag.x2 = p.x;
      drag.y2 = p.y;
      const g = $("#plan-draft");
      if (g) g.innerHTML = shapeSvg(drag, -1, true);
    }
  });

  document.addEventListener("pointerup", () => {
    if (!drag) return;
    const d = drag;
    drag = null;
    if (d.mode === "seat") {
      render();
    } else if (d.mode === "draw") {
      if (Math.hypot(d.x2 - d.x1, d.y2 - d.y1) >= 4) {
        S.shapes.push({
          kind: d.kind,
          hall: S.hall,
          x1: d.x1,
          y1: d.y1,
          x2: d.x2,
          y2: d.y2,
          label: d.kind === "zone" ? "Зона" : "",
        });
        S.selShape = S.shapes.length - 1;
        S.selSeat = null;
        S.dirty = true;
      }
      render();
    }
  });

  /* ---------- events ---------- */
  const A = {
    tab: (t) => {
      S.tab = t.dataset.t;
      run(async () => {});
    },
    "bk-filter": (t) => {
      S.bkFilter = t.dataset.f;
      render();
    },
    "open-manual": () => openManualModal(),
    "to-map": () => (location.href = "/"),
    logout: () => {
      try {
        localStorage.removeItem(TOKEN_KEY);
      } catch (e) {}
      home();
    },
    totp: () => openTotp(false),
    "totp-retry": () => openTotp(true),
    "totp-done": () => {
      S.totp = null;
      run(async () => {});
    },
    "m-close": () => {
      if (S.totp && S.totp.forced) return;
      S.totp = null;
      S.modal = null;
      renderModal();
    },
    "m-scrim": (t, e) => {
      if (e.target === t) A["m-close"]();
    },
    "ws-open": (t) =>
      run(() => api("/workspaces/" + t.dataset.id + "/open", "PUT", { is_open_for_booking: t.dataset.v === "1" })),
    "ws-del": (t) =>
      confirm("Видалити місце?") && run(() => api("/workspaces/" + t.dataset.id, "DELETE"), "Місце видалено."),
    "bk-confirm": (t) => run(() => api("/bookings/" + t.dataset.id + "/confirm", "POST"), "Підтверджено."),
    "bk-complete": (t) => run(() => api("/bookings/" + t.dataset.id + "/complete", "POST"), "Завершено."),
    "bk-dismiss-cancel": (t) =>
      run(() => api("/bookings/" + t.dataset.id + "/dismiss-cancel", "POST"), "Запит на скасування відхилено."),
    "bk-cancel": (t) => openCancelModal(t.dataset.id),
    "ref-preset": (t) => {
      if (!S.modal || S.modal.kind !== "cancel") return;
      const p = Number(t.dataset.p);
      S.modal.pct = p;
      S.modal.amount = Math.round(((S.modal.total * p) / 100) * 100) / 100;
      S.modal.err = "";
      renderModal();
    },
    "do-cancel-refund": async () => {
      const m = S.modal;
      if (!m || m.kind !== "cancel" || m.busy) return;
      const b = m.bk;
      const needCall = !!(b.user_id || b.cancel_requested);
      const cb = $("#c-called");
      if (needCall && cb && !cb.checked) {
        m.err = "Підтвердьте, що зв’язалися з клієнтом для узгодження скасування.";
        return renderModal();
      }
      if (b.status === "Confirmed" && (isNaN(m.amount) || m.amount < 0 || m.amount > m.total)) {
        m.err = "Сума повернення має бути від 0 до " + money(m.total) + ".";
        return renderModal();
      }
      m.busy = true;
      m.err = "";
      renderModal();
      try {
        if (b.status === "Confirmed") {
          await api("/bookings/" + b.id + "/payment/refund", "POST", {
            refund_percent: Number(m.pct),
            refund_amount: Number(m.amount),
          });
        } else {
          await api("/bookings/" + b.id + "/cancel", "POST");
        }
        S.modal = null;
        await load();
        render();
        toast(
          b.status === "Confirmed"
            ? `Бронювання скасовано. Повернено ${money(m.amount)} (${m.pct}%).`
            : "Бронювання скасовано.",
          "ok",
        );
      } catch (e) {
        if (e.message !== "401" && e.message !== "2FA") {
          m.busy = false;
          m.err = e.message;
          renderModal();
        }
      }
      },
    "pick-hall": (t) => {
      S.hall = t.dataset.h;
      S.selSeat = null;
      S.selShape = null;
      render();
    },
    "add-hall": () => {
      const name = (prompt("Назва нового залу:", "Зал " + (hallNames().length + 1)) || "").trim();
      if (!name) return;
      S.hall = name;
      S.selSeat = null;
      S.selShape = null;
      render();
    },
    "set-tool": (t) => {
      S.tool = t.dataset.t;
      render();
    },
    "place-seat": (t) => {
      const id = Number(t.dataset.id);
      const w = S.ws.find((x) => Number(x.id) === id);
      const idx = S.layout.filter((l) => l.hall === S.hall).length;
      const room = w && isRoomType(w.type);
      S.layout.push({
        workspace_id: id,
        x: clamp(16 + (idx % 5) * 16, 8, 92),
        y: clamp(24 + Math.floor(idx / 5) * 18, 12, 88),
        code: (room ? "M" : "A") + String(idx + 1).padStart(2, "0"),
        features: "s",
        capacity: room ? 6 : 1,
        hall: S.hall,
      });
      S.selSeat = id;
      S.selShape = null;
      S.dirty = true;
      render();
    },
    "unplace-seat": () => {
      if (S.selSeat == null) return;
      S.layout = S.layout.filter((l) => Number(l.workspace_id) !== Number(S.selSeat));
      S.selSeat = null;
      S.dirty = true;
      render();
    },
    "toggle-feat": (t) => {
      const item = S.layout.find((l) => Number(l.workspace_id) === Number(S.selSeat));
      if (!item) return;
      const k = t.dataset.k;
      const set = new Set((item.features || "").split("").filter(Boolean));
      set.has(k) ? set.delete(k) : set.add(k);
      item.features = ["s", "w", "p"].filter((x) => set.has(x)).join("");
      S.dirty = true;
      render();
    },
    "del-shape": () => {
      if (S.selShape == null) return;
      S.shapes.splice(S.selShape, 1);
      S.selShape = null;
      S.dirty = true;
      render();
    },
    "save-plan": () => {
      if (!S.co) return;
      run(async () => {
        await Promise.all([
          api("/coworkings/" + S.co.id + "/layout", "PUT", {
            items: S.layout.map((l) => ({
              workspace_id: Number(l.workspace_id),
              x: Number(l.x),
              y: Number(l.y),
              code: (l.code || "").trim() || null,
              features: l.features || "",
              capacity: Number(l.capacity) || 1,
              hall: (l.hall || "Основний зал").trim(),
            })),
          }),
          api("/coworkings/" + S.co.id + "/shapes", "PUT", {
            items: S.shapes.map((s) => ({
              kind: s.kind,
              hall: (s.hall || "Основний зал").trim(),
              x1: Number(s.x1),
              y1: Number(s.y1),
              x2: Number(s.x2),
              y2: Number(s.y2),
              label: (s.label || "").trim() || null,
            })),
          }),
        ]);
      }, "План залу збережено.");
    },
  };

  document.addEventListener("click", (e) => {
    const t = e.target.closest("[data-act]");
    if (t && A[t.dataset.act]) A[t.dataset.act](t, e);
  });

  document.addEventListener("input", (e) => {
    const t = e.target;
    if (t.id === "ref-amt" && S.modal && S.modal.kind === "cancel") {
      const val = clamp(Number(t.value) || 0, 0, S.modal.total);
      S.modal.amount = val;
      S.modal.pct = S.modal.total > 0 ? Math.round((val / S.modal.total) * 100) : 0;
      const pctEl = $("#ref-pct");
      if (pctEl) pctEl.value = S.modal.pct;
      const btn = $('[data-act="do-cancel-refund"]');
      if (btn) btn.textContent = "Повернути " + money(S.modal.amount) + " і скасувати";
      return;
    }
    if (t.id === "ref-pct" && S.modal && S.modal.kind === "cancel") {
      const p = clamp(Math.round(Number(t.value) || 0), 0, 100);
      S.modal.pct = p;
      S.modal.amount = Math.round(((S.modal.total * p) / 100) * 100) / 100;
      const amtEl = $("#ref-amt");
      if (amtEl) amtEl.value = S.modal.amount;
      const btn = $('[data-act="do-cancel-refund"]');
      if (btn) btn.textContent = "Повернути " + money(S.modal.amount) + " і скасувати";
      return;
    }
    if (t.dataset.seatProp && S.selSeat != null) {
      const item = S.layout.find((l) => Number(l.workspace_id) === Number(S.selSeat));
      if (!item) return;
      const p = t.dataset.seatProp;
      if (p === "code") item.code = t.value;
      else if (p === "capacity") item.capacity = clamp(Number(t.value) || 1, 1, 50);
      else if (p === "x" || p === "y") item[p] = clamp(Number(t.value) || 0, 0, 100);
      S.dirty = true;
      const el = document.querySelector(`[data-drag-seat="${item.workspace_id}"]`);
      if (el) {
        el.style.left = item.x + "%";
        el.style.top = item.y + "%";
      }
    } else if (t.dataset.shapeProp && S.selShape != null && S.shapes[S.selShape]) {
      S.shapes[S.selShape][t.dataset.shapeProp] = t.value;
      S.dirty = true;
    }
  });

  document.addEventListener("change", (e) => {
    const t = e.target;
    if (t.id === "c-called" && S.modal && S.modal.kind === "cancel") {
      S.modal.checked = t.checked;
      return;
    }
    if (t.dataset.coSwitch !== undefined) {
      const picked = S.cos.find((c) => String(c.id) === String(t.value));
      if (picked) {
        S.co = picked;
        run(async () => {});
      }
    }
  });

  document.addEventListener("submit", async (e) => {
    e.preventDefault();
    const f = new FormData(e.target),
      k = e.target.dataset.form;

    if (k === "manual-bk") {
      const m = S.modal;
      if (!m || m.kind !== "manual" || m.busy) return;
      const guest_name = (f.get("guest_name") || "").trim();
      const guest_phone = (f.get("guest_phone") || "").trim();
      const guest_email = (f.get("guest_email") || "").trim() || null;
      const workspace_id = Number(f.get("workspace_id"));
      const date = (f.get("date") || "").trim();
      const start = Number(f.get("start"));
      const dur = Number(f.get("dur"));

      if (guest_name.length < 2) {
        m.err = "Вкажіть ПІБ клієнта.";
        return renderModal();
      }
      if (!/^\+?[\d\s()-]{10,18}$/.test(guest_phone)) {
        m.err = "Вкажіть коректний номер телефону.";
        return renderModal();
      }
      if (!workspace_id || !date) {
        m.err = "Оберіть робоче місце та дату.";
        return renderModal();
      }

      const pad = (n) => String(n).padStart(2, "0");
      const start_time = `${date}T${pad(start)}:00:00`;
      const end_time = `${date}T${pad(start + dur)}:00:00`;

      m.busy = true;
      m.err = "";
      renderModal();
      try {
        const created = await api("/bookings", "POST", {
          workspace_id,
          start_time,
          end_time,
          client_name: guest_name,
          client_phone: guest_phone,
          client_email: guest_email,
        });
        try {
          await api("/bookings/" + created.id + "/confirm", "POST");
        } catch (err) {}
        try {
          await api("/bookings/" + created.id + "/pay", "POST");
        } catch (err) {}
        S.modal = null;
        await load();
        render();
        toast("Бронювання зафіксовано.", "ok");
      } catch (err) {
        if (err.message !== "401" && err.message !== "2FA") {
          m.busy = false;
          m.err = err.message;
          renderModal();
        }
      }
      return;
    }

    if (k === "add-ws") {
      if (!S.co) return toast("Коворкінг не призначено.", "bad");
      const type = f.get("type").trim(),
        price = Number(f.get("price"));
      if (!type || isNaN(price) || price < 0) return toast("Вкажіть тип і ціну.", "bad");
      run(
        () =>
          api("/coworkings/" + S.co.id + "/workspaces", "POST", {
            type,
            price_per_hour: price,
            is_open_for_booking: true,
          }),
        "Місце додано.",
      );
    } else if (k === "edit-co") {
      if (!S.co) return toast("Коворкінг не призначено.", "bad");
      const name = f.get("name").trim(),
        address = f.get("address").trim(),
        amenities = f.get("amenities").trim() || null;
      if (!name || !address) return toast("Вкажіть назву та адресу.", "bad");
      run(
        () => api("/coworkings/" + S.co.id, "PUT", { name, address, amenities }),
        "Дані коворкінгу оновлено.",
      );
    } else if (k === "edit-settings") {
      if (!S.co) return toast("Коворкінг не призначено.", "bad");
      const open_hour = Number(f.get("open_hour")),
        close_hour = Number(f.get("close_hour")),
        max_desk_hours = Number(f.get("max_desk_hours")),
        max_room_hours = Number(f.get("max_room_hours"));
      if (close_hour <= open_hour) return toast("Година закриття має бути пізніше за відкриття.", "bad");
      if (max_desk_hours < 1 || max_desk_hours > 24 || max_room_hours < 1 || max_room_hours > 24) {
        return toast("Ліміт годин має бути від 1 до 24.", "bad");
      }
      run(
        () =>
          api("/coworkings/" + S.co.id + "/settings", "PUT", {
            open_hour,
            close_hour,
            max_desk_hours,
            max_room_hours,
          }),
        "Налаштування збережено.",
      );
    } else if (k === "totp-enable") {
      const code = f.get("code").trim().replace(/\s/g, "");
      if (!/^\d{6,8}$/.test(code)) {
        S.totp.err = "Введіть 6-значний код із додатка.";
        return render();
      }
      api("/auth/totp/enable", "POST", { code })
        .then((r) => {
          S.totp = { codes: r.recovery_codes || [], forced: !!(S.totp && S.totp.forced) };
          if (S.me) S.me.is_totp_enabled = true;
          render();
        })
        .catch((err) => {
          if (err.message === "401" || err.message === "2FA") return;
          if (S.totp) S.totp.err = err.message;
          render();
        });
    }
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && (S.totp || S.modal)) A["m-close"]();
  });

  (async function () {
    if (!getTok()) return home();
    try {
      S.me = await api("/users/me");
    } catch (e) {
      if (e.message !== "401" && e.message !== "2FA") toast(e.message, "bad");
      return;
    }
    if (!S.me || (S.me.role !== "SpaceManager" && S.me.role !== "PlatformAdmin")) {
      return home();
    }
    if (S.me.is_totp_enabled === false) {
      openTotp(true);
      render();
      return;
    }
    await run(async () => {});
  })();
})();