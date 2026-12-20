// 资源编辑页共用权限提示。实际授权仍由服务端逐次检查。
(() => {
  "use strict";
  // 与 AgentTemplate.ID 保持一致。查看现有公共模板使用工作流的查看权限。
  const templateId = "ae000008-0000-4000-8000-000000000001";
  function permissions(kind, heading) {
    const notice = WorkspaceUI.el("span", "ws-muted");
    notice.setAttribute("role", "status");
    notice.id = "resource-access";
    const host = heading || (window.parent!==window && document.querySelector("#server-heading,#library-title")) ||
      document.querySelector(".page-title h1");
    host.after(notice);
    let member, ready = false, issue = "";
    async function load() {
      ready = false;
      member = null;
      issue = "";
      let state;
      try {
        state = await ModelUIRequest("/health");
        if (state.writeReady === false || state.readReady === false) {
          issue = "服务暂为只读";
        } else if (state.capabilities?.team === true) {
          const session = await ModelUIRequest("/team/session");
          if (!session.authenticated || !session.member) issue = "请先登录团队账号";
          else if (!Array.isArray(session.member.actions) || !Array.isArray(session.member.resources?.[kind])) issue = "暂时无法核对权限";
          else member = session.member;
        } else if (state.capabilities?.team !== false && !Array.isArray(state.models)) {
          issue = "暂时无法核对权限";
        }
        ready = !issue;
      } catch {
        issue = "暂时无法核对权限";
      }
      describe();
      return state;
    }
    function can(action, id, resource=kind) {
      if (!ready) return false;
      if (!member) return true; // 本地单人模式及尚未启用团队功能的旧版服务
      const scope = member.resources?.[resource] || [];
      return member.actions.includes(action) && (scope.includes("*") || (!!id && scope.includes(id)));
    }
    function describe(id) {
      const edit = can("edit", id), debug = can("debug", id);
      notice.hidden = edit && debug;
      notice.textContent = issue || (edit ? "当前账号不能调试" : debug ? "可调试，不可编辑" :
        !id && member?.actions.includes("edit") ? "仅可编辑已授权的资源" : "只读 · 可查看已授权的资源");
      if (issue) {
        const reload = WorkspaceUI.action("重新核对", "ws-link", () => location.reload());
        notice.append(" ", reload);
      }
    }
    function denied(error) {
      if (!member) return false;
      if ((error.status === 401 && error.code === "TEAM_LOGIN") ||
          (error.status === 403 && error.code === "TEAM_REVOKED")) {
        ready = false;
        WorkspaceUI.sessionChanged();
        return true;
      }
      if (error.status !== 403 || error.code !== "TEAM_DENIED") return false;
      ready = false;
      issue = "本次操作未获授权，请核对成员权限";
      describe();
      return true;
    }
    const template = () => can("view", templateId, "workflows");
    return {load, can, describe, denied, template};
  }

  function invalid(control, message) {
    return Object.assign(new Error(message), {control});
  }
  const marked = new WeakMap();
  function mark(control, status) {
    if (!control?.isConnected) return;
    marked.get(status)?.();
    const detail = control.closest("details");
    if (detail) detail.open = true;
    control.setAttribute("aria-invalid", "true");
    control.setAttribute("aria-errormessage", status.id);
    // 保留表单原有的读屏提示。视觉副本紧跟输入框，避免长表单把提示隔在几屏之外。
    const hint = document.createElement("span");
    hint.className = "ws-field-error";
    hint.setAttribute("aria-hidden","true");
    hint.textContent = status.textContent;
    control.after(hint);
    status.classList.add("ws-field-announcement");
    const clear = () => {
      observer.disconnect();
      control.removeEventListener("input", correct);
      control.removeAttribute("aria-invalid");
      control.removeAttribute("aria-errormessage");
      status.classList.remove("ws-field-announcement");
      hint.remove();
      marked.delete(status);
    };
    const correct = () => {
      clear();
      if (status.textContent === hint.textContent) status.textContent = "";
    };
    // 切换资源、移除动态参数行或收到新的服务端提示时，一并取消旧标记。
    const observer = new MutationObserver(() => {
      if (!control.isConnected || !hint.isConnected) correct();
      else if (status.textContent !== hint.textContent) clear();
    });
    observer.observe(status,{childList:true,characterData:true,subtree:true});
    if (control.form) observer.observe(control.form,{childList:true,subtree:true});
    marked.set(status,clear);
    control.addEventListener("input", correct, {once:true});
    // 表单解锁时同步定位，避免错误提示先出现，下一帧才抢走用户的新焦点。
    control.focus({preventScroll:true});
    control.scrollIntoView({block:"center"});
    hint.scrollIntoView({block:"nearest"});
  }
  window.ResourceForms = {permissions, invalid, mark};
})();
