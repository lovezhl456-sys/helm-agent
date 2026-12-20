(function () {
  "use strict";

  const strokes = {
    book: '<path d="M3 5.5c3-1.2 6-1.1 9 1 3-2.1 6-2.2 9-1v13c-3-1.1-6-1.1-9 1-3-2.1-6-2.1-9-1zM12 6.5v13"/>',
    moon: '<path d="M20.6 14A8.9 8.9 0 0 1 10 3.4 9 9 0 1 0 20.6 14z"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5m11 11L19 19M19 5l-1.5 1.5m-11 11L5 19"/>',
    preview: '<rect x="3" y="4" width="18" height="16" rx="3"/><path d="m10 9 5 3-5 3z"/>',
    code: '<path d="m8 7-5 5 5 5m8-10 5 5-5 5m-3-14-2 18"/>',
    package: '<path d="m12 2 9 5v10l-9 5-9-5V7zM3.5 7.2 12 12l8.5-4.8M12 12v9M7.5 4.5l9 5"/>',
    copy: '<rect x="8" y="8" width="12" height="13" rx="2"/><path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v9a2 2 0 0 0 2 2h3"/>',
    close: '<path d="m6 6 12 12M18 6 6 18"/>',
    stream: '<path d="M4 5h16v12H9l-5 4zM8 9h8m-8 4h5"/>',
    prompt: '<rect x="3" y="5" width="18" height="14" rx="3"/><path d="m7 10 2.5 2L7 14m5 0h4"/>',
    cadence: '<path d="M2 13h4l2-7 4 13 3-15 2 9h5"/>',
    context: '<path d="m12 3 9 5-9 5-9-5zM3 12l9 5 9-5M3 16l9 5 9-5"/>',
    tool: '<path d="m13 7 4 4m-9 1-3.8 4a2.5 2.5 0 0 0 3.6 3.5l4-4M14 4a6 6 0 0 0-6 8l4 4a6 6 0 0 0 8-7l-3.5 2-3.5-3.5L15 4z"/>',
    flow: '<rect x="3" y="3" width="6" height="6" rx="1.3"/><rect x="15" y="15" width="6" height="6" rx="1.3"/><path d="M6 9v5a4 4 0 0 0 4 4h5m-1-9 3-3-3-3m-4 3h7"/>',
    play: '<path d="m7 4 13 8-13 8z" fill="currentColor" stroke="none"/>',
    pause: '<path d="M7 5h3v14H7zm7 0h3v14h-3z" fill="currentColor" stroke="none"/>',
    replay: '<path d="M3 11a9 9 0 1 1 2.3 7M3 4v7h7"/>',
    send: '<path d="m4 11 16-7-6 16-2.7-7.3zM11.3 12.7 20 4"/>',
    check: '<path d="m4.5 12 5 5 10-10"/>',
    bot: '<rect x="3" y="7" width="18" height="13" rx="4"/><path d="M12 3v4m-5 6h2m6 0h2m-7 3h4"/>',
    clock: '<circle cx="12" cy="12" r="9"/><path d="M12 6v6l4 2"/>',
    reset: '<path d="M3 10a9 9 0 1 1 2 8m-2-14v6h6"/>',
    arrow: '<path d="M4 12h16m-6-6 6 6-6 6"/>'
  };

  function icon(name) {
    return `<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${strokes[name] || ""}</svg>`;
  }

  const commonStyle = `
    :host{display:block;min-width:0;color-scheme:var(--model-color-scheme,light dark);--bg:light-dark(#fff,#212939);--soft:light-dark(#f5f7fc,#293247);--fg:light-dark(#1b2439,#edf1fb);--dim:light-dark(#57647b,#bac4d8);--border:light-dark(#dce2ed,#3d475b);--rule:light-dark(#e9edf3,#364052);--accent:light-dark(#514bcc,#b9b2ff);--tint:light-dark(#efefff,#353354);--ok:light-dark(#167461,#7ed9bf);--ok-tint:light-dark(#edf8f4,#213f3d);--warn:light-dark(#9c5114,#ffbd7b);--warn-tint:light-dark(#fff2df,#48392c);--danger:light-dark(#ac394b,#ffa4af);--danger-tint:light-dark(#fff0f2,#492f3a);color:var(--fg);font:14px/1.55 Inter,-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
    *{box-sizing:border-box}button,input,textarea,select{font:inherit;color:inherit}button,summary{cursor:pointer}button{touch-action:manipulation}button:disabled{cursor:default;opacity:.54}
    button:focus-visible,input:focus-visible,textarea:focus-visible,select:focus-visible,summary:focus-visible{outline:3px solid var(--accent);outline-offset:2px}
    [hidden]{display:none!important}.icon{width:16px;height:16px;vertical-align:middle;flex:none}.card{background:var(--bg);border:1px solid var(--border);border-radius:12px;overflow:hidden;box-shadow:0 5px 18px -9px #14234430}
    .head,.foot{display:flex;align-items:center;gap:10px;flex-wrap:wrap;padding:12px 17px}.head{border-bottom:1px solid var(--rule)}.foot{border-top:1px solid var(--rule);justify-content:space-between}
    .heading{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:650}.heading>.icon{color:var(--accent)}.body{padding:16px 17px}
    .badge{display:inline-flex;align-items:center;gap:6px;font-size:11px;font-weight:600;background:var(--soft);color:var(--dim);border-radius:20px;padding:3px 9px;margin-left:auto}
    .badge:before{content:"";width:6px;height:6px;background:currentColor;border-radius:50%}.badge[data-tone="ok"]{color:var(--ok);background:var(--ok-tint)}.badge[data-tone="active"]{color:var(--accent);background:var(--tint)}.badge[data-tone="warn"]{color:var(--warn);background:var(--warn-tint)}.badge[data-tone="error"]{color:var(--danger);background:var(--danger-tint)}
    .primary,.secondary{display:inline-flex;align-items:center;justify-content:center;gap:6px;border:1px solid transparent;border-radius:7px;min-height:33px;padding:5px 12px;font-size:12px;font-weight:600}.primary{background:#5650d3;color:white}.primary:not(:disabled):hover{background:#4540b4}.secondary{color:var(--dim);background:var(--bg);border-color:var(--border)}.secondary:hover{background:var(--soft)}
    .primary .icon,.secondary .icon{width:13px;height:13px}.meta,.label{color:var(--dim);font-size:12px}.meta{display:inline-flex;align-items:center;gap:6px}.meta .icon{width:14px;height:14px}
    .mono,code,pre{font-family:"SFMono-Regular",Consolas,"Liberation Mono",monospace}.label{font-weight:560}.error{margin:9px 0 0;padding:8px 10px;color:var(--danger);background:var(--danger-tint);border-radius:6px;font-size:12px;overflow-wrap:anywhere}
    .sr{position:absolute;width:1px;height:1px;padding:0;margin:-1px;overflow:hidden;clip-path:inset(50%);white-space:nowrap;border:0}
    @media(max-width:520px){.head,.foot{padding:10px 12px}.body{padding:13px 12px}.head,.foot{gap:7px}}
  `;

  class Widget extends HTMLElement {
    constructor() {
      super();
      this.attachShadow({ mode: "open" });
    }

    mount(markup, style = "") {
      this.shadowRoot.innerHTML = `<style>${commonStyle}${style}</style>${markup}`;
    }

    $(selector) {
      return this.shadowRoot.querySelector(selector);
    }

    badge(text, tone = "") {
      const element = this.$(".badge");
      element.textContent = text;
      element.dataset.tone = tone;
    }

    button(label, glyph) {
      const button = this.$(".primary");
      button.innerHTML = icon(glyph);
      button.append(document.createTextNode(label));
    }

    emit(name, detail) {
      this.dispatchEvent(new CustomEvent(name, { detail, bubbles: true, composed: true }));
    }
  }

  class CancellableWidget extends Widget {
    cancel() {
      this.controller?.abort();
    }

    newRun() {
      this.cancel();
      this.controller = new AbortController();
      return this.controller.signal;
    }

    disconnectedCallback() {
      this.cancel();
    }
  }

  class ModelStream extends CancellableWidget {
    constructor() {
      super();
      this.mount(`
        <article class="card">
          <header class="head"><span class="heading">${icon("stream")}对话输出</span><span role="status" class="badge"></span></header>
          <div class="body">
            <div class="question"><span class="label">用户</span><div id="question"></div></div>
            <div class="reply"><span class="avatar">${icon("bot")}</span><div class="answer"><strong>模型回复</strong><div id="answer"></div></div></div>
            <p hidden class="error" role="alert"></p>
          </div>
          <footer class="foot"><span class="meta">${icon("cadence")}<span id="pieces"></span></span><button class="primary" type="button"></button></footer>
        </article>`, `
        .question{display:flex;align-items:baseline;gap:9px;background:var(--soft);border-radius:7px;padding:8px 11px;font-size:13px;overflow-wrap:anywhere}
        .question .label{font-size:11px;flex:none}.reply{display:flex;gap:10px;margin-top:15px;align-items:flex-start}
        .avatar{width:29px;height:29px;flex:none;border-radius:8px;display:grid;place-items:center;background:var(--tint);color:var(--accent)}.avatar .icon{width:18px;height:18px}
        .answer{min-width:0}.answer strong{font-size:12px;line-height:1.4}.answer #answer{font-size:13px;line-height:1.8;min-height:2.8em;white-space:pre-wrap;overflow-wrap:anywhere}
        .answer #answer:empty:before{color:var(--dim)}#answer[data-state="ready"]:empty:before{content:"等待播放"}#answer[data-state="running"]:empty:before{content:"等待首个片段…"}#answer[data-state="paused"]:empty:before{content:"已暂停"}
        #answer[data-state="running"]:not(:empty):after{content:"";display:inline-block;width:2px;height:1em;margin-left:3px;background:var(--accent);vertical-align:-.12em}
      `);
      this.$(".primary").addEventListener("click", () => {
        if (this.state === "running") this.pause();
        else if (this.state === "paused") this.resume();
        else this.play();
      });
      this.preview("", "");
    }

    set prompt(value) {
      this.$("#question").textContent = String(value || "");
      this.$(".question").hidden = !value;
    }

    preview(prompt, answer = "") {
      this.cancel();
      this.prompt = prompt;
      this.$("#answer").textContent = answer;
      this.$(".error").hidden = true;
      this.$("#pieces").textContent = answer ? "完整示例" : "等待播放";
      this.setState("ready");
    }

    setState(state) {
      this.state = state;
      const [status, tone, action, glyph] = {
        ready: ["待播放", "", "播放输出", "play"],
        running: ["输出中", "active", "暂停", "pause"],
        paused: ["已暂停", "warn", "继续输出", "play"],
        done: ["已完成", "ok", "重新播放", "replay"],
        error: ["输出中断", "error", "重试", "replay"]
      }[state];
      this.badge(status, tone);
      this.button(action, glyph);
      this.$("#answer").dataset.state = state;
    }

    cancel() {
      super.cancel();
      this.release?.();
      this.release = null;
    }

    disconnectedCallback() {
      super.disconnectedCallback();
      if (this.state === "running" || this.state === "paused") this.setState("ready");
    }

    pause() {
      if (this.state === "running") this.setState("paused");
    }

    resume() {
      if (this.state !== "paused") return;
      this.setState("running");
      this.release?.();
      this.release = null;
    }

    async waitForResume(signal) {
      while (!signal.aborted && this.state === "paused") {
        await new Promise(resolve => { this.release = resolve; });
      }
    }

    async play() {
      const signal = this.newRun();
      const answer = document.createTextNode("");
      this.$("#answer").replaceChildren(answer);
      this.$(".error").hidden = true;
      this.$("#pieces").textContent = "已接收 0 个片段";
      this.setState("running");
      let pieces = 0;
      try {
        if (typeof this.source !== "function") throw new Error("请先设置 source 函数。");
        const chunks = await this.source({ signal });
        if (signal.aborted) return;
        for await (const chunk of chunks) {
          await this.waitForResume(signal);
          if (signal.aborted) return;
          answer.appendData(String(chunk));
          this.$("#pieces").textContent = `已接收 ${++pieces} 个片段`;
        }
        await this.waitForResume(signal);
        if (!signal.aborted) {
          this.setState("done");
          if (!pieces) this.$("#answer").textContent = "本次回复为空。";
          this.emit("model-complete", { pieces, text: answer.data });
        }
      } catch (error) {
        if (signal.aborted) return;
        this.setState("error");
        this.$(".error").textContent = error.message || String(error);
        this.$(".error").hidden = false;
      }
    }
  }

  class ModelPrompt extends Widget {
    static get observedAttributes() { return ["limit"]; }

    constructor() {
      super();
      this.mount(`
        <article class="card">
          <div class="head"><span class="heading">${icon("prompt")}撰写提示词</span><span class="badge" role="status"></span></div>
          <form><div class="body"><div class="chips" aria-label="示例提示词"></div><textarea aria-label="提示词" placeholder="输入你希望模型完成的任务…"></textarea>
            <div class="hint"><span>Enter 提交 · Shift + Enter 换行</span><span class="mono counter"></span></div></div>
            <div class="foot"><span class="meta receipt" role="status">等待输入</span><button type="submit" class="primary">${icon("send")}提交提示词</button></div></form>
        </article>`, `
        .chips{display:flex;align-items:center;gap:6px;flex-wrap:wrap;margin-bottom:10px}.chips:empty{display:none}.chips button{background:var(--tint);color:var(--accent);border:0;border-radius:6px;padding:4px 8px;font-size:11px}
        textarea{width:100%;display:block;resize:vertical;min-height:82px;border:1px solid var(--border);background:var(--bg);border-radius:7px;padding:9px 11px;font:inherit;font-size:13px}
        textarea::placeholder{color:var(--dim)}.hint{display:flex;justify-content:space-between;gap:5px;margin-top:6px;color:var(--dim);font-size:10px}.hint .over{color:var(--danger)}
        .receipt{overflow-wrap:anywhere;max-width:100%}
      `);
      const field = this.$("textarea");
      field.addEventListener("input", () => this.refresh());
      field.addEventListener("keydown", event => {
        if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
        event.preventDefault();
        this.$("form").requestSubmit();
      });
      this.$("form").addEventListener("submit", event => {
        event.preventDefault();
        const text = this.value.trim();
        if (!text || this.length > this.limit) return;
        this.value = "";
        this.$(".receipt").textContent = `已提交 ${Array.from(text).length} 字`;
        this.emit("model-submit", { text });
      });
      this.refresh();
    }

    get value() { return this.$("textarea").value; }
    set value(text) { this.$("textarea").value = String(text || ""); this.refresh(); }
    get length() { return Array.from(this.value).length; }
    get limit() { return Math.max(1, Number(this.getAttribute("limit")) || 400); }

    set suggestions(items) {
      const chips = this.$(".chips");
      chips.replaceChildren();
      for (const item of items) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.textContent = item.label;
        btn.addEventListener("click", () => {
          this.value = item.text;
          this.$("textarea").focus();
        });
        chips.append(btn);
      }
    }

    attributeChangedCallback() { this.refresh(); }

    refresh() {
      const over = this.length > this.limit;
      this.$(".counter").textContent = `${this.length} / ${this.limit}`;
      this.$(".counter").classList.toggle("over", over);
      this.$("textarea").setAttribute("aria-invalid", String(over));
      this.$(".primary").disabled = !this.value.trim() || over;
      this.badge(over ? "超出上限" : "可编辑", over ? "error" : "");
      this.$(".receipt").textContent = over ? `请减少 ${this.length - this.limit} 字` : (this.length ? "已输入草稿" : "等待输入");
    }
  }

  class ModelCadence extends CancellableWidget {
    constructor() {
      super();
      this.mount(`
        <article class="card"><div class="head"><span class="heading">${icon("cadence")}片段到达间隔</span><span class="badge" role="status"></span></div>
          <div class="body"><div class="metrics"><div><span class="label">中位间隔</span><strong id="median"></strong></div><div><span class="label">最长等待</span><strong id="peak"></strong></div><div><span class="label">超阈值</span><strong id="late"></strong></div></div>
          <div class="chart" role="group" aria-label="各片段的到达间隔，按片段可查看数值"></div>
          <div class="axis"><span>首个片段</span><span>最后片段</span></div></div>
          <div class="foot"><span class="meta" id="readout" role="status"></span><button type="button" class="primary"></button></div></article>`, `
        .metrics{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px;margin-bottom:13px}
        .metrics .label{display:block;font-size:11px}.metrics strong{font:650 clamp(16px,2vw,22px)/1.5 "SFMono-Regular",Consolas,monospace;letter-spacing:-.06em}
        .metrics strong small{font:500 10px/1 sans-serif;color:var(--dim);letter-spacing:0;margin-left:3px}
        .chart{display:flex;align-items:stretch;gap:3px;height:60px;background:repeating-linear-gradient(to top,var(--rule) 0 1px,transparent 1px 20px);border-bottom:1px solid var(--border)}
        .chart button{display:flex;align-items:end;flex:1;min-width:0;padding:0 1px;border:0;background:none;border-radius:3px}.chart button i{width:100%;max-width:32px;margin:auto auto 0;background:light-dark(#9692e7,#817acd);border-radius:3px 3px 0 0}
        .chart button[data-late="true"] i{background:light-dark(#d48c54,#e4a46f)}.chart button[aria-pressed="true"] i{background:var(--accent);outline:1px solid var(--accent);outline-offset:1px}
        .axis{display:flex;justify-content:space-between;color:var(--dim);font-size:10px;margin-top:4px}
      `);
      this._threshold = 300;
      this._intervals = [];
      this.selected = -1;
      this.$(".primary").addEventListener("click", () => this.play());
      this.intervals = [];
    }

    set threshold(value) {
      this._threshold = Math.max(0, Number(value) || 0);
      this.draw();
    }

    set intervals(values) {
      this.cancel();
      this._intervals = Array.from(values || []).map(Number).filter(n => Number.isFinite(n) && n >= 0);
      this.selected = -1;
      this.draw();
      this.idle();
    }

    idle() {
      this.badge("待播放");
      this.button("播放节奏", "play");
      this.$(".primary").disabled = !this._intervals.length;
    }

    disconnectedCallback() {
      super.disconnectedCallback();
      this.idle();
    }

    draw() {
      const samples = this._intervals;
      const sorted = [...samples].sort((a, b) => a - b);
      const n = samples.length;
      const median = n ? (sorted[Math.floor((n - 1) / 2)] + sorted[Math.floor(n / 2)]) / 2 : 0;
      const peak = sorted.at(-1) || 0;
      const late = samples.filter(value => value > this._threshold).length;
      this.$("#median").innerHTML = `${Math.round(median)}<small>ms</small>`;
      this.$("#peak").innerHTML = `${Math.round(peak)}<small>ms</small>`;
      this.$("#late").innerHTML = `${late}<small>个</small>`;
      const chart = this.$(".chart");
      chart.replaceChildren();
      for (const [index, value] of samples.entries()) {
        const bar = document.createElement("button");
        bar.type = "button";
        bar.dataset.late = String(value > this._threshold);
        bar.title = `片段 ${index + 1}，${value} 毫秒`;
        bar.setAttribute("aria-label", bar.title);
        const fill = document.createElement("i");
        fill.style.height = `${Math.max(4, (value / (peak || 1)) * 96)}%`;
        bar.append(fill);
        bar.addEventListener("click", () => { this.cancel(); this.idle(); this.select(index); });
        chart.append(bar);
      }
      this.select(this.selected);
    }

    select(index) {
      this.selected = index;
      for (const [i, bar] of Array.from(this.$(".chart").children).entries()) {
        bar.setAttribute("aria-pressed", String(i === index));
      }
      this.$("#readout").textContent = index < 0
        ? `${this._intervals.length} 个片段 · 阈值 ${this._threshold} ms`
        : `片段 ${index + 1} / ${this._intervals.length} · ${this._intervals[index]} ms`;
    }

    async play() {
      const signal = this.newRun();
      this.select(-1);
      this.badge("播放中", "active");
      this.$(".primary").disabled = true;
      for (const [index, value] of this._intervals.entries()) {
        await wait(value, signal);
        if (signal.aborted) return;
        this.select(index);
      }
      this.badge("已完成", "ok");
      this.button("重新播放", "replay");
      this.$(".primary").disabled = false;
    }
  }

  function wait(ms, signal) {
    return new Promise(resolve => {
      if (signal.aborted) { resolve(); return; }
      const timer = setTimeout(done, ms);
      function done() {
        clearTimeout(timer);
        signal.removeEventListener("abort", done);
        resolve();
      }
      signal.addEventListener("abort", done, { once: true });
    });
  }

  const formatNumber = new Intl.NumberFormat("zh-CN");
  class ModelContext extends Widget {
    constructor() {
      super();
      this.mount(`
        <article class="card"><div class="head"><span class="heading">${icon("context")}上下文预算</span><span class="badge" role="status"></span></div>
          <div class="body"><div class="total"><strong id="used"></strong><span class="meta" id="budget"></span></div><div class="meter" role="img"></div>
          <div class="legend"></div></div><div class="foot"><span class="meta" id="balance" role="status"></span></div></article>`, `
        .total{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}.total strong{font:650 30px/1.2 "SFMono-Regular",Consolas,monospace;letter-spacing:-.07em}
        .meter{display:flex;gap:0;background:var(--soft);border-radius:6px;height:13px;overflow:hidden;margin:13px 0 14px}.meter i{display:block;min-width:0}
        .legend{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:7px 16px}.legend>div{display:flex;align-items:center;gap:6px;color:var(--dim);font-size:12px}.legend i{width:8px;height:8px;border-radius:2px;flex:none}.legend b{margin-left:auto;color:var(--fg);font-weight:600;font-family:Consolas,monospace}
      `);
      this.usage = { limit: 8192, parts: [] };
    }

    set usage({ limit, parts }) {
      const valid = value => Number.isFinite(Number(value)) ? Math.max(0, Math.floor(Number(value))) : 0;
      const budget = Math.max(1, valid(limit));
      const items = Array.from(parts || [], part => ({ label: String(part.label), value: valid(part.value) }));
      const total = items.reduce((sum, part) => sum + part.value, 0);
      const balance = budget - total;
      const percent = Math.round(total / budget * 100);
      const palette = ["#7771db", "#5799c8", "#65ab96", "#d9a869"];
      this.$("#used").textContent = formatNumber.format(total);
      this.$("#budget").textContent = `/ ${formatNumber.format(budget)} tokens`;
      this.badge(balance < 0 ? "超出预算" : (percent >= 85 ? "接近上限" : "预算充足"), balance < 0 ? "error" : (percent >= 85 ? "warn" : "ok"));
      this.$("#balance").textContent = `${balance < 0 ? "超出" : "剩余"} ${formatNumber.format(Math.abs(balance))} tokens · 已分配 ${percent}%`;
      const meter = this.$(".meter");
      meter.setAttribute("aria-label", `已分配 ${percent}%，预算 ${budget} tokens`);
      const legend = this.$(".legend");
      meter.replaceChildren();
      legend.replaceChildren();
      items.forEach(({ label, value }, index) => {
        const color = palette[index % palette.length];
        const section = document.createElement("i");
        section.style.backgroundColor = color;
        section.style.width = `${value / Math.max(budget, total) * 100}%`;
        section.title = `${label} ${value} tokens`;
        meter.append(section);
        const row = document.createElement("div");
        const dot = document.createElement("i");
        dot.style.backgroundColor = color;
        const amount = document.createElement("b");
        amount.textContent = formatNumber.format(value);
        row.append(dot, document.createTextNode(label), amount);
        legend.append(row);
      });
    }
  }

  function pretty(data) {
    if (typeof data === "string") return data;
    try { return JSON.stringify(data, null, 2) ?? "无返回值"; }
    catch { return String(data); }
  }

  class ModelTool extends CancellableWidget {
    constructor() {
      super();
      this.mount(`
        <article class="card"><div class="head"><span class="heading">${icon("tool")}工具调用</span><span class="badge" role="status"></span></div>
          <div class="body"><strong class="tool-name mono"></strong><details open><summary>调用参数</summary><pre id="args"></pre></details>
          <details hidden id="result-box"><summary>返回结果</summary><pre id="result"></pre></details><p class="error" role="alert" hidden></p></div>
          <div class="foot"><span class="meta" id="tool-note"></span><button type="button" class="primary"></button></div></article>`, `
        .tool-name{display:block;font-size:14px;color:var(--accent);overflow-wrap:anywhere}details{margin-top:8px;border:1px solid var(--rule);border-radius:6px}summary{font-size:12px;padding:6px 9px;color:var(--dim)}pre{font-size:11px;line-height:1.6;margin:0;padding:7px 10px;background:var(--soft);border-radius:0 0 6px 6px;white-space:pre-wrap;overflow-wrap:anywhere}
      `);
      this.$(".primary").addEventListener("click", () => this.run());
      this.tool = { name: "tool", args: {} };
    }

    set tool({ name, args }) {
      this.cancel();
      this._args = args;
      this.$(".tool-name").textContent = String(name);
      this.$("#args").textContent = pretty(args);
      this.reset();
    }

    reset() {
      this.cancel();
      this.$("#result-box").hidden = true;
      this.$(".error").hidden = true;
      this.$(".primary").disabled = false;
      this.button("执行调用", "play");
      this.badge("待调用");
      this.$("#tool-note").textContent = "等待执行";
    }

    disconnectedCallback() { this.reset(); }

    async run() {
      const signal = this.newRun();
      this.$(".error").hidden = true;
      this.$("#result-box").hidden = true;
      this.$(".primary").disabled = true;
      this.badge("调用中", "active");
      this.$("#tool-note").textContent = "等待返回结果…";
      try {
        if (typeof this.invoke !== "function") throw new Error("请先设置 invoke 函数。");
        const result = await this.invoke(this._args, { signal });
        if (signal.aborted) return;
        this.$("#result").textContent = pretty(result);
        this.$("#result-box").hidden = false;
        this.$("#result-box").open = true;
        this.badge("成功", "ok");
        this.$("#tool-note").textContent = "已收到返回结果";
        this.button("再次调用", "replay");
        this.emit("model-tool-result", { result });
      } catch (error) {
        if (signal.aborted) return;
        this.badge("失败", "error");
        this.$(".error").textContent = error.message || String(error);
        this.$(".error").hidden = false;
        this.$("#tool-note").textContent = "可重新执行本次调用";
        this.button("重试调用", "replay");
      } finally {
        if (!signal.aborted) this.$(".primary").disabled = false;
      }
    }
  }

  class ModelFlow extends CancellableWidget {
    constructor() {
      super();
      this.mount(`
        <article class="card"><div class="head"><span class="heading">${icon("flow")}工作流执行</span><span class="badge" role="status"></span></div>
          <div class="body"><div class="nodes" role="group" aria-label="流程节点"></div><div class="inspector"><div class="label" id="node-title"></div><div id="node-detail"></div></div></div>
          <div class="foot"><span class="meta" id="progress"></span><button type="button" class="primary"></button></div></article>`, `
        .nodes{display:flex;align-items:stretch;gap:6px;flex-wrap:wrap}.node{flex:1 1 80px;min-width:0;background:var(--soft);border:1px solid var(--border);color:var(--fg);border-radius:7px;padding:8px 7px;display:grid;gap:3px;font-size:12px;text-align:left}.node strong{overflow-wrap:anywhere}.node small{font-size:10px;color:var(--dim)}
        .node[aria-pressed="true"]{border-color:var(--accent)}.node[data-state="执行中"]{background:var(--tint)}.node[data-state="已完成"] small{color:var(--ok)}.node[data-state="失败"] small{color:var(--danger)}
        .connector{color:var(--dim);align-self:center}.connector .icon{width:12px;height:12px}.inspector{padding:10px 11px;margin-top:13px;background:var(--soft);border-radius:7px;min-height:65px}
        #node-detail{font-size:12px;white-space:pre-wrap;overflow-wrap:anywhere;margin-top:4px}
        @media(max-width:520px){.nodes{gap:3px}.node{flex-basis:55px;padding:6px 4px;font-size:11px}.connector .icon{width:9px}}
      `);
      this.$(".primary").addEventListener("click", () => this.run());
      this.steps = [];
    }

    set steps(value) {
      this.cancel();
      this._steps = Array.from(value || []);
      this.reset();
    }

    reset() {
      this.cancel();
      this.results = [];
      this.states = this._steps.map(() => "待执行");
      this.selected = 0;
      this.failedAt = null;
      this.$(".primary").disabled = !this._steps.length;
      this.button("运行流程", "play");
      this.badge("待运行");
      this.draw();
    }

    disconnectedCallback() { this.reset(); }

    draw() {
      const nodes = this.$(".nodes");
      nodes.replaceChildren();
      this._steps.forEach((step, index) => {
        if (index) {
          const connector = document.createElement("span");
          connector.className = "connector";
          connector.innerHTML = icon("arrow");
          nodes.append(connector);
        }
        const node = document.createElement("button");
        node.type = "button";
        node.className = "node";
        node.dataset.state = this.states[index];
        const name = document.createElement("strong");
        name.textContent = step.label;
        const status = document.createElement("small");
        status.textContent = this.states[index];
        node.append(name, status);
        node.addEventListener("click", () => this.select(index));
        nodes.append(node);
      });
      this.select(this.selected);
      this.$("#progress").textContent = `${this.states.filter(state => state === "已完成").length} / ${this._steps.length} 个节点完成`;
    }

    select(index) {
      this.selected = index;
      this.shadowRoot.querySelectorAll(".node").forEach((node, i) => node.setAttribute("aria-pressed", String(i === index)));
      const step = this._steps[index];
      this.$("#node-title").textContent = step ? `${step.label} · ${this.states[index]}` : "暂无节点";
      this.$("#node-detail").textContent = this.results[index] === undefined ? (step?.description || "") : pretty(this.results[index]);
    }

    async run() {
      if (!this._steps.length) return;
      if (this.failedAt === null) this.reset();
      const start = this.failedAt ?? 0;
      const signal = this.newRun();
      this.failedAt = null;
      this.$(".primary").disabled = true;
      this.badge("执行中", "active");
      for (let index = start; index < this._steps.length; index++) {
        this.selected = index;
        this.states[index] = "执行中";
        this.results[index] = undefined;
        this.draw();
        try {
          const result = await this._steps[index].run({ signal, previous: this.results[index - 1] });
          if (signal.aborted) return;
          this.results[index] = result;
          this.states[index] = "已完成";
        } catch (error) {
          if (signal.aborted) return;
          this.results[index] = error.message || String(error);
          this.states[index] = "失败";
          this.failedAt = index;
          this.badge("执行失败", "error");
          this.button("从此节点重试", "replay");
          this.$(".primary").disabled = false;
          this.draw();
          return;
        }
      }
      this.badge("已完成", "ok");
      this.button("重新运行", "replay");
      this.$(".primary").disabled = false;
      this.draw();
      this.emit("model-flow-complete", { results: [...this.results] });
    }
  }

  const registry = {
    "model-stream": ModelStream, "model-prompt": ModelPrompt, "model-cadence": ModelCadence,
    "model-context": ModelContext, "model-tool": ModelTool, "model-flow": ModelFlow
  };
  for (const [tag, constructor] of Object.entries(registry)) {
    if (!customElements.get(tag)) customElements.define(tag, constructor);
  }
  window.ModelUI = Object.freeze({ icon, delay: wait });
})();
