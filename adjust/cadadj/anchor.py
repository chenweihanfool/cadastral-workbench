"""權重共識錨定：整區平移量由各類現況證據加權投票決定，且要多類證據同意。

分數 = Σ 權重 × 吻合度（證據點離舊圖界線 <0.5 m）  − 房子跨界懲罰
房子跨界：房子通常整棟落在一宗地內，平移後房子被界線切開就扣分。
共識：取前幾個候選平移量，各算每類證據的支持度；至少兩類（或房子＋大範圍測點）支持者優先。
"""
from __future__ import annotations
import numpy as np, cv2
from .features import KIND

SEARCH = 8.0
NAMES = {v: k for k, v in KIND.items()}


class ZoneScorer:
    def __init__(self, XY, edges, rings, ev_xy, ev_w, ev_kind, bld_polys, res=0.1):
        self.res = res
        A = XY[edges[:, 0]]; B = XY[edges[:, 1]]
        lo = np.minimum(A.min(0), B.min(0)) - SEARCH - 3
        hi = np.maximum(A.max(0), B.max(0)) + SEARCH + 3
        self.lo = lo
        W = int((hi[0] - lo[0]) / res) + 1; H = int((hi[1] - lo[1]) / res) + 1
        self.W, self.H = W, H
        img = np.full((H, W), 255, np.uint8)
        P = lambda a: ((a - lo) / res).astype(np.int32)
        for p, q in zip(P(A), P(B)):
            cv2.line(img, tuple(map(int, p)), tuple(map(int, q)), 0, 1)
        self.D = cv2.distanceTransform(img, cv2.DIST_L2, 5) * res
        lab = np.zeros((H, W), np.int32)
        for i, r in enumerate(rings):
            cv2.fillPoly(lab, [P(XY[r])], i + 1)
        self.lab = lab
        m = np.all((ev_xy > lo + SEARCH) & (ev_xy < hi - SEARCH), 1) & (ev_kind != KIND['bld'])
        self.R, self.w, self.k = ev_xy[m], ev_w[m], ev_kind[m]
        # 房子牆線：每棟各自取樣，貢獻有上限（牆線多，隨便平移都會碰巧對上幾條界線）
        bx, bid = [], []
        for i, poly in enumerate(bld_polys):
            if not (np.all(poly.min(0) > lo + SEARCH) and np.all(poly.max(0) < hi - SEARCH)):
                continue
            q = np.vstack([poly, poly[:1]])
            for a, b in zip(q[:-1], q[1:]):
                n = max(1, int(np.linalg.norm(b - a)))
                tt = (np.arange(n) + .5) / n
                bx.append(a + (b - a) * tt[:, None]); bid += [i] * n
        self.bx = np.vstack(bx) if bx else np.zeros((0, 2)); self.bid = np.array(bid, int)
        # 房子：取內部取樣點（1 m 格）
        self.bs = []
        for poly in bld_polys:
            if not (np.all(poly.min(0) > lo + SEARCH) and np.all(poly.max(0) < hi - SEARCH)):
                continue
            x0, y0 = poly.min(0); x1, y1 = poly.max(0)
            gx, gy = np.meshgrid(np.arange(x0 + .5, x1, 1.0), np.arange(y0 + .5, y1, 1.0))
            g = np.c_[gx.ravel(), gy.ravel()]
            if not len(g):
                continue
            inside = np.array([cv2.pointPolygonTest(poly.astype(np.float32), (float(a), float(b)), False) > 0 for a, b in g])
            if inside.sum() >= 4:
                self.bs.append(g[inside])

    def _look(self, arr, Q):
        I = ((Q - self.lo) / self.res).astype(np.int32)
        ok = (I[:, 0] >= 0) & (I[:, 0] < self.W) & (I[:, 1] >= 0) & (I[:, 1] < self.H)
        out = np.full(len(Q), -1.0 if arr is self.lab else 99.0)
        out[ok] = arr[I[ok, 1], I[ok, 0]]
        return out

    def score(self, t, detail=False):
        d = self._look(self.D, self.R - t)
        c = self.w * np.clip(1 - d / 0.5, 0, None)
        per = {NAMES[k]: float(c[self.k == k].sum()) for k in np.unique(self.k)}
        if len(self.bx):
            db = self._look(self.D, self.bx - t)
            cb = np.clip(1 - db / 0.5, 0, None)
            u, inv = np.unique(self.bid, return_inverse=True)
            got = np.bincount(inv, cb); n = np.bincount(inv)
            per['bld'] = float(np.sum(3.0 * np.minimum(1.0, got / np.maximum(0.25 * n, 1))))
        c_b = per.get('bld', 0.0)
        pen = 0.0
        for g in self.bs:
            L = self._look(self.lab, g - t).astype(int)
            L = L[L > 0]
            if len(L) >= 4:
                purity = np.bincount(L).max() / len(L)
                pen += 3.0 * np.sqrt(len(g)) * (1 - purity)
        per['跨界'] = -pen
        s = float(c.sum()) + c_b - pen - 1.0 * float(np.linalg.norm(t))   # 平移越大越不可信（廠商已調整過）
        return (s, per, d) if detail else s


def vote(S: ZoneScorer):
    g = np.arange(-SEARCH, SEARCH + 1e-9, 0.25)
    grid = np.array([[S.score(np.array([dx, dy])) for dx in g] for dy in g])
    # 局部極大，彼此距離 ≥1.5 m
    order = np.argsort(-grid.ravel())
    peaks = []
    for idx in order:
        iy, ix = divmod(idx, len(g)); t = np.array([g[ix], g[iy]])
        if all(np.linalg.norm(t - p) >= 1.5 for p in peaks):
            peaks.append(t)
        if len(peaks) >= 5:
            break
    cands = []
    for t in peaks:   # 細調
        best = (S.score(t), t)
        for dx in np.arange(-0.25, 0.26, 0.05):
            for dy in np.arange(-0.25, 0.26, 0.05):
                tt = t + [dx, dy]; s = S.score(tt)
                if s > best[0]:
                    best = (s, tt)
        s, per, _ = S.score(best[1], True)
        s0, per0, _ = S.score(np.zeros(2), True)
        gain = {k: per.get(k, 0) - per0.get(k, 0) for k in per}
        support = [k for k in ('bld', 'run', 'pt', 'img', '跨界') if gain.get(k, 0) > 1.0]
        sv = gain.get('run', 0) + gain.get('pt', 0)              # 測點（唯一實測）的改善量
        worse = gain.get('run', 0) < -1.0 or gain.get('pt', 0) < -1.0
        photo = gain.get('bld', 0) > 1.0 or gain.get('img', 0) > 1.0 or gain.get('跨界', 0) > 1.0
        # 測點必須同意（改善且不惡化）；再加影像類（房子／航照）佐證才算高信心
        conf = 'low' if (sv < 2.0 or worse) else ('high' if photo else 'mid')
        cands.append(dict(t=best[1], score=s, per=per, gain=gain, support=support, conf=conf, sv=sv))
    rank = {'high': 0, 'mid': 1, 'low': 2}
    cands.sort(key=lambda c: (rank[c['conf']], -c['score']))
    chosen = cands[0]
    return chosen, chosen['conf'], cands
