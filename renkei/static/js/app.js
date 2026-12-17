// RenkeiNavi — 依存ライブラリなしの小さなスクリプト
(function () {
  "use strict";
  var csrf = (document.querySelector('meta[name="csrf"]') || {}).content || "";

  // モバイルのメニュー開閉
  document.addEventListener("click", function (e) {
    var t = e.target.closest("[data-toggle-nav]");
    if (t) { document.body.classList.toggle("nav-open"); e.preventDefault(); return; }
    if (document.body.classList.contains("nav-open") && !e.target.closest(".side")) {
      document.body.classList.remove("nav-open");
    }
  });

  // 確認ダイアログ
  document.addEventListener("submit", function (e) {
    var f = e.target;
    var msg = f.getAttribute("data-confirm");
    if (msg && !window.confirm(msg)) { e.preventDefault(); return; }
    // CSRF トークンを自動付与
    if ((f.getAttribute("method") || "").toLowerCase() === "post" && !f.querySelector('input[name="_csrf"]')) {
      var i = document.createElement("input");
      i.type = "hidden"; i.name = "_csrf"; i.value = csrf; f.appendChild(i);
    }
  }, true);

  // 一覧の全選択
  document.addEventListener("change", function (e) {
    var t = e.target;
    if (t.matches("[data-check-all]")) {
      var name = t.getAttribute("data-check-all");
      document.querySelectorAll('input[name="' + name + '"]').forEach(function (c) { c.checked = t.checked; });
    }
  });

  // 連携先のインクリメンタル検索（datalist）
  document.querySelectorAll("input[data-facility-search]").forEach(function (inp) {
    var hidden = document.getElementById(inp.getAttribute("data-facility-search"));
    var list = document.createElement("datalist");
    list.id = "dl-" + Math.random().toString(36).slice(2);
    document.body.appendChild(list);
    inp.setAttribute("list", list.id);
    var timer = null, cache = Object.create(null);
    inp.addEventListener("input", function () {
      clearTimeout(timer);
      var q = inp.value.trim();
      if (hidden) {
        hidden.value = cache[q] || "";
      }
      if (q.length < 1 || cache[q]) return;
      timer = setTimeout(function () {
        fetch("/facilities/search.json?q=" + encodeURIComponent(q), { credentials: "same-origin" })
          .then(function (r) { return r.json(); })
          .then(function (rows) {
            list.innerHTML = "";
            rows.forEach(function (r) {
              var o = document.createElement("option");
              o.value = r.label; list.appendChild(o); cache[r.label] = r.id;
            });
            if (hidden && cache[inp.value.trim()]) hidden.value = cache[inp.value.trim()];
          });
      }, 200);
    });
    inp.addEventListener("change", function () {
      if (hidden) hidden.value = cache[inp.value.trim()] || hidden.value;
    });
  });

  // 印刷ボタン
  document.querySelectorAll("[data-print]").forEach(function (b) {
    b.addEventListener("click", function () { window.print(); });
  });

  // 状態によって入力欄の表示切替（data-show-when="field=value1,value2"）
  function applyShow() {
    document.querySelectorAll("[data-show-when]").forEach(function (el) {
      var spec = el.getAttribute("data-show-when").split("=");
      var src = document.querySelector('[name="' + spec[0] + '"]');
      if (!src) return;
      var vals = spec[1].split(",");
      el.style.display = vals.indexOf(src.value) >= 0 ? "" : "none";
    });
  }
  document.addEventListener("change", applyShow);
  applyShow();
})();
