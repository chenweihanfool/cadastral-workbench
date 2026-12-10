"""由 out/<段>/run.pkl 產製視覺化逐案報告（不重跑調整）。

用法：python make_report.py <段代碼>
"""
import sys, os, pickle, html
sys.path.insert(0, 'data'); sys.path.insert(0, '.')
from datetime import date
import numpy as np
from paths import *
from sections import SEC_NAMES, PROJECT
from cadadj.kcio import read_kc, read_cnt, label
from cadadj.model import Parcels, ring_area
from cadadj.metrics import area_stats, survey_fit
from cadadj.ortho import Ortho
from cadadj.render import render_state, IndexMap, C_OK, C_SHORT, C_OVER, C_UNREG, C_EXCL, P_GOOD, P_MID, P_BAD
from cadadj import cases as C
from cadadj.report import img_uri, parcel_table, f1



def rgb(c):
    return 'rgb(%d,%d,%d)' % c


CSS = """
:root{--good:#16924a;--bad:#d1242f;--mid:#c27a00}
*{box-sizing:border-box}
body{font-family:'Microsoft JhengHei','Noto Sans TC',sans-serif;margin:0;background:#eef1ee;color:#1d2420;line-height:1.6}
header{background:linear-gradient(120deg,#1f3d33,#2f6b57);color:#fff;padding:26px 40px}
header h1{margin:0 0 4px;font-size:26px}header div{opacity:.85}
nav{position:sticky;top:0;z-index:9;background:#fff;box-shadow:0 2px 6px #0002;padding:8px 40px;display:flex;gap:18px;flex-wrap:wrap;align-items:center;font-size:14px}
nav a{color:#1f3d33;text-decoration:none;font-weight:bold}
.lg{display:flex;gap:12px;flex-wrap:wrap;font-size:13px;color:#333;margin-left:auto}
.lg i{display:inline-block;width:14px;height:14px;border-radius:3px;vertical-align:-2px;margin-right:3px;border:1px solid #0004}
.lg b{display:inline-block;width:11px;height:11px;border-radius:6px;vertical-align:-1px;margin-right:3px;border:1px solid #000}
main{max-width:1240px;margin:0 auto;padding:10px 28px 80px}
h2{margin-top:44px;border-left:6px solid #2f6b57;padding-left:12px}
h3.cat{margin:34px 0 4px;font-size:21px}
.big{display:grid;grid-template-columns:repeat(4,1fr);gap:14px;margin:16px 0}
.card{background:#fff;border-radius:12px;padding:14px 16px;box-shadow:0 1px 4px #0002}
.card small{color:#555}.card .v{display:flex;align-items:baseline;gap:8px;margin:4px 0}
.card .b0{font-size:20px;color:#888;text-decoration:line-through}.card .b1{font-size:30px;font-weight:bold}
.card .up{color:var(--good)}.card .dn{color:var(--bad)}
.bar{height:10px;border-radius:5px;background:#e3e6e3;position:relative;margin-top:4px}
.bar span{position:absolute;left:0;top:0;bottom:0;border-radius:5px}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
.pair figure{margin:0;position:relative}.pair img{width:100%;display:block;border-radius:8px;cursor:zoom-in}
.case{background:#fff;border-radius:14px;padding:16px 18px;margin:18px 0;box-shadow:0 1px 5px #0002}
.case .hd{display:flex;align-items:center;gap:12px;margin-bottom:10px}
.case .tag{background:#1f3d33;color:#fff;border-radius:8px;padding:2px 10px;font-weight:bold}
.case h4{margin:0;font-size:17px;flex:1}
.verdict{border-radius:20px;padding:4px 14px;font-weight:bold;color:#fff;white-space:nowrap}
.verdict.good{background:var(--good)}.verdict.bad{background:var(--bad)}.verdict.mid{background:var(--mid)}
.top{display:grid;grid-template-columns:300px 1fr;gap:16px;margin-bottom:10px;align-items:start}
.top img{width:100%;border-radius:8px}
table{border-collapse:collapse;font-size:14px;background:#fff}
th,td{border:1px solid #d5dad6;padding:4px 8px;text-align:right}th{background:#e9eeea}
td:first-child,th:first-child{text-align:left}
.score td.w{color:var(--bad);font-weight:bold}.score td.g{color:var(--good);font-weight:bold}
.score td.arrow{font-size:18px;text-align:center}
.ok{color:var(--good);font-weight:bold}.short{color:var(--bad);font-weight:bold}.over{color:var(--mid);font-weight:bold}.na{color:#888}
.why{background:#f1f6f2;border-left:4px solid #2f6b57;padding:8px 12px;margin-top:10px;font-size:14.5px}
details{margin-top:8px}summary{cursor:pointer;color:#1f3d33;font-weight:bold}
.note{color:#4a524d;font-size:14.5px}
#zoom{display:none;position:fixed;inset:0;background:#000d;z-index:99;align-items:center;justify-content:center;cursor:zoom-out}
#zoom img{max-width:96vw;max-height:94vh}
input#q{padding:6px 10px;width:260px;margin:6px 0}
"""

