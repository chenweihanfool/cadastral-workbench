"""錨定撐開：舊圖分區後，先整區平移卡住可靠現況，再沿一個方向掃描撐開，界址點碰到現況就鎖定。

三圖層：OLD（舊圖坐標）、REAL（現況點：測點、航照假點）、NEW（輸出）。
"""
from __future__ import annotations
import numpy as np
import cv2
from scipy.spatial import cKDTree


def _isotonic(x, y):
    """單調遞增（PAV），回傳可內插的 (xs, ys)。"""
    o = np.argsort(x); x = np.asarray(x)[o]; y = np.asarray(y, float)[o]
    blocks = [[y[i], 1.0, x[i], x[i]] for i in range(len(y))]
    out = []
    for b in blocks:
        out.append(b)
        while len(out) > 1 and out[-2][0] > out[-1][0]:
            v2, w2, _, x2 = out.pop(); v1, w1, x1, _ = out.pop()
            out.append([(v1 * w1 + v2 * w2) / (w1 + w2), w1 + w2, x1, x2])
    xs, ys = [], []
    for v, _, a, b in out:
        xs += [a, b]; ys += [max(v, 0), max(v, 0)]
    return np.array(xs), np.array(ys)

MATCH = 0.30     # 吻合門檻（m）
SEARCH = 8.0     # 錨定平移搜尋半徑（m）
SWEEP_MAX = 6.0  # 撐開最大距離（m）


def _seg_dist(Q, A, B):
    ab = B - A
    t = np.clip(np.sum((Q - A) * ab, -1) / np.maximum(np.sum(ab * ab, -1), 1e-12), 0, 1)
    return np.linalg.norm(Q - (A + ab * t[..., None]), axis=-1)


def zone_edges(M, keys):
    E = set()
    for k in keys:
        r = M.kc.rings[k]
        for i in range(len(r)):
            a, b = r[i], r[(i + 1) % len(r)]
            if a != b:
                E.add((min(a, b), max(a, b)))
    return sorted(E)


def anchor_vote(XY, edges, R, w, res=0.1):
    """平移投票：找讓最多現況點落在舊圖界線上的整區平移量。回傳 (t, score, matched_mask)。"""
    A = XY[edges[:, 0]]; B = XY[edges[:, 1]]
    lo = np.minimum(A.min(0), B.min(0)) - SEARCH - 2
    hi = np.maximum(A.max(0), B.max(0)) + SEARCH + 2
    W = int((hi[0] - lo[0]) / res) + 1; H = int((hi[1] - lo[1]) / res) + 1
    img = np.full((H, W), 255, np.uint8)
    pa = ((A - lo) / res).astype(np.int32); pb = ((B - lo) / res).astype(np.int32)
    for p, q in zip(pa, pb):
        cv2.line(img, (int(p[0]), int(p[1])), (int(q[0]), int(q[1])), 0, 1)
    D = cv2.distanceTransform(img, cv2.DIST_L2, 5) * res
    def score(t):
        Q = ((R - t - lo) / res).astype(np.int32)
        ok = (Q[:, 0] >= 0) & (Q[:, 0] < W) & (Q[:, 1] >= 0) & (Q[:, 1] < H)
        d = np.full(len(R), 99.0); d[ok] = D[Q[ok, 1], Q[ok, 0]]
        return np.sum(w * np.clip(1 - d / 0.5, 0, None)), d
    best = (-1, None)
    for step, rad, c in ((0.25, SEARCH, np.zeros(2)), (0.05, 0.4, None)):
        c = best[1] if c is None else c
        g = np.arange(-rad, rad + 1e-9, step)
        for dx in g:
            for dy in g:
                t = c + np.array([dx, dy])
                s, _ = score(t)
                s -= 0.01 * np.linalg.norm(t)          # 同分取位移小的
                if s > best[0]:
                    best = (s, t)
    s, d = score(best[1])
    return best[1], s, d <= MATCH


