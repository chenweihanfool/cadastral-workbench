"""套疊過程動畫：「新圖長出來」。

時間軸：
  1 鋪航照 → 2 現況點出現 → 3 舊圖（廠商成果）套上去
  4 舊圖整張不變形，逐區平移：先移到該區的錨定位置，再沿撐開方向一停一停地移，
    每停一次就有界址點與現況吻合 → 該點引用成新圖界址點（綠點）；套完一區，整區依吻合點撐開的位置引用成新圖（青線青底）
  5 其餘界址點依鎖定點內插、補足面積 → 新圖完成，舊圖淡出
舊圖從頭到尾只平移、不縮放不變形；新圖是一點一點被「印」下來的。
"""
from __future__ import annotations
import json
import numpy as np
from PIL import Image
from .render import status_color
from .report import img_uri

# 各段時間（秒）
T_ORTHO, T_SURV, T_OLD = 1.2, 1.2, 1.2
T_MOVE, T_SWEEP_MAX, T_STOP = 0.45, 0.9, 0.12
T_FINAL = 3.0
T_STRAIN, T_NOTE, T_HOLD = 1.6, 1.1, 2.5


def anchor_only(kc, M, diag):
    """（舊版相容）只有分區平移的坐標。"""
    from scipy.spatial import cKDTree
    acc = {}
    for d in diag:
        if d.get('conf') not in ('high', 'mid'):
            continue
        t = np.asarray(d['t'])
        for k in d['keys']:
            for pid in kc.rings.get(k, []):
                acc.setdefault(pid, []).append(t)
    ref = {p: np.mean(v, 0) for p, v in acc.items()}
    P = {}
    if ref:
        have = list(ref); H = np.array([[kc.points[p][1], kc.points[p][0]] for p in have]); V = np.array([ref[p] for p in have])
        tr = cKDTree(H)
    for pid, p in kc.points.items():
        if pid in ref:
            d = ref[pid]
        elif ref:
            dist, j = tr.query([p[1], p[0]], k=min(8, len(H)))
            w = 1 / np.maximum(dist, 1) ** 2
            d = (V[j] * w[:, None]).sum(0) / w.sum()
        else:
            d = np.zeros(2)
        P[pid] = [p[0] + d[1], p[1] + d[0]]
    return P


def _stops(t, disps):
    """區內鎖定點的平移量 → 停靠順序：先往一側由近而遠，回到錨定位置，再往另一側。相近（<5cm）的合併成一站。"""
    if not disps:
        return []
    V = np.array([d for d, _ in disps]) - t
    if len(V) > 1 and np.abs(V).sum() > 1e-6:
        ax = np.linalg.svd(V - V.mean(0), full_matrices=False)[2][0]
    else:
        ax = np.array([1.0, 0.0])
    pr = V @ ax
    neg = sorted([i for i in range(len(pr)) if pr[i] < 0], key=lambda i: -pr[i])   # 由近而遠
    pos = sorted([i for i in range(len(pr)) if pr[i] >= 0], key=lambda i: pr[i])
    stops = []
    for side, idx in enumerate((neg, pos)):
        if side == 1 and neg and pos:
            stops.append([np.asarray(t, float), []])          # 回到錨定位置再走另一側
        for i in idx:
            d = np.asarray(disps[i][0], float)
            if stops and stops[-1][1] and np.hypot(*(stops[-1][0] - d)) < 0.05:
                stops[-1][1].append(disps[i][1])
            else:
                stops.append([d, [disps[i][1]]])
    return stops


