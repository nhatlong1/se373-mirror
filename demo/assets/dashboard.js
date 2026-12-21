// Bảng quản lý đơn hàng & lịch hẹn cho website demo (chỉ đọc).
// Đọc dữ liệu từ API giả lập của doanh nghiệp qua proxy của demo/serve.mjs:
//   GET <data-api>/meta   -> /meta
//   GET <data-api>/state  -> /_admin/state  (orders, bookings, now)
(() => {
  const root = document.querySelector("[data-dashboard]");
  const API = root.dataset.api;
  const REFRESH_MS = 5000;

  const $ = (sel, el = document) => el.querySelector(sel);
  const esc = (v) =>
    String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const vnd = (n) => (typeof n === "number" ? n.toLocaleString("vi-VN") + "đ" : "–");
  const pad = (n) => String(n).padStart(2, "0");
  // Hiển thị đúng giờ ghi trong dữ liệu (đã có múi giờ doanh nghiệp), không đổi theo máy xem.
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
    pending: "warn", processing: "warn", delivering: "warn", pending_approval: "warn",
    confirmed: "info", active: "ok", completed: "ok",
    cancelled: "bad", failed: "bad", no_show: "bad", expired: "mute", refunded: "purple",
  };
  const badge = (status, label) => `<span class="d-badge d-${TONE[status] || "mute"}">${esc(label || status)}</span>`;

  const state = { meta: null, now: null, orders: [], bookings: [], seen: null, tab: "orders", open: new Set() };

  const locName = (id) => state.meta?.locations?.find((l) => l.id === id)?.name ?? id ?? "–";

  // ------------------------------------------------------------------ chuẩn hoá bản ghi
  const orderRow = (o) => {
    const f = o.fulfillment || {};
    const date = f.scheduled_date || o.period?.start_date || "";
    const created = o.timeline?.[0]?.at || "";
    const content = (o.items || []).filter((i) => i.amount_vnd >= 0 && !/^Phí /.test(i.name)).map((i) => (i.quantity > 1 ? `${i.quantity} × ${i.name}` : i.name));
    return {
      raw: o, code: o.code, status: o.status, label: o.status_label,
      name: o.customer?.full_name || "–", phone: o.customer?.phone || "", member: o.customer?.member_code || "",
      content: content.join(", ") || "–", loc: f.location_id, date, created,
      when: f.window_label ? `${fmtDate(date)} · ${f.window_label}` : o.period ? `${fmtDate(o.period.start_date)} → ${fmtDate(o.period.end_date)}` : fmtDate(date),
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
      service: b.service_label || b.service_id, sub: b.service_id === "class" ? detailMain : "",
      start: b.start_at, loc: b.location_id, staff: b.resource_name || "–", fee: b.fee_vnd, deposit: b.deposit_vnd,
    };
  };

  // ------------------------------------------------------------------ tải dữ liệu
  async function load() {
    try {
      if (!state.meta) state.meta = await fetch(`${API}/meta`).then(ok);
      const snap = await fetch(`${API}/state`).then(ok);
      state.now = snap.now;
      state.orders = (snap.orders || []).map(orderRow);
      state.bookings = (snap.bookings || []).map(bookingRow);
      const codes = new Set([...state.orders, ...state.bookings].map((r) => r.code));
      if (!state.seen) state.seen = codes; // lần đầu: mọi bản ghi là cũ
      $(".d-error", root).hidden = true;
      $(".d-body", root).hidden = false;
      render();
      $("[data-updated]", root).textContent = new Date().toLocaleTimeString("vi-VN");
    } catch (err) {
      $(".d-error", root).hidden = false;
      $(".d-body", root).hidden = state.orders.length === 0;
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
    root.querySelectorAll("[data-biz]").forEach((el) => (el.textContent = name));
    $("[data-now]", root).textContent = fmtDateTime(state.now);
    renderKpis();
    fillSelects();
    renderTable();
  }

  function renderKpis() {
    const today = dayKey(state.now);
    const live = state.orders.filter((o) => !["cancelled", "refunded", "failed", "expired"].includes(o.status));
    const revenue = state.orders.reduce((s, o) => s + (o.paid || 0) - (o.refunded || 0), 0);
    const upcoming = state.bookings.filter((b) => b.status === "confirmed" && b.start >= state.now);
    const todayB = state.bookings.filter((b) => b.status !== "cancelled" && dayKey(b.start) === today);
    const isGym = state.orders.some((o) => o.raw.period);
    const waiting = isGym
      ? state.orders.filter((o) => o.status === "active").length
      : state.orders.filter((o) => ["pending", "confirmed", "processing", "delivering"].includes(o.status)).length;
    const cards = [
      ["Đơn hàng", state.orders.length, `${live.length} đơn còn hiệu lực`],
      [isGym ? "Gói đang hoạt động" : "Đơn đang xử lý", waiting, isGym ? "hội viên đang tập" : "chờ xác nhận, cắm hoa, giao"],
      ["Đã thu", vnd(revenue), "sau khi trừ tiền hoàn"],
      ["Lịch sắp tới", upcoming.length, `${todayB.length} lịch trong hôm nay`],
    ];
    $(".d-kpis", root).innerHTML = cards
      .map(([t, v, s]) => `<div class="d-kpi"><span>${t}</span><b>${esc(v)}</b><small>${esc(s)}</small></div>`)
      .join("");
    $("[data-count-orders]", root).textContent = state.orders.length;
    $("[data-count-bookings]", root).textContent = state.bookings.length;
  }

  function fillSelects() {
    const rows = state.tab === "orders" ? state.orders : state.bookings;
    const sel = $("[data-filter-status]", root);
    const cur = sel.value;
    const labels = new Map();
    rows.forEach((r) => labels.set(r.label, r.status));
    sel.innerHTML = `<option value="">Tất cả trạng thái</option>` + [...labels.keys()].sort().map((l) => `<option${l === cur ? " selected" : ""}>${esc(l)}</option>`).join("");
    const lsel = $("[data-filter-loc]", root);
    const lcur = lsel.value;
    lsel.innerHTML = `<option value="">Tất cả chi nhánh</option>` + (state.meta?.locations || []).map((l) => `<option value="${esc(l.id)}"${l.id === lcur ? " selected" : ""}>${esc(l.name)}</option>`).join("");
  }

  function filtered() {
    const q = $("[data-search]", root).value.trim().toLowerCase();
    const st = $("[data-filter-status]", root).value;
    const loc = $("[data-filter-loc]", root).value;
    const when = $("[data-filter-when]", root).value;
    const today = dayKey(state.now);
    const rows = state.tab === "orders" ? state.orders : state.bookings;
    return rows.filter((r) => {
      if (st && r.label !== st) return false;
      if (loc && r.loc !== loc) return false;
      if (q && ![r.code, r.name, r.phone, r.member, r.content, r.service, r.sub, r.staff].some((v) => (v || "").toLowerCase().includes(q))) return false;
      const d = state.tab === "orders" ? r.date : dayKey(r.start);
      if (when === "today" && d !== today) return false;
      if (when === "future" && !(d >= today)) return false;
      if (when === "past" && !(d < today)) return false;
      return true;
    });
  }

  function renderTable() {
    const isOrders = state.tab === "orders";
    let rows = filtered();
    rows = rows.sort((a, b) => {
      const na = !state.seen.has(a.code), nb = !state.seen.has(b.code);
      if (na !== nb) return na ? -1 : 1; // bản ghi mới tạo trong lúc demo lên đầu
      if (isOrders) return (b.created || b.code).localeCompare(a.created || a.code);
      // lịch sắp tới: gần nhất lên trước; còn lại: mới nhất lên trước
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

  function detail(r, isOrders) {
    const o = r.raw;
    if (isOrders) {
      const items = (o.items || []).map((i) => `<tr><td>${esc(i.name)}</td><td class="num">${i.quantity}</td><td class="num">${vnd(i.amount_vnd)}</td></tr>`).join("");
      const f = o.fulfillment || {};
      const tl = (o.timeline || []).map((t) => `<li><b>${esc(fmtDateTime(t.at))}</b> ${esc(t.note || t.status)}</li>`).join("");
      return `<div class="d-detail-grid">
        <div><h4>Sản phẩm</h4><table class="d-mini"><tbody>${items}</tbody></table>
          <p>Tổng <b>${vnd(o.total_vnd)}</b> · Đã trả <b>${vnd(o.paid_vnd)}</b>${o.refunded_vnd ? ` · Đã hoàn <b>${vnd(o.refunded_vnd)}</b>` : ""}</p></div>
        <div><h4>Nhận hàng</h4><p>${esc(r.fulfil)}${f.address ? `<br />${esc(f.address)}` : ""}${f.window_label ? `<br />${esc(fmtDate(f.scheduled_date))} · ${esc(f.window_label)}` : ""}${o.period ? `<br />Thời hạn: ${esc(fmtDate(o.period.start_date))} → ${esc(fmtDate(o.period.end_date))}` : ""}</p></div>
        ${tl ? `<div><h4>Lịch sử</h4><ul class="d-timeline">${tl}</ul></div>` : ""}
      </div>`;
    }
    const det = Object.entries(o.details || {}).map(([k, v]) => `<tr><td>${esc(k)}</td><td>${esc(v)}</td></tr>`).join("");
    return `<div class="d-detail-grid">
      <div><h4>Lịch hẹn</h4><p>${esc(r.service)}<br />${esc(fmtDateTime(o.start_at))} → ${esc(fmtDateTime(o.end_at))}<br />${esc(locName(o.location_id))} · ${esc(r.staff)}${o.reschedule_count ? `<br />Đã đổi lịch ${o.reschedule_count} lần` : ""}</p></div>
      ${det ? `<div><h4>Chi tiết</h4><table class="d-mini"><tbody>${det}</tbody></table></div>` : ""}
    </div>`;
  }

  // ------------------------------------------------------------------ sự kiện
  root.querySelectorAll("[data-tab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      state.tab = btn.dataset.tab;
      root.querySelectorAll("[data-tab]").forEach((b) => b.setAttribute("aria-selected", String(b === btn)));
      $("[data-filter-status]", root).value = "";
      $("[data-search]", root).placeholder = state.tab === "orders" ? "Tìm mã đơn, tên, SĐT, sản phẩm…" : "Tìm mã lịch, tên, SĐT, lớp, HLV…";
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
  $("[data-refresh]", root).addEventListener("click", load);
  let timer = setInterval(load, REFRESH_MS);
  $("[data-auto]", root).addEventListener("change", (e) => {
    clearInterval(timer);
    if (e.target.checked) timer = setInterval(load, REFRESH_MS);
  });

  load();
})();
