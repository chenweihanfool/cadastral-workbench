"""動畫最後的說明圖層：
  ① 拉開／夾掉箭頭：每宗舊圖→新圖做仿射擬合，取變形最大的方向；拉開畫往外的雙箭頭，夾掉畫往內的雙箭頭。
  ② 手繪標註：卡房子、卡成片測點的線；面積少往面積多調整的線（往哪推、為什麼）。
所有輸出都是畫布像素坐標。
"""
from __future__ import annotations
import numpy as np
from .kcio import label
from .model import ring_area

KIND_TXT = {'bld': '卡房子', 'run': '卡成片測點'}


def _xy(P, p):
    return np.array([P[p][1], P[p][0]], float)


def _pick(cands, nmax, gap, taken):
    """依分數由大到小挑，錨點彼此至少隔 gap 像素。"""
    out = []
    for c in sorted(cands, key=lambda c: -c['score']):
        if len(out) >= nmax:
            break
        a = np.array(c['at'])
        if all(np.hypot(*(a - b)) >= gap for b in taken):
            out.append(c); taken.append(a)
    return out


def strain_arrows(M, vis, P0, P1, topx, res, nmax=30, gap=60):
    kc = M.kc; cands = []
    for k in vis:
        r = kc.rings[k]
        if len(r) < 3:
            continue
        X0 = np.array([_xy(P0, p) for p in r]); X1 = np.array([_xy(P1, p) for p in r])
        a0 = abs(ring_area(r, P0))
        if a0 < 30:
            continue
        c0, c1 = X0.mean(0), X1.mean(0)
        A, *_ = np.linalg.lstsq(X0 - c0, X1 - c1, rcond=None)     # x1 ≈ x0 @ A
        U, S, Vt = np.linalg.svd(A.T)
        i = int(np.argmax(np.abs(S - 1))); m = float(S[i] - 1)
        if abs(m) < 0.01:
            continue
        u = U[:, i]
        L = float(np.clip(0.5 * np.sqrt(a0) / res, 40, 110))
        cx, cy = topx(*c1)
        cands.append(dict(at=[cx, cy], u=[round(float(u[0]), 3), round(float(-u[1]), 3)], len=round(L, 1),
                          s=1 if m > 0 else -1, score=abs(m) * np.sqrt(a0)))
    return [[c['at'][0], c['at'][1], c['u'][0], c['u'][1], c['len'], c['s']] for c in _pick(cands, nmax, gap, [])]


