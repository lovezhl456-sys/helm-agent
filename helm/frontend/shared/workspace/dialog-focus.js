// 原生模态框边界处，避免 Tab 跳到浏览器地址栏。
(() => {
  function tabStops(root) {
    const items = root.querySelectorAll("a[href],button,input,select,textarea,summary,iframe,[tabindex]");
    const stops = [];
    for (const el of items) {
      if (el.tabIndex < 0 || el.matches(":disabled") || el.closest("[inert]") ||
          !el.getClientRects().length || el.ownerDocument.defaultView.getComputedStyle(el).visibility !== "visible") continue;
      // Agent 的同源资源编辑器和外层返回按钮构成一个键盘循环。
      if (el.tagName === "IFRAME" && el.contentDocument) stops.push(...tabStops(el.contentDocument));
      else stops.push(el);
    }
    return stops;
  }
  document.addEventListener("keydown", event => {
    if (event.defaultPrevented || event.key !== "Tab" || event.ctrlKey || event.altKey || event.metaKey || event.isComposing) return;
    // 编辑器自己的弹窗优先，关闭后再回到外层模态框。
    const dialog = event.target.closest?.("dialog:modal") || window.frameElement?.closest("dialog:modal");
    if (!dialog) return;
    const stops = tabStops(dialog);
    const start = stops[0], end = stops.at(-1);
    if (!start) { event.preventDefault(); return; }
    if (event.target === (event.shiftKey ? start : end) || event.target === dialog) {
      event.preventDefault();
      (event.shiftKey ? end : start).focus();
    }
  });
})();
