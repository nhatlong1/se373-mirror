/* Reusable KV-cache estimator for the teaching workspace.
   Formula (standard transformer KV cache):
     bytes/token = 2 (K and V) * layers * kv_heads * head_dim * bytes_per_value
     total       = bytes/token * context_tokens * concurrent_sequences
   This is an estimate: it ignores allocator alignment, attention implementation
   overhead, and any shared prefix caching. It is meant to build intuition, not
   to size production hardware. */
(function () {
  "use strict";

  var UNITS = [
    { limit: 1024, label: "B" },
    { limit: 1024 * 1024, label: "KB" },
    { limit: 1024 * 1024 * 1024, label: "MB" },
    { limit: Infinity, label: "GB" },
  ];

  function formatBytes(bytes) {
    var value = bytes;
    for (var i = 0; i < UNITS.length; i += 1) {
      if (value < UNITS[i].limit || i === UNITS.length - 1) {
        var scaled = value / (i === 0 ? 1 : Math.pow(1024, i));
        return scaled.toFixed(scaled >= 100 ? 0 : scaled >= 10 ? 1 : 2) + " " + UNITS[i].label;
      }
    }
    return bytes + " B";
  }

  function readNumber(root, key, fallback) {
    var el = root.querySelector('[data-kv="' + key + '"]');
    var value = el ? Number(el.value) : NaN;
    return Number.isFinite(value) && value > 0 ? value : fallback;
  }

  function update(root) {
    var layers = readNumber(root, "layers", 32);
    var heads = readNumber(root, "heads", 8);
    var headDim = readNumber(root, "headDim", 128);
    var tokens = readNumber(root, "tokens", 8000);
    var sequences = readNumber(root, "sequences", 1);
    var bytesEl = root.querySelector('[data-kv="bytes"]');
    var bytes = bytesEl ? Number(bytesEl.value) : 2;

    var perToken = 2 * layers * heads * headDim * bytes;
    var total = perToken * tokens * sequences;

    var out = root.querySelector("[data-kv-output]");
    if (!out) return;
    out.innerHTML =
      "KV cache / token: <strong>" + formatBytes(perToken) + "</strong><br />" +
      "Một sequence " + tokens.toLocaleString("vi-VN") + " token: <strong>" + formatBytes(perToken * tokens) + "</strong><br />" +
      "Tổng " + sequences + " sequence song song: <strong>" + formatBytes(total) + "</strong>";
  }

  function init() {
    document.querySelectorAll("[data-kv-calc]").forEach(function (root) {
      root.addEventListener("input", function () { update(root); });
      root.addEventListener("change", function () { update(root); });
      update(root);
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();