def notes(M, rows, vis, P0, P1, init, locks, topx, res, nb=4, nr=3, na=6, gap=90, view=None):
    kc = M.kc
    Pi = {p: [P0[p][0] + init[p][1], P0[p][1] + init[p][0]] if p in init else P0[p] for p in P0}
    taken = []; out = []
    # 邊 → 宗地
    e2k = {}
    for k in vis:
        r = kc.rings[k]
        for a, b in zip(r, r[1:] + r[:1]):
            if a != b:
                e2k.setdefault((min(a, b), max(a, b)), []).append(k)
    # ── 卡現況的線 ──
    for kind, nmax, minlen in (('bld', nb, 6.0), ('run', nr, 10.0)):
        E = [e for e in e2k if all(p in locks and locks[p][1] == kind for p in e)]
        par = {}
        def f(x):
            while par.setdefault(x, x) != x:
                x = par[x]
            return x
        for a, b in E:
            par[f(a)] = f(b)
        comp = {}
        for e in E:
            comp.setdefault(f(e[0]), []).append(e)
        cands = []
        for es in comp.values():
            ln = sum(np.hypot(*(_xy(P1, a) - _xy(P1, b))) for a, b in es)
            if ln < minlen:
                continue
            a, b = max(es, key=lambda e: np.hypot(*(_xy(P1, e[0]) - _xy(P1, e[1]))))
            m = (_xy(P1, a) + _xy(P1, b)) / 2
            cands.append(dict(at=list(topx(*m)), score=ln, lines=[[topx(*_xy(P1, a)), topx(*_xy(P1, b))] for a, b in es],
                              txt=KIND_TXT[kind], kind=kind))
        out += _pick(cands, nmax, gap, taken)
    # ── 面積少往面積多調整的線 ──
    reg = lambda k: k in rows and not rows[k]['unreg'] and not rows[k]['excluded']
    aI = {k: abs(ring_area(kc.rings[k], Pi)) for k in vis}
    aF = {k: abs(ring_area(kc.rings[k], P1)) for k in vis}
    pairs = {}
    for e, ks in e2k.items():
        if len(ks) != 2 or any(p in locks and locks[p][1] == 'bld' for p in e):
            continue
        v = ((_xy(P1, e[0]) + _xy(P1, e[1])) - (_xy(Pi, e[0]) + _xy(Pi, e[1]))) / 2
        if np.hypot(*v) < 0.4:
            continue
        k1, k2 = ks
        g, l = (k1, k2) if aF[k1] - aI[k1] > aF[k2] - aI[k2] else (k2, k1)
        if not (aF[g] - aI[g] > 0 > aF[l] - aI[l]) or g not in rows:
            continue
        if reg(g) and rows[g]['short0']:
            why = f'{label(g)} 面積少 → 線往 {label(l)} 推'
        elif l in rows and rows[l]['unreg']:
            why = f'擠壓未登記地 {label(l)} 補 {label(g)}'
        elif reg(l) and rows[l]['a0'] is not None and rows[l]['reg'] and rows[l]['a0'] > rows[l]['reg']:
            why = f'{label(l)} 面積多 → 讓給 {label(g)}'
        else:
            continue
        L = np.hypot(*(_xy(P1, e[0]) - _xy(P1, e[1])))
        pr = pairs.setdefault((g, l), dict(score=0, es=[], why=why, best=None))
        s = float(np.hypot(*v)) * L
        pr['score'] += s; pr['es'].append(e)
        if pr['best'] is None or s > pr['best'][0]:
            pr['best'] = (s, e, v)
    cands = []
    for (g, l), pr in pairs.items():
        _, e, v = pr['best']
        m = (_xy(P1, e[0]) + _xy(P1, e[1])) / 2
        u = v / np.hypot(*v); mp = topx(*m)
        d = [float(u[0]), float(-u[1])]
        cands.append(dict(at=list(mp), score=pr['score'], txt=pr['why'], kind='area', shift=round(float(np.hypot(*v)), 1),
                          lines=[[topx(*_xy(P1, a)), topx(*_xy(P1, b))] for a, b in pr['es']],
                          parcels=[g, l],
                          arrow=[[mp[0] - d[0] * 46, mp[1] - d[1] * 46], [mp[0] + d[0] * 8, mp[1] + d[1] * 8]]))
    out += _pick(cands, na, gap, taken)
    from shapely.geometry import Polygon, box
    V = box(*view) if view else None
    def tag(k):
        pg = Polygon([topx(*_xy(P1, p)) for p in kc.rings[k]]).buffer(0)
        if V is not None:
            pg = pg.intersection(V)
        if pg.is_empty:
            return None
        q = pg.representative_point()
        ring = [[round(v, 1) for v in topx(*_xy(P1, p))] for p in kc.rings[k]]
        return [label(k), round(q.x, 1), round(q.y, 1), ring]
    res_ = []
    for c in out:
        txt = c['txt'] + (f'（推 {c["shift"]} m）' if c['kind'] == 'area' else '')
        res_.append(dict(k=c['kind'], t=txt, at=[round(c['at'][0], 1), round(c['at'][1], 1)],
                         ln=[[[round(v, 1) for v in p] for p in seg] for seg in c['lines']],
                         ar=[[round(v, 1) for v in p] for p in c.get('arrow', [])],
                         pc=[x for x in (tag(k) for k in c.get('parcels', [])) if x]))
    return res_
