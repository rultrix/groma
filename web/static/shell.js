/* Groma 壳脚本（全站唯一外链 JS，零依赖零框架）。
   管三件事：侧栏 Chrome 式收起/展开、Ctrl+\（Cmd+\）快捷键、收起状态的 localStorage 记忆。
   约定：任何一步失败都安静退出——控件缺失或存储不可用时，壳退化为纯 HTML 照常可用，
   不能因为脚本报错把页面拖垮。 */
(function () {
  /* 双提交护栏：整页提交后禁用本表单的提交按钮，连点不会写两次。
     只认 submit、只动按钮；没有脚本时行为完全不变。 */
  document.addEventListener("submit", function (event) {
    var form = event.target;
    if (!form || form.tagName !== "FORM") return;
    var buttons = form.querySelectorAll('button[type="submit"], input[type="submit"]');
    for (var i = 0; i < buttons.length; i++) {
      buttons[i].disabled = true;
    }
  }, true);
})();

(function () {
  var STORAGE_KEY = "groma_sidebar_collapsed";

  var rail = document.getElementById("sidebar");
  if (!rail) return;
  var collapseBtn = document.getElementById("collapseBtn");
  var topbarToggle = document.getElementById("topbarToggle");
  var topbarBrand = document.getElementById("topbarBrand");

  function applyCollapsed(collapsed) {
    rail.classList.toggle("collapsed", collapsed);
    if (topbarToggle) topbarToggle.classList.toggle("active", collapsed);
    if (topbarBrand) topbarBrand.classList.toggle("visible", collapsed);
  }

  function setCollapsed(collapsed) {
    applyCollapsed(collapsed);
    try {
      window.localStorage.setItem(STORAGE_KEY, collapsed ? "1" : "0");
    } catch (err) {
      /* 隐私模式等场景存储会抛：记忆失败不拦交互，这次不记而已。 */
    }
  }

  function toggleSidebar() {
    setCollapsed(!rail.classList.contains("collapsed"));
  }

  try {
    if (window.localStorage.getItem(STORAGE_KEY) === "1") {
      applyCollapsed(true);
    }
  } catch (err) {
    /* 读不到记忆就按展开渲染。 */
  }

  if (collapseBtn) collapseBtn.addEventListener("click", toggleSidebar);
  if (topbarToggle) topbarToggle.addEventListener("click", toggleSidebar);
  window.addEventListener("keydown", function (e) {
    if ((e.ctrlKey || e.metaKey) && e.key === "\\") {
      e.preventDefault();
      toggleSidebar();
    }
  });

  /* 复制反馈 + Toast：命令/ID/SHA 块（.cmd-copy[data-copy]）的一键复制。
     委托在 document 上——页面里出现多少个复制钮都不用再接线；
     剪贴板 API 不可用（非安全上下文等）就退化为只报原文，不让按钮哑掉。 */
  var toast = document.getElementById("toast");
  var toastTimer = null;

  function showToast(message) {
    if (!toast) return;
    toast.textContent = message;
    toast.classList.add("show");
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () { toast.classList.remove("show"); }, 1800);
  }

  function copyText(text) {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(
        function () { showToast("已复制：" + text); },
        function () { showToast(text); }
      );
    } else {
      showToast(text);
    }
  }

  document.addEventListener("click", function (e) {
    var target = e.target;
    var btn = target && target.closest ? target.closest(".cmd-copy") : null;
    if (btn) copyText(btn.getAttribute("data-copy") || "");
  });
})();
