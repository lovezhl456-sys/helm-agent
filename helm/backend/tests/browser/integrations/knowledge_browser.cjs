// 由隔离浏览器传入已打开 browser_fixture.py 同源入口的页面。
async page => {
  const ctx=await page.context().browser().newContext({viewport:{width:1440,height:900}});
  const p=await ctx.newPage();p.setDefaultTimeout(8000);
  const failures=[],statuses=[];
  p.on("pageerror",e=>failures.push(e.message));
  p.on("response",r=>{if(r.status()>=400)statuses.push([new URL(r.url()).pathname,r.status()]);});
  const $=id=>p.locator("#"+id);
  const assert=(test,message)=>{if(!test)throw Error(message);};
  try {
    await p.goto(new URL("/practice/model-ui/knowledge.html",page.url()).href);
    await $("new-library").click();
    await $("kb-name").fill("售后浏览器验收");await $("apply-dialog").click();
    await $("new-faq").click();await $("kb-question").fill("退款到账时间");await $("kb-answer").fill("一般三个工作日。");
    await $("apply-dialog").click();await p.getByRole("button",{name:/退款到账时间/}).waitFor();
    await $("import-table").click();await $("kb-file").setInputFiles({name:"退款政策.csv",mimeType:"text/csv",buffer:Buffer.from("渠道,规则,天数\n微信支付,原路退回,3\n线下现金,柜台办理,1")});
    await p.getByRole("heading",{name:"列映射"}).waitFor();await $("apply-dialog").click();
    await p.getByRole("button",{name:/退款政策.csv · 第 2 行/}).click();
    assert((await $("dialog-fields").innerText()).includes("微信支付"),"原始表格行缺失");
    await $("kb-text").fill("微信订单五天到账。");await $("apply-dialog").click();
    await p.getByRole("button",{name:/微信订单五天到账/}).waitFor();
    await $("search-tab").click();await $("test-query").fill("钱什么时候回来");await p.getByRole("button",{name:"运行检索"}).click();
    await p.locator(".kb-hit").first().waitFor({timeout:25000});
    const hit=await p.locator(".kb-hit").first().innerText();
    assert(hit.includes("退款到账时间")&&hit.includes("关键词 0.000")&&hit.includes("语义"),hit);
    await p.getByRole("button",{name:"查看来源"}).first().click();
    assert(await $("kb-question").inputValue()==="退款到账时间","来源定位错误");
    await $("cancel-dialog").click();
    await p.setViewportSize({width:375,height:812});await p.locator(".theme-button").click();await $("chunks-tab").click();
    assert(await p.evaluate(()=>document.documentElement.scrollWidth<=375),"移动端溢出");
    await $("new-faq").click();assert(await $("kb-dialog").isVisible(),"移动端编辑器不可用");await $("cancel-dialog").click();
    assert(failures.length===0&&statuses.length===0,JSON.stringify({failures,statuses}));
    return {desktop:"1440×900",mobile:"375×812",theme:await p.locator("html").getAttribute("data-theme"),hit,failures,statuses};
  } finally {await ctx.close();}
}
