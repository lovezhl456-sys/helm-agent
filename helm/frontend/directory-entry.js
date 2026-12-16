/* 四页共用桌面框架。只在目录能力可用的列表中挂载，避免挤占编辑页和内嵌资源弹窗。 */
(()=>{
  "use strict";
  const captions={workflows:"全部工作流",agents:"全部 Agent",knowledge:"全部知识库",functions:"全部函数"};
  function mount({kind,input,initial,onSelect,onRefresh}){
    const {el,action,glyph}=WorkspaceUI;
    const header=document.querySelector(".ws-header"),brand=header.querySelector(".ws-brand");
    const title=document.querySelector(kind==="agents"?"#agent-list-page h1":".page-title h1");
    const group=el("div","dir-heading"),path=el("span","dir-path");
    title.before(group);group.append(title,path);
    const side=el("aside","dir-sidebar"),top=el("div","dir-brand"),host=el("div","dir-tree-body");
    side.id="dir-sidebar";side.setAttribute("aria-label",captions[kind].slice(2).trim()+"分类目录");
    side.append(top,host);header.before(side);
    document.body.classList.add("dir-managed","dir-"+kind);
    const storageKey="helm.directory.collapsed";
    const compact=matchMedia("(max-width:1060px)");
    const toggle=action("","dir-toggle",()=>collapse(!side.hidden,true));
    toggle.append(glyph("inspect"));toggle.setAttribute("aria-controls",side.id);
    function collapse(value,remember=false){
      side.hidden=value;
      document.body.classList.toggle("dir-collapsed",value);
      toggle.title=value?"展开分类树":"收起分类树";
      toggle.setAttribute("aria-label",toggle.title);
      toggle.setAttribute("aria-expanded",String(!value));
      if(value)header.prepend(toggle,brand);else top.append(brand,toggle);
      if(remember){
        // 缩放后临时展开目录，回到正常宽度仍使用原先的桌面偏好。
        if(!compact.matches){
          collapsed=value;
          try{localStorage.setItem(storageKey,value?"1":"0");}catch{}
        }
        toggle.focus({preventScroll:true});
      }
    }
    let collapsed=false;
    try{collapsed=localStorage.getItem(storageKey)==="1";}catch{}
    collapse(compact.matches||collapsed);
    compact.addEventListener("change",()=>{
      const hadFocus=side.contains(document.activeElement)||document.activeElement===toggle;
      collapse(compact.matches||collapsed);
      if(hadFocus)toggle.focus({preventScroll:true});
    });
    const tree=DirectoryTree.mount({host,kind,initial,onSelect,onRefresh});
    function breadcrumb(id,text){
      const value=id==="none"?"未分类":id?text:captions[kind];
      path.textContent=value||"";
      path.title=path.textContent;
    }
    breadcrumb(initial);
    document.addEventListener("keydown",event=>{
      if(event.key!=="/"||event.ctrlKey||event.altKey||event.metaKey||event.isComposing||event.defaultPrevented||
        event.target.closest("input,select,textarea,[contenteditable=true]")||document.querySelector("dialog[open]"))return;
      event.preventDefault();input.focus();input.select();
    });
    input.setAttribute("aria-keyshortcuts","/");
    return {
      sync(id,text){breadcrumb(id,text);tree.sync(id,text);},
      reset(){breadcrumb("");tree.select("");},
      refresh(){return tree.refresh();},
      denied(){path.textContent=path.title="";tree.deny();}
    };
  }
  window.DirectoryShell={mount};
})();
