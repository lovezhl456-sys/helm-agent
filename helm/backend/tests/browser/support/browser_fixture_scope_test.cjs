"use strict";
// 两个一次性回环端口。即使地址看起来都是本机，也不能把写请求带到另一个站点。
const assert=require("node:assert/strict");
const http=require("node:http");
const {chromium}=require("playwright");
const scope=require("./browser_fixture_scope.cjs");

async function serve(handler){
  const server=http.createServer(handler);
  await new Promise((resolve,reject)=>server.once("error",reject).listen(0,"127.0.0.1",resolve));
  return {origin:scope.localOrigin(server.address().port),close:()=>server.close()};
}

async function main(){
  for(const value of [80,443,2047,8080,8794,18080,-1,65536,"http://127.0.0.1:8080","http://127.0.0.1:8794/",
          "http://127.1:54321",["http://127.0.0.1:54321","invalid.example"].join("@"),"https://invalid.example"]){
    assert.throws(()=>scope.localOrigin(value));
  }
  let outsideHits=0,mode="identity",writes=0;
  const outside=await serve((_,res)=>{outsideHits++;res.end("unexpected");});
  const site=await serve((req,res)=>{
    const identify=req.url==="/fixture/quality";
    if(identify&&mode==="redirect"||req.url.endsWith("/redirect")){
      res.writeHead(307,{Location:outside.origin+"/unexpected"});return res.end();
    }
    if(identify){
      if(mode!=="unmarked")res.setHeader("X-Helm-Fixture","local");
      res.setHeader("Content-Type","application/json");
      return res.end(JSON.stringify({fixture:"scope-test",origin:mode==="other"?outside.origin:site.origin}));
    }
    if(req.method==="POST")writes++;
    res.setHeader("Content-Type","text/html; charset=utf-8");
    res.end("<!doctype html><title>隔离测试</title>");
  });
  let browser;
  try{
    for(mode of ["unmarked","other","redirect"])await assert.rejects(scope.fixture(site.origin,"scope-test"));
    mode="identity";
    await assert.rejects(scope.fixture(site.origin,"different-fixture"));
    const meta=await scope.fixture(site.origin,"scope-test");
    browser=await chromium.launch({headless:true,executablePath:process.env.CHROME});
    const ctx=await scope.context(browser,meta,{});
    const page=await ctx.newPage();
    await page.goto(site.origin);
    assert.equal(await page.title(),"隔离测试");
    const post=url=>scope.api(ctx.request,meta,url,{method:"POST",data:{check:true}});
    const api="/api/model-ui/v1/";
    assert((await post(site.origin+api+"ok")).ok());
    await assert.rejects(post(site.origin+api+"redirect"),/重定向/);
    await assert.rejects(post(outside.origin+api+"write"),/当前夹具/);
    for(const url of [outside.origin,site.origin+"/redirect"]){
      assert(await page.evaluate(target=>fetch(target,{mode:"no-cors"}).then(()=>false,()=>true),url));
    }
    await assert.rejects(page.goto(outside.origin));
    await assert.rejects(page.goto(site.origin+"/redirect"));
    assert.equal(writes,1);
    assert.equal(outsideHits,0);
    console.log("已阻止错误夹具、正式端口、跨站请求和重定向，另一回环站点收到 0 次请求。");
  }finally{
    await browser?.close();
    site.close();outside.close();
  }
}
main().catch(error=>{console.error(error);process.exitCode=1;});