JS = """
document.addEventListener('click',function(e){var z=document.getElementById('zoom');
if(e.target.tagName=='IMG'&&e.target.closest('.pair,.top,.ov')){z.querySelector('img').src=e.target.src;z.style.display='flex';}
else if(e.target.closest('#zoom')){z.style.display='none';}});
function filt(){var q=document.getElementById('q').value.trim();document.querySelectorAll('#all tr').forEach(function(r,i){if(i==0)return;r.style.display=(!q||r.cells[0].textContent.indexOf(q)>=0)?'':'none';});}
"""


def main(SEC, R=None, verdict_only=False):
    """verdict_only=True：只回傳各案判定 [(案, 判定, 範圍內宗地)]，不產報告（run_section 用來找較差範圍）。"""
    OUT = f'out/{SEC}'
    R = R or pickle.load(open(f'{OUT}/run.pkl', 'rb'))
    SEC_NAME = SEC_NAMES.get(SEC, SEC)
    EXCLUDE = R['exclude']; cfg = R['cfg']
    kc = read_kc(*vendor(SEC))
    M = Parcels(kc, exclude=set(EXCLUDE))
    P0 = kc.points; P1 = R['P1']
    ARC = {k for k in M.keys if any(i in kc.arc_mid for i in kc.rings[k])}

    def pun_area(k, P=None):
        P = P or P0
        ring = abs(ring_area(kc.rings[k], P))
        v = kc.par.get(k, {}).get('calc', 0) or 0
        if k in ARC and v > 0:
            return round(v + ring - abs(ring_area(kc.rings[k], P0)), 2)
        return round(ring, 2)
    M.area = pun_area
    S = np.array([[y, x] for _, _, y, x in read_cnt(cnt(SEC))])
    st0, st1 = area_stats(M, P0), area_stats(M, P1)
    f0, f1_ = survey_fit(M, S, P0), survey_fit(M, S, P1)
    d0, d1 = f0['d'], f1_['d']
    cand = (d0 <= 4.0) | (d1 <= 4.0)   # 可能是界址的現況點；其餘（房屋、林內）畫小灰點
    rows, cases, nb = C.build(M, P0, P1, S, R['match'], d0, d1, R['reverted'])
    for k, why in EXCLUDE.items():
        if k in rows and why.startswith('道路'):
            rows[k]['road'] = True
    o = Ortho('cache')
    from cadadj import anim as AN
    S1d = R.get('stage1') or {}
    idx = IndexMap(o, M, P1, rows, px_w=300)
    reg_keys = [k for k in M.keys if not rows[k]['unreg'] and not rows[k]['excluded']]

    def ctx_keys(keys):
        s = set(keys)
        for k in keys:
            s |= nb[k]
        return sorted(s, key=lambda k: (k[0], k[1]))

    def in_bbox(bb):
        ks = []
        for k in M.keys:
            r = kc.rings[k]
            cx = np.mean([P1[i][1] for i in r]); cy = np.mean([P1[i][0] for i in r])
            if bb[0] < cx < bb[2] and bb[1] < cy < bb[3]:
                ks.append(k)
        return ks

    def score(keys, bb):
        """案件範圍內的指標（調整前、調整後）。"""
        reg = [k for k in keys if not rows[k]['unreg'] and not rows[k]['excluded']]
        m = (S[:, 1] > bb[0]) & (S[:, 1] < bb[2]) & (S[:, 0] > bb[1]) & (S[:, 0] < bb[3])
        out = []
        def cnt(f):
            return sum(1 for k in reg if f(rows[k]))
        out.append(('不足登記面積且超公差', cnt(lambda r: r['short0'] and not r['ok0']), cnt(lambda r: r['short1'] and not r['ok1']), 'low', '宗'))
        out.append(('計算面積 < 登記面積', cnt(lambda r: r['short0']), cnt(lambda r: r['short1']), 'low', '宗'))
        out.append(('超出公差（含過大）', cnt(lambda r: not r['ok0']), cnt(lambda r: not r['ok1']), 'low', '宗'))
        if m.sum() >= 3:
            out.append(('現況點 ≤36 cm', (d0[m] <= .36).mean() * 100, (d1[m] <= .36).mean() * 100, 'high', '%'))
            out.append(('現況點離線中位', float(np.median(d0[m])), float(np.median(d1[m])), 'low', 'm'))
        else:
            out.append(('現況點', None, None, 'none', f'範圍內 {int(m.sum())} 點'))
        return out

    def verdict(sc):
        better = worse = 0
        for name, a, b, sense, unit in sc:
            if a is None or sense == 'none':
                continue
            tol = 0.5 if unit == '%' else (0.05 if unit == 'm' else 0)
            if abs(b - a) <= tol:
                continue
            good = (b < a) if sense == 'low' else (b > a)
            # 面積不足是第一目標：加權
            wgt = 3 if name.startswith('不足') else 1
            if good: better += wgt
            else: worse += wgt
        if better and not worse:
            return 'good', '調整後較好'
        if worse and not better:
            return 'bad', '調整後較差'
        if better > worse:
            return 'good', '調整後較好（互有得失）'
        if worse > better:
            return 'bad', '調整後較差（互有得失）'
        return 'mid', '差異不大'

    def score_table(sc):
        h = ['<table class="score"><tr><th>指標（本案範圍）</th><th>調整前</th><th></th><th>調整後</th></tr>']
        for name, a, b, sense, unit in sc:
            if a is None:
                h.append(f'<tr><td>{name}</td><td colspan="3" class="na">{unit}，無法比較</td></tr>'); continue
            fmt = (lambda v: f'{v:.0f}%') if unit == '%' else ((lambda v: f'{v:.2f} m') if unit == 'm' else (lambda v: f'{v} 宗'))
            tol = 0.5 if unit == '%' else (0.05 if unit == 'm' else 0)
            if abs(b - a) <= tol:
                cls, ar = '', '＝'
            else:
                good = (b < a) if sense == 'low' else (b > a)
                cls, ar = ('g', '▲' if b > a else '▼') if good else ('w', '▲' if b > a else '▼')
            h.append(f'<tr><td>{name}</td><td>{fmt(a)}</td><td class="arrow {cls}">{ar}</td><td class="{cls}">{fmt(b)}</td></tr>')
        h.append('</table>')
        return ''.join(h)

    CASES = []   # (cat, tag, title, bb, hi, why, table_keys)

    def add(cat, tag, title, bb, hi, why, tkeys):
        CASES.append(dict(cat=cat, tag=tag, title=title, bb=bb, hi=list(hi), why=why, tkeys=tkeys))

    def donors(keys):
        s = set(keys); out = []
        for k in ctx_keys(keys):
            if k in s:
                continue
            r = rows[k]
            if r['a1'] < r['a0'] - 1:
                out.append(f'{r["label"]}（{"未登記" if r["unreg"] else "登記"}，讓出 {r["a0"]-r["a1"]:.1f} ㎡）')
        return out

    def sbbox(pts, pad=30):
        xy = S[pts][:, ::-1]
        cx, cy = xy.mean(0); h = max(np.ptp(xy[:, 0]), np.ptp(xy[:, 1])) / 2 + pad
        h = max(h, 60)
        return (cx - h, cy - h, cx + h, cy + h)

    for i, comp in enumerate(cases['area_fixed'][:10]):
        d = donors(comp)
        add('A', f'A{i+1}', '、'.join(rows[k]['label'] for k in comp), C.bbox_of(M, P1, comp), comp,
            '面積優先。' + ('面積來源：' + '、'.join(d[:6]) + '。' if d else '主要靠本宗自身界線外推。')
            + ('本群邊界有現況點，同時貼近現況。' if any(rows[k]['npts'] for k in comp) else '本群邊界沒有現況點，只能依面積與航照，建議補測。'),
            ctx_keys(comp))
    for i, it in enumerate(cases['shift'][:10]):
        bb = sbbox(it['pts'])
        ks = in_bbox(bb)
        add('B', f'B{i+1}', f'{it["n"]} 個成群現況點整體偏離 {it["before"]:.1f} m', bb, [],
            '大範圍現況吻合，現況優先：整塊平移／拉伸貼合現況點，形狀與點數不變。', [k for k in ks if rows[k]['disp'] > .3][:14])
    for i, it in enumerate(cases['conflict_area_won'][:7]):
        bb = sbbox(it['pts'])
        ks = in_bbox(bb)
        add('C1', f'C1-{i+1}', f'{it["n"]} 個現況點未完全採用（調整後仍離線 {it["after"]:.1f} m）', bb, [],
            '面積優先，現況未全採。貼過去會讓鄰地面積不足或形狀扭曲。請到現場確認這群點是不是經界（屋簷、路中心、擋土牆內緣都不是）。',
            sorted(ks, key=lambda k: -(rows[k]['r1'] or 0))[:12])
    for i, k in enumerate(cases['conflict_survey_won'][:6]):
        add('C2', f'C2-{i+1}', f'{rows[k]["label"]}（邊界現況點 {rows[k]["npts"]} 點）', C.bbox_of(M, P1, [k]), [k],
            f'現況優先：邊界現況點多且已貼合，但面積仍超公差 {rows[k]["r1"]:.2f}T（{"過大" if not rows[k]["short1"] else "不足"}）。'
            '可能登記面積與現況本來就不符，或鄰地沒有可讓出的面積，建議查分割、合併歷史圖。', ctx_keys([k]))
    for i, k in enumerate(cases['no_survey'][:6]):
        add('D', f'D{i+1}', rows[k]['label'], C.bbox_of(M, P1, [k]), [k],
            '邊界 3 m 內沒有現況點，只能依面積' + ('與航照直線判斷。' if rows[k]['nimg'] else '判斷（林地，航照也看不出界線）。') + '建議補測。',
            ctx_keys([k]))
    for i, k in enumerate(cases['unreg_buffer'][:4]):
        add('E', f'E{i+1}', f'{rows[k]["label"]}（{rows[k]["a0"]:.0f} → {rows[k]["a1"]:.0f} ㎡）', C.bbox_of(M, P1, [k]), [k],
            f'未登記地當緩衝，讓出 {rows[k]["a0"]-rows[k]["a1"]:.0f} ㎡ 給鄰近登記地（上限為原面積的 {(1-cfg.w.unreg_keep)*100:.0f}%）。',
            ctx_keys([k]))
    for i, k in enumerate(cases['reverted']):
        add('G', f'G{i+1}', rows[k]['label'], C.bbox_of(M, P1, [k]), [k],
            '自動調整會翻折或與鄰地重疊，本宗點位已退回廠商原位，需人工處理。', ctx_keys([k]))

    CAT = {
        'A': ('A. 面積不足且超公差 → 補足', f'{sum(len(c) for c in cases["area_fixed"])} 宗、{len(cases["area_fixed"])} 群；列最嚴重的 10 群', '廠商成果計算面積小於登記面積且超出公差。原則一：調整後計算面積須 ≥ 登記面積，面積從鄰地（優先未登記地、其次面積有餘的登記地）移過來。'),
        'B': ('B. 推圖偏移 → 依成群現況點改正', f'{len(cases["shift"])} 處；列改善最多的 10 處', '同一條界線上連續 5 點以上、跨距 20 m 以上的現況點在廠商成果中整體偏離地籍線，代表推圖位置不對。'),
        'C1': ('C-1. 面積與現況競合：面積優先', f'{len(cases["conflict_area_won"])} 處', '原則：先顧面積與形狀，除非大範圍現況吻合。'),
        'C2': ('C-2. 面積與現況競合：現況優先', f'{len(cases["conflict_survey_won"])} 宗；列最嚴重的 6 宗', '大範圍現況已貼合，面積因此仍超公差。'),
        'D': ('D. 地形點測不夠', f'超公差且邊界 3 m 內無現況點 {len(cases["no_survey"])} 宗；列 6 宗，全部見附錄', '只能依面積與航照判斷，建議列為補測優先區。'),
        'E': ('E. 犧牲未登記地當緩衝', f'{len(cases["unreg_buffer"])} 宗；列 4 宗', '9XXX 未登記地沒有面積目標，鄰地不足時讓出面積。'),
        'G': ('G. 退回廠商原位（需人工）', f'{len(cases["reverted"])} 宗', '照最佳化結果會自交或與鄰地重疊，點位退回原位。'),
    }

    if verdict_only:
        return [(c, verdict(score(in_bbox(c['bb']), c['bb']))[0], in_bbox(c['bb'])) for c in CASES]

    # ── 產生每案卡片 ──
    body = []
    cur = None
    allmarks = []
    colmap = {'A': (0, 230, 255), 'B': (255, 235, 0), 'C1': (255, 120, 40), 'C2': (255, 120, 40), 'D': (255, 80, 200), 'E': (200, 200, 200), 'G': (255, 60, 60)}
    nverd = {'good': 0, 'bad': 0, 'mid': 0}
    for c in CASES:
        if c['cat'] != cur:
            cur = c['cat']; t, n, d = CAT[cur]
            body.append(f'<h3 class="cat" id="cat{cur}">{t}<small style="font-weight:normal;font-size:14px;color:#555">　{n}</small></h3><p class="note">{d}</p>')
        bb = c['bb']
        sc = score(in_bbox(bb), bb)
        vc, vt = verdict(sc)
        nverd[vc] += 1
        hi = c['hi']
        im0 = render_state(o, M, P0, rows, '0', S, d0, bb, px_w=760, hi=hi, title='調整前（廠商成果）', cand=cand, near_keys=c['tkeys'])
        im1 = render_state(o, M, P1, rows, '1', S, d1, bb, px_w=760, hi=hi, title='調整後', cand=cand, near_keys=c['tkeys'])
        ix = idx.mark(bb, c['tag'])
        allmarks.append((bb, c['tag'], colmap[c['cat']]))
        body.append(f"""<div class="case" id="{c['tag']}"><div class="hd"><span class="tag">{c['tag']}</span><h4>{html.escape(c['title'])}</h4><span class="verdict {vc}">{vt}</span></div>
<div class="top"><img src="{img_uri(ix, 300, 62)}" title="本案在全區的位置"><div>{score_table(sc)}<div class="why"><b>判斷：</b>{c['why']}</div></div></div>
<div class="pair"><figure><img src="{img_uri(im0, 760, 62)}"></figure><figure><img src="{img_uri(im1, 760, 62)}"></figure></div>
<p class="note" style="margin:6px 0 0">套疊過程（按 ▶ 播放，可拖時間軸、切換速度）：</p>{AN.block(c['tag'].replace('-', '_'), o, M, rows, P0, P1, S1d, S, cand, bb)}
<details><summary>宗地明細</summary>{parcel_table(rows, c['tkeys'])}</details></div>""")
        print(c['tag'], vt)

    # ── 全區總覽 ──
    ov_bb = (idx.e0, idx.n1 - idx.base.height * idx.res, idx.e0 + idx.base.width * idx.res, idx.n1)
    side = max(ov_bb[2] - ov_bb[0], ov_bb[3] - ov_bb[1])
    cx, cy = (ov_bb[0] + ov_bb[2]) / 2, (ov_bb[1] + ov_bb[3]) / 2
    obb = (cx - side / 2, cy - side / 2, cx + side / 2, cy + side / 2)
    ov0 = render_state(o, M, P0, rows, '0', S, d0, obb, px_w=1100, title='調整前（廠商成果）', labels=False, cand=cand)
    ov1 = render_state(o, M, P1, rows, '1', S, d1, obb, px_w=1100, title='調整後', labels=False, cand=cand)
    big = IndexMap(o, M, P1, rows, px_w=1200).mark_many(allmarks)

    def kcard(title, a, b, unit, sense, n=None):
        good = (b < a) if sense == 'low' else (b > a)
        cls = 'up' if good else 'dn'
        fa = f'{a:.1f}%' if unit == '%' else (f'{a:.2f} m' if unit == 'm' else f'{a}')
        fb = f'{b:.1f}%' if unit == '%' else (f'{b:.2f} m' if unit == 'm' else f'{b}')
        bar = ''
        if unit == '%':
            bar = (f'<div class="bar"><span style="width:{a}%;background:#bbb"></span></div>'
                   f'<div class="bar"><span style="width:{b}%;background:var(--good)"></span></div>')
        elif n:
            bar = (f'<div class="bar"><span style="width:{a/n*100}%;background:#bbb"></span></div>'
                   f'<div class="bar"><span style="width:{b/n*100}%;background:{"var(--good)" if good else "var(--bad)"}"></span></div>')
        return f'<div class="card"><small>{title}</small><div class="v"><span class="b0">{fa}</span><span class="b1 {cls}">{fb}</span><span>{"" if unit in "%m" else unit}</span></div>{bar}</div>'

    kpi = ('<div class="big">'
           + kcard('不足登記面積且超公差', st0['short_out'], st1['short_out'], '宗', 'low', st0['n'] / 4)
           + kcard('計算面積 < 登記面積', st0['short'], st1['short'], '宗', 'low', st0['n'])
           + kcard('公差內比率（1/1200）', st0['ok_pct'], st1['ok_pct'], '%', 'high')
           + kcard('現況點距地籍線 ≤36 cm', f0['le36'], f1_['le36'], '%', 'high') + '</div>')
    dn = np.linalg.norm(R['D'], axis=1)
    disp = np.percentile(dn, [50, 90, 100])
    nchg = sum(1 for k in M.keys if rows[k]['disp'] > .05)
    over_extra = sum(rows[k]['a0'] - rows[k]['reg'] for k in reg_keys)

    summary_html = f"""{kpi}
<p class="note">登記宗地 {st0['n']:,} 宗（不含未登記地、道路與異動未更新宗地）。界址點數、點號、宗地組成完全不變，只移點：位移中位 {disp[0]:.2f} m、90% {disp[1]:.2f} m、最大 {disp[2]:.2f} m；有移動的宗地 {nchg:,} 宗。逐案判定：<b style="color:var(--good)">調整後較好 {nverd['good']} 案</b>、<b style="color:var(--bad)">調整後較差 {nverd['bad']} 案</b>、差異不大 {nverd['mid']} 案。</p>
<div class="pair ov"><figure><img src="{img_uri(ov0, 1100, 68)}"></figure><figure><img src="{img_uri(ov1, 1100, 68)}"></figure></div>
<h3 class="cat">全區套疊過程</h3><p class="note">按 ▶ 播放：鋪航照 → 現況點 → 舊圖（黃）套上去 → 舊圖整張逐區平移，碰到現況吻合的界址點（綠）先引用，套完一區整區引用成新圖（青），新圖一區一區長出來 → 其餘點內插、補面積完成新圖 → 箭頭標出哪裡拉開、哪裡夾掉 → 手繪標出調整依據（卡房子、卡測點、面積少往面積多推）。舊圖從頭到尾不變形。</p>{AN.block('ov', o, M, rows, P0, P1, S1d, S, cand, ov_bb, px_w=1600)}
<p class="note">每宗標「地號／較差（計算−登記，㎡）」：綠字＝≥登記且公差內、黃字＝公差內但小於登記、紅字＝不足超公差、橘字＝過大超公差。全區對照：綠＝公差內、紅＝不足且超公差、橘＝過大超公差。調整後紅色幾乎消失；橘色是解不掉的過大宗地。</p>
<h3 class="cat">案件位置總圖</h3><div class="ov"><img src="{img_uri(big, 1200, 75)}" style="width:100%;border-radius:10px;cursor:zoom-in"></div>"""

    nroad = sum(1 for v in EXCLUDE.values() if v.startswith('道路'))
    others = [(k, v) for k, v in EXCLUDE.items() if not v.startswith('道路')]
    vend = []
    if kc.rekeyed:
        vend.append(f'廠商 BUN 有 {kc.rekeyed} 圈的地號欄與 PAR 標示點對不上（圖形與 PAR 面積一致，只是地號欄錯置），本報告已依標示點改對；成果檔的 BUN 仍是廠商原檔，須請廠商更正')
    if kc.missing:
        vend.append('廠商 BUN 引用了 COA 沒有的點號：' + '、'.join(f'{label(k)}（{",".join(map(str, m))}）' for k, m in kc.missing.items()) + '，這幾宗圖形不完整，維持廠商原圖、不參與調整與面積比對')
    vend_li = ''.join(f'<li><b>廠商資料問題</b>：{v}。</li>' for v in vend)
    vend_box = ''.join(f'<p class="note" style="color:#b45309"><b>⚠ 廠商資料問題</b>：{v}。</p>' for v in vend)
    KEPT = R.get('kept') or {}
    kept_reg = [k for k in KEPT if k in rows and not rows[k]['unreg']]
    kept_txt = (f'<b>較差不調整</b>：初次調整後有 {len(set(KEPT.values()))} 處指標比廠商原圖差，這些範圍內 {len(KEPT)} 宗'
                f'（登記地 {len(kept_reg)} 宗）維持廠商原圖不調整，其餘部分重新調整。') if KEPT else ''
    principle = f"""<ol>
<li><b>形狀不變、段界不動</b>：界址點數、點號不動，直線上的點不會被拉出轉折；宗地只能平移、拉長、縮小。段界點維持廠商原位。</li>
<li><b>三圖層套疊</b>：舊圖（廠商成果）、現況（測點、房子、航照）、新圖。先分區，用房子與成片測點把舊圖平移卡住，再往一個方向撐開，碰到現況吻合的界址點就鎖定。測點不同意的平移不採用。</li>
<li><b>面積</b>：計算面積 ≥ 登記面積最優先，其次不超過 243 條公差（1/1200）。</li>
<li><b>面積與現況權衡</b>：本案沒有地主參與，偏重現況；但現況要夠分量——房子 ＞ 成片測點 ＞ 零星測點 ＞ 道路邊。只是道路就讓面積優先。</li>
<li><b>未登記地當緩衝</b>：9XXX 可被擠壓，補給鄰近登記地。</li>
<li><b>道路維持原圖線形與路寬，不比面積</b>：{nroad} 宗（圖上藍色）。{f'另有 {len(others)} 宗不比面積：' + "、".join(label(k) for k, _ in others) + '（原因見附錄）。' if others else ''}</li>
{f'<li>{kept_txt}清單見附錄。</li>' if KEPT else ''}</ol>{vend_box}"""

    chg = sorted([k for k in M.keys if rows[k]['disp'] > 0.05], key=lambda k: (k[0], k[1]))
    kept_html = (f'<details><summary>較差不調整、維持廠商原圖（{len(KEPT)} 宗）</summary><p class="note">'
                 + '；'.join(f'{w}：' + '、'.join(label(k) for k in sorted(ks)) for w, ks in
                             sorted({w: [k for k in KEPT if KEPT[k] == w] for w in set(KEPT.values())}.items()))
                 + '</p></details>') if KEPT else ''
    appendix = kept_html + (f'<details><summary>全段逐宗對照（有移動的 {len(chg)} 宗）</summary><input id="q" placeholder="輸入地號篩選" oninput="filt()">'
                + parcel_table(rows, chg).replace('<table class="pt">', '<table class="pt" id="all">', 1) + '</details>'
                f'<details><summary>D 類全部清單：超公差且無現況點（{len(cases["no_survey"])} 宗）</summary>' + parcel_table(rows, cases['no_survey']) + '</details>'
                f'<details><summary>仍超公差清單（{len(cases["still_out"])} 宗）</summary>' + parcel_table(rows, cases['still_out']) + '</details>'
                f'<details><summary>已不再不足、但補過頭超出公差上限（{len(cases["area_partial"])} 宗）</summary>' + parcel_table(rows, cases['area_partial']) + '</details>'
                '<details><summary>輸出檔與限制</summary><ul>'
                f'<li>成果檔：{html.escape(os.path.abspath(OUT + "/成果檔"))}（CUN／COA、PUN／PAR 只改坐標與計算面積欄，BUN／BNP 原樣；未移動點的資料行與廠商原檔逐位元組相同）。</li>'
                '<li>面積口徑與 PUN 相同：非圓弧宗地直接以坐標重算；圓弧宗地＝廠商弧面積＋弦面積變化量；沿用廠商不扣地中地的算法。</li>'
                + ''.join(f'<li>{label(k)} 廠商 PUN 計算面積為 0，「調整前」以廠商坐標重算值計。</li>' for k in M.keys if k in kc.par and not kc.par[k]['calc'])
                + vend_li + ''.join(f'<li>{label(k)} 不比面積：{html.escape(w)}。</li>' for k, w in others) +
                '<li>本報告為程式自動調整的試辦結果，正式成果仍須以地政系統重算核對。</li></ul></details>')

    legend = (f'<div class="lg"><span><i style="background:{rgb(C_OK)}"></i>公差內</span><span><i style="background:{rgb(C_SHORT)}"></i>不足且超公差</span>'
              f'<span><i style="background:{rgb(C_OVER)}"></i>過大超公差</span><span><i style="background:{rgb(C_UNREG)}"></i>未登記</span>'
              f'<span><i style="background:{rgb(C_EXCL)}"></i>排除</span><span><i style="background:transparent;border:3px solid #00e6ff"></i>本案宗地</span>'
              f'<span><b style="background:{rgb(P_GOOD)}"></b>現況點 ≤36cm</span><span><b style="background:{rgb(P_MID)}"></b>≤1m</span><span><b style="background:{rgb(P_BAD)}"></b>&gt;1m</span><span><b style="background:#ccc;width:6px;height:6px"></b>離線 &gt;4m（非界址地物）</span></div>')
    navl = ''.join(f'<a href="#cat{k}">{v[0].split(".")[0]}</a>' for k, v in CAT.items() if any(c['cat'] == k for c in CASES))
    title = f'{PROJECT} {SEC_NAME}（{SEC}）圖籍再調整報告'
    summ = (f'{SEC_NAME}再調整：不足且超公差 {st0["short_out"]}→{st1["short_out"]} 宗，公差內 {st0["ok_pct"]:.1f}%→{st1["ok_pct"]:.1f}%，'
            f'現況點36cm內 {f0["le36"]:.0f}%→{f1_["le36"]:.0f}%')
    today = date.today().isoformat()
    doc = f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="report:title" content="{html.escape(title)}"><meta name="report:date" content="{today}">
