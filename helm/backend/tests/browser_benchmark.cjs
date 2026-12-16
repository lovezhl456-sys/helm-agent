async page => {
  const origin = new URL(page.url()).origin;
  const probe = await page.request.get(origin + "/fixture/commits");
  if (!probe.ok() || !(probe.headers()["content-type"] || "").startsWith("text/plain"))
    throw Error("性能测试需要隔离的 browser_fixture.py");
  const browser = page.context().browser();
  const clients = await Promise.all([0,1].map(async () => {
    const ctx = await browser.newContext({viewport:{width:1440,height:900}});
    const p = await ctx.newPage();
    await p.goto(origin + "/practice/model-ui/?draft=1");
    await p.locator("#import-file").setInputFiles({
      name:"benchmark.json",mimeType:"application/json",buffer:Buffer.from(JSON.stringify({
        version:1,name:"性能验收",nodes:[
          {id:"s",name:"输入",type:"start",x:0,y:0,config:{sample:"验证新画布"}},
          {id:"p",name:"模板",type:"prompt",x:200,y:0,config:{template:"已收到：{{question}}"}},
          {id:"z",name:"结束",type:"end",x:400,y:0,config:{template:"{{text}}"}}
        ],edges:[{id:"e1",from:"s",port:"next",to:"p"},{id:"e2",from:"p",port:"next",to:"z"}]}))
    });
    await p.waitForFunction(()=>document.querySelector("#flow-name").value==="性能验收");
    await p.locator("#open-run").click();
    return {ctx,p};
  }));
  try {
    const all = await Promise.all(clients.map(({p}) => p.evaluate(async () => {
      const fetchOriginal=window.fetch.bind(window);
      let creation=null;
      window.fetch=async function(url, opts){
        const start=performance.now(), response=await fetchOriginal(url,opts);
        if(opts?.method==="POST" && String(url).endsWith("/runs")){
          const elapsed=performance.now()-start;
          creation={elapsed,status:response.status};
        }
        return response;
      };
      async function once() {
        creation=null;
        return new Promise((resolve,reject)=>{
          let captured=false;
          const timeout=setTimeout(()=>{observer.disconnect();reject(Error("等待结束输出超时"));},8000);
          const observer=new MutationObserver(()=>{
            const output=document.querySelector(".result-box");
            if(captured || !output || output.textContent!=="已收到：验证新画布" || !creation)return;
            captured=true;
            requestAnimationFrame(()=>requestAnimationFrame(()=>{
              const box=output.getBoundingClientRect();
              const visible=box.height>0 && box.width>0 && box.bottom>0 && box.top<innerHeight &&
                output.contains(document.elementFromPoint(box.left+box.width/2,box.top+box.height/2));
              const id=sessionStorage.getItem("model-ui.backend.view.v1");
              const sample={id,created:creation.elapsed,status:creation.status,visibleAt:performance.timeOrigin+performance.now(),visible};
              clearTimeout(timeout);observer.disconnect();resolve(sample);
            }));
          });
          observer.observe(document.querySelector("#panel-body"),{childList:true,subtree:true});
          document.querySelector("#run-button").click();
        });
      }
      const samples=[];
      for(let i=0;i<53;i++){
        const sample=await once();
        if(i>=3)samples.push(sample);
        document.querySelector("#back-draft").click();
      }
      return samples;
    })));
    const commits=(await (await page.request.get(origin+"/fixture/commits")).text()).trim().split("\n");
    const last=new Map();
    for(const row of commits){
      const [id,seq,micros]=row.split("\t");
      if (!last.has(id) || +seq>=last.get(id).seq)last.set(id,{seq:+seq,at:+micros/1000});
    }
    const samples=all.flat().map(s=>({...s,committed:last.get(s.id)?.at,paint:s.visibleAt-last.get(s.id)?.at}));
    const good=samples.filter(s=>s.visible&&s.status===202&&s.paint>=0&&Number.isFinite(s.paint));
    const quantile=(k,p)=>{const values=good.map(s=>s[k]).sort((a,b)=>a-b);return Number(values[Math.ceil(p*values.length)-1]?.toFixed(2));};
    return {clients:2,warmup:6,total:samples.length,valid:good.length,createdP50:quantile("created",.50),createdP95:quantile("created",.95),paintP50:quantile("paint",.50),paintP95:quantile("paint",.95),samples};
  } finally {
    await Promise.all(clients.map(x=>x.ctx.close()));
  }
}