def sweep(XY, edges, R, w, run, t0, matched0, lock_disp, log=None):
    """從錨點沿 ±dir 撐開。lock_disp：已鎖點 → 位移（就地更新）。回傳每點模型位移 (n,2) 與方向。"""
    n = len(XY)
    disp = np.tile(t0, (n, 1)).astype(float)
    X1 = XY + t0
    A = X1[edges[:, 0]]; B = X1[edges[:, 1]]
    d_now = np.array([_seg_dist(q, A, B).min() for q in R]) if len(R) else np.zeros(0)
    un = np.where((d_now > MATCH) & (d_now <= SWEEP_MAX))[0]
    if matched0.sum() < 2 or len(un) < 3:
        return disp, None
    c0 = R[matched0].mean(0)
    v = R[un].mean(0) - c0
    if np.linalg.norm(v) < 1e-6:
        return disp, None
    dirv = v / np.linalg.norm(v)
    used_dirs = []
    for sgn in (1, -1):
        dr = dirv * sgn
        s_R = (R[un] - c0) @ dr
        cand = un[s_R > 0]
        if len(cand) < 2:
            continue
        # 每個現況點：沿 dr 推動舊圖時，最先碰到哪條邊、要推多少（δ）
        ab = B - A; L = np.linalg.norm(ab, axis=1); nrm = np.stack([-ab[:, 1], ab[:, 0]], 1) / np.maximum(L, 1e-9)[:, None]
        nd = nrm @ dr
        tree = cKDTree((A + B) / 2)
        hits = {}   # edge -> [(δ, wt)]
        for qi in cand:
            q = R[qi]
            es = tree.query_ball_point(q, SWEEP_MAX + L.max() / 2)
            best = None
            for e in es:
                if abs(nd[e]) < 0.35:
                    continue
                h = nrm[e] @ (q - A[e])
                delta = h / nd[e]
                if not (0 < delta <= SWEEP_MAX):
                    continue
                a2 = A[e] + delta * dr; b2 = B[e] + delta * dr
                if _seg_dist(q[None], a2[None], b2[None])[0] > MATCH:
                    continue
                if best is None or delta < best[0]:
                    best = (delta, e)
            if best:
                hits.setdefault(best[1], []).append((best[0], w[qi] * (2 if run[qi] else 1)))
        # 一條邊至少 2 個現況點、δ 一致，才鎖點
        knots = [(0.0, 0.0)]
        for e, hs in hits.items():
            ds = np.array([h[0] for h in hs])
            if len(ds) < 2 or ds.std() > 0.3:
                continue
            delta = float(np.median(ds))
            for vtx in edges[e]:
                dd = t0 + delta * dr
                if vtx not in lock_disp or np.linalg.norm(lock_disp[vtx] - t0) > np.linalg.norm(dd - t0):
                    lock_disp[vtx] = dd
                knots.append(((XY[vtx] + t0 - c0) @ dr, delta))
        if len(knots) < 2:
            continue
        ks = np.array(knots)
        xs, ys = _isotonic(ks[:, 0], ks[:, 1])
        s_v = (XY + t0 - c0) @ dr
        side = s_v > 0
        disp[side] += np.interp(s_v[side], xs, ys)[:, None] * dr
        used_dirs.append(dr)
    return disp, (c0, used_dirs)


def run_zones(M, zones, P, ev_xy, ev_w, ev_kind, bld_polys, log=print):
    """回傳：ref_disp {pid: (dx,dy)}（模型位移，x 東 y 北）、locked {pid: (dx,dy)}、診斷 list。"""
    from .anchor import ZoneScorer, vote
    ref = {}; cnt = {}; locked_all = {}; diag = []
    for zi, keys in enumerate(zones):
        E = zone_edges(M, keys)
        ids = sorted({i for e in E for i in e})
        loc = {pid: j for j, pid in enumerate(ids)}
        XY = np.array([[P[i][1], P[i][0]] for i in ids])
        edges = np.array([[loc[a], loc[b]] for a, b in E])
        rings = [[loc[i] for i in M.kc.rings[k]] for k in keys]
        lo = XY.min(0) - 10; hi = XY.max(0) + 10
        m = np.all((ev_xy > lo) & (ev_xy < hi), 1)
        R = ev_xy[m]; w = ev_w[m]; run = w >= 2
        info = dict(zone=zi, keys=keys, n_real=int(m.sum()), t=np.zeros(2), score=0, n_lock=0, dirs=None, c0=None, conf='none', cands=[])
        if (w >= 1).sum() < 4:      # 可靠證據太少：不錨定，留給面積微調
            diag.append(info); continue
        S = ZoneScorer(XY, edges, rings, ev_xy, ev_w, ev_kind, bld_polys)
        ch, conf, cands = vote(S)
        info.update(conf=conf, cands=cands)
        if conf == 'low':
            diag.append(info); continue
        t = ch['t']; sc = ch['score']
        _, _, dd0 = S.score(t, True)
        A = XY[edges[:, 0]] + t; B = XY[edges[:, 1]] + t
        matched = np.array([_seg_dist(q, A, B).min() <= MATCH for q in R])
        lock = {}
        # 錨定吻合：該邊上 ≥2 個吻合點 → 兩端點鎖定
        A = XY[edges[:, 0]] + t; B = XY[edges[:, 1]] + t
        cnt_e = np.zeros(len(edges), int)
        for q in R[matched]:
            cnt_e[np.argmin(_seg_dist(q, A, B))] += 1
        for e in np.where(cnt_e >= 2)[0]:
            for vtx in edges[e]:
                lock[vtx] = t.copy()
        disp, dd = sweep(XY, edges, R, w, run, t, matched, lock)
        for j, pid in enumerate(ids):
            ref[pid] = ref.get(pid, 0) + disp[j]; cnt[pid] = cnt.get(pid, 0) + 1
        for j, dv in lock.items():
            locked_all.setdefault(ids[j], []).append(dv)
        info.update(t=t, score=float(sc), n_lock=len(lock), dirs=dd[1] if dd else None, c0=dd[0] if dd else None)
        diag.append(info)
    ref = {pid: ref[pid] / cnt[pid] for pid in ref}
    locked = {pid: np.mean(v, 0) for pid, v in locked_all.items()}
    return ref, locked, diag
