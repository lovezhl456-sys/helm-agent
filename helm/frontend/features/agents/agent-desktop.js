(() => {
  "use strict";
  const scroller = document.getElementById("config-side");
  const jumps = document.querySelector(".ag-section-nav");
  jumps.addEventListener("click", event => {
    const button = event.target.closest("button[aria-controls]");
    if (!button) return;
    const section = document.getElementById(button.getAttribute("aria-controls"));
    if (section.tagName === "DETAILS") section.open = true;
    const top = section.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
    scroller.scrollTop = top - 12;
    section.querySelector("summary, h2, textarea")?.focus({preventScroll:true});
  });

  const input = document.getElementById("chat-input");
  const send = document.getElementById("send-turn");
  const modifier = /Mac/i.test(navigator.platform) ? "⌘" : "Ctrl";
  document.getElementById("send-shortcut").textContent = modifier + " + Enter 发送";
  input.setAttribute("aria-keyshortcuts", "Control+Enter Meta+Enter");
  input.addEventListener("keydown", event => {
    if (event.key !== "Enter" || !(event.metaKey || event.ctrlKey) || event.isComposing) return;
    event.preventDefault();
    if (!event.repeat && !send.disabled) input.form.requestSubmit(send);
  });

  const divider = document.getElementById("ag-divider");
  const columns = divider.parentElement;
  const configPane = divider.previousElementSibling;
  const defaultShare = 1.3 / 2.3;
  const storageKey = "model-ui.agent-config-width";
  let share = defaultShare;
  let drag = null;
  try {
    const saved = Number(localStorage.getItem(storageKey));
    if (saved > 0 && saved < 1) share = saved;
  } catch {}

  function limits() {
    const style = getComputedStyle(columns);
    const available = columns.clientWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight) - divider.offsetWidth;
    return {available, min:Math.min(408, available * .52), max:available - Math.min(350, available * .46)};
  }
  function resize(remember = false) {
    if (!divider.offsetWidth) return;
    const {available,min,max} = limits();
    const width = Math.max(min, Math.min(max, share * available));
    columns.style.setProperty("--ag-config-width", width + "px");
    const percent = value => String(Math.round(value / available * 100));
    divider.setAttribute("aria-valuemin", percent(min));
    divider.setAttribute("aria-valuemax", percent(max));
    divider.setAttribute("aria-valuenow", percent(width));
    if (remember) {
      share = width / available;
      try { localStorage.setItem(storageKey, String(share)); } catch {}
    }
  }
  new ResizeObserver(() => resize()).observe(columns);
  divider.addEventListener("pointerdown", event => {
    if (!event.isPrimary || event.button !== 0) return;
    drag = {id:event.pointerId, x:event.clientX, width:configPane.getBoundingClientRect().width, share};
    divider.setPointerCapture(event.pointerId);
    divider.dataset.dragging = "";
    divider.focus({preventScroll:true});
  });
  divider.addEventListener("pointermove", event => {
    if (drag?.id !== event.pointerId) return;
    share = (drag.width + event.clientX - drag.x) / limits().available;
    resize();
  });
  divider.addEventListener("lostpointercapture", () => {
    if (!drag) return;
    drag = null;
    delete divider.dataset.dragging;
    resize(true);
  });
  divider.addEventListener("pointercancel", () => { if (drag) share = drag.share; });
  function restore() { share = defaultShare; resize(true); }
  divider.addEventListener("dblclick", restore);
  divider.addEventListener("keydown", event => {
    const {available,min,max} = limits();
    const current = configPane.getBoundingClientRect().width;
    const widths = {ArrowLeft:current-24, ArrowRight:current+24, Home:min, End:max};
    if (event.key === "Enter") restore();
    else if (Object.hasOwn(widths, event.key)) { share = widths[event.key] / available; resize(true); }
    else return;
    event.preventDefault();
  });
})();
