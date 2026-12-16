"use strict";
const http=require("node:http");

// 只接收脚本创建的回环站点。拒绝正式端口、用户信息、非标准主机写法及路径拼接。
function localOrigin(raw){
  const value=typeof raw==="number"?"http://127.0.0.1:"+raw:raw;
  const match=typeof value==="string" && /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})$/.exec(value);
  if(!match || Number(match[1])<2048 || Number(match[1])>65535 || [8080,8794,18080].includes(Number(match[1])))
    throw Error("仅允许临时验收站点");
  return value;
}

function fixture(raw,expected){
  const origin=localOrigin(raw);
  // 不使用环境代理或跟随重定向。验明夹具身份之前，不启动页面或提交操作。
  return new Promise((resolve,reject)=>{
    const fail=()=>reject(Error("验收夹具身份或来源不一致"));
    const req=http.get(origin+"/fixture/quality",{agent:false,signal:AbortSignal.timeout(6000)},res=>{
      if(res.statusCode!==200 || res.headers["x-helm-fixture"]!=="local" ||
          !res.headers["content-type"]?.startsWith("application/json")){
        res.destroy();return fail();
      }
      let data="";
      res.setEncoding("utf8");
      res.on("error",fail);
      res.on("data",part=>{
        data+=part;
        if(data.length>1024*1024){res.destroy();fail();}
      });
      res.on("end",()=>{
        try{
          const meta=JSON.parse(data);
          if(!expected || meta.fixture!==expected || meta.origin!==origin)return fail();
          resolve(meta);
        }catch{return fail();}
      });
    });
    req.on("error",fail);
  });
}

async function context(browser,meta,options){
  const origin=localOrigin(meta.origin);
  const ctx=await browser.newContext({...options,serviceWorkers:"block"});
  await ctx.route("**/*",async route=>{
    const request=route.request();
    if(new URL(request.url()).origin!==origin)return route.abort("blockedbyclient");
    // Playwright 对跳转只拦截首个 URL。导航单独处理，保留原生 API 流式响应与断流测试。
    if(!request.isNavigationRequest())return route.continue();
    const response=await route.fetch({maxRedirects:0});
    if(response.status()>=300&&response.status()<400)return route.abort("blockedbyclient");
    const headers=response.headers();
    headers["content-security-policy"]??="default-src 'self'; connect-src 'self'; form-action 'self'";
    return route.fulfill({response,headers});
  });
  await ctx.routeWebSocket("**/*",socket=>socket.close());
  return ctx;
}

// Playwright 独立 API 请求不经过浏览器的路由拦截，须在发送之前另行核对。
async function api(request,meta,url,options={}){
  const dest=new URL(url);
  if(dest.origin!==localOrigin(meta.origin) || dest.username || dest.password ||
      !dest.pathname.startsWith("/api/model-ui/v1/"))throw Error("只允许当前夹具的 API");
  const result=await request.fetch(dest.href,{...options,maxRedirects:0});
  if(result.status()>=300&&result.status()<400)throw Error("验收 API 不允许重定向");
  return result;
}

module.exports={localOrigin,fixture,context,api};
