// 来源：Wire Lab。由 helm/backend/deploy/sync_wire_renderers.py 同步，来源声明与许可证见 helm/frontend/wire-licenses/。
(function () {
"use strict";
// 移植自指定会话最终 power/field.js。逐条路径保有独立火花状态，共用画布视口和合成图层。
const forks=[
      {i:3,n:24,s:-1,h:37,phase:3},
      {i:17,n:29,s:1,h:42,phase:8},
      {i:45,n:25,s:-1,h:36,phase:12},
      {i:64,n:25,s:1,h:32,phase:20},
      {i:32,n:21,s:-1,h:27,phase:26}, {i:53,n:25,s:1,h:35,phase:32},
      {i:10,n:15,s:1,h:24,phase:39}, {i:72,n:16,s:-1,h:30,phase:46}
    ];

function createArcPainter(ctx, seed) {
  const sampleCount = 90;
  let sparks = [];
  let widthScale=1;

  let nextSpark = 0;
  let burstEmitted = false;
  let randomState = seed;

  function rand() {
    randomState = (Math.imul(randomState,1664525) + 1013904223) >>> 0;
    return randomState / 4294967296;
  }
  const mix = (a,b,t) => a + (b-a)*t;
  const smooth = t => t*t*(3-2*t);
  function hash(i,j,key) {
    let n=Math.imul(i+4517,374761393)^Math.imul(j+7823,668265263)^Math.imul(key,1274126177);
    n=Math.imul(n^(n>>>13),1274126177);
    return ((n^(n>>>16))>>>0)/2147483648-1;
  }
  // 连续时间噪声让粗分支保持一段时间，细节可以在其上快速变化。
  function noise(u,t,key) {
    const i=Math.floor(u),j=Math.floor(t),x=smooth(u-i),y=smooth(t-j);
    return mix(mix(hash(i,j,key),hash(i+1,j,key),x),
               mix(hash(i,j+1,key),hash(i+1,j+1,key),x),y);
  }

  const sample = new Float64Array(4);
  function axis(path,u) {
    path.find(u*path.length,sample);
    return {x:sample[0], y:sample[1], nx:-sample[3], ny:sample[2]};
  }
  function bend(p,w) {
    return {x:p.x+p.nx*w,y:p.y+p.ny*w,nx:p.nx,ny:p.ny};
  }
  function stroke(points,color,width) {
    ctx.strokeStyle=color;
    ctx.lineWidth=width*widthScale;
    ctx.beginPath();
    ctx.moveTo(points[0].x,points[0].y);
    for(let i=1;i<points.length;i++) ctx.lineTo(points[i].x,points[i].y);
    ctx.stroke();
  }

  function aura(x,y,r,color,opacity) {
    const light=ctx.createRadialGradient(x,y,0,x,y,r);
    light.addColorStop(0,`rgba(${color},${opacity})`);
    light.addColorStop(.22,`rgba(${color},${opacity*.60})`);
    light.addColorStop(1,`rgba(${color},0)`);
    ctx.fillStyle=light;
    ctx.fillRect(x-r,y-r,r*2,r*2);
  }

  function emit(origin,count,power,loose,now,heading=0) {
    for(let i=0;i<count;i++) {
      const angle=heading+(rand()-.5)*(loose?Math.PI*1.75:2.35);
      const speed=(55+210*Math.pow(rand(),.7))*power;
      sparks.push({
        x:origin.x,y:origin.y, born:now,
        vx:Math.cos(angle)*speed,vy:Math.sin(angle)*speed-17,
        life:(.12+rand()*.23)*(power>.9?1.32:1),
        width:.55+rand()*.95, warm:loose&&rand()>(power>.9?.57:.87)
      });
    }
  }
  function sparksAt(now) {
    sparks=sparks.filter(p=>now-p.born < p.life);
    for(const p of sparks) {
      const age=now-p.born;
      const fade=(1-age/p.life)**1.4;
      const x=p.x+p.vx*age,y=p.y+p.vy*age+125*age**2;
      const trace=Math.min(age,.046)*(1-.33*age/p.life);
      const px=x-p.vx*trace, py=y-(p.vy+250*age)*trace;
      const color=p.warm?'255,164,77':'116,198,255';
      const duo=[{x:px,y:py},{x,y}];
      stroke(duo,`rgba(${color},${.43*fade})`,p.width*2.35);
      stroke(duo,`rgba(246,252,255,${.9*fade})`,p.width*.62);
    }
  }

  function mainFilament(path,t,releaseAge,scale) {
    const surge = releaseAge>=0 ? 1+Math.exp(-releaseAge*11)*.42 : 1;
    const wave=.17*noise(t*.75,1.5,1)+1;
    return Array.from({length:sampleCount+1},(_,i)=>{
      const u=i/sampleCount;
      const envelope=Math.sin(Math.PI*u)**.55;
      const sway = 17*noise(u*12+3,t*7,11) + 12*noise(u*31-1,t*14,23)
        + 8*noise(u*81,t*20,37) + 6*noise(u*151,t*26,41);
      return bend(axis(path,u),envelope*sway*surge*wave*scale);
    });
  }

  function secondary(paths,t,opacity,scale,count) {
    for(let fi=0;fi<count;fi++) {
      const f=forks[fi];
      const base=f.i+Math.round(4*noise(t*4,2,f.phase));
      const life=.10+.70*Math.pow(.5+.5*Math.sin(t*15+f.phase),2);
      const trace=[];
      for(let j=0;j<=f.n;j++){
        const i=Math.max(0,Math.min(sampleCount,base+j));
        const u=j/f.n,q=paths[i];
        const jump=f.s*f.h*Math.sin(Math.PI*u*.92)**1.1*(.73+.28*noise(t*7,3,f.phase));
        const crack=13*noise(i*.68,t*15,f.phase)*Math.sin(Math.PI*u);
        trace.push(bend(q,(jump+crack)*scale));
      }
      stroke(trace,`rgba(49,135,255,${opacity*life*.45})`,3.4);
      stroke(trace,`rgba(150,218,255,${opacity*life*.96})`,.85);
      if(life>.55) {
        const root=trace[Math.ceil(trace.length*.42)],side=-f.s;
        const ends=Array.from({length:7},(_,i)=>{
          const u=i/6;
          return {x:root.x+(root.ny*i*6.1+root.nx*side*17*u)*scale,
                  y:root.y+(-root.nx*i*6.1+root.ny*side*17*u+noise(u*5,t*12,f.phase+17)*10*u)*scale};
        });
        stroke(ends,`rgba(127,198,255,${opacity*life*.46})`,.72);
      }
    }
  }

  function flare(point,r,strength) {
    aura(point.x,point.y,r,'33,113,255',strength*.52);
    aura(point.x,point.y,r*.42,'91,195,255',strength*.79);
    aura(point.x,point.y,4.8,'233,250,255',strength*.83);
  }

  function draw(path,phase,now,releaseAge,reduced,light,strength=1,branches=4,gain=1) {
    if(strength<=0||gain<=0)return;
    widthScale=Math.sqrt(strength);
    const active=releaseAge<0;
    const t=reduced?1.3:phase+seed*.013;
    const source=axis(path,0),end=axis(path,1);
    const scale=Math.max(.22,Math.min(1,path.length/250));
    ctx.save();
    ctx.globalAlpha=Math.min(1,strength)*gain;
    ctx.globalCompositeOperation='source-over';
    ctx.lineJoin='round';
    ctx.lineCap='round';
    const charge=active?1:(releaseAge>=0?Math.max(0,1-releaseAge/.54)**1.55:0);
    if(charge>.015){
      const core=mainFilament(path,t,releaseAge,scale*(.55+.45*widthScale));
      if(light)stroke(core,'rgba(22,61,155,'+(.7*charge)+')',5.3);
      ctx.globalCompositeOperation='lighter';
      const shake=.84+.16*noise(t*27,2,8);
      const heat=charge*shake;
      ctx.shadowColor=`rgba(43,109,255,${.70*charge})`;
      ctx.shadowBlur=14*widthScale;
      stroke(core,`rgba(34,78,245,${.34*heat})`,10.4);
      ctx.shadowBlur=7*widthScale;
      stroke(core,`rgba(68,165,255,${.48*heat})`,4.5);
      ctx.shadowBlur=0;
      secondary(core,t,charge,scale,branches);
      ctx.lineJoin='miter';
      ctx.miterLimit=3.8;
      stroke(core,`rgba(98,185,255,${.75*heat})`,2.8);
      for(let i=0;i<sampleCount;i+=4) {
        const hot = .55+.45*(.5+.5*noise(i*.172,t*18,63));
        stroke(core.slice(i,i+5),`rgba(232,251,255,${heat*hot})`,.64+.69*hot);
      }
      ctx.lineJoin='round';
      // 三个亮段沿主弧前进，照亮它们经过的局部。
      for(let k=0;k<3;k++) {
        const u=((t*(2.15+.19*k)+.32*k)%1);
        const i=Math.round(u*sampleCount);
        const fade=Math.min(1,i/5,(sampleCount-i)/5);
        const v=core[i];
        if(fade<=0) continue;
        aura(v.x,v.y,25,'70,137,255',charge*fade*.77);
        aura(v.x,v.y,9,'146,221,255',charge*fade*.81);
        stroke(core.slice(Math.max(0,i-8), Math.min(sampleCount+1,i+3)),
               `rgba(243,254,255,${charge*fade*.95})`,2.25);
      }
      const pulse=.70+.23*Math.sin(t*39)+.10*noise(t*20,3,4);
      flare(source,29*widthScale,charge*pulse);
      flare(end,(active?29:47)*widthScale,charge*(.95+.18*pulse));
      if(!reduced&&active&&now>=nextSpark) {
        nextSpark=now+.042+rand()*.025;
        emit(end,3+Math.floor(rand()*3),.72,true,now,Math.atan2(end.y-source.y,end.x-source.x)+Math.PI);
        if(rand()<.65) emit(source,1+Math.floor(rand()*2),.58,false,now,0);
      }
    }
    if(!reduced && !active && !burstEmitted) {
      burstEmitted=true;
      emit(end,Math.round(34*widthScale),1.21,true,now,Math.atan2(end.y-source.y,end.x-source.x));
      emit(source,Math.round(15*widthScale),.87,false,now,0);
    }
    if(!reduced)sparksAt(now);
    ctx.restore();
  }
  return draw;
}

// xyflow/xyflow @ 6ec942fc6501 · MIT. Local build uses the four standalone Position values.
const Position = {
    Left: 'left',
    Right: 'right',
    Top: 'top',
    Bottom: 'bottom'
};
function getBezierEdgeCenter({ sourceX, sourceY, targetX, targetY, sourceControlX, sourceControlY, targetControlX, targetControlY }) {
    const centerX = sourceX * 0.125 + sourceControlX * 0.375 + targetControlX * 0.375 + targetX * 0.125;
    const centerY = sourceY * 0.125 + sourceControlY * 0.375 + targetControlY * 0.375 + targetY * 0.125;
    const offsetX = Math.abs(centerX - sourceX);
    const offsetY = Math.abs(centerY - sourceY);
    return [
        centerX,
        centerY,
        offsetX,
        offsetY
    ];
}
function calculateControlOffset(distance, curvature) {
    if (distance >= 0) {
        return 0.5 * distance;
    }
    return curvature * 25 * Math.sqrt(-distance);
}
function getControlWithCurvature({ pos, x1, y1, x2, y2, c }) {
    switch(pos){
        case Position.Left:
            return [
                x1 - calculateControlOffset(x1 - x2, c),
                y1
            ];
        case Position.Right:
            return [
                x1 + calculateControlOffset(x2 - x1, c),
                y1
            ];
        case Position.Top:
            return [
                x1,
                y1 - calculateControlOffset(y1 - y2, c)
            ];
        case Position.Bottom:
            return [
                x1,
                y1 + calculateControlOffset(y2 - y1, c)
            ];
    }
}
function getBezierPath({ sourceX, sourceY, sourcePosition = Position.Bottom, targetX, targetY, targetPosition = Position.Top, curvature = 0.25 }) {
    const [sourceControlX, sourceControlY] = getControlWithCurvature({
        pos: sourcePosition,
        x1: sourceX,
        y1: sourceY,
        x2: targetX,
        y2: targetY,
        c: curvature
    });
    const [targetControlX, targetControlY] = getControlWithCurvature({
        pos: targetPosition,
        x1: targetX,
        y1: targetY,
        x2: sourceX,
        y2: sourceY,
        c: curvature
    });
    const [labelX, labelY, offsetX, offsetY] = getBezierEdgeCenter({
        sourceX,
        sourceY,
        targetX,
        targetY,
        sourceControlX,
        sourceControlY,
        targetControlX,
        targetControlY
    });
    return [
        `M${sourceX},${sourceY} C${sourceControlX},${sourceControlY} ${targetControlX},${targetControlY} ${targetX},${targetY}`,
        labelX,
        labelY,
        offsetX,
        offsetY
    ];
}

const NS='http://www.w3.org/2000/svg';
const clamp=(value,lo,hi)=>Math.max(lo,Math.min(hi,value));
const distance=(a,b)=>Math.hypot(a.x-b.x,a.y-b.y);
function svg(tag,attrs={}) {
  const el=document.createElementNS(NS,tag);
  for(const [key,value] of Object.entries(attrs)) el.setAttribute(key,String(value));
  return el;
}
function size(mobile) { return mobile ? {w:132,h:57} : {w:154,h:68}; }
function curve(a,b,mobile) {
  return getBezierPath({sourceX:a.x,sourceY:a.y,targetX:b.x,targetY:b.y,
    sourcePosition:a.side||(mobile?'bottom':'right'),targetPosition:b.side||(mobile?'top':'left')})[0];
}
// 用 SVG 的长度和端点切线适配原项目 LinkPath，动态形状由上游解算器写回。
function cableBase(a,b,mobile) {
  const d=curve(a,b,mobile);
  const path=svg('path',{d});
  const length=Math.max(path.getTotalLength(),0.001);
  const tangent=end=>{
    const s=path.getPointAtLength(end?Math.max(0,length-1):0);
    const t=path.getPointAtLength(end?length:Math.min(length,1));
    const m=Math.hypot(t.x-s.x,t.y-s.y)||1;
    return [(t.x-s.x)/m,(t.y-s.y)/m];
  };
  const first=tangent(false),last=tangent(true);
  return {a:[a.x,a.y],b:[b.x,b.y],length,d,
    find(pos,out){const end=pos>0,point=end?b:a,t=end?last:first;out.set([point.x,point.y,t[0],t[1]]);},
    follow(points,n){const s=[];for(let i=0;i<n;i++)s.push((i?'L':'M')+points[2*i].toFixed(2)+' '+points[2*i+1].toFixed(2));this.d=s.join(' ');},
  };
}
// 绘制、透镜、框选与剪线共享同一条 SVG 的弧长采样。路径改变才失效。
const measurements=new WeakMap();
function measurePath(element){
  const d=element.getAttribute('d'),cached=measurements.get(element);
  if(cached?.d===d)return cached;
  let bounds,points,length;
  const shape={d,
    get bounds(){return bounds??=element.getBBox();},
    get length(){return length??=Math.max(.001,element.getTotalLength());},
    get points(){
      if(!points){
        const count=clamp(Math.ceil(this.length/6),4,1024);
        points=Array.from({length:count+1},(_,i)=>element.getPointAtLength(this.length*i/count));
      }
      return points;
    }
  };
  measurements.set(element,shape);return shape;
}
function overlaps(box,left,top,right,bottom){
  return box.x<=right&&box.x+box.width>=left&&box.y<=bottom&&box.y+box.height>=top;
}
function nearestPoint(path,point){
  const {points,length}=measurePath(path),stride=length/(points.length-1);
  let i=0,best=Infinity;
  for(let j=0;j<points.length;j++){
    const gap=distance(points[j],point);if(gap<best){i=j;best=gap;}
  }
  let along=i*stride;
  for(let step=stride/2;step>.45;step/=2){
    const initial=along;
    for(const pos of [Math.max(0,initial-step),Math.min(length,initial+step)]){
      const gap=distance(path.getPointAtLength(pos),point);if(gap<best){best=gap;along=pos;}
    }
  }
  return {distance:best,point:path.getPointAtLength(along)};
}
function crosses(a,b,c,d) {
  const det=(p,q,r)=>(q.x-p.x)*(r.y-p.y)-(q.y-p.y)*(r.x-p.x);
  const overlap=(a,b,c,d)=>Math.max(a,b)>=Math.min(c,d)&&Math.max(c,d)>=Math.min(a,b);
  return overlap(a.x,b.x,c.x,d.x)&&overlap(a.y,b.y,c.y,d.y)&&det(a,b,c)*det(a,b,d)<=0&&det(c,d,a)*det(c,d,b)<=0;
}

// 只给插入点相邻的上下游让位。无碰撞时保留原来的排布。
function openInsertionSpace(data, edge, nodeId, mobile) {
  const nodes=new Map(data.nodes.map(n=>[n.id,n]));
  const source=nodes.get(edge.from), target=nodes.get(edge.to), added=nodes.get(nodeId);
  const {w,h}=size(mobile), gap=mobile?14:22;
  const horizontal=Math.abs(target.x-source.x)/w>=Math.abs(target.y-source.y)/h;
  const axis=horizontal?'x':'y', across=horizontal?'y':'x';
  const spacing=(horizontal?w:h)+gap, clearance=(horizontal?h:w)+gap;
  const direction=Math.sign(target[axis]-source[axis])||1;
  for(const [neighbor,upstream] of [[source,true],[target,false]]){
    if(Math.abs(neighbor[across]-added[across])>=clearance)continue;
    const sign=upstream?-direction:direction;
    const required=spacing-(neighbor[axis]-added[axis])*sign;
    if(required<=0)continue;
    const visited=new Set([nodeId]), pending=[neighbor.id];
    while(pending.length){
      const id=pending.pop();
      if(visited.has(id))continue;
      visited.add(id);nodes.get(id)[axis]+=sign*required;
      for(const link of data.edges){
        if(upstream&&link.to===id)pending.push(link.from);
        if(!upstream&&link.from===id)pending.push(link.to);
      }
    }
  }
}

function sampledPath(element) {
  const {length,points:samples}=measurePath(element),steps=samples.length-1;
  const path={length,find(s,out){
    const at=clamp(s*steps/length,0,steps),i=Math.min(steps-1,Math.floor(at));
    const a=samples[i],b=samples[i+1],dx=b.x-a.x,dy=b.y-a.y,unit=Math.hypot(dx,dy)||1;
    out.set([a.x+dx*(at-i),a.y+dy*(at-i),dx/unit,dy/unit]);
  }};
  return {path,len:length,chain:length,u0:0,local:t=>t,within:t=>t>=0&&t<=1};
}

// 从被拖的一端断开时，让最强的一束火花落在松手位置。
function arcPath(segment,reverse){
  const path=segment.path;
  if(!reverse)return path;
  return {length:path.length,find(s,out){
    path.find(path.length-s,out);out[2]=-out[2];out[3]=-out[3];
  }};
}

const routedPath=(()=>{
// 在障碍边界与端点形成的网格里搜索。只有位置或转向点变化时重新计算。
const between = (v, a, b) => v > Math.min(a, b) && v < Math.max(a, b);
const inside = (p, r) => between(p.x, r.l, r.r) && between(p.y, r.t, r.b);
const free = (a, b, boxes) => !boxes.some(
    r => a.x === b.x ? between(a.x, r.l, r.r) && Math.min(a.y, b.y) < r.b && Math.max(a.y, b.y) > r.t :
                       between(a.y, r.t, r.b) && Math.min(a.x, b.x) < r.r && Math.max(a.x, b.x) > r.l);
function lead(p, side, boxes) {
  const [x, y] = {left: [-1, 0], right: [1, 0], top: [0, -1], bottom: [0, 1]}[side];
  let length = 14;
  for (const r of boxes) {
    if (inside(p, r)) continue;
    if (x && between(p.y, r.t, r.b)) {
      const gap = x > 0 ? r.l - p.x : p.x - r.r;
      if (gap >= 0) length = Math.min(length, gap / 2);
    }
    if (y && between(p.x, r.l, r.r)) {
      const gap = y > 0 ? r.t - p.y : p.y - r.b;
      if (gap >= 0) length = Math.min(length, gap / 2);
    }
  }
  return {x: p.x + x * length, y: p.y + y * length};
}
function route(a, b, boxes) {
  boxes = boxes.filter(r => !inside(a, r) && !inside(b, r));
  // 常见的直连和一个拐点已有最短路径，直接返回，无需建立搜索网格。
  if ((a.x === b.x || a.y === b.y) && free(a, b, boxes)) return [a, b];
  for (const corner of [{x: b.x, y: a.y}, {x: a.x, y: b.y}]) {
    if (free(a, corner, boxes) && free(corner, b, boxes)) return [a, corner, b];
  }
  const coords = (axis, lo, hi) => [...new Set([a[axis], b[axis], ...boxes.flatMap(r => [r[lo], r[hi]])])].sort((m, n) => m - n);
  const xs = coords('x', 'l', 'r'), ys = coords('y', 't', 'b');
  const cost = p => Math.abs(p.x - b.x) + Math.abs(p.y - b.y);
  const start = {...a, i: xs.indexOf(a.x), j: ys.indexOf(a.y), g: 0, d: -1};
  const queue = [{...start, f: cost(a)}], best = new Map();
  while (queue.length) {
    const p = queue.pop();
    if (p.g > best.get(p.key)) continue;
    if (p.x === b.x && p.y === b.y) {
      const path = [];
      for (let n = p; n; n = n.prev) path.push({x: n.x, y: n.y});
      return path.reverse();
    }
    for (const [di, dj] of [[1, 0], [-1, 0], [0, 1], [0, -1]]) {
      const i = p.i + di, j = p.j + dj, x = xs[i], y = ys[j], d = di ? 0 : 1;
      if (x === undefined || y === undefined) continue;
      const g = p.g + Math.abs(x - p.x) + Math.abs(y - p.y) + (p.d >= 0 && p.d !== d ? 16 : 0),
            key = (j * xs.length + i) * 2 + d;
      if (g >= (best.get(key) ?? Infinity) || !free(p, {x, y}, boxes)) continue;
      best.set(key, g);
      const f = g + cost({x, y}), n = {x, y, i, j, d, g, key, f, prev: p};
      let l = 0, r = queue.length;
      while (l < r) {
        const m = (l + r) >> 1;
        if (queue[m].f > f)
          l = m + 1;
        else
          r = m;
      }
      queue.splice(l, 0, n);
    }
  }
  return [a, {x: a.x, y: b.y}, b];
}
function routedPath(a, b, rects, style, startSide, endSide, sourceId, targetId, bounds) {
  const gap = (p, r) => Math.max(r.l - p.x, p.x - r.r, r.t - p.y, p.y - r.b, 0);
  const boxes = rects.map(r => {
    const padding = r.id === sourceId || r.id === targetId ? 0 : Math.min(8, gap(a, r) / 2, gap(b, r) / 2);
    return {id: r.id, l: r.l - padding, r: r.r + padding, t: r.t - padding, b: r.b + padding};
  });
  const start = startSide ? lead(a, startSide, boxes.filter(r => r.id !== sourceId)) : a,
        end = endSide ? lead(b, endSide, boxes.filter(r => r.id !== targetId)) : b;
  const pts = [];
  for (const p of [a, ...route(start, end, boxes), b]) {
    const last = pts.at(-1), prev = pts.at(-2);
    if (last && last.x === p.x && last.y === p.y) continue;
    if (prev && ((prev.x === last.x && last.x === p.x) || (prev.y === last.y && last.y === p.y))) pts.pop();
    pts.push(p);
  }
  if (bounds) {
    // 记录留有安全间距的走线范围。拖动远处的卡片无需使这段缓存失效。
    bounds.l = Math.min(...pts.map(p => p.x)) - 16;
    bounds.r = Math.max(...pts.map(p => p.x)) + 16;
    bounds.t = Math.min(...pts.map(p => p.y)) - 16;
    bounds.b = Math.max(...pts.map(p => p.y)) + 16;
  }
  let d = 'M ' + a.x + ' ' + a.y;
  for (let i = 1; i < pts.length - 1; i++) {
    const p = pts[i], prev = pts[i - 1], next = pts[i + 1];
    const k = style === 'metro' ?
        Math.min(24, Math.hypot(p.x - prev.x, p.y - prev.y) / 2, Math.hypot(next.x - p.x, next.y - p.y) / 2) :
        0;
    const l = {x: p.x + Math.sign(prev.x - p.x) * k, y: p.y + Math.sign(prev.y - p.y) * k},
          r = {x: p.x + Math.sign(next.x - p.x) * k, y: p.y + Math.sign(next.y - p.y) * k};
    const clear = !boxes.some(
        box => Math.min(l.x, r.x) < box.r && Math.max(l.x, r.x) > box.l && Math.min(l.y, r.y) < box.b &&
            Math.max(l.y, r.y) > box.t);
    d += k && clear ? ' L ' + l.x + ' ' + l.y + ' L ' + r.x + ' ' + r.y : ' L ' + p.x + ' ' + p.y;
  }
  return d + ' L ' + b.x + ' ' + b.y;
}

return routedPath;})();
function makeCables(wake) {
const L={physicsProfile:'rope',physicsAmount:1},live={wires:0};
// AEmotionStudio · GPL-3.0-or-later. 2026-12-06: stripped types and mapped host imports. Original source: aemotion-physics.ts.
const PROFILES = {
    rope: {
        gravity: 1400,
        damping: 0.88,
        slack: 1.06,
        passes: 6,
        bend: 0.06
    },
    whip: {
        gravity: 1200,
        damping: 0.95,
        slack: 1.02,
        passes: 10,
        bend: 0.06
    },
    gel: {
        gravity: 300,
        damping: 0.93,
        slack: 1.12,
        passes: 3,
        bend: 0.03
    }
};
const STEP = 1 / 60;
const SUBSTEPS = 4;
const EARLY = 0.001;
const FEWEST = 12;
const MOST = 16;
const SPAN = 48;
const WAKE = 0.5;
const SLEEPY = 0.5;
const REST_S = 0.3;
const FASTEST = 3000;
const SETTLING = 0.85;
const SETTLED = 1.5;
const SETTLE_STEPS = 240;
const MISSED = 2;
const PRUNE = 120;
const BETWEEN = 4;
class Wire {
    p = new Float64Array(2 * MOST);
    q = new Float64Array(2 * MOST);
    n = 0;
    reach = 0;
    span = 0;
    gravity = 0;
    damping = 0;
    passes = 0;
    bend = 0;
    pass = -Infinity;
    awake = false;
    still = 0;
    rested = new Float64Array(10);
}
const wires = new Map();
let pass = 0;
let graph;
let workflow;
let held = false;
const laid = [];
let due = 0;
function startWires(shown, still) {
    pass += shown === graph && shown?.id === workflow ? 1 : MISSED + 2;
    graph = shown;
    workflow = shown?.id;
    held = still;
    laid.length = 0;
}
function wireOf(key) {
    let wire = wires.get(key);
    if (!wire) wires.set(key, wire = new Wire());
    return wire.pass === pass ? undefined : wire;
}
const forget = (wire, key)=>{
    if (pass - wire.pass > PRUNE) wires.delete(key);
};
function swinging() {
    let awake = 0;
    for (const wire of laid)if (wire.awake) awake++;
    return live.wires = awake;
}
function endWires() {
    if (swinging()) wake();
    wires.forEach(forget);
}
const here = new Float64Array(4);
function put(p, i, x, y, from = p, j = i) {
    const moved = Math.sqrt((x - from[j]) ** 2 + (y - from[j + 1]) ** 2);
    p[i] = x;
    p[i + 1] = y;
    return moved;
}
function pin(wire, path) {
    const { gravity, damping, slack, passes, bend } = PROFILES[L.physicsProfile];
    const { p, n, rested } = wire;
    const length = path.length;
    wire.gravity = gravity * L.physicsAmount;
    wire.damping = damping;
    wire.passes = passes;
    wire.bend = bend;
    wire.reach = length / (n - 1);
    wire.span = (length * (1 + (slack - 1) * L.physicsAmount) - 2 * wire.reach) / (n - 3);
    const last = 2 * (n - 1);
    const [ax, ay] = path.a;
    const [bx, by] = path.b;
    let moved = wire.gravity === rested[9] ? Math.abs(wire.span - rested[8]) * (n - 3) : Infinity;
    path.find(0, here);
    moved = Math.max(moved, put(p, 0, ax, ay, rested, 0), put(p, 2, ax + here[2] * wire.reach, ay + here[3] * wire.reach, rested, 2));
    path.find(length, here);
    return Math.max(moved, put(p, last - 2, bx - here[2] * wire.reach, by - here[3] * wire.reach, rested, 4), put(p, last, bx, by, rested, 6));
}
function relax(wire, back) {
    const { p, n, span } = wire;
    for(let k = 1; k < n - 2; k++){
        const j = back ? n - 2 - k : k;
        const i = 2 * j;
        const dx = p[i + 2] - p[i];
        const dy = p[i + 3] - p[i + 1];
        const d = Math.sqrt(dx * dx + dy * dy);
        if (!d) continue;
        const from = j > 1 ? 1 : 0;
        const to = j < n - 3 ? 1 : 0;
        const f = (d - span) / d / (from + to);
        p[i] += dx * f * from;
        p[i + 1] += dy * f * from;
        p[i + 2] -= dx * f * to;
        p[i + 3] -= dy * f * to;
    }
}
const bends = new Float64Array(2 * MOST);
function straighten(wire) {
    const { p, n, bend } = wire;
    for(let i = 2; i < 2 * n - 2; i++)bends[i] = p[i - 2] - 2 * p[i] + p[i + 2];
    bends[0] = bends[1] = bends[2 * n - 2] = bends[2 * n - 1] = 0;
    for(let i = 4; i < 2 * n - 4; i++)p[i] -= bend * (bends[i - 2] - 2 * bends[i] + bends[i + 2]);
}
function step(wire, damping) {
    const { p, q } = wire;
    const end = 2 * (wire.n - 2);
    const fall = wire.gravity * STEP * STEP;
    const most = FASTEST * STEP;
    for(let i = 4; i < end; i += 2){
        let vx = (p[i] - q[i]) * damping;
        let vy = (p[i + 1] - q[i + 1]) * damping + fall;
        const v = Math.sqrt(vx * vx + vy * vy);
        if (v > most) {
            vx *= most / v;
            vy *= most / v;
        }
        q[i] = p[i];
        q[i + 1] = p[i + 1];
        p[i] += vx;
        p[i + 1] += vy;
    }
    straighten(wire);
    for(let k = 0; k < wire.passes; k++)relax(wire, k % 2 === 1);
    let fastest = 0;
    for(let i = 4; i < end; i += 2)fastest = Math.max(fastest, (p[i] - q[i]) ** 2 + (p[i + 1] - q[i + 1]) ** 2);
    return Math.sqrt(fastest) / STEP;
}
function sleep(wire) {
    const { p, n, rested } = wire;
    const last = 2 * (n - 1);
    rested.set(p.subarray(0, 4));
    rested.set(p.subarray(last - 2, last + 2), 4);
    rested[8] = wire.span;
    rested[9] = wire.gravity;
    wire.awake = false;
}
const curve = new Float64Array(2 * ((MOST - 1) * BETWEEN + 1));
function shape(wire, path) {
    const { p, n } = wire;
    let m = 0;
    for(let j = 0; j < n - 1; j++){
        const a = 2 * Math.max(0, j - 1);
        const b = 2 * j;
        const d = 2 * Math.min(n - 1, j + 2);
        for(let s = 0; s < BETWEEN; s++, m += 2){
            const t = s / BETWEEN;
            for(let k = 0; k < 2; k++){
                const p0 = p[a + k];
                const p1 = p[b + k];
                const p2 = p[b + 2 + k];
                const p3 = p[d + k];
                curve[m + k] = p1 + 0.5 * t * (p2 - p0 + t * (2 * p0 - 5 * p1 + 4 * p2 - p3 + t * (3 * (p1 - p2) + p3 - p0)));
            }
        }
    }
    curve[m] = p[2 * n - 2];
    curve[m + 1] = p[2 * n - 1];
    path.follow(curve, m / 2 + 1);
}
function rest(wire, path) {
    const n = Math.min(MOST, Math.max(FEWEST, Math.ceil(path.length / SPAN)));
    wire.n = n;
    pin(wire, path);
    const { p, span } = wire;
    const x = p[2];
    const y = p[3];
    const dx = p[2 * n - 4] - x;
    const dy = p[2 * n - 3] - y;
    const chord = Math.sqrt(dx * dx + dy * dy);
    const sag = Math.sqrt(3 * chord * Math.max(0, span * (n - 3) - chord) / 8);
    for(let j = 2; j < n - 2; j++){
        const u = (j - 1) / (n - 3);
        put(p, 2 * j, x + dx * u, y + dy * u + 4 * sag * u * (1 - u));
    }
    wire.q.set(p);
    for(let i = 0; i < SETTLE_STEPS && step(wire, SETTLING) >= SETTLED; i++);
    wire.q.set(p);
    sleep(wire);
    shape(wire, path);
}
function hang(wire, path) {
    const fresh = pass - wire.pass > MISSED + 1;
    wire.pass = pass;
    laid.push(wire);
    if (fresh) return rest(wire, path);
    const moved = pin(wire, path) > WAKE;
    if (held && (moved || wire.awake)) return rest(wire, path);
    if (moved && !wire.awake) {
        wire.awake = true;
        wire.still = 0;
    }
    shape(wire, path);
}
function stepWires(dt) {
    due = Math.min(due + dt, SUBSTEPS * STEP);
    for(; due >= STEP - EARLY; due -= STEP){
        for (const wire of laid){
            if (!wire.awake) continue;
            wire.still = step(wire, wire.damping) < SLEEPY ? wire.still + STEP : 0;
            if (wire.still >= REST_S) sleep(wire);
        }
    }
    swinging();
}
return {configure(profile,amount){L.physicsProfile=profile;L.physicsAmount=amount;},startWires,wireOf,hang,endWires,stepWires,get awake(){return live.wires>0;}};
}
const {stardust,merkabaBeads,cometTrails}=(()=>{
// AEmotionStudio, GPL-3.0-or-later. Adapted from commit 3b61fb70f12b. See NOTICE.txt.
const L={quality:1,particleDensity:1,thickness:2,glowIntensity:5},moving={density:1,alpha:1,glow:1};
const here=new Float64Array(4);
const along=(s,u)=>s.path.find(u*s.path.length,here);
const grown=(s,t)=>Math.min(1,t*s.chain/12,(1-t)*s.chain/12);
const wrap=x=>((x%1)+1)%1;
const noise=i=>wrap(Math.sin(i*127.1+19.9)*43758.5453);
function lighter(color){const n=parseInt(color.slice(1),16);return 'rgb('+[n>>16,(n>>8)&255,n&255].map(x=>Math.round(x+(255-x)*.52)).join(',')+')';}
const DOT={path(ctx,x,y,r){ctx.beginPath();ctx.arc(x,y,Math.max(0,r),0,2*Math.PI);}};
function shine(ctx,shape,x,y,r,angle,fill,color,blur){ctx.shadowColor=color;ctx.shadowBlur=blur;ctx.fillStyle=fill;ctx.strokeStyle=fill;if(shape.stroked)ctx.stroke();else ctx.fill();}
const COMET_PX = 120;
const COMET_RATE = 0.125;
const STRAY = 0.4;
const TAIL_PX = 100;
const LAYERS = [
    [
        1,
        1,
        0.2
    ],
    [
        0.6,
        0.75,
        0.3
    ],
    [
        0.3,
        0.5,
        0.5
    ]
];
const LAYER_COLORS = [
    'primary',
    'secondary',
    'accent'
];
const WHITE = '#ffffff';
let tail = new Float64Array(4 * 32);
function trail(ctx, s, head, length, width) {
    const tip = head - length;
    const from = Math.max(Math.min(head, tip), s.u0);
    const to = Math.min(Math.max(head, tip), s.u0 + s.len);
    if (from >= to) return;
    const n = Math.max(2, Math.ceil((to - from) / 4) + 1);
    if (tail.length < 4 * n) tail = new Float64Array(8 * n);
    for(let j = 0; j < n; j++){
        const D = from + (to - from) * j / (n - 1);
        s.path.find((D - s.u0) / s.len * s.path.length, here);
        const w = width * Math.sqrt((D - tip) / length);
        tail[4 * j] = here[0];
        tail[4 * j + 1] = here[1];
        tail[4 * j + 2] = -here[3] * w;
        tail[4 * j + 3] = here[2] * w;
    }
    ctx.beginPath();
    for(let j = 0; j < n; j++)ctx.lineTo(tail[4 * j] + tail[4 * j + 2], tail[4 * j + 1] + tail[4 * j + 3]);
    for(let j = n - 1; j >= 0; j--)ctx.lineTo(tail[4 * j] - tail[4 * j + 2], tail[4 * j + 1] - tail[4 * j + 3]);
    ctx.closePath();
    ctx.fill();
}
function cometTrails(ctx, s, k) {
    const { pal } = s;
    const count = Math.max(1, Math.floor(s.chain * L.quality * L.particleDensity * moving.density / COMET_PX));
    const radius = L.thickness * 2;
    const length = Math.min(TAIL_PX, s.chain) * k.linkDir;
    const ahead = length < 0 ? -1 : 1;
    const core = lighter(pal.accent);
    for(let i = 0; i < count; i++){
        const T = wrap((i + 0.5 + STRAY * (noise(i) - 0.5)) / count + k.linkFlow * COMET_RATE);
        ctx.shadowBlur = 0;
        for(let lap = 0; lap < 2; lap++){
            const head = (T + lap * ahead) * s.chain;
            for(let l = 0; l < LAYERS.length; l++){
                ctx.fillStyle = pal[LAYER_COLORS[l]];
                ctx.globalAlpha = LAYERS[l][2] * moving.alpha;
                trail(ctx, s, head, length * LAYERS[l][0], radius * LAYERS[l][1]);
            }
        }
        const u = s.local(T);
        if (!s.within(u)) continue;
        along(s, u);
        const r = radius * grown(s, T);
        ctx.globalAlpha = moving.alpha;
        DOT.path(ctx, here[0], here[1], r, 0);
        shine(ctx, DOT, here[0], here[1], r, 0, core, pal.accent, L.glowIntensity * moving.glow * 2);
        ctx.shadowBlur = 0;
        DOT.path(ctx, here[0], here[1], r * 0.5, 0);
        ctx.fillStyle = WHITE;
        ctx.fill();
    }
}
const STAR_PX = 8;
const STAR_RATE = 0.075;
const STAR = 0.8;
const SPARKLE = 5;
const BRIGHT = 0.8;
const CROSS = {
    path (ctx, x, y, size) {
        ctx.beginPath();
        ctx.moveTo(x - size, y);
        ctx.lineTo(x + size, y);
        ctx.moveTo(x, y - size);
        ctx.lineTo(x, y + size);
    },
    stroked: true,
    turn: Math.PI / 2
};
function stardust(ctx, s, k) {
    const { primary } = s.pal;
    const dust = lighter(primary);
    const glowIntensity = L.glowIntensity * moving.glow;
    const count = Math.max(1, Math.floor(s.chain * L.quality * L.particleDensity * moving.density / STAR_PX));
    for(let i = 0; i < count; i++){
        const T = wrap(i / count + k.linkFlow * STAR_RATE);
        const u = s.local(T);
        if (!s.within(u)) continue;
        const life = Math.sin(Math.PI * T);
        const bright = life * (0.6 + 0.4 * Math.sin(2 * k.linkPhase + i * 2.4));
        if (bright <= 0.05) continue;
        along(s, u);
        const r = L.thickness * STAR * (0.3 + 0.7 * life);
        ctx.globalAlpha = bright * moving.alpha;
        DOT.path(ctx, here[0], here[1], r, 0);
        shine(ctx, DOT, here[0], here[1], r, 0, dust, primary, glowIntensity * life);
        ctx.shadowBlur = 0;
        DOT.path(ctx, here[0], here[1], r * 0.45, 0);
        ctx.fillStyle = WHITE;
        ctx.fill();
        if (i % SPARKLE || bright <= BRIGHT) continue;
        ctx.lineWidth = Math.max(1, L.thickness / 3);
        ctx.globalAlpha = (bright - BRIGHT) / (1 - BRIGHT) * 0.8 * moving.alpha;
        CROSS.path(ctx, here[0], here[1], r * 3, 0);
        shine(ctx, CROSS, here[0], here[1], r * 3, 0, WHITE, dust, glowIntensity * 0.5);
        ctx.shadowBlur = 0;
    }
}


const SACRED={TRINITY:3};
function triangle(ctx, size, angle) {
    for(let i = 0; i <= SACRED.TRINITY; i++){
        const a = angle + i / SACRED.TRINITY * Math.PI * 2;
        if (i) ctx.lineTo(Math.cos(a) * size, Math.sin(a) * size);
        else ctx.moveTo(Math.cos(a) * size, Math.sin(a) * size);
    }
}
const MERKABA = {
    path (ctx, x, y, size, angle) {
        ctx.save();
        ctx.translate(x, y);
        ctx.rotate(angle);
        ctx.beginPath();
        triangle(ctx, size, 0);
        triangle(ctx, size, Math.PI / SACRED.TRINITY);
        ctx.restore();
    },
    stroked: true,
    turn: Math.PI / SACRED.TRINITY
};
const BEAD_PX = 60;
const BEAD_RATE = 0.1;
function merkabaBeads(ctx, s, k) {
    const { primary, secondary, accent } = s.pal;
    const glowIntensity = L.glowIntensity * moving.glow;
    const count = Math.max(1, Math.floor(s.chain * L.quality * L.particleDensity * moving.density / BEAD_PX));
    ctx.globalAlpha = moving.alpha;
    for(let i = 0; i < count; i++){
        const T = wrap((i + 0.5) / count + k.linkFlow * BEAD_RATE);
        const u = s.local(T);
        if (!s.within(u)) continue;
        along(s, u);
        const size = L.thickness * 3 * grown(s, T);
        ctx.lineWidth = size * 0.18;
        MERKABA.path(ctx, here[0], here[1], size, k.linkPhase);
        shine(ctx, MERKABA, here[0], here[1], size, k.linkPhase, primary, secondary, glowIntensity);
        ctx.shadowBlur = 0;
        DOT.path(ctx, here[0], here[1], size * 0.25, 0);
        ctx.fillStyle = accent;
        ctx.fill();
    }
}

return {stardust,merkabaBeads,cometTrails};})();
function makePlayground(board,types){
const notes={message:['Do',261.63],intent:['Ré',293.66],knowledge:['Mi',329.63],order:['Sol',392],reply:['La',440],ask:['Do ↑',523.25]};
const tone=name=>'var(--wf-'+name+')';
const place=(el,p)=>el.setAttribute('transform','translate('+p.x+' '+p.y+')');
function shape(parent,tag,attrs){
  const el=svg(tag,attrs);parent.append(el);return el;
}
function setPoint(el,p){el.setAttribute('cx',p.x);el.setAttribute('cy',p.y);}
function hitOnSegment(a,b,c){
  const dx=b.x-a.x,dy=b.y-a.y;
  const t=clamp(((c.x-a.x)*dx+(c.y-a.y)*dy)/(dx*dx+dy*dy||1),0,1);
  return distance(c,{x:a.x+dx*t,y:a.y+dy*t});
}

// 玩法只借用当前图的坐标和真实线形。临时位移同时供节点、端口与软线绘制使用。
class Playground{
  constructor(board){
    this.board=board;this.world=board.playWorld;this.surface=this.world.ownerSVGElement;
    this.mode='';this.sound=true;this.actors=[];this.offsets=new Map();this.lights=new Map();this.inkCount=0;
  }
  reset(){
    this.hold=null;this.wave=null;this.offsets.clear();this.actors=[];this.last=0;
    for(const el of this.lights.keys())el.classList.remove('play-lit');
    this.lights.clear();this.world.replaceChildren();this.surface.setAttribute('hidden','');
  }
  leave(){
    this.reset();this.mode='';delete this.board.canvas.dataset.game;
    this.soundBus?.gain.setTargetAtTime(0,this.audio.currentTime,.02);
    this.onChange?.();
  }
  cancel(){
    if(!this.hold)return;
    this.hold.visual?.remove();this.hold=null;this.board.requestDraw();
  }
  display(id,p){
    const d=this.offsets.get(id);
    return d?{x:p.x+d.x,y:p.y+d.y}:p;
  }
  center(node){return this.board.center(this.board.displayed(node));}
  light(id){
    const el=this.board.nodeViews.get(id);if(!el)return;
    el.classList.add('play-lit');this.lights.set(el,performance.now()+470);
  }
  group(name,color){return shape(this.world,'g',{class:'game-'+name,color});}
  animate(el,duration,paint){
    if(this.actors.length>=90)this.actors.shift().el.remove();
    this.actors.push({el,duration,start:performance.now(),paint});
    this.board.requestDraw();
  }
  burst(p,color,label=''){
    const g=this.group('burst',color);place(g,p);
    const ring=shape(g,'circle',{r:11,class:'game-line'});
    const sparks=shape(g,'path',{class:'game-line'});
    if(label)shape(g,'text',{x:0,y:-27,class:'game-label'}).textContent=label;
    this.animate(g,550,t=>{
      const progress=this.board.reducedMotion.matches?0.55:t;
      const r=12+52*progress;
      ring.setAttribute('r',r);
      const lines=[];
      for(let i=0;i<8;i++){
        const a=i*Math.PI/4,dx=Math.cos(a),dy=Math.sin(a);
        lines.push('M'+dx*(r+4)+' '+dy*(r+4)+'l'+dx*7+' '+dy*7);
      }
      sparks.setAttribute('d',lines.join(' '));g.style.opacity=1-t;
    });
  }
  down(p,node){
    const mode=this.mode;
    this.hold={p:{...p},start:{...p},node:node?.id};
    if(mode==='sling'&&node){
      const center=this.board.center(node);
      Object.assign(this.hold,{origin:center,visual:this.group('aim',tone('amber'))});
      shape(this.hold.visual,'path',{class:'elastic game-line'});
      shape(this.hold.visual,'path',{class:'trajectory game-line','stroke-dasharray':'4 8'});
      shape(this.hold.visual,'circle',{r:6,class:'game-target'});
    }else if(mode==='gravity'){
      const g=this.hold.visual=this.group('well',tone('violet'));
      shape(g,'circle',{r:59,class:'well-halo'});shape(g,'ellipse',{rx:56,ry:20,class:'game-line',transform:'rotate(-25)'});
      shape(g,'ellipse',{rx:40,ry:13,class:'game-line',transform:'rotate(35)'});shape(g,'circle',{r:8,class:'game-core'});
    }else if(mode==='ink'){
      const color='hsl('+((this.inkCount++*67+168)%360)+' 82% 61%)';
      const g=this.hold.visual=this.group('ink',color);
      shape(g,'path',{class:'ink-halo'});shape(g,'path',{class:'ink-line'});
      shape(g,'path',{class:'ink-glints'});this.hold.points=[p];this.inkPath();
    }else if(mode==='notes'&&node)this.note(node);
    this.board.requestDraw();
  }
  move(p,nodeId){
    const h=this.hold;if(!h)return;
    h.p=p;
    if(this.mode==='ink'&&distance(h.points.at(-1),p)*this.board.view.k>2){
      if(h.points.length>=1600)h.points.splice(1,2);
      h.points.push({...p});this.inkPath();
    }
    if(this.mode==='notes'){
      if(nodeId&&nodeId!==h.lastNote)this.note(this.board.graph.byId.get(nodeId));
      if(!nodeId)h.lastNote=null;
    }
    this.board.requestDraw();
  }
  up(p,moved){
    const h=this.hold;if(!h)return;
    this.hold=null;
    if(this.mode==='relay'&&!moved&&h.node)this.signal(h.node);
    if(this.mode==='radar'&&!moved)this.radar(p);
    if(this.mode==='sling'&&h.node&&moved)this.launch(h);
    if(this.mode==='ink'){
      const g=h.visual,points=h.points,glints=g.lastElementChild;
      this.animate(g,1850,t=>{
        const a=Math.max(0,(t-.3)/.7);g.style.opacity=1-a;
        const dots=points.filter((_,i)=>i%8===0).map((pt,i)=>{
          const drift=this.board.reducedMotion.matches?0:a*18;
          const x=pt.x+Math.sin(i*7)*drift,y=pt.y-drift;
          return 'M'+x+' '+y+'l.1 .1';
        });
        glints.setAttribute('d',dots.join(' '));glints.style.opacity=a;
      });
    }else h.visual?.remove();
    this.board.requestDraw();
  }
  inkPath(){
    const h=this.hold,pts=h.points;
    const line='M'+pts.map(p=>p.x+' '+p.y).join(' L')+(pts.length===1?'l.1 .1':'');
    h.visual.children[0].setAttribute('d',line);h.visual.children[1].setAttribute('d',line);
  }
  muteChanged(){
    this.soundBus?.gain.setTargetAtTime(this.sound?1:0,this.audio.currentTime,.015);
  }
  note(node){
    if(!node)return;
    if(this.hold)this.hold.lastNote=node.id;
    const [name,f]=notes[types[node.type].instrument]||notes.intent,level=types[node.type];
    this.light(node.id);this.burst(this.center(node),tone(level.tone),name);
    this.board.notify(level.title+' · '+name);
    const Audio=window.AudioContext||window.webkitAudioContext;
    if(!this.sound||!Audio)return;
    if(!this.audio){
      this.audio=new Audio();this.soundBus=this.audio.createGain();this.soundBus.connect(this.audio.destination);
    }
    if(this.audio.state==='suspended')this.audio.resume().catch(()=>{});
    this.muteChanged();
    for(const [ratio,amp,decay] of [[1,.15,.52],[3,.047,.22]]){
      const osc=this.audio.createOscillator(),gain=this.audio.createGain(),now=this.audio.currentTime;
      osc.frequency.value=f*ratio;gain.gain.setValueAtTime(.0001,now);gain.gain.exponentialRampToValueAtTime(amp,now+.009);
      gain.gain.exponentialRampToValueAtTime(.0001,now+decay);osc.connect(gain);gain.connect(this.soundBus);
      osc.onended=()=>{osc.disconnect();gain.disconnect();};osc.start(now);osc.stop(now+decay+.01);
    }
  }
  signal(id){
    this.wave?.group.remove();
    this.wave={group:this.group('relay',tone('teal')),seen:new Set(),packets:[],count:0};
    this.arrive(id,performance.now());
    this.board.requestDraw();
  }
  arrive(id,t){
    const wave=this.wave;if(wave.seen.has(id))return;
    wave.seen.add(id);const n=this.board.graph.byId.get(id);
    this.light(id);this.burst(this.center(n),tone(types[n.type].tone));
    for(const e of this.board.graph.edges){
      if(e.from!==id)continue;
      const body=this.board.edgeViews.get(e.id)?.body;if(!body?.getAttribute('d'))continue;
      const g=shape(wave.group,'g',{class:'signal-packet',color:tone(this.board.edgeViews.get(e.id).tone)});
      shape(g,'path',{class:'signal-tail'});shape(g,'circle',{r:5,class:'game-core'});
      wave.packets.push({e,g,body,start:t,duration:clamp(body.getTotalLength()*2.4,420,960)});
      wave.count++;
    }
  }
  paintSignal(time){
    const wave=this.wave;if(!wave)return;
    const arrived=[];
    wave.packets=wave.packets.filter(({e,g,body,start,duration})=>{
      g.style.visibility=this.board.refund?.route.muted(e.id)?'hidden':'';
      const k=clamp((time-start)/duration,0,1),length=body.getTotalLength();
      if(k===1){g.remove();arrived.push(e.to);return false;}
      const s=this.board.reducedMotion.matches?0.5:k;
      const pos=body.getPointAtLength(s*length);setPoint(g.lastElementChild,pos);
      const trail=[];
      for(let i=0;i<=5;i++){
        const p=body.getPointAtLength(Math.max(0,s*length-i*5));
        trail.push(p.x+' '+p.y);
      }
      g.firstElementChild.setAttribute('d','M'+trail.join(' L'));return true;
    });
    for(const id of arrived)this.arrive(id,time);
    if(!wave.packets.length){
      this.board.notify('接力结束 · '+wave.seen.size+' 个节点，'+wave.count+' 条连线');
      wave.group.remove();this.wave=null;
    }
  }
  radar(p){
    const b=this.board,seen=new Set(),g=this.group('radar',tone('blue'));place(g,p);
    const shell=shape(g,'circle',{class:'radar-shell'}),inner=shape(g,'circle',{class:'game-line'});shape(g,'path',{class:'game-line',d:'M-8 0H8M0-8V8'});
    const corners=[{x:0,y:0},{x:b.canvas.clientWidth,y:0},{x:0,y:b.canvas.clientHeight},{x:b.canvas.clientWidth,y:b.canvas.clientHeight}];
    const radius=Math.max(...corners.map(c=>distance(b.world(c),p)));
    this.animate(g,1450,t=>{
      const r=radius*(1-(1-t)**1.4);
      shell.setAttribute('r',b.reducedMotion.matches?24:r);inner.setAttribute('r',b.reducedMotion.matches?18:Math.max(0,r-13));
      g.style.opacity=Math.min(1,(1-t)*4);
      for(const n of b.graph.nodes){
        if(seen.has(n.id)||distance(this.center(n),p)>r)continue;
        seen.add(n.id);this.light(n.id);
      }
      if(t===1)b.notify('扫描完成 · 波及 '+seen.size+' 个节点');
    });
  }
  pull(h){
    const scale=this.board.view.k,dx=h.p.x-h.start.x,dy=h.p.y-h.start.y;
    const cap=Math.min(1,110/scale/(Math.hypot(dx,dy)||1));
    return {x:dx*cap,y:dy*cap};
  }
  launch(h){
    const d=this.pull(h),force=Math.hypot(d.x,d.y);if(force<2)return;
    const b=this.board,start={x:h.origin.x+d.x,y:h.origin.y+d.y},dir={x:-d.x/force,y:-d.y/force};
    const color=tone('amber'),g=this.group('bolt',color),tail=shape(g,'path',{class:'bolt-tail'}),head=shape(g,'circle',{class:'game-core',r:6});
    const range=force*9+120,{w,h:height}=size(b.mobile);
    let previous=start,hit=false;
    this.animate(g,820,t=>{
      if(hit)return;
      const pos={x:start.x+dir.x*range*t,y:start.y+dir.y*range*t};
      const candidates=b.graph.nodes.filter(n=>n.id!==h.node&&hitOnSegment(previous,pos,this.center(n))<Math.min(w,height)*.63);
      const target=candidates.sort((a,z)=>distance(previous,this.center(a))-distance(previous,this.center(z)))[0];
      if(target){
        this.light(target.id);this.burst(this.center(target),color);b.notify('光弹命中「'+types[target.type].title+'」');hit=true;g.setAttribute('visibility','hidden');return;
      }
      const lag=Math.min(range*t,33);
      if(b.reducedMotion.matches){g.setAttribute('visibility','hidden');}
      else{setPoint(head,pos);tail.setAttribute('d','M'+pos.x+' '+pos.y+'l'+(-dir.x*lag)+' '+(-dir.y*lag));}
      previous=pos;g.style.opacity=Math.min(1,(1-t)*5);
    });
  }
  physics(time){
    const b=this.board,h=this.hold,well=this.mode==='gravity'&&h,aim=this.mode==='sling'&&h?.node;
    if(!well&&!aim&&!this.offsets.size)return;
    const dt=clamp((time-(this.last||time-16))/1000,.001,.033);this.last=time;
    const pull=aim?this.pull(h):null;
    if(well){
      place(h.visual,h.p);h.visual.children[1].setAttribute('transform','rotate('+(b.reducedMotion.matches?-25:time*.07%360)+')');
    }
    if(aim){
      const a=h.origin,end={x:a.x+pull.x,y:a.y+pull.y};
      h.visual.children[0].setAttribute('d','M'+a.x+' '+(a.y-17)+'L'+end.x+' '+end.y+'L'+a.x+' '+(a.y+17));
      h.visual.children[1].setAttribute('d','M'+a.x+' '+a.y+'l'+(-pull.x*2.3)+' '+(-pull.y*2.3));setPoint(h.visual.children[2],a);
    }
    for(const n of b.graph.nodes){
      let tx=0,ty=0;
      if(well){
        const c=b.center(n),dx=h.p.x-c.x,dy=h.p.y-c.y,dist=Math.hypot(dx,dy);
        const gain=.68*Math.max(0,1-dist*b.view.k/470)**1.25;
        tx=dx*gain;ty=dy*gain;
      }else if(aim===n.id){tx=pull.x;ty=pull.y;}
      const d=this.offsets.get(n.id)||{x:0,y:0,vx:0,vy:0};
      if(b.reducedMotion.matches||aim===n.id){d.x=tx;d.y=ty;d.vx=d.vy=0;}
      else{
        const damp=Math.exp(-11*dt);
        d.vx=(d.vx+(tx-d.x)*180*dt)*damp;d.vy=(d.vy+(ty-d.y)*180*dt)*damp;
        d.x+=d.vx*dt;d.y+=d.vy*dt;
      }
      if(Math.hypot(d.x,d.y,d.vx,d.vy,tx,ty)<.12)this.offsets.delete(n.id);else this.offsets.set(n.id,d);
    }
    b.positions();
  }
  paint(time){
    if(!this.mode)return;
    this.paintSignal(time);
    // 回调可能在本帧追加命中火花；遍历副本，保留新增效果。
    for(const a of [...this.actors]){
      const t=clamp((time-a.start)/a.duration,0,1);a.paint(t);
      if(t===1){a.el.remove();const index=this.actors.indexOf(a);if(index>=0)this.actors.splice(index,1);}
    }
    for(const [el,end] of this.lights)if(time>=end){el.classList.remove('play-lit');this.lights.delete(el);}
    this.surface.toggleAttribute('hidden',!this.world.childElementCount);
    const moving=!this.board.reducedMotion.matches&&(this.offsets.size||this.hold&&this.mode==='gravity');
    if(this.wave||this.actors.length||this.lights.size||moving)this.board.requestDraw();
  }
  keyboard(node){
    if(!node)return;
    const c=this.center(node);
    if(this.mode==='relay')this.signal(node.id);
    if(this.mode==='radar')this.radar(c);
    if(this.mode==='notes')this.note(node);
  }
}

return new Playground(board);}
const hands = (()=>{
// AEmotionStudio, GPL-3.0-or-later. Adapted from commit 3b61fb70f12b. See NOTICE.txt.
const WRISTS = [[-26.9, -3.2], [27, -5.2]];
function translucent(hex,alpha){const n=parseInt(hex.slice(1),16);return 'rgba('+[(n>>16)&255,(n>>8)&255,n&255,alpha].join(',')+')';}
const WHITE = '#fdfdfd';
const INK = '#1d1d24';
const OUTLINE = 1.6;
const BLUSH = 'rgba(255, 110, 150, 0.55)';
function finger(path, x1, y1, x2, y2, r) {
    const turn = Math.atan2(y2 - y1, x2 - x1);
    path.moveTo(x1 + r * Math.sin(turn), y1 - r * Math.cos(turn));
    path.arc(x2, y2, r, turn - Math.PI / 2, turn + Math.PI / 2);
    path.arc(x1, y1, r, turn + Math.PI / 2, turn + 1.5 * Math.PI);
    path.closePath();
}
function build() {
    const reach = new Path2D();
    reach.roundRect(-1, -9, 20, 19, 7);
    const tips = [
        [
            -6.3,
            31
        ],
        [
            -1.7,
            34
        ],
        [
            2.9,
            32
        ],
        [
            7.3,
            28
        ]
    ];
    for (const [y, tip] of tips)finger(reach, 14, y, tip, y, 2.55);
    finger(reach, 7, -6.5, 19, -11.5, 3);
    const knuckles = new Path2D();
    for (const y of [
        -4,
        0.5,
        5
    ]){
        knuckles.moveTo(2.5, 0.9 * y);
        knuckles.lineTo(9, y);
    }
    const creases = new Path2D();
    for(let i = 1; i < tips.length; i++){
        const y = (tips[i - 1][0] + tips[i][0]) / 2;
        const tip = Math.min(tips[i - 1][1], tips[i][1]) - 2.5;
        knuckles.moveTo(23, y);
        knuckles.lineTo(tip, y);
        creases.moveTo(19, y);
        creases.lineTo(tip, y);
    }
    creases.moveTo(10, -6.4);
    creases.quadraticCurveTo(14, -7.4, 17.5, -9.2);
    const cuff = new Path2D();
    cuff.roundRect(-10, -9.5, 10.5, 19, 4);
    const hands = new Path2D('M-25.6-12.5C-17.2-12-8.1-10.7-0.3-8.8C8.8-10.1 17.9-11.4 24.4-13.3C26.8-7.8 28.1-1.3 26.8 2.9C24.4 6.5 21.8 9.8 19.2 13C15.3 18.9 8.8 24.7 1.3 25C-1.6 25-3.5 24.1-4.8 23.1L-18.5 13.7C-21.1 11.7-23.7 9.1-27.6 6.2C-27.8 0-27.3-6.5-25.6-12.5Z');
    const curled = [
        [
            -6,
            20.9,
            -3.9,
            22.5,
            2.5
        ],
        [
            -9.8,
            18.1,
            -7.7,
            19.6,
            2.7
        ],
        [
            -13.9,
            15,
            -11.8,
            16.5,
            2.9
        ],
        [
            -18.3,
            11.6,
            -16.2,
            13.1,
            2.9
        ]
    ].map(([x1, y1, x2, y2, r])=>{
        const path = new Path2D();
        finger(path, x1, y1, x2, y2, r);
        return path;
    });
    const clasped = new Path2D('M0-6.8C-6.1-5.9-10.9-4.5-11.3-2.3C-11.6-0.5-8.7-0.1-5.2-0.5C2.3-1.3 10.8-0.3 17.7 2.9L19.5 11.4M2.3 15.9L7 20.8M6.9 10.7L14 17.7');
    const cuffs = new Path2D('M-25.6-12.5C-23-12.3-21.1-12.2-19.8-12L-20.8 8.1C-23 7.5-25.6 6.8-27.6 6.2C-27.8 0-27.3-6.5-25.6-12.5ZM19.2-12C21.2-12.5 22.9-12.9 24.4-13.3C26.8-7.8 28.1-1.3 26.8 2.9C25.5 4.2 24.2 5.2 22.9 6.2C22.5 0 20.8-6.5 19.2-12Z');
    return {
        reach,
        knuckles,
        creases,
        cuff,
        clasp: [
            hands,
            ...curled
        ],
        clasped,
        cuffs
    };
}
function inked(ctx, path, colour) {
    ctx.lineWidth = 2 * OUTLINE;
    ctx.strokeStyle = INK;
    ctx.stroke(path);
    ctx.fillStyle = colour;
    ctx.fill(path);
}
function arm(ctx, from, x, y, colour) {
    const d = Math.hypot(x - from, y);
    const nx = -y / d;
    const ny = (x - from) / d;
    const path = new Path2D();
    path.moveTo(from + 3 * nx, 3 * ny);
    path.lineTo(x + 5.5 * nx, y + 5.5 * ny);
    path.lineTo(x - 5.5 * nx, y - 5.5 * ny);
    path.lineTo(from - 3 * nx, -3 * ny);
    path.closePath();
    inked(ctx, path, colour);
}
function place(ctx, x, y, turn, size, flip) {
    ctx.translate(x, y);
    ctx.rotate(turn);
    ctx.scale(size, flip ? -size : size);
}
function glove(ctx, s, palm, x, y, turn, size, cuff, stretch = 0) {
    ctx.save();
    place(ctx, x, y, turn, size, palm);
    if (stretch > 8) arm(ctx, -stretch, -8, 0, cuff);
    inked(ctx, s.reach, WHITE);
    ctx.lineWidth = 1.2;
    ctx.stroke(palm ? s.creases : s.knuckles);
    inked(ctx, s.cuff, cuff);
    ctx.restore();
}
function clasp(ctx, s, x, y, turn, size, flip, cuff, slot) {
    ctx.save();
    place(ctx, x, y, flip ? turn + Math.PI : turn, size, false);
    const [wx, wy] = WRISTS[flip ? 0 : 1];
    const from = flip ? -slot : slot;
    if (Math.abs(from) > Math.abs(wx)) arm(ctx, from, wx, wy, cuff);
    for (const part of s.clasp)inked(ctx, part, WHITE);
    ctx.lineWidth = 1.2;
    ctx.stroke(s.clasped);
    inked(ctx, s.cuffs, cuff);
    ctx.restore();
}
function shine(ctx, x, y, unit, p, tint, lit) {
    const grown = 1 - (1 - p) ** 3;
    const core = lit ? WHITE : tint;
    const glow = 0.3 + 0.5 * (1 - p);
    const r = (30 + 40 * grown) * unit;
    ctx.save();
    if (lit) ctx.globalCompositeOperation = 'lighter';
    const aura = ctx.createRadialGradient(x, y, 0, x, y, r);
    aura.addColorStop(0, translucent(core, glow));
    aura.addColorStop(0.45, translucent(tint, glow * 0.6));
    aura.addColorStop(1, translucent(tint, 0));
    ctx.fillStyle = aura;
    ctx.beginPath();
    ctx.arc(x, y, r, 0, 2 * Math.PI);
    ctx.fill();
    if (p < 1) {
        ctx.globalAlpha = 1 - p;
        ctx.fillStyle = core;
        ctx.beginPath();
        for(let i = 0; i < 10; i++){
            const turn = i * Math.PI / 5 + 0.35 * grown;
            const [c, s] = [
                Math.cos(turn),
                Math.sin(turn)
            ];
            const from = (18 + 6 * grown) * unit;
            const to = from + (i % 2 ? 22 : 34) * grown * unit;
            const w = 3 * unit;
            ctx.moveTo(x + c * from - s * w, y + s * from + c * w);
            ctx.lineTo(x + c * to, y + s * to);
            ctx.lineTo(x + c * from + s * w, y + s * from - c * w);
            ctx.closePath();
        }
        ctx.fill();
        const k = 4 * Math.sin(Math.PI * Math.min(1, 1.4 * p)) * unit;
        ctx.beginPath();
        for(let i = 0; i < 6; i++){
            const turn = i * Math.PI / 3 + 0.5;
            const far = (26 + 44 * grown) * unit;
            const sx = x + far * Math.cos(turn);
            const sy = y + far * Math.sin(turn);
            ctx.moveTo(sx, sy - 1.6 * k);
            ctx.quadraticCurveTo(sx, sy, sx + k, sy);
            ctx.quadraticCurveTo(sx, sy, sx, sy + 1.6 * k);
            ctx.quadraticCurveTo(sx, sy, sx - k, sy);
            ctx.quadraticCurveTo(sx, sy, sx, sy - 1.6 * k);
        }
        ctx.fill();
    }
    ctx.restore();
}


return {build,glove,clasp,shine};
})();
window.WireLabRenderers={createArcPainter,stardust,merkabaBeads,cometTrails,hands,makeCables,makePlayground,routedPath,curve,cableBase,sampledPath,arcPath,measurePath,overlaps,nearestPoint,crosses,openInsertionSpace};
})();
