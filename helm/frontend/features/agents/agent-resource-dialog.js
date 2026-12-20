(() => {
  "use strict";
  const dialog = document.getElementById("ag-resource-dialog");
  const back = document.getElementById("ag-resource-return");
  const status = document.getElementById("ag-resource-status");
  const body = document.getElementById("ag-resource-body");
  let current;
  async function close() {
    if (!current || back.disabled) return;
    back.disabled = true;
    const {frame, opener, scroll, refresh} = current;
    frame.inert = true;
    try {
      const beforeClose = frame.contentDocument && frame.contentWindow.modelUIResourceBeforeClose;
      if (beforeClose && (await beforeClose()) === false) return;
      let next = opener;
      try {
        next = await refresh();
      } catch (error) {
        WorkspaceUI.toast("资源列表刷新失败：" + error.message);
      }
      current = null;
      dialog.close();
      body.replaceChildren();
      document.getElementById("config-side").scrollTop = scroll;
      next.focus({preventScroll:true});
    } catch (error) {
      status.textContent = error.message;
      status.hidden = false;
    } finally {
      back.disabled = false;
      frame.inert = false;
    }
  }
  back.onclick = close;
  dialog.addEventListener("cancel", event => { event.preventDefault(); void close(); });
  window.openAgentResourceEditor = (opener, kind, name, href, refresh) => {
    if (current) return;
    const frame = document.createElement("iframe");
    document.getElementById("ag-resource-title").textContent = "编辑" + kind;
    document.getElementById("ag-resource-name").textContent = name;
    status.textContent = "正在打开编辑器…";
    status.hidden = false;
    dialog.dataset.canvas = String(kind === "业务流程");
    frame.title = kind + "编辑器 · " + name;
    const target = new URL(href, location.href);
    target.searchParams.set("embed", "agent");
    frame.src = target.href;
    frame.style.visibility = "hidden";
    frame.onload = () => {
      frame.style.visibility = "";
      status.hidden = true;
      const child = frame.contentDocument;
      if (!child) return;
      child.documentElement.dataset.agentResource = "";
      child.addEventListener("keydown", event => {
        if (event.key !== "Escape" || event.defaultPrevented || child.querySelector("dialog[open]")) return;
        event.preventDefault();
        void close();
      });
    };
    current = {opener, frame, refresh, scroll:document.getElementById("config-side").scrollTop};
    body.replaceChildren(frame);
    dialog.showModal();
    back.focus();
  };
})();
