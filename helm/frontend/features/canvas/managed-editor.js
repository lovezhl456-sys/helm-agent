(function(){
  "use strict";
  function read(area,key){try{return JSON.parse(window[area].getItem(key));}catch{return null;}}
  function write(area,key,value){
    try{
      if(value===null)window[area].removeItem(key);
      else window[area].setItem(key,JSON.stringify(value));
      return true;
    }catch{return false;}
  }
  const same=(a,b)=>JSON.stringify(FlowKit.validateGraph(a))===JSON.stringify(FlowKit.validateGraph(b));
  const denied=e=>e?.status===401||e?.status===403;
  const accountSignal="model-ui.team.changed";
  const local="localStorage",session="sessionStorage";
  // 每个编辑页单独保留待同步内容。只有占用它的页面关闭后，另一页才能接续这份草稿。
  function claim(key){
    return new Promise(resolve=>{
      navigator.locks.request(key,{ifAvailable:true},lock=>{
        if(!lock){resolve(false);return;}
        return new Promise(release=>{
          addEventListener("pagehide",()=>release(),{once:true});
          resolve(true);
        });
      }).catch(()=>resolve(false));
    });
  }
  class LocalDraft{
    constructor(id){
      this.key="model-ui.managed.v3."+id;
      this.prefix=this.key+".edit.";
      this.tab=this.key+".tab";
    }
    async open(){
      const fallback=read(session,this.key);
      if(!navigator.locks||!crypto.randomUUID)return fallback;
      const prior=read(session,this.tab);
      let keys;
      try{keys=Object.keys(localStorage).filter(k=>k.startsWith(this.prefix));}
      catch{return fallback;}
      if(prior&&keys.includes(prior))keys=[prior,...keys.filter(k=>k!==prior)];
      for(const key of [...keys,this.prefix+crypto.randomUUID()]){
        if(!await claim(key))continue;
        this.slot=key;
        write(session,this.tab,key);
        return fallback||read(local,key);
      }
      return fallback;
    }
    store(data){
      if(this.slot&&write(local,this.slot,data)){
        write(session,this.key,null);
        return true;
      }
      // 空间不足时会话稿更新，不能在下次打开时以旧的磁盘副本覆盖它。
      if(write(session,this.key,data)&&this.slot)write(local,this.slot,null);
      return false;
    }
  }
  class ManagedEditor{
    constructor(id,status){
      this.id=id;this.status=status;this.draft=new LocalDraft(id);this.revision=0;
      this.pending=null;this.timer=null;this.saving=null;this.conflict=false;this.unverified=null;
      this.scope="local";this.durable=false;this.locked=false;
      addEventListener("beforeunload",e=>{
        if(this.pending&&!this.durable&&!this.locked){e.preventDefault();e.returnValue=true;}
      });
      addEventListener("storage",e=>{
        if(e.key===accountSignal)this.lock("成员身份已切换，请重新载入画布。");
      });
      // 从后退缓存恢复时须重新取锁，也要重新核对当前成员。
      addEventListener("pageshow",e=>{if(e.persisted)location.reload();});
    }
    stash(){
      if(this.scope!=="local"||this.locked)return;
      this.durable=this.draft.store(this.pending?{revision:this.revision,graph:this.pending,copyId:this.copyId}:null);
    }
    copyKey(){
      if(!this.copyId){this.copyId=crypto.randomUUID();this.stash();}
      return this.copyId;
    }
    lock(reason){
      if(this.locked)return;
      clearTimeout(this.timer);
      this.locked=true;
      this.pending=null;
      write(local,this.draft.key,{denied:true});
      this.status("locked","请重新载入",reason);
    }
    async verifyMember(){
      if(this.locked)throw Error("请重新载入工作流。");
      try{
        const latest=await ModelWorkspace.get(this.id);
        if(!this.locked&&latest.editorScope===this.scope)return;
        this.lock("当前成员或权限已变化，请重新载入。");
        throw Error("请重新载入工作流。");
      }catch(e){
        if(denied(e)||e.status===404)this.lock(e.message);
        throw e;
      }
    }
    accept(head){
      this.revision=head.revision;
      if(this.scope==="local")write(local,this.draft.key,head);
      this.unverified=null;
    }
    conflictAt(head){
      this.conflict=true;
      const message=head?"服务器已有其他修改。可以保存副本，或重新载入当前版本。":"工作流已删除，本页内容仍可保存为副本。";
      this.status("conflict","版本冲突",message);
      return message;
    }
    async open(){
      const key=this.draft.key,cached=read(local,key),legacy="model-ui.managed.v2."+this.id;
      let settled;
      const remote=ModelWorkspace.get(this.id).then(head=>({head}),error=>({error})).then(r=>settled=r);
      // 仅已确认的独立模式可以先读本机副本。团队工作流始终以本次授权读取为准。
      const candidate=cached?.graph&&!cached.denied;
      if(candidate)await Promise.race([remote,new Promise(r=>setTimeout(r,180))]);
      else await remote;
      if(candidate&&!settled?.head&&!denied(settled?.error)){
        let identity;
        try{identity=await ModelUIRequest("/team/session",{signal:AbortSignal.timeout(2000)});}
        catch(e){if(denied(e))throw e;}
        if(identity?.team||(!identity&&read(local,accountSignal))){
          write(local,key,{denied:true});
          await remote;
          if(!settled.head)throw settled.error;
          if(identity?.team&&!settled.head.editorScope)throw Error("成员身份已变化，请重新载入工作流。");
        }
      }
      const {head,error}=settled||{};
      if(denied(error)){
        write(local,key,{denied:true});
        throw error;
      }
      if(this.locked)throw Error("成员身份已切换，请重新载入。");
      if(head?.editorScope){
        this.scope=head.editorScope;
        document.addEventListener("visibilitychange",()=>{
          if(!document.hidden&&!this.locked)this.verifyMember().catch(()=>{});
        });
        // 团队模式不向共享浏览器写入图正文，也不使用早期无身份标记的临时副本。
        write(local,key,null);write(local,legacy,null);write(session,legacy,null);
        this.accept(head);this.status("saved","已保存 · 修订 "+this.revision);
        return FlowKit.validateGraph(head.graph);
      }
      if(!head&&!candidate)throw error;
      const prior=await this.draft.open();
      const pending=prior||(head?read(session,legacy):null);
      this.copyId=pending?.copyId;
      if(this.locked)throw Error("成员身份已切换，请重新载入。");
      if(!head){
        if(error?.status===404&&!pending){write(local,key,null);throw error;}
        this.revision=pending?.revision??cached.revision;
        this.pending=pending?.graph??null;
        this.unverified=cached.graph;
        if(this.pending)this.stash();
        if(!error){
          this.status("checking","正在核对本机副本…");
          this.checking=remote.then(value=>new Promise(resolve=>setTimeout(resolve,0,value)))
            .then(value=>this.reconcile(value)).finally(()=>{this.checking=null;});
        }else if(error.status===404)this.conflictAt(null);
        else this.status("offline","离线草稿",error.message);
        return FlowKit.validateGraph(this.pending??cached.graph);
      }
      this.accept(head);
      if(pending&&!same(pending.graph,head.graph)){
        this.pending=pending.graph;this.revision=pending.revision;
        if(pending.revision!==head.revision){this.stash();this.conflictAt(head);}
        else this.update(this.pending);
        if(this.durable)write(session,legacy,null);
        return FlowKit.validateGraph(pending.graph);
      }
      this.stash();write(session,legacy,null);
      this.status("saved","已保存 · 修订 "+this.revision);
      return FlowKit.validateGraph(head.graph);
    }
    reconcile({head,error}){
      if(this.locked)return;
      if(denied(error)||head?.editorScope)return this.lock("当前身份已变化，请重新核对访问权限。");
      if(error){
        if(error.status===404){
          if(!this.pending)return this.lock("工作流已删除。");
          this.conflictAt(null);
        }else this.status("offline",this.pending?"尚未保存":"离线草稿",error.message);
        return;
      }
      if(this.pending&&!same(this.pending,head.graph)){
        if(this.revision!==head.revision)this.conflictAt(head);
        else this.update(this.pending);
        return;
      }
      const refresh=!this.pending&&!same(this.unverified,head.graph);
      this.accept(head);this.pending=null;this.stash();
      if(refresh)this.onRefresh?.(FlowKit.validateGraph(head.graph));
      this.status("saved","已保存 · 修订 "+this.revision);
    }
    update(graph){
      if(this.locked)return;
      this.copyId=null;
      this.pending=structuredClone(graph);this.stash();clearTimeout(this.timer);
      if(this.conflict)return;
      this.status("dirty","等待保存");this.timer=setTimeout(()=>this.flush().catch(()=>{}),450);
    }
    async flush(){
      clearTimeout(this.timer);
      if(this.checking)await this.checking;
      if(this.locked)throw Error("成员身份已变化，请重新载入工作流。");
      if(this.conflict)throw Error("工作流版本冲突，请先处理本页修改。");
      if(!this.saving)this.saving=this.drain().finally(()=>{this.saving=null;});
      return this.saving;
    }
    async drain(){
      if(this.unverified&&!this.pending){
        this.status("saving","正在核对服务器版本…");
        let head;
        try{head=await ModelWorkspace.get(this.id);}
        catch(err){
          if(denied(err)){this.lock(err.message);throw err;}
          if(err.status!==404){
            this.status("offline",this.pending?"尚未保存":"离线草稿",err.message);
            throw err;
          }
        }
        if(this.locked||head?.editorScope){this.lock("当前身份已变化，请重新载入。");throw Error("当前身份已变化。");}
        if(!head||!same(head.graph,this.unverified)){
          this.pending??=this.unverified;this.stash();
          throw Error(this.conflictAt(head));
        }
        this.accept(head);
      }
      while(this.pending&&!this.locked){
        const graph=this.pending;
        this.status("saving","正在保存…");
        let head;
        try{head=await ModelWorkspace.save(this.id,this.revision,graph,this.scope);}
        catch(err){
          if(err.status===409){
            // 上一次写请求可能已成功。只能在同一身份下用服务器内容确认。
            try{
              const server=await ModelWorkspace.get(this.id);
              if((server.editorScope??"local")!==this.scope)this.lock("当前身份已变化，请重新载入。");
              else if(same(server.graph,graph))head=server;
            }catch(e){if(denied(e))this.lock(e.message);}
          }
          if(!head){
            if(denied(err))this.lock(err.message);
            if(this.locked)throw err;
            this.conflict=err.status===409||err.status===404;
            const detail=err.message+(this.durable?" 本机已保留修改。":" 修改仅在当前页，请勿关闭。");
            this.status(this.conflict?"conflict":"offline",this.conflict?"版本冲突":"尚未保存",detail);
            throw err;
          }
        }
        if(this.locked)throw Error("当前身份已变化。");
        this.accept(head);
        if(this.pending===graph)this.pending=null;
        this.stash();
      }
      this.status("saved","已保存 · 修订 "+this.revision);
      return {workflowId:this.id,workflowRevision:this.revision};
    }
    discard(){clearTimeout(this.timer);this.pending=null;this.stash();}
  }
  window.ManagedWorkflowEditor=ManagedEditor;
})();