def block(uid, ortho, M, rows, P0, P1, s1, survey, cand, bbox, px_w=1200):
    """回傳一段 HTML（畫布＋控制列＋內嵌資料）。s1：第一階段結果（diag、locks）。"""
    e0, n0, e1, n1 = bbox
    cx, cy = (e0 + e1) / 2, (n0 + n1) / 2
    w, h = e1 - e0, n1 - n0
    if w / h < 16 / 9:
        w = h * 16 / 9
    else:
        h = w * 9 / 16
    e0, e1, n0, n1 = cx - w / 2, cx + w / 2, cy - h / 2, cy + h / 2
    res = (e1 - e0) / px_w
    im, _ = ortho.crop(e0, n0, e1, n1, res)
    base = Image.fromarray(im).convert('RGB')
    W, H = base.size
    kc = M.kc
    inb = lambda p: e0 - 30 < p[1] < e1 + 30 and n0 - 30 < p[0] < n1 + 30
    vis = [k for k in M.keys if any(inb(P0[i]) for i in kc.rings[k])]
    vis.sort(key=lambda k: k in M.inside_of)
    ids = sorted({i for k in vis for i in kc.rings[k]})
    loc = {p: j for j, p in enumerate(ids)}
    px = lambda E, N: [round((E - e0) / res, 1), round((n1 - N) / res, 1)]
    p0 = [px(P0[p][1], P0[p][0]) for p in ids]
    p1 = [px(P1[p][1], P1[p][0]) for p in ids]
    rings = [[loc[i] for i in kc.rings[k]] for k in vis]
    vidx = {k: j for j, k in enumerate(vis)}
    c1 = ['rgba(%d,%d,%d,.45)' % status_color(rows[k], '1') for k in vis]

    # ── 逐區平移的時間軸 ──
    locks = (s1 or {}).get('locks') or {}
    init = {p: np.asarray(v, float) for p, v in ((s1 or {}).get('init') or {}).items()}
    islock = [0] * len(ids)
    diag = [d for d in (s1 or {}).get('diag', []) if d.get('conf') in ('high', 'mid')]
    diag.sort(key=lambda d: (d['conf'] != 'high', -float(d.get('score') or 0)))   # 高信心、高分（房子多）的區先套
    t = T_ORTHO + T_SURV + T_OLD
    key = [[0.0, 0.0, 0.0], [t, 0.0, 0.0]]          # (秒, 位移 E px, 位移 N px)
    born = [None] * len(ids); lockpx = [None] * len(ids)
    zones = []; used = set()
    for d in diag:
        zk = [k for k in d['keys'] if k in vidx]
        zl = [(np.asarray(locks[p][0], float), p) for k in d['keys'] for p in kc.rings.get(k, []) if p in locks and p in loc and p not in used]
        if not zk:
            continue
        zl = list({p: (dd, p) for dd, p in zl}.values())
        used.update(p for _, p in zl)
        tz = np.asarray(d['t'], float)
        z0 = t
        t += T_MOVE; key.append([round(t, 3), tz[0] / res, tz[1] / res])
        st = _stops(tz, zl)
        dt = min(T_STOP * 2, T_SWEEP_MAX / max(1, len(st)))
        for dd, pids in st:
            t += dt; key.append([round(t, 3), dd[0] / res, dd[1] / res])
            for p in pids:
                j = loc[p]; born[j] = round(t, 3); islock[j] = 1
                lockpx[j] = px(P0[p][1] + dd[0], P0[p][0] + dd[1])
        # 區內其餘界址點：依吻合點撐開後的位置（第一階段結果）一起引用成新圖
        t += 0.15; key.append([round(t, 3), key[-1][1], key[-1][2]])
        for k in zk:
            for p in kc.rings[k]:
                j = loc[p]
                if born[j] is None and p in init:
                    born[j] = round(t, 3); lockpx[j] = px(P0[p][1] + init[p][0], P0[p][0] + init[p][1])
        t += 0.25; key.append([round(t, 3), key[-1][1], key[-1][2]])
        zones.append([round(z0, 3), round(t, 3), [vidx[k] for k in zk]])
    t_final = t + 0.4
    t_str = t_final + T_FINAL
    # 拉開／夾掉箭頭、手繪標註（調整依據）
    from . import annot
    big = px_w >= 1500
    topx = lambda E, N: [round((E - e0) / res, 1), round((n1 - N) / res, 1)]
    arrows = annot.strain_arrows(M, vis, P0, P1, topx, res, nmax=28 if big else 9)
    notes = annot.notes(M, rows, vis, P0, P1, init, locks, topx, res,
                        view=(0, 0, W, H), **(dict(nb=4, nr=3, na=6) if big else dict(nb=2, nr=2, na=4)))
    t_note = t_str + T_STRAIN + 0.3
    t_end = t_note + T_NOTE * len(notes) + T_HOLD
    sv = []
    for j, (y, x) in enumerate(survey):
        if e0 < x < e1 and n0 < y < n1 and (cand is None or cand[j]):
            sv.append([round((x - e0) / res, 1), round((n1 - y) / res, 1)])
    edges = sorted({(min(a, b), max(a, b)) for r in rings for a, b in zip(r, r[1:] + r[:1]) if a != b})
    nz = len(zones)
    data = dict(w=W, h=H, img=img_uri(base, W, 62), p0=p0, p1=p1, lk=lockpx, born=born, il=islock, rings=rings, edges=edges,
                c1=c1, sv=sv, arw=arrows, nt=notes, t4=round(t_note, 3), key=key, zones=zones, tf=round(t_final, 3), t3=round(t_str, 3), te=round(t_end, 3), nz=nz,
                ts=[0, T_ORTHO, T_ORTHO + T_SURV, T_ORTHO + T_SURV + T_OLD],
                bar=round(20 / res, 1) if 20 / res < W / 3 else round(50 / res, 1), barm=20 if 20 / res < W / 3 else 50)
    return (f'<div class="anim" id="an_{uid}"><canvas width="{W}" height="{H}"></canvas>'
            f'<div class="actl"><button class="apl" onclick="animToggle(\'{uid}\')">▶ 播放</button>'
            f'<input class="asl" type="range" min="0" max="{round(t_end, 2)}" step="0.01" value="0" oninput="animSeek(\'{uid}\',+this.value)">'
            f'<button class="asp" onclick="animSpeed(\'{uid}\')">1×</button><span class="acap"></span></div>'
            f'<script type="application/json" id="ad_{uid}">{json.dumps(data, separators=(",", ":"))}</script></div>')