<meta name="report:project" content="{html.escape(PROJECT)}"><meta name="report:tags" content="地籍,圖解數化,圖籍調整,面積,{SEC_NAME}">
<meta name="report:status" content="草稿"><meta name="report:summary" content="{html.escape(summ)}">
<style>{CSS}{AN.CSS}</style></head><body>
<header><h1>{html.escape(title)}</h1><div>產製日期 {today}｜廠商第 3 階段成果再調整｜每案左＝調整前（廠商）、右＝調整後</div></header>
<nav><a href="#sum">摘要</a><a href="#rule">原則</a>{navl}<a href="#app">附錄</a>{legend}</nav>
<main>
<h2 id="sum">一、結果摘要</h2>{summary_html}
<h2 id="rule">二、調整原則</h2>{principle}
<h2>三、逐案對照</h2>{''.join(body)}
<h2 id="app">四、附錄</h2>{appendix}
</main><div id="zoom"><img></div><script>{JS}{AN.JS}</script></body></html>"""
    rp = f'{OUT}/{SEC}_圖籍再調整報告.html'
    open(rp, 'w', encoding='utf-8').write(doc)
    print('報告', rp, round(os.path.getsize(rp) / 1e6, 1), 'MB', nverd)


if __name__ == '__main__':
    main(sys.argv[1])
