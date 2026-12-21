// Bảng quản lý thích ứng theo cấu hình /meta của từng doanh nghiệp demo (đăng nhập mẫu + chỉ đọc dữ liệu live).
// Đọc dữ liệu từ API giả lập của doanh nghiệp qua proxy của demo/serve.mjs:
//   GET <data-api>/meta   -> /meta
//   GET <data-api>/state  -> /_admin/state  (orders, bookings, products, now)
(() => {
  const root = document.querySelector("[data-dashboard]");
  const API = root.dataset.api;
  const AUTH_KEY = `biz_demo_auth:${API}`; // pragma: allowlist secret
  const DEMO_ACCOUNT = {
    user: root.dataset.demoUser || "admin@demo.vn",
    pass: root.dataset.demoPass || "demo123", // pragma: allowlist secret
    name: root.dataset.demoName || "Quản trị viên",
    role: root.dataset.demoRole || "Quản lý",
  };
  const REFRESH_MS = 5000;
  const LOW_STOCK_AT = 3;

  const $ = (sel, el = document) => el.querySelector(sel);
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const vnd = (n) => (typeof n === "number" ? n.toLocaleString("vi-VN") + "đ" : "–");
  const parts = (iso) => {
    const m = /^(\d{4})-(\d{2})-(\d{2})(?:T(\d{2}):(\d{2}))?/.exec(iso || "");
    return m ? { y: m[1], mo: m[2], d: m[3], h: m[4], mi: m[5] } : null;
  };
  const fmtDate = (iso) => {
    const p = parts(iso);
    return p ? `${p.d}/${p.mo}/${p.y}` : "–";
  };
  const fmtDateTime = (iso) => {
    const p = parts(iso);
    return p ? `${p.h ?? "--"}:${p.mi ?? "--"} ${p.d}/${p.mo}/${p.y}` : "–";
  };
  const dayKey = (iso) => (iso || "").slice(0, 10);

  const TONE = {
    pending: "warn", processing: "warn", delivering: "warn", pending_approval: "warn", low_stock: "warn",
    confirmed: "info", active: "ok", completed: "ok", in_stock: "ok",
    cancelled: "bad", failed: "bad", no_show: "bad", out_of_stock: "bad", expired: "mute", refunded: "purple",
  };
  const ORDER_STATUS_LABELS = {
    pending: "Chờ xác nhận / thanh toán",
    confirmed: "Đã xác nhận",
    processing: "Đang chuẩn bị",
    delivering: "Đang giao",
    completed: "Đã hoàn thành",
    cancelled: "Đã huỷ",
  };
  const BOOKING_STATUS_LABELS = {
    confirmed: "Đã đặt lịch",
    completed: "Đã hoàn thành",
    cancelled: "Đã huỷ",
    no_show: "Vắng mặt",
  };
  const PAYMENT_LABELS = {
    unpaid: "Chưa thanh toán",
    partial: "Đã cọc 50%",
    paid: "Đã thanh toán đủ",
  };
  const badge = (status, label) => `<span class="d-badge d-${TONE[status] || "mute"}">${esc(label || status)}</span>`;

  const state = {
    meta: null,
    now: null,
    orders: [],
    bookings: [],
    products: [],
    seen: null,
    tab: null,
    open: new Set(),
    timer: null,
  };

  const locName = (id) => state.meta?.locations?.find((l) => l.id === id)?.name ?? id ?? "–";
  const catName = (id) => state.meta?.product?.categories?.find((c) => c.id === id)?.label ?? id ?? "–";

  // ------------------------------------------------------------------ đăng nhập mẫu (1 tài khoản seed / doanh nghiệp)
  function getSession() {
    try {
      return JSON.parse(sessionStorage.getItem(AUTH_KEY) || "null");
    } catch {
      return null;
    }
  }

  function setSession(acc) {
    if (acc) sessionStorage.setItem(AUTH_KEY, JSON.stringify(acc));
    else sessionStorage.removeItem(AUTH_KEY);
  }

  function stopAutoRefresh() {
    if (state.timer) {
      clearInterval(state.timer);
      state.timer = null;
    }
  }

  function startAutoRefresh() {
    stopAutoRefresh();
    if ($("[data-auto]", root)?.checked) {
      state.timer = setInterval(() => {
        // Không tự vẽ lại bảng khi người dùng đang gõ trong form chỉnh sửa
        if (document.activeElement?.closest(".d-edit-form")) return;
        load();
      }, REFRESH_MS);
    }
  }

  function syncAuthUI() {
    const session = getSession();
    const loginGate = $("[data-login-gate]", root);
    const appShell = $("[data-app-shell]", root);
    const userBar = $("[data-user-bar]");
    const userLabel = $("[data-user-label]");
    if (session) {
      if (loginGate) loginGate.hidden = true;
      if (appShell) appShell.hidden = false;
      if (userBar) userBar.hidden = false;
      if (userLabel) userLabel.textContent = `${session.name} (${session.role})`;
      load();
      startAutoRefresh();
    } else {
      stopAutoRefresh();
      if (loginGate) loginGate.hidden = false;
      if (appShell) appShell.hidden = true;
      if (userBar) userBar.hidden = true;
    }
  }

  const loginForm = $("[data-login-form]", root);
  if (loginForm) {
    loginForm.addEventListener("submit", (e) => {
      e.preventDefault();
      const fd = new FormData(loginForm);
      const u = String(fd.get("username") || "").trim().toLowerCase();
      const p = String(fd.get("password") || "");
      const errEl = $("[data-login-error]", root);
      if (u === DEMO_ACCOUNT.user.toLowerCase() && p === DEMO_ACCOUNT.pass) {
        errEl.hidden = true;
        setSession({ user: DEMO_ACCOUNT.user, name: DEMO_ACCOUNT.name, role: DEMO_ACCOUNT.role });
        syncAuthUI();
      } else {
        errEl.textContent = "Sai tài khoản hoặc mật khẩu. Bạn có thể bấm chọn nhanh tài khoản mẫu bên dưới.";
        errEl.hidden = false;
      }
    });
  }

  const quickBtn = $("[data-quick-login]", root);
  if (quickBtn) {
    quickBtn.addEventListener("click", () => {
      if (loginForm) {
        loginForm.elements.username.value = DEMO_ACCOUNT.user;
        loginForm.elements.password.value = DEMO_ACCOUNT.pass;
      }
      const errEl = $("[data-login-error]", root);
      if (errEl) errEl.hidden = true;
      setSession({ user: DEMO_ACCOUNT.user, name: DEMO_ACCOUNT.name, role: DEMO_ACCOUNT.role });
      syncAuthUI();
    });
  }

  $("[data-logout]")?.addEventListener("click", () => {
    setSession(null);
    if (loginForm) loginForm.reset();
    syncAuthUI();
  });

  // ------------------------------------------------------------------ chuẩn hoá bản ghi
  const orderRow = (o) => {
    const f = o.fulfillment || {};
    const date = f.scheduled_date || o.period?.start_date || "";
    const created = o.timeline?.[0]?.at || "";
    const content = (o.items || [])
      .filter((i) => i.amount_vnd >= 0 && !/^Phí /.test(i.name))
      .map((i) => (i.quantity > 1 ? `${i.quantity} × ${i.name}` : i.name));
    return {
      raw: o, code: o.code, status: o.status, label: o.status_label,
      name: o.customer?.full_name || "–", phone: o.customer?.phone || "", member: o.customer?.member_code || "",
      content: content.join(", ") || "–", loc: f.location_id, date, created,
      when: f.window_label
        ? `${fmtDate(date)} · ${f.window_label}`
        : o.period
          ? `${fmtDate(o.period.start_date)} → ${fmtDate(o.period.end_date)}`
          : fmtDate(date),
      fulfil: f.type === "delivery" ? "Giao tận nơi" : f.type === "pickup" ? "Nhận tại cửa hàng" : f.type === "on_site" ? "Tại phòng tập" : "",
      total: o.total_vnd, paid: o.paid_vnd, due: o.amount_due_vnd, refunded: o.refunded_vnd || 0,
      pay: o.payment_method_label || "", payStatus: o.payment_status,
    };
  };

  const bookingRow = (b) => {
    const detailMain = b.details ? Object.values(b.details)[0] : "";
    return {
      raw: b, code: b.code, status: b.status, label: b.status_label,
      name: b.customer?.full_name || "–", phone: b.customer?.phone || "", member: b.customer?.member_code || "",
      service: b.service_label || b.service_id, serviceId: b.service_id, sub: b.service_id === "class" ? detailMain : "",
      start: b.start_at, loc: b.location_id, staff: b.resource_name || "–", fee: b.fee_vnd, deposit: b.deposit_vnd,
    };
  };

  const productRow = (p) => {
    const stockMap = p.stock || {};
    const totalQty = Object.values(stockMap).reduce((s, q) => s + Number(q || 0), 0);
    const status = totalQty <= 0 ? "out_of_stock" : totalQty <= LOW_STOCK_AT ? "low_stock" : "in_stock";
    const label = status === "out_of_stock" ? "Hết hàng" : status === "low_stock" ? "Sắp hết" : "Còn hàng";
    return {
      raw: p, code: p.sku, name: p.name, categoryId: p.category || "", category: catName(p.category),
      price: p.price_vnd, unit: p.unit || "", leadHours: p.lead_time_hours || 0,
      stock: stockMap, totalQty, status, label,
    };
  };

  function enabledTabs() {
    const tabs = [];
    if (state.meta?.order) tabs.push("orders");
    if (state.meta?.booking) tabs.push("bookings");
    if (state.meta?.stock || state.meta?.product) tabs.push("stock");
    return tabs.length ? tabs : ["stock"];
  }

  function syncTabs() {
    const tabs = enabledTabs();
    if (!state.tab || !tabs.includes(state.tab)) state.tab = tabs[0];
    root.querySelectorAll("[data-tab]").forEach((btn) => {
      const t = btn.dataset.tab;
      btn.hidden = !tabs.includes(t);
      btn.setAttribute("aria-selected", String(t === state.tab));
    });
    const whenSel = $("[data-filter-when]", root);
    if (whenSel) whenSel.hidden = state.tab === "stock";
    const search = $("[data-search]", root);
    if (search) {
      search.placeholder =
        state.tab === "orders"
          ? "Tìm mã đơn, tên, SĐT, sản phẩm…"
          : state.tab === "bookings"
            ? "Tìm mã lịch, tên, SĐT, lớp, HLV…"
            : "Tìm mã SKU, tên sản phẩm, danh mục…";
    }
  }

  // ------------------------------------------------------------------ tải dữ liệu
  async function load() {
    try {
      if (!state.meta) state.meta = await fetch(`${API}/meta`).then(ok);
      const snap = await fetch(`${API}/state`).then(ok);
      state.now = snap.now;
      state.orders = state.meta.order ? (snap.orders || []).map(orderRow) : [];
      state.bookings = state.meta.booking ? (snap.bookings || []).map(bookingRow) : [];
      state.products = (snap.products || []).map(productRow);
      const codes = new Set([...state.orders, ...state.bookings].map((r) => r.code));
      if (!state.seen) state.seen = codes;
      $(".d-error", root).hidden = true;
      $(".d-body", root).hidden = false;
      syncTabs();
      render();
      $("[data-updated]", root).textContent = new Date().toLocaleTimeString("vi-VN");
    } catch (err) {
      $(".d-error", root).hidden = false;
      $(".d-body", root).hidden = state.orders.length === 0 && state.bookings.length === 0 && state.products.length === 0;
      $("[data-error-detail]", root).textContent = err.message;
    }
  }
  const ok = async (r) => {
    if (!r.ok) throw new Error(`${r.status} ${(await r.text()).slice(0, 160)}`);
    return r.json();
  };

  // ------------------------------------------------------------------ hiển thị
  function render() {
    const name = state.meta?.name ?? "";
    document.querySelectorAll("[data-biz]").forEach((el) => (el.textContent = name));
    $("[data-now]", root).textContent = fmtDateTime(state.now);
    renderKpis();
    fillSelects();
    renderTable();
  }

  function renderKpis() {
    const today = dayKey(state.now);
    const hasOrders = Boolean(state.meta?.order);
    const hasBookings = Boolean(state.meta?.booking);
    const lowStock = state.products.filter((p) => p.status === "low_stock").length;
    const outStock = state.products.filter((p) => p.status === "out_of_stock").length;
    const totalUnits = state.products.reduce((s, p) => s + p.totalQty, 0);

    const cards = [];
    if (hasOrders) {
      const live = state.orders.filter((o) => !["cancelled", "refunded", "failed", "expired"].includes(o.status));
      const waiting = state.orders.filter((o) => ["pending", "confirmed", "processing", "delivering"].includes(o.status)).length;
      const revenue = state.orders.reduce((s, o) => s + (o.paid || 0) - (o.refunded || 0), 0);
      cards.push(
        ["Đơn hàng", state.orders.length, `${live.length} đơn còn hiệu lực`],
        ["Đơn đang xử lý", waiting, "chờ xác nhận, chuẩn bị, giao"],
        ["Đã thu", vnd(revenue), "sau khi trừ tiền hoàn"],
      );
    }
    if (hasBookings) {
      const confirmed = state.bookings.filter((b) => b.status === "confirmed").length;
      const upcoming = state.bookings.filter((b) => b.status === "confirmed" && b.start >= state.now).length;
      const todayB = state.bookings.filter((b) => b.status !== "cancelled" && dayKey(b.start) === today).length;
      const ptCount = state.bookings.filter((b) => b.serviceId === "pt" && b.status !== "cancelled").length;
      const classCount = state.bookings.filter((b) => b.serviceId === "class" && b.status !== "cancelled").length;
      cards.push(
        ["Lịch hẹn", state.bookings.length, `${confirmed} lịch đã xác nhận`],
        ["Lịch sắp tới", upcoming, `${todayB} lịch trong hôm nay`],
      );
      if (!hasOrders) {
        cards.push(["Phân bổ dịch vụ", `${classCount} lớp · ${ptCount} PT`, "lịch đang hoạt động"]);
      }
    }
    if (state.meta?.stock || state.meta?.product) {
      cards.push([
        "Tồn kho & Sản phẩm",
        `${state.products.length} mã`,
        `${totalUnits} sản phẩm · ${lowStock} sắp hết · ${outStock} hết`,
      ]);
    }

    $(".d-kpis", root).innerHTML = cards
      .slice(0, 4)
      .map(([t, v, s]) => `<div class="d-kpi"><span>${esc(t)}</span><b>${esc(v)}</b><small>${esc(s)}</small></div>`)
      .join("");

    const oc = $("[data-count-orders]", root);
    const bc = $("[data-count-bookings]", root);
    const sc = $("[data-count-stock]", root);
    if (oc) oc.textContent = state.orders.length;
    if (bc) bc.textContent = state.bookings.length;
    if (sc) sc.textContent = state.products.length;
  }

  function currentRows() {
    if (state.tab === "orders") return state.orders;
    if (state.tab === "bookings") return state.bookings;
    return state.products;
  }

  function fillSelects() {
    const rows = currentRows();
    const sel = $("[data-filter-status]", root);
    const cur = sel.value;
    const labels = new Map();
    rows.forEach((r) => labels.set(r.label, r.status));
    sel.innerHTML =
      `<option value="">Tất cả trạng thái</option>` +
      [...labels.keys()].sort().map((l) => `<option${l === cur ? " selected" : ""}>${esc(l)}</option>`).join("");
    const lsel = $("[data-filter-loc]", root);
    const lcur = lsel.value;
    lsel.innerHTML =
      `<option value="">Tất cả chi nhánh</option>` +
      (state.meta?.locations || []).map((l) => `<option value="${esc(l.id)}"${l.id === lcur ? " selected" : ""}>${esc(l.name)}</option>`).join("");
  }

  function filtered() {
    const q = $("[data-search]", root).value.trim().toLowerCase();
    const st = $("[data-filter-status]", root).value;
    const loc = $("[data-filter-loc]", root).value;
    const when = $("[data-filter-when]", root).value;
    const today = dayKey(state.now);
    const rows = currentRows();

    if (state.tab === "stock") {
      return rows.filter((p) => {
        if (st && p.label !== st) return false;
        if (loc && !(loc in p.stock)) return false;
        if (q && ![p.code, p.name, p.category, p.raw.description].some((v) => (v || "").toLowerCase().includes(q))) {
          return false;
        }
        return true;
      });
    }

    return rows.filter((r) => {
      if (st && r.label !== st) return false;
      if (loc && r.loc !== loc) return false;
      if (q && ![r.code, r.name, r.phone, r.member, r.content, r.service, r.sub, r.staff].some((v) => (v || "").toLowerCase().includes(q))) {
        return false;
      }
      const d = state.tab === "orders" ? r.date : dayKey(r.start);
      if (when === "today" && d !== today) return false;
      if (when === "future" && !(d >= today)) return false;
      if (when === "past" && !(d < today)) return false;
      return true;
    });
  }

  function renderTable() {
    const tab = state.tab;
    const locFilter = $("[data-filter-loc]", root).value;
    let rows = filtered();

    if (tab === "stock") {
      rows = [...rows].sort((a, b) => a.totalQty - b.totalQty || a.code.localeCompare(b.code));
      const head = ["Mã SKU", "Sản phẩm", "Danh mục", "Giá bán", "Tồn kho theo chi nhánh", "Tổng tồn", "Trạng thái"];
      const body = rows
        .map((p) => {
          const open = state.open.has(p.code);
          const entries = Object.entries(p.stock).filter(([id]) => !locFilter || id === locFilter);
          const chips = entries
            .map(([id, qty]) => `<span class="d-stock-chip">${esc(locName(id))}: <b>${qty}</b></span>`)
            .join("");
          const shownQty = locFilter ? Number(p.stock[locFilter] || 0) : p.totalQty;
          const rowStatus = shownQty <= 0 ? "out_of_stock" : shownQty <= LOW_STOCK_AT ? "low_stock" : "in_stock";
          const rowLabel = rowStatus === "out_of_stock" ? "Hết hàng" : rowStatus === "low_stock" ? "Sắp hết" : "Còn hàng";
          const cells = [
            `<code>${esc(p.code)}</code>`,
            `<b>${esc(p.name)}</b>${p.unit ? `<small>Đơn vị: ${esc(p.unit)}</small>` : ""}`,
            esc(p.category),
            `<span class="num">${vnd(p.price)}</span>`,
            `<div class="d-stock-chips">${chips || "–"}</div>`,
            `<span class="num"><b>${shownQty}</b></span>`,
            badge(rowStatus, rowLabel),
          ];
          const row = `<tr class="d-row${open ? " is-open" : ""}" data-code="${esc(p.code)}">${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`;
          return open ? row + `<tr class="d-detail"><td colspan="${head.length}">${stockDetail(p)}</td></tr>` : row;
        })
        .join("");
      $(".d-table thead", root).innerHTML = `<tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr>`;
      $(".d-table tbody", root).innerHTML = body || `<tr><td colspan="${head.length}" class="d-empty">Không có sản phẩm phù hợp.</td></tr>`;
      $("[data-shown]", root).textContent = `${rows.length} / ${state.products.length}`;
      return;
    }

    const isOrders = tab === "orders";
    rows = [...rows].sort((a, b) => {
      const na = !state.seen.has(a.code), nb = !state.seen.has(b.code);
      if (na !== nb) return na ? -1 : 1;
      if (isOrders) return (b.created || b.code).localeCompare(a.created || a.code);
      const asc = ["today", "future"].includes($("[data-filter-when]", root).value);
      return asc ? (a.start || "").localeCompare(b.start || "") : (b.start || "").localeCompare(a.start || "");
    });
    const head = isOrders
      ? ["Mã đơn", "Khách hàng", "Nội dung", "Nhận hàng / thời hạn", "Chi nhánh", "Tổng tiền", "Thanh toán", "Trạng thái"]
      : ["Mã lịch", "Khách hàng", "Dịch vụ", "Thời gian", "Chi nhánh", "Phụ trách", "Phí / cọc", "Trạng thái"];
    const body = rows
      .map((r) => {
        const isNew = !state.seen.has(r.code);
        const open = state.open.has(r.code);
        const cust = `<b>${esc(r.name)}</b><small>${esc(r.phone)}${r.member ? " · " + esc(r.member) : ""}</small>`;
        const cells = isOrders
          ? [
              `<code>${esc(r.code)}</code>${isNew ? ' <span class="d-new">Mới</span>' : ""}`,
              cust,
              `<span class="d-clip">${esc(r.content)}</span>`,
              `${esc(r.when)}<small>${esc(r.fulfil)}</small>`,
              esc(locName(r.loc)),
              `<span class="num">${vnd(r.total)}</span>`,
              `${esc(r.pay)}${r.due > 0 ? `<small class="d-due">Còn nợ ${vnd(r.due)}</small>` : ""}`,
              badge(r.status, r.label),
            ]
          : [
              `<code>${esc(r.code)}</code>${isNew ? ' <span class="d-new">Mới</span>' : ""}`,
              cust,
              `${esc(r.service)}${r.sub ? `<small>${esc(r.sub)}</small>` : ""}`,
              esc(fmtDateTime(r.start)),
              esc(locName(r.loc)),
              esc(r.staff),
              `<span class="num">${r.deposit ? "Cọc " + vnd(r.deposit) : r.fee ? vnd(r.fee) : "–"}</span>`,
              badge(r.status, r.label),
            ];
        const row = `<tr class="d-row${isNew ? " is-new" : ""}${open ? " is-open" : ""}" data-code="${esc(r.code)}">${cells.map((c) => `<td>${c}</td>`).join("")}</tr>`;
        return open ? row + `<tr class="d-detail"><td colspan="${head.length}">${detail(r, isOrders)}</td></tr>` : row;
      })
      .join("");
    $(".d-table thead", root).innerHTML = `<tr>${head.map((h) => `<th>${h}</th>`).join("")}</tr>`;
    $(".d-table tbody", root).innerHTML = body || `<tr><td colspan="${head.length}" class="d-empty">Không có bản ghi phù hợp.</td></tr>`;
    $("[data-shown]", root).textContent = `${rows.length} / ${(isOrders ? state.orders : state.bookings).length}`;
  }

  async function savePatch(patch) {
    const r = await fetch(`${API}/load`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    });
    return ok(r);
  }

  function stockDetail(p) {
    const o = p.raw;
    const rows = Object.entries(p.stock)
      .map(([id, qty]) => `<tr><td>${esc(locName(id))}</td><td class="num"><b>${qty}</b></td></tr>`)
      .join("");
    const inputs = Object.entries(p.stock)
      .map(
        ([id, qty]) =>
          `<label class="d-edit-field"><span>${esc(locName(id))}</span><input type="number" min="0" step="1" name="stock:${esc(id)}" value="${Number(qty)}" required /></label>`,
      )
      .join("");
    return `<div class="d-detail-grid">
      <div><h4>Thông tin sản phẩm</h4><p><b>${esc(p.name)}</b> (${esc(p.code)})<br />Nhóm: ${esc(p.category)}${o.description ? `<br />${esc(o.description)}` : ""}${p.leadHours ? `<br />Cần đặt trước tối thiểu <b>${p.leadHours} giờ</b>` : ""}${o.note ? `<br />Ghi chú: ${esc(o.note)}` : ""}</p></div>
      <div><h4>Tồn kho chi tiết</h4><table class="d-mini"><tbody>${rows}</tbody></table></div>
    </div>
    <div class="d-edit-box">
      <h4>Cập nhật tồn kho (Demo)</h4>
      <form class="d-edit-form" data-edit-kind="product" data-edit-code="${esc(p.code)}">
        ${inputs}
        <button class="d-edit-save" type="submit">Lưu tồn kho</button>
        <span class="d-edit-msg" data-edit-msg></span>
      </form>
    </div>`;
  }

  function detail(r, isOrders) {
    const o = r.raw;
    if (isOrders) {
      const items = (o.items || []).map((i) => `<tr><td>${esc(i.name)}</td><td class="num">${i.quantity}</td><td class="num">${vnd(i.amount_vnd)}</td></tr>`).join("");
      const f = o.fulfillment || {};
      const tl = (o.timeline || []).map((t) => `<li><b>${esc(fmtDateTime(t.at))}</b> ${esc(t.note || t.status)}</li>`).join("");
      const statusOpts = Object.entries(ORDER_STATUS_LABELS)
        .map(([k, lbl]) => `<option value="${k}"${o.status === k ? " selected" : ""}>${esc(lbl)}</option>`)
        .join("");
      const payOpts = Object.entries(PAYMENT_LABELS)
        .map(([k, lbl]) => `<option value="${k}"${o.payment_status === k ? " selected" : ""}>${esc(lbl)}</option>`)
        .join("");
      return `<div class="d-detail-grid">
        <div><h4>Sản phẩm</h4><table class="d-mini"><tbody>${items}</tbody></table>
          <p>Tổng <b>${vnd(o.total_vnd)}</b> · Đã trả <b>${vnd(o.paid_vnd)}</b>${o.refunded_vnd ? ` · Đã hoàn <b>${vnd(o.refunded_vnd)}</b>` : ""}</p></div>
        <div><h4>Nhận hàng</h4><p>${esc(r.fulfil)}${f.address ? `<br />${esc(f.address)}` : ""}${f.window_label ? `<br />${esc(fmtDate(f.scheduled_date))} · ${esc(f.window_label)}` : ""}${o.period ? `<br />Thời hạn: ${esc(fmtDate(o.period.start_date))} → ${esc(fmtDate(o.period.end_date))}` : ""}</p></div>
        ${tl ? `<div><h4>Lịch sử</h4><ul class="d-timeline">${tl}</ul></div>` : ""}
      </div>
      <div class="d-edit-box">
        <h4>Cập nhật trạng thái đơn (Demo)</h4>
        <form class="d-edit-form" data-edit-kind="order" data-edit-code="${esc(r.code)}">
          <label class="d-edit-field"><span>Trạng thái đơn</span><select name="status">${statusOpts}</select></label>
          <label class="d-edit-field"><span>Thanh toán</span><select name="payment_status">${payOpts}</select></label>
          <button class="d-edit-save" type="submit">Lưu đơn hàng</button>
          <span class="d-edit-msg" data-edit-msg></span>
        </form>
      </div>`;
    }
    const det = Object.entries(o.details || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
    const bOpts = Object.entries(BOOKING_STATUS_LABELS)
      .map(([k, lbl]) => `<option value="${k}"${o.status === k ? " selected" : ""}>${esc(lbl)}</option>`)
      .join("");
    return `<div class="d-detail-grid">
      <div><h4>Lịch hẹn</h4><p>${esc(r.service)}<br />${esc(fmtDateTime(o.start_at))} → ${esc(fmtDateTime(o.end_at))}<br />${esc(locName(o.location_id))} · ${esc(r.staff)}${o.reschedule_count ? `<br />Đã đổi lịch ${o.reschedule_count} lần` : ""}</p></div>
      ${det ? `<div><h4>Chi tiết</h4><table class="d-mini"><tbody>${det}</tbody></table></div>` : ""}
    </div>
    <div class="d-edit-box">
      <h4>Cập nhật trạng thái lịch (Demo)</h4>
      <form class="d-edit-form" data-edit-kind="booking" data-edit-code="${esc(r.code)}">
        <label class="d-edit-field"><span>Trạng thái lịch</span><select name="status">${bOpts}</select></label>
        <button class="d-edit-save" type="submit">Lưu lịch hẹn</button>
        <span class="d-edit-msg" data-edit-msg></span>
      </form>
    </div>`;
  }

  // ------------------------------------------------------------------ sự kiện
  root.querySelectorAll("[data-tab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.tab = btn.dataset.tab;
      syncTabs();
      $("[data-filter-status]", root).value = "";
      fillSelects();
      renderTable();
    }),
  );
  ["input", "change"].forEach((ev) => root.querySelector(".d-filters").addEventListener(ev, renderTable));
  $(".d-table tbody", root).addEventListener("click", (e) => {
    const tr = e.target.closest("tr.d-row");
    if (!tr) return;
    const code = tr.dataset.code;
    state.open.has(code) ? state.open.delete(code) : state.open.add(code);
    renderTable();
  });
  $(".d-table tbody", root).addEventListener("submit", async (e) => {
    const form = e.target.closest(".d-edit-form");
    if (!form) return;
    e.preventDefault();
    const kind = form.dataset.editKind;
    const code = form.dataset.editCode;
    const btn = form.querySelector(".d-edit-save");
    const msg = form.querySelector("[data-edit-msg]");
    const fd = new FormData(form);
    btn.disabled = true;
    msg.classList.remove("is-err");
    msg.textContent = "Đang lưu…";
    try {
      if (kind === "order") {
        const row = state.orders.find((x) => x.code === code);
        if (!row) throw new Error("Không tìm thấy đơn hàng");
        const nextStatus = String(fd.get("status"));
        const nextPay = String(fd.get("payment_status"));
        const total = Number(row.raw.total_vnd || 0);
        const paid = nextPay === "paid" ? total : nextPay === "partial" ? Math.round(total / 2) : 0;
        const updated = {
          ...row.raw,
          status: nextStatus,
          status_label: ORDER_STATUS_LABELS[nextStatus] || nextStatus,
          payment_status: nextPay,
          paid_vnd: paid,
          amount_due_vnd: Math.max(0, total - paid),
          timeline: [
            ...(row.raw.timeline || []),
            {
              at: state.now || new Date().toISOString(),
              status: nextStatus,
              note: `Quản lý cập nhật: ${ORDER_STATUS_LABELS[nextStatus] || nextStatus} (${PAYMENT_LABELS[nextPay] || nextPay})`,
            },
          ],
        };
        await savePatch({ orders: [updated] });
      } else if (kind === "booking") {
        const row = state.bookings.find((x) => x.code === code);
        if (!row) throw new Error("Không tìm thấy lịch hẹn");
        const nextStatus = String(fd.get("status"));
        const updated = {
          ...row.raw,
          status: nextStatus,
          status_label: BOOKING_STATUS_LABELS[nextStatus] || nextStatus,
        };
        await savePatch({ bookings: [updated] });
      } else if (kind === "product") {
        const row = state.products.find((x) => x.code === code);
        if (!row) throw new Error("Không tìm thấy sản phẩm");
        const nextStock = { ...row.raw.stock };
        for (const [k, v] of fd.entries()) {
          if (k.startsWith("stock:")) nextStock[k.slice(6)] = Math.max(0, Number.parseInt(String(v), 10) || 0);
        }
        await savePatch({ products: [{ ...row.raw, stock: nextStock }] });
      }
      await load();
      const afterMsg = root.querySelector(`.d-edit-form[data-edit-code="${CSS.escape(code)}"] [data-edit-msg]`);
      if (afterMsg) afterMsg.textContent = "Đã lưu ✓";
    } catch (err) {
      msg.classList.add("is-err");
      msg.textContent = `Lỗi: ${err.message}`;
    } finally {
      btn.disabled = false;
    }
  });
  $("[data-refresh]", root).addEventListener("click", load);
  $("[data-auto]", root).addEventListener("change", startAutoRefresh);

  syncAuthUI();
})();
