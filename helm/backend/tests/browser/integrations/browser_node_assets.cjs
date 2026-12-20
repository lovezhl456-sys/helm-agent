async page => {
  const results=[];
  for (const [width,theme] of [[1440,"light"],[375,"dark"]]) {
    const context=await page.context().browser().newContext({viewport:{width,height:900},colorScheme:theme});
    const p=await context.newPage(), errors=[];
    p.on("pageerror",error=>errors.push(error.message));
    try {
      await p.goto("http://127.0.0.1:8080/practice/model-ui/?draft=1");
      await p.locator("#open-templates").click();
      if(width<600) await p.locator("#scene-select").selectOption("doc-title");
      else await p.locator("#template-list [data-scene=doc-title]").click();
      await p.locator("#load-scene").click();
      await p.locator('#stage .wf-node[data-id="read-document"]').click();
      const system=p.getByRole("textbox",{name:"系统提示词",exact:true});
      await system.fill("测试规则 ");
      await system.evaluate(input=>input.setSelectionRange(5,5));
      await system.locator("..").getByText("全屏编辑").click();
      const modal=p.locator(".asset-modal[open]");
      await modal.getByRole("combobox").selectOption("nodes.document-input.question");
      await modal.getByText("收起").click();
      await system.locator("..").getByText("全屏编辑").click();
      await p.keyboard.press("Escape");
      await p.waitForFunction(()=>!document.querySelector(".asset-modal"));
      if(!await system.isVisible() || !await system.evaluate(n=>n===document.activeElement))throw Error("Esc 后未返回系统提示词");
      const expected="测试规则 {{nodes.document-input.question}}";
      if(await system.inputValue()!==expected)throw Error("全屏编辑正文未保留");
      const caret=await system.evaluate(input=>input.selectionStart);
      if(caret!==expected.length)throw Error("光标位置异常 "+caret);
      await p.getByLabel("答复格式",{exact:true}).selectOption("structured");
      await p.getByText("从示例 JSON 导入").click();
      await p.getByLabel("示例 JSON").fill('{"eligible":true,"lines":[{"amount":50},{"amount":5.5,"channel":"card"}]}');
      await p.getByText("生成字段树").click();
      await p.getByText("应用输出字段").click();
      if(await p.getByLabel("字段名",{exact:true}).count()!==4)throw Error("嵌套字段树不符");
      await p.reload();
      await p.locator('#stage .wf-node[data-id="read-document"]').click();
      if(await system.inputValue()!==expected || await p.getByLabel("字段名",{exact:true}).count()!==4)throw Error("刷新后节点设置丢失");
      const overflow=await p.evaluate(()=>document.documentElement.scrollWidth>innerWidth+1);
      if(overflow || errors.length)throw Error(JSON.stringify({overflow,errors}));
      results.push({width,theme,fullScreen:true,caret:true,fields:4,persisted:true,overflow,errors});
    } finally {await context.close();}
  }
  return results;
}