JS = r"""
const AN={};
function animInit(uid){
  if(AN[uid])return AN[uid];
  const d=JSON.parse(document.getElementById('ad_'+uid).textContent);
  const root=document.getElementById('an_'+uid), cv=root.querySelector('canvas'), cx=cv.getContext('2d');
  const im=new Image(); const st={d,cv,cx,im,t:0,raf:0,root,play:false,sp:1,last:0}; AN[uid]=st;
  im.onload=()=>draw(st); im.src=d.img; return st;
}
const clamp=(v,a,b)=>Math.max(a,Math.min(b,v));
function ease(u){u=clamp(u,0,1);return u<.5?2*u*u:1-Math.pow(-2*u+2,2)/2}
function offAt(d,t){const K=d.key;if(t<=K[0][0])return[0,0];
  for(let i=1;i<K.length;i++){if(t<=K[i][0]){const a=K[i-1],b=K[i],u=ease((t-a[0])/Math.max(1e-6,b[0]-a[0]));return[a[1]+(b[1]-a[1])*u,a[2]+(b[2]-a[2])*u]}}
  const z=K[K.length-1];return[z[1],z[2]];}
function draw(st){
  const {d,cx,im}=st,t=st.t;
  cx.fillStyle='#000';cx.fillRect(0,0,d.w,d.h);
  // 1 航照
  cx.globalAlpha=ease(t/d.ts[1]);cx.drawImage(im,0,0,d.w,d.h);cx.fillStyle='rgba(0,0,0,.22)';cx.fillRect(0,0,d.w,d.h);cx.globalAlpha=1;
  const uf=ease((t-d.tf)/(d.t3-d.tf));            // 新圖完成的進度
  const ux=ease((t-d.t3)/1.6);                    // 拉開／夾掉箭頭
  // 5 新圖填色（最後）
  if(uf>0){cx.globalAlpha=uf;d.rings.forEach((r,i)=>{cx.beginPath();r.forEach((j,n)=>{const q=d.p1[j];n?cx.lineTo(q[0],q[1]):cx.moveTo(q[0],q[1])});cx.closePath();cx.fillStyle=d.c1[i];cx.fill()});cx.globalAlpha=1;}
  // 2 現況點
  const us=ease((t-d.ts[1])/(d.ts[2]-d.ts[1]));
  if(us>0){cx.globalAlpha=us;cx.fillStyle='#ff3ad0';d.sv.forEach(p=>{cx.beginPath();cx.arc(p[0],p[1],2.6,0,7);cx.fill()});cx.globalAlpha=1;}
  // 3/4 舊圖：整張只平移
  const uo=ease((t-d.ts[2])/(d.ts[3]-d.ts[2]))*(1-uf);
  const o=offAt(d,t), ox=o[0], oy=-o[1];
  let zi=-1;d.zones.forEach((z,i)=>{if(t>=z[0]&&t<z[1])zi=i});
  if(uo>0){cx.save();cx.translate(ox,oy);cx.globalAlpha=uo;
    if(zi>=0){cx.fillStyle='rgba(255,209,102,.28)';d.zones[zi][2].forEach(i=>{const r=d.rings[i];cx.beginPath();r.forEach((j,n)=>{const q=d.p0[j];n?cx.lineTo(q[0],q[1]):cx.moveTo(q[0],q[1])});cx.closePath();cx.fill()});}
    cx.strokeStyle='#ffd166';cx.lineWidth=1.1;cx.beginPath();
    d.rings.forEach(r=>{r.forEach((j,n)=>{const q=d.p0[j];n?cx.lineTo(q[0],q[1]):cx.moveTo(q[0],q[1])});cx.closePath()});cx.stroke();
    cx.restore();cx.globalAlpha=1;}
  // 4 新圖：引用下來的點與兩端都已引用的界線（最後移到最終位置）
  const P=j=>{const b=d.born[j];const a=(b!==null&&t>=b)?d.lk[j]:null;
    if(uf<=0)return a; const f=d.p1[j]; if(!a)return f; return [a[0]+(f[0]-a[0])*uf,a[1]+(f[1]-a[1])*uf];};
  const got=j=>d.born[j]!==null&&t>=d.born[j];
  if(uf<1){cx.globalAlpha=1-uf;cx.fillStyle='rgba(34,230,255,.22)';
    d.rings.forEach(r=>{if(!r.every(got))return;cx.beginPath();r.forEach((j,n)=>{const q=P(j);n?cx.lineTo(q[0],q[1]):cx.moveTo(q[0],q[1])});cx.closePath();cx.fill()});cx.globalAlpha=1;}
  cx.strokeStyle='#22e6ff';cx.lineWidth=2.4;cx.beginPath();
  d.edges.forEach(([a,b])=>{if(!got(a)||!got(b))return;const A=P(a),B=P(b);cx.moveTo(A[0],A[1]);cx.lineTo(B[0],B[1])});cx.stroke();
  if(uf>0){cx.globalAlpha=uf;cx.beginPath();d.edges.forEach(([a,b])=>{if(got(a)&&got(b))return;const A=P(a),B=P(b);cx.moveTo(A[0],A[1]);cx.lineTo(B[0],B[1])});cx.stroke();cx.globalAlpha=1;}
  d.born.forEach((b,j)=>{if(b===null||t<b||!d.il[j])return;const q=P(j),age=t-b;
    if(age<.5){cx.strokeStyle='rgba(61,255,106,'+(1-age/.5)+')';cx.lineWidth=2.5;cx.beginPath();cx.arc(q[0],q[1],4+age*36,0,7);cx.stroke();}
    cx.globalAlpha=1-.65*ux;cx.fillStyle='#3dff6a';cx.beginPath();cx.arc(q[0],q[1],3.4,0,7);cx.fill();cx.globalAlpha=1;});
  if(ux>0)drawArrows(st,ux);
  if(t>=d.t4)drawNotes(st,t);
  // 比例尺
  cx.fillStyle='rgba(0,0,0,.6)';cx.fillRect(d.w-d.bar-24,d.h-34,d.bar+16,26);cx.strokeStyle='#fff';cx.lineWidth=3;
  cx.beginPath();cx.moveTo(d.w-d.bar-16,d.h-14);cx.lineTo(d.w-16,d.h-14);cx.stroke();
  cx.fillStyle='#fff';cx.font='12px sans-serif';cx.textAlign='center';cx.fillText(d.barm+' m',d.w-16-d.bar/2,d.h-19);
  // 說明
  const nb=d.born.filter(b=>b!==null&&t>=b).length, tot=d.p0.length;
  let cap;
  if(t<d.ts[1])cap='① 鋪上航照';
  else if(t<d.ts[2])cap='② 現況點（洋紅）';
  else if(t<d.ts[3])cap='③ 舊圖（黃線，廠商成果）套上去';
  else if(t<d.tf)cap=`④ 舊圖整張平移套第 ${Math.max(1,zi+1||d.zones.filter(z=>t>=z[1]).length)}/${d.nz} 區：吻合現況的點（綠）先引用，整區再引用成新圖（青），已引用 ${nb} 點`;
  else if(t<d.t3)cap=`⑤ 其餘界址點依引用點內插、補足面積 → 新圖完成（舊圖從頭到尾只平移、不變形）`;
  else if(t<d.t4)cap='⑥ 哪裡拉開、哪裡夾掉：↔ 往兩邊指＝拉開，→← 往內指＝夾掉（箭頭越長變形越多）';
  else cap='⑦ 調整依據：卡房子、卡成片測點的線；面積少的往面積多的那邊推';
  st.root.querySelector('.acap').textContent=cap;
  st.root.querySelector('.asl').value=t;
}
// ── 手繪風格 ──
function rng(s){return()=>{s|=0;s=s+0x6D2B79F5|0;let t=Math.imul(s^s>>>15,1|s);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296}}
function rough(cx,pts,prog,seed,w){ // pts 折線；prog 0~1 畫到哪；兩筆略抖的線
  const R=rng(seed);let L=0;const seg=[];for(let i=1;i<pts.length;i++){const l=Math.hypot(pts[i][0]-pts[i-1][0],pts[i][1]-pts[i-1][1]);seg.push(l);L+=l}
  for(let pass=0;pass<2;pass++){cx.lineWidth=w*(pass?0.7:1);cx.beginPath();let acc=0,first=true;
    for(let i=1;i<pts.length;i++){const a=pts[i-1],b=pts[i],l=seg[i-1];if(acc>=L*prog)break;
      const n=Math.max(2,Math.ceil(l/10)),nx=-(b[1]-a[1])/(l||1),ny=(b[0]-a[0])/(l||1);
      for(let k=0;k<=n;k++){const u=k/n;if(acc+u*l>L*prog)break;const j=(R()-.5)*2.2+(pass?1:-1)*.6;
        const x=a[0]+(b[0]-a[0])*u+nx*j,y=a[1]+(b[1]-a[1])*u+ny*j;first?cx.moveTo(x,y):cx.lineTo(x,y);first=false}
      acc+=l}
    cx.stroke()}}
function head(cx,a,b,sz,seed){const R=rng(seed),ang=Math.atan2(b[1]-a[1],b[0]-a[0]);
  for(const s of[-1,1]){const g=ang+Math.PI+s*(0.45+(R()-.5)*.15);rough(cx,[b,[b[0]+Math.cos(g)*sz,b[1]+Math.sin(g)*sz]],1,seed+s*7,cx.lineWidth)}}
function drawArrows(st,u){const {d,cx}=st,k=Math.max(1,d.w/1000);
  d.arw.forEach((a,i)=>{const [x,y,ux,uy,L,s]=a,h=L/2*u,c=s>0?'#ff5a3c':'#4aa8ff';
    cx.save();cx.lineCap='round';cx.strokeStyle='rgba(0,0,0,.55)';
    for(const pass of[0,1]){cx.strokeStyle=pass?c:'rgba(0,0,0,.6)';const w=(pass?3.4:6.5)*k;cx.lineWidth=w;
      for(const sg of[-1,1]){const tip=[x+sg*ux*h,y+sg*uy*h],mid=[x+sg*ux*4*k,y+sg*uy*4*k];
        if(s>0){rough(cx,[mid,tip],1,i*31+sg,w);head(cx,mid,tip,11*k,i*13+sg)}
        else{rough(cx,[tip,mid],1,i*31+sg,w);head(cx,tip,mid,11*k,i*13+sg)}}}
    cx.restore()});}
function noteBox(st,i){ // 標籤位置：試八個方位，避開已放的標籤，只算一次
  if(!st.nb){const {d,cx}=st,k=Math.max(1,d.w/1000);cx.save();
    cx.font=`bold ${Math.round(17*k)}px "DFKai-SB","標楷體","BiauKai","KaiTi","STKaiti",cursive`;const put=[];
    st.nb=d.nt.map(n=>{const tw=cx.measureText(n.t).width,h=26*k,W=tw+12*k,a=n.at;
      const cand=[[14,-34],[14,8],[-W/k-14,-34],[-W/k-14,8],[14,-70],[-W/k-14,-70],[14,44],[-W/k-14,44],[-W/k/2,-104],[-W/k/2,78]];
      let best=null,bo=1e18;
      for(const [ox,oy] of cand){let x=clamp(a[0]+ox*k,8*k,d.w-W-8*k),y=clamp(a[1]+oy*k,8*k,d.h-h-40*k);
        const ov=put.reduce((s,p)=>s+Math.max(0,Math.min(x+W,p[0]+p[2])-Math.max(x,p[0]))*Math.max(0,Math.min(y+h,p[1]+p[3])-Math.max(y,p[1])),0);
        if(ov<bo){bo=ov;best=[x,y,W,h]}if(ov===0)break}
      put.push(best);return [best[0]+6*k,best[1]+h/2,tw,best]});cx.restore()}
  return st.nb[i];}
function pip(x,y,r){let c=false;for(let i=0,j=r.length-1;i<r.length;j=i++){const a=r[i],b=r[j];if((a[1]>y)!==(b[1]>y)&&x<(b[0]-a[0])*(y-a[1])/(b[1]-a[1])+a[0])c=!c}return c}
function tagPos(st,p){ // 地號：先找宗地內、畫面內、不壓標籤框與其他地號的位置；找不到就放旁邊拉引線
  st.tp=st.tp||new Map();st.tb=st.tb||[];const key=p[0]+'@'+p[1];if(st.tp.has(key))return st.tp.get(key);
  const {d}=st,k=Math.max(1,d.w/1000),B=st.d.nt.map((_,i)=>noteBox(st,i)[3]),hw=p[0].length*6*k+5*k,hh=12*k;
  const hit=(x,y,b)=>x+hw>b[0]&&x-hw<b[0]+b[2]&&y+hh>b[1]&&y-hh<b[1]+b[3];
  const free=(x,y)=>x>hw&&x<d.w-hw&&y>hh&&y<d.h-hh-34*k&&!B.some(b=>hit(x,y,b))&&!st.tb.some(b=>hit(x,y,b));
  let best=null,lead=false;
  if(free(p[1],p[2]))best=[p[1],p[2]];
  else{const xs=p[3].map(q=>q[0]),ys=p[3].map(q=>q[1]);let bd=1e18;
    const x0=Math.max(0,Math.min(...xs)),x1=Math.min(d.w,Math.max(...xs)),y0=Math.max(0,Math.min(...ys)),y1=Math.min(d.h,Math.max(...ys)),sp=Math.max(4,(x1-x0+y1-y0)/60);
    for(let x=x0;x<=x1;x+=sp)for(let y=y0;y<=y1;y+=sp){if(!pip(x,y,p[3])||!free(x,y))continue;const dd=(x-p[1])**2+(y-p[2])**2;if(dd<bd){bd=dd;best=[x,y]}}
    if(!best){for(let r=20*k;r<=160*k&&!best;r+=10*k)for(let a=0;a<6.28;a+=.35){const x=p[1]+Math.cos(a)*r,y=p[2]+Math.sin(a)*r;if(free(x,y)){best=[x,y];lead=true;break}}}
    if(!best)best=[p[1],p[2]];}
  st.tb.push([best[0]-hw,best[1]-hh,2*hw,2*hh]);const res={x:best[0],y:best[1],lead,ax:p[1],ay:p[2]};st.tp.set(key,res);return res;}
function drawNotes(st,t){const {d,cx}=st,k=Math.max(1,d.w/1000);
  d.nt.forEach((n,i)=>{const t0=d.t4+i*1.1,u=clamp((t-t0)/0.7,0,1);if(t<t0)return;
    const col=n.k==='area'?'#ffb347':'#fff35c';cx.save();cx.lineCap='round';cx.lineJoin='round';
    (n.pc||[]).forEach((p,j)=>{const v=clamp((t-t0)/0.5,0,1);cx.setLineDash([7*k,5*k]);cx.globalAlpha=v;cx.strokeStyle=j?'#9fd3ff':'#ffd27a';cx.lineWidth=2.2*k;
      cx.beginPath();p[3].forEach((q,m)=>m?cx.lineTo(q[0],q[1]):cx.moveTo(q[0],q[1]));cx.closePath();cx.stroke();cx.setLineDash([]);
      cx.font=`bold ${Math.round(20*k)}px "DFKai-SB","標楷體","BiauKai","KaiTi","STKaiti",cursive`;cx.textAlign='center';cx.textBaseline='middle';
      const q=tagPos(st,p);if(q.lead){cx.strokeStyle=j?'#cfe8ff':'#ffe3a8';rough(cx,[[q.ax,q.ay],[q.x,q.y]],1,j+5,1.5*k);cx.fillStyle=cx.strokeStyle;cx.beginPath();cx.arc(q.ax,q.ay,3*k,0,7);cx.fill()}cx.lineWidth=5*k;cx.strokeStyle='rgba(0,0,0,.75)';cx.strokeText(p[0],q.x,q.y);cx.fillStyle=j?'#cfe8ff':'#ffe3a8';cx.fillText(p[0],q.x,q.y);cx.globalAlpha=1});
    n.ln.forEach((sg,j)=>{cx.strokeStyle='rgba(0,0,0,.55)';rough(cx,sg,u,i*97+j,6*k);cx.strokeStyle=col;rough(cx,sg,u,i*97+j,3.2*k)});
    if(n.ar.length&&u>.3){const v=clamp((u-.3)/.7,0,1),a=n.ar[0],b=n.ar[1],e=[a[0]+(b[0]-a[0])*v,a[1]+(b[1]-a[1])*v];
      cx.strokeStyle='rgba(0,0,0,.55)';rough(cx,[a,e],1,i*5,5.5*k);cx.strokeStyle=col;rough(cx,[a,e],1,i*5,3*k);if(v>=1)head(cx,a,b,10*k,i*11)}
    const ua=clamp((t-t0-.5)/.4,0,1);if(ua>0){cx.globalAlpha=ua;
      cx.font=`bold ${Math.round(17*k)}px "DFKai-SB","標楷體","BiauKai","KaiTi","STKaiti",cursive`;cx.textAlign='left';cx.textBaseline='middle';
      const b=noteBox(st,i),tw=b[2],x=b[0],y=b[1];
      cx.fillStyle='rgba(255,250,235,.92)';cx.beginPath();cx.roundRect?cx.roundRect(x-6*k,y-13*k,tw+12*k,26*k,6*k):cx.rect(x-6*k,y-13*k,tw+12*k,26*k);cx.fill();
      cx.strokeStyle=col;cx.lineWidth=1.5*k;cx.stroke();cx.fillStyle='#3a2a10';cx.fillText(n.t,x,y+1);
      const bx=b[3],lx=clamp(n.at[0],bx[0],bx[0]+bx[2]),ly=clamp(n.at[1],bx[1],bx[1]+bx[3]);cx.strokeStyle=col;rough(cx,[[n.at[0],n.at[1]],[lx,ly]],1,i*3,1.6*k);cx.globalAlpha=1}
    cx.restore()});}
function animLoop(st,now){if(!st.play)return;const dt=Math.min(.1,(now-st.last)/1000)*st.sp;st.last=now;st.t=Math.min(st.d.te,st.t+dt);draw(st);
  if(st.t>=st.d.te){st.play=false;st.root.querySelector('.apl').textContent='▶ 重播';return}
  st.raf=requestAnimationFrame(n=>animLoop(st,n));}
function animToggle(uid){const st=animInit(uid);const b=st.root.querySelector('.apl');
  if(st.play){st.play=false;cancelAnimationFrame(st.raf);b.textContent='▶ 播放';return}
  if(st.t>=st.d.te)st.t=0;st.play=true;b.textContent='⏸ 暫停';st.last=performance.now();st.raf=requestAnimationFrame(n=>animLoop(st,n));}
function animSeek(uid,v){const st=animInit(uid);st.t=v;draw(st);}
function animSpeed(uid){const st=animInit(uid);st.sp=st.sp>=4?1:st.sp*2;st.root.querySelector('.asp').textContent=st.sp+'×';}
document.addEventListener('DOMContentLoaded',()=>{const io=new IntersectionObserver(es=>es.forEach(e=>{if(e.isIntersecting){animInit(e.target.id.slice(3));io.unobserve(e.target)}}));
  document.querySelectorAll('.anim').forEach(a=>io.observe(a));});
"""

CSS = """
.anim{margin:10px 0;background:#111;border-radius:10px;overflow:hidden}
.anim canvas{display:block;margin:0 auto;max-width:100%;max-height:calc(100vh - 90px);width:auto;height:auto}
.actl{display:flex;gap:8px;align-items:center;padding:6px 10px;background:#1b1f1c;color:#eee;flex-wrap:wrap}
.actl button{background:#2d6a4f;color:#fff;border:0;border-radius:6px;padding:4px 10px;cursor:pointer;font-size:14px}
.actl .apl{background:#e07a1f;min-width:84px}
.actl .asl{flex:0 1 260px}
.acap{font-size:14px;margin-left:4px;flex:1 1 300px}
"""
