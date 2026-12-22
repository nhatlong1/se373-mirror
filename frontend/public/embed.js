/*!
 * BizCare – mã nhúng chat widget (de_tai_03 §1.5, §5.b; BizCare §5.2, §6).
 *
 * Doanh nghiệp dán 1 dòng vào website (trong <head> hoặc trước </body>):
 *   <script src="http://localhost:3000/embed.js" data-workspace-id="moc-mien-florist" data-public-key="pk_live_moc_mien_florist_98f12" async></script>
 *
 * File này sẽ:
 *   1. Đọc workspace_id, public_key và hostname của trang nhúng (host_domain).
 *   2. Tạo iframe trỏ tới <địa chỉ widget>/widget?workspace_id=...&public_key=...&host_domain=...
 *   3. Nghe widget báo đóng/mở (postMessage) để co iframe về cỡ nút tròn hoặc mở ra.
 *   4. Màn hình hẹp (< 480px): mở toàn màn hình và báo cho widget biết để bỏ lề, bỏ bo góc.
 *
 * Chỉ dùng public key và workspace_id công khai, tuyệt đối không chứa secret key.
 */
(function () {
  "use strict";

  var IFRAME_ID = "bizcare-chat-widget";
  var EVENTS = {
    EXPAND: "BIZCARE_WIDGET_EXPAND", // widget → trang: khung chat đang mở
    MINIMIZE: "BIZCARE_WIDGET_MINIMIZE", // widget → trang: khung chat đã thu nhỏ
    LAYOUT: "BIZCARE_HOST_LAYOUT" // trang → widget: { fullscreen: true/false }
  };
  // Kích thước iframe = phần nhìn thấy + lề 16px mỗi bên (để bóng đổ không bị cắt)
  var MINIMIZED = { width: 88, height: 88 }; // nút tròn 56px
  var EXPANDED = { width: 432, height: 672 }; // khung chat tối đa 400 x 640
  var FULLSCREEN_MAX_WIDTH = 479; // màn hình < 480px thì mở toàn màn hình

  // Dán 2 lần (hoặc file chạy lại) thì bỏ qua
  if (window.__BIZCARE_WIDGET_LOADED__ || document.getElementById(IFRAME_ID)) return;

  // currentScript chỉ đọc được ngay lúc file đang chạy; dự phòng bằng cách tìm thẻ script
  var script =
    document.currentScript ||
    document.querySelector('script[src*="embed.js"][data-workspace-id]');
  var workspaceId = script && script.getAttribute("data-workspace-id");
  var publicKey = (script && script.getAttribute("data-public-key")) || "";

  if (!script || !script.src || !workspaceId) {
    console.warn("[BizCare] Không nhúng được widget: thẻ <script> cần có src và data-workspace-id.");
    return;
  }
  window.__BIZCARE_WIDGET_LOADED__ = true;

  var hostDomain = window.location.hostname || "localhost";
  var widgetOrigin = new URL(script.src, window.location.href).origin;
  var iframe = document.createElement("iframe");
  iframe.id = IFRAME_ID;
  iframe.title = "Chat hỗ trợ khách hàng";
  iframe.allow = "clipboard-write";

  var targetSrc = widgetOrigin + "/widget?workspace_id=" + encodeURIComponent(workspaceId);
  if (publicKey) {
    targetSrc += "&public_key=" + encodeURIComponent(publicKey);
  }
  targetSrc += "&host_domain=" + encodeURIComponent(hostDomain);
  iframe.src = targetSrc;

  var style = iframe.style;
  style.position = "fixed";
  style.right = "0";
  style.bottom = "0";
  style.border = "0";
  style.margin = "0";
  style.padding = "0";
  style.maxWidth = "100%";
  style.maxHeight = "100%";
  style.background = "transparent";
  style.colorScheme = "normal"; // trang dùng chế độ tối thì trình duyệt không tô nền đặc cho iframe
  style.zIndex = "2147483000";

  var expanded = false;
  var fullscreen = false;

  function applyLayout() {
    fullscreen = expanded && window.innerWidth <= FULLSCREEN_MAX_WIDTH;
    var size = expanded ? EXPANDED : MINIMIZED;
    style.top = fullscreen ? "0" : "auto";
    style.left = fullscreen ? "0" : "auto";
    style.width = fullscreen ? "100%" : size.width + "px";
    style.height = fullscreen ? "100%" : size.height + "px";
    if (iframe.contentWindow) {
      iframe.contentWindow.postMessage({ type: EVENTS.LAYOUT, fullscreen: fullscreen }, widgetOrigin);
    }
  }

  window.addEventListener("message", function (event) {
    // Chỉ tin tin nhắn đến từ đúng iframe widget của mình
    if (event.origin !== widgetOrigin || event.source !== iframe.contentWindow) return;
    var type = event.data && event.data.type;
    if (type === EVENTS.EXPAND) expanded = true;
    else if (type === EVENTS.MINIMIZE) expanded = false;
    else return;
    applyLayout();
  });

  // Xoay màn hình / đổi cỡ cửa sổ: vượt ngưỡng 480px thì đổi bố cục
  window.addEventListener("resize", function () {
    if (fullscreen !== (expanded && window.innerWidth <= FULLSCREEN_MAX_WIDTH)) applyLayout();
  });

  applyLayout();

  function mount() {
    document.body.appendChild(iframe);
  }
  if (document.body) mount();
  else document.addEventListener("DOMContentLoaded", mount);
})();
