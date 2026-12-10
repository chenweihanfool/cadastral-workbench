"""圖籍調整核心：界址點數與拓樸不變，只移點。

能量（全段同時最佳化，L-BFGS）：
  E = W_area·Σ面積罰  + W_fit·Σ現況點／航照假點 Huber
      + W_lap·Σ鄰點位移差²（形狀平滑：可整塊平移、緩慢拉伸，不准局部扭曲）
      + W_anc·Σ位移²（不無故遠離原圖） + W_bnd·Σ段界點位移²

面積罰（登記宗地）：A<R → ((R−A)/T)²×SHORT_W；A>R+T → ((A−R−T)/T)²；其間 0。
未登記地（9XXX）與排除宗地沒有面積罰 → 自然成為緩衝。

現況點權重依「大範圍吻合」分級：同一條界線鏈上連續有點（run）者權重高，零星點權重低
（原則：面積與現況競合時先顧面積，除非大範圍現況吻合）。

兩種模式（mode）：
  'vendor'：成果已調整過（例：委外廠商成果），位移錨定較強、配對距離較小。
  'raw'   ：完全未調整（例：重測區原數化圖），先做分區剛體／相似套合，再進本最佳化，錨定較弱。
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
import numpy as np
from scipy.optimize import minimize
from scipy.spatial import cKDTree
from .model import ring_area, tol_1200, is_unregistered


@dataclass
class Weights:
    area: float = 1.0
    short: float = 15.0       # 不足登記面積的加倍
    fit: float = 1.0
    fit_sigma: float = 0.30   # m
    img: float = 0.15         # 影像假點權重（相對現況點 1.0）
    img_dmax: float = 3.0     # 影像線段與地籍線的最大距離
    img_angle: float = 10.0   # 平行容許角（度）
    lap: float = 3.0
    anc: float = 0.002
    bnd: float = 2.0
    run_boost: float = 4.0    # 大範圍吻合的現況點權重倍數
    margin: float = 0.03      # 面積目標下限＝登記＋margin×公差（留安全量）
    flip: float = 50.0        # 邊翻轉／壓扁懲罰
    cap: float = 1.0          # 位移超過 dcap 的懲罰
    dcap: float = 6.0         # m
    road: float = 300.0       # 道路宗地三角網邊長維持
    bend: float = 30.0        # 彎曲保持（局部扭動懲罰）
    tri: float = 200.0        # 三角形翻折懲罰
    colin: float = 20000.0      # 共線點偏離直線的懲罰（每 m²）
    unreg_keep: float = 0.02  # 未登記地可任意擠壓（使用者 2026-12-10：當初留未登記地就是稀釋測量誤差），只留極小值防止壓成零
    unreg_lap: float = 0.3    # 只屬於未登記地的邊，形狀項權重倍數（不用管形狀）
    lock_w: dict = field(default_factory=lambda: {'bld': 20.0, 'run': 8.0, 'pt': 3.0, 'road': 0.3, 'img': 0.3})


@dataclass
class Config:
    mode: str = 'vendor'
    match_dists: tuple = (4.0, 2.5, 1.5)   # ICP 逐輪縮小的配對距離
    run_min_pts: int = 5
    run_min_len: float = 20.0
    w: Weights = field(default_factory=Weights)
    max_iter: int = 400


def _huber(r, d):
    a = np.abs(r)
    return np.where(a <= d, 0.5 * r * r, d * (a - 0.5 * d)), np.where(a <= d, r, d * np.sign(r))


class Adjuster:
    def __init__(self, M, survey_yx, cfg: Config = None, img=None, init=None, locks=None, roads=(), keep=()):
        """init：{pid: (dx,dy)} 錨定撐開後的初始位移；locks：{pid: ((dx,dy), 類別)} 鎖定點與其現況分量。"""
        """M: model.Parcels；survey_yx: (n,2) [y,x]；img: 可選 (n,4) 航照直線段 [E0,N0,E1,N1]（TWD97）。"""
        self.M = M
        self.cfg = cfg or Config()
        kc = M.kc
        self.ids = sorted({i for k in M.keys for i in kc.rings[k]})
        self.idx = {pid: j for j, pid in enumerate(self.ids)}
        self.X0 = np.array([[kc.points[i][1], kc.points[i][0]] for i in self.ids])   # (x東, y北)
        self.org = self.X0.mean(0)
        self.X0c = self.X0 - self.org
        # 宗地環（索引）
        self.rings = {k: np.array([self.idx[i] for i in kc.rings[k]]) for k in M.keys}
        E = M.edges()
        self.edges = np.array([[self.idx[a], self.idx[b]] for (a, b) in E])
        self.edge_parcels = list(E.values())
        bnd = {i for e, ps in zip(self.edges, self.edge_parcels) if len(ps) == 1 for i in e}
        self.is_bnd = np.zeros(len(self.ids), bool)
        self.is_bnd[list(bnd)] = True
        # 面積目標
        self.targets = []
        for k in M.keys:
            R = M.reg[k]
            if is_unregistered(k, R) or k in M.exclude:
                continue
            self.targets.append((k, R, tol_1200(R)))
        self.roads = set(roads)
        self.unreg = [(k, self.parcel_area(self.X0c, k)) for k in M.keys
                      if (is_unregistered(k, M.reg[k]) or k in M.exclude) and k not in M.inside_of and k not in self.roads]
        self.survey = np.array([[x, y] for y, x in survey_yx]) - self.org if len(survey_yx) else np.zeros((0, 2))
        self.img = None if img is None or len(img) == 0 else np.asarray(img, float) - np.r_[self.org, self.org]
        L = np.linalg.norm(self.X0c[self.edges[:, 0]] - self.X0c[self.edges[:, 1]], axis=1)
        self.lap_w = 1.0 / np.maximum(L, 0.5)   # 應變型：|Δ邊向量|²/原長，短邊重罰、長邊可拉伸
        unreg_keys = {k for k in M.keys if is_unregistered(k, M.reg[k]) and k not in self.roads}
        self.unreg_keys = unreg_keys
        only_unreg = np.array([all(k in unreg_keys for k in ps) for ps in self.edge_parcels])
        self.lap_w[only_unreg] *= self.cfg.w.unreg_lap
        n = len(self.ids)
        self.Dinit = np.zeros((n, 2))
        if init:
            for pid, d in init.items():
                if pid in self.idx:
                    self.Dinit[self.idx[pid]] = d
        # 段界不動（見下）
        self.lock_t = np.zeros((n, 2)); self.lock_wt = np.zeros(n)
        if locks:
            for pid, (d, kind) in locks.items():
                j = self.idx.get(pid)
                if j is not None:
                    self.lock_t[j] = d; self.lock_wt[j] = self.cfg.w.lock_w.get(kind, 0.3)
        # 段界不動：段界點錨定目標、鎖定都歸零，最佳化時以上下界鎖死在廠商原位
        self.Dinit[self.is_bnd] = 0; self.lock_wt[self.is_bnd] = 0
        self.bounds = [(0.0, 0.0) if b else (None, None) for b in self.is_bnd for _ in range(2)]
        self.e0 = self.X0c[self.edges[:, 1]] - self.X0c[self.edges[:, 0]]
        self.L02 = np.maximum(np.sum(self.e0 * self.e0, 1), 1e-6)
        self.extra_anc = np.zeros(len(self.ids))
        # T 字點：頂點落在別的邊上（非該邊端點），調整時須留在線上
        tr = cKDTree(self.X0c); T = []
        for a, b in self.edges:
            A = self.X0c[a]; B = self.X0c[b]; L = np.linalg.norm(B - A)
            if L < 1e-6:
                continue
            for j in tr.query_ball_point((A + B) / 2, L / 2 + 0.1):
                if j in (a, b):
                    continue
                t = np.dot(self.X0c[j] - A, B - A) / L ** 2
                h = abs((B - A)[0] * (self.X0c[j] - A)[1] - (B - A)[1] * (self.X0c[j] - A)[0]) / L
                if 0 < t < 1 and h < 0.05:
                    T.append((j, a, b, t))
        self.tpts = np.array(T) if T else np.zeros((0, 4))
        # 共線點：原本在某宗直線邊上（離直線 ≤5 cm）的點，調整後須留在直線上——不准把直線拉出轉折（形狀不變）
        from .shape import collinear_triples
        P0d = {pid: [self.X0[j, 1], self.X0[j, 0]] for pid, j in self.idx.items()}
        CT = collinear_triples(M, P0d, skip=unreg_keys)
        self.colin = np.array([[self.idx[v], self.idx[a], self.idx[b]] for v, a, b in CT], int) if CT else np.zeros((0, 3), int)
        # 段界點夾在直線中間時，直線兩端也固定（否則端點一動，段界點就被拉出轉折）
        self.fix = self.is_bnd.copy()
        # keep：報告判定「調整後較差」範圍內的點，維持廠商原位（使用者 2026-12-11：較差的地方就不要調整）
        for pid in keep:
            if pid in self.idx:
                self.fix[self.idx[pid]] = True
        for _ in range(20):
            ch = False
            for v, a, b in self.colin:
                if self.fix[v] and not (self.fix[a] and self.fix[b]):
                    self.fix[a] = self.fix[b] = True; ch = True
            if not ch:
                break
        self.bounds = [(0.0, 0.0) if b else (None, None) for b in self.fix for _ in range(2)]
        self.Dinit[self.fix] = 0; self.lock_wt[self.fix] = 0
        # 三角網：每宗切三角形，三角形面積掉到原本 20% 以下（含翻面）就重罰 → 不翻折、不重疊
        from .tri import ear_clip
        TR = []; RE = set(); self.tri_k = {}
        for k, r in self.rings.items():
            P = self.X0c[r]
            for a, b, c in ear_clip(P):
                ia, ib, ic = r[a], r[b], r[c]
                self.tri_k.setdefault(k, []).append((ia, ib, ic))
                if k in self.roads:     # 道路：三角形三邊長維持原樣 → 路寬、線形不變
                    for u, v in ((ia, ib), (ib, ic), (ic, ia)):
                        RE.add((min(u, v), max(u, v)))
                A0 = 0.5 * ((self.X0c[ib, 0] - self.X0c[ia, 0]) * (self.X0c[ic, 1] - self.X0c[ia, 1])
                            - (self.X0c[ib, 1] - self.X0c[ia, 1]) * (self.X0c[ic, 0] - self.X0c[ia, 0]))
                if abs(A0) >= 0.5:
                    TR.append((ia, ib, ic, A0))
        self.tris = np.array(TR) if TR else np.zeros((0, 4))
        RE = np.array(sorted(RE), int) if RE else np.zeros((0, 2), int)
        self.re = RE
        self.re_L0 = np.linalg.norm(self.X0c[RE[:, 0]] - self.X0c[RE[:, 1]], axis=1) if len(RE) else np.zeros(0)
        # 彎曲保持：每宗相鄰三點 (a,v,b) 的位移二階差（局部扭動）要小 → 線形只能平移、緩慢拉伸
        B3 = set()
        for k, r in self.rings.items():
            n = len(r)
            for i in range(n):
                a, v, b = int(r[i - 1]), int(r[i]), int(r[(i + 1) % n])
                if len({a, v, b}) == 3:
                    B3.add((min(a, b), v, max(a, b)))
        B3 = np.array(sorted(B3), int) if B3 else np.zeros((0, 3), int)
        La = np.linalg.norm(self.X0c[B3[:, 0]] - self.X0c[B3[:, 1]], axis=1); Lb = np.linalg.norm(self.X0c[B3[:, 2]] - self.X0c[B3[:, 1]], axis=1)
        self.b3 = B3; self.b3_w = 1.0 / np.maximum((La + Lb) / 2, 1.0)
        # 近點對：彼此 1 m 內的點要一起移動（微小構造一動就交叉）
        tr2 = cKDTree(self.X0c)
        self.near = np.array(sorted(tr2.query_pairs(1.0)), int) if len(self.X0c) else np.zeros((0, 2), int)
        self.match = None

    # ── 面積 ──
    def _area_grad(self, X, k):
        r = self.rings[k]
        P = X[r]; Pn = np.roll(P, -1, 0); Pp = np.roll(P, 1, 0)
        A = 0.5 * np.sum(P[:, 0] * Pn[:, 1] - Pn[:, 0] * P[:, 1])
        s = 1.0 if A >= 0 else -1.0
        g = np.zeros_like(P)
        g[:, 0] = 0.5 * (Pn[:, 1] - Pp[:, 1]) * s
        g[:, 1] = 0.5 * (Pp[:, 0] - Pn[:, 0]) * s
        return abs(A), r, g

    def parcel_area(self, X, k):
        a, _, _ = self._area_grad(X, k)
        for h in self.M.holes.get(k, []):
            a -= self._area_grad(X, h)[0]
        return a

    # ── 現況點配對 ──
    def assign(self, X, dmax):
        """每個現況點配到最近的界線段（≤dmax），並標記大範圍吻合者。"""
        A = X[self.edges[:, 0]]; B = X[self.edges[:, 1]]
        # 以邊上取樣點建 KD 樹找候選
        samp, own = [], []
        for j, (a, b) in enumerate(zip(A, B)):
            n = max(2, int(np.linalg.norm(b - a) / 2.0) + 2)
            t = np.linspace(0, 1, n)[:, None]
            samp.append(a + (b - a) * t); own += [j] * n
        samp = np.vstack(samp); own = np.array(own)
        tree = cKDTree(samp)
        S = self.survey
        cand = tree.query_ball_point(S, dmax + 2.0)
        e_of = np.full(len(S), -1); d_of = np.full(len(S), np.inf); t_of = np.zeros(len(S))
        for i, c in enumerate(cand):
            if not c:
                continue
            es = np.unique(own[c])
            a = A[es]; b = B[es]; ab = b - a
            t = np.clip(np.sum((S[i] - a) * ab, 1) / np.maximum(np.sum(ab * ab, 1), 1e-9), 0, 1)
            q = a + ab * t[:, None]
            d = np.linalg.norm(S[i] - q, axis=1)
            j = np.argmin(d)
            if d[j] <= dmax:
                e_of[i] = es[j]; d_of[i] = d[j]; t_of[i] = t[j]
        # 大範圍吻合：同一宗地邊界鏈（以邊為單位，合併共點的相鄰邊）上的點數與跨距
        w = np.where(e_of >= 0, 1.0, 0.0)
        run = np.zeros(len(S), bool)
        by_edge = {}
        for i, e in enumerate(e_of):
            if e >= 0:
                by_edge.setdefault(e, []).append(i)
        # 相鄰邊合併成鏈（共用端點且兩邊都有點）
        parent = {e: e for e in by_edge}
        def f(e):
            while parent[e] != e:
                parent[e] = parent[parent[e]]; e = parent[e]
            return e
        v2e = {}
        for e in by_edge:
            for v in self.edges[e]:
                v2e.setdefault(v, []).append(e)
        for v, es in v2e.items():
            for e2 in es[1:]:
                parent[f(e2)] = f(es[0])
        groups = {}
        for e, pts in by_edge.items():
            groups.setdefault(f(e), []).extend(pts)
        for g, pts in groups.items():
            P = S[pts]
            span = np.linalg.norm(P.max(0) - P.min(0))
            if len(pts) >= self.cfg.run_min_pts and span >= self.cfg.run_min_len:
                run[pts] = True
        w = w * np.where(run, self.cfg.w.run_boost, 1.0)
        pts, edge, ww, kind = [S], [e_of], [w], [np.zeros(len(S), int)]
        if self.img is not None and self.cfg.w.img > 0:
            ip, ie = self._img_points(X, set(e_of[e_of >= 0].tolist()))
            if len(ip):
                pts.append(ip); edge.append(ie); ww.append(np.full(len(ip), self.cfg.w.img)); kind.append(np.ones(len(ip), int))
        self.match = dict(edge=e_of, dist=d_of, t=t_of, w=w, run=run,
                          pts=np.vstack(pts), pedge=np.concatenate(edge), pw=np.concatenate(ww), kind=np.concatenate(kind))
        return self.match

    def _img_points(self, X, supported):
        """沒有現況點的地籍邊：找平行（≤img_angle）、距離 ≤img_dmax、投影重疊的航照直線段，每 1 m 取一個假點。"""
        cfg = self.cfg.w
        seg = self.img
        a0 = seg[:, :2]; a1 = seg[:, 2:]
        mid = (a0 + a1) / 2
        d = a1 - a0; Ls = np.linalg.norm(d, axis=1); u = d / np.maximum(Ls, 1e-9)[:, None]
        tree = cKDTree(mid)
        # 密集短線（太陽能板、屋頂）剔除：10 m 內超過 6 條
        dens = np.array([len(c) for c in tree.query_ball_point(mid, 10.0)])
        good = dens <= 6
        out_p, out_e = [], []
        cosmax = math.cos(math.radians(cfg.img_angle))
        for j, (ia, ib) in enumerate(self.edges):
            if j in supported:
                continue
            A = X[ia]; B = X[ib]; ab = B - A; L = np.linalg.norm(ab)
            if L < 5.0:
                continue
            ue = ab / L; ne = np.array([-ue[1], ue[0]])
            c = tree.query_ball_point((A + B) / 2, L / 2 + cfg.img_dmax + 10)
            for i in c:
                if not good[i] or abs(u[i] @ ue) < cosmax:
                    continue
                # 線段取樣點
                n = max(1, int(Ls[i]))
                tt = (np.arange(n) + .5) / n
                P = a0[i] + d[i] * tt[:, None]
                s_ = (P - A) @ ue
                h = np.abs((P - A) @ ne)
                ok = (s_ > 0) & (s_ < L) & (h <= cfg.img_dmax)
                if ok.sum() >= 3:
                    out_p.append(P[ok]); out_e += [j] * int(ok.sum())
        if not out_p:
            return np.zeros((0, 2)), np.zeros(0, int)
        P = np.vstack(out_p); e = np.array(out_e)
        # 同一假點（同坐標）只留給最近的一條邊
        A = X[self.edges[e, 0]]; B = X[self.edges[e, 1]]; ab = B - A
        t = np.clip(np.sum((P - A) * ab, 1) / np.maximum(np.sum(ab * ab, 1), 1e-9), 0, 1)
        d = np.linalg.norm(P - (A + ab * t[:, None]), axis=1)
        key = np.round(P, 3)
        order = np.lexsort((d, key[:, 1], key[:, 0]))
        keep = np.ones(len(P), bool)
        ks = key[order]
        dup = np.r_[False, np.all(ks[1:] == ks[:-1], axis=1)]
        keep[order[dup]] = False
        return P[keep], e[keep]

    # ── 能量 ──
    def energy(self, z):
        cfg = self.cfg; W = cfg.w
        D = z.reshape(-1, 2)
        X = self.X0c + D
        g = np.zeros_like(X)
        E = 0.0
        # 面積
        for k, R, T in self.targets:
            a, r, ga = self._area_grad(X, k)
            ghs = []
            for h in self.M.holes.get(k, []):
                ah, rh, gh = self._area_grad(X, h)
                a -= ah; ghs.append((rh, gh))
            Rm = R + W.margin * T
            if a < Rm:
                u = (Rm - a) / T; E += W.area * W.short * (u * u + 0.5 * u)
                c = -W.area * W.short * (2 * u + 0.5) / T
            elif a > R + T:
                u = (a - R - T) / T; E += W.area * u * u
                c = 2 * W.area * u / T
            else:
                continue
            np.add.at(g, r, c * ga)
            for rh, gh in ghs:
                np.add.at(g, rh, -c * gh)
        # 未登記地最多讓出 (1-unreg_keep)
        for k, a0 in self.unreg:
            lim = W.unreg_keep * a0
            a, r, ga = self._area_grad(X, k)
            ghs = []
            for h in self.M.holes.get(k, []):
                ah, rh, gh = self._area_grad(X, h); a -= ah; ghs.append((rh, gh))
            if a < lim:
                sc = 0.1 * a0 + 1.0
                u = (lim - a) / sc; E += W.area * W.short * u * u
                c = -2 * W.area * W.short * u / sc
                np.add.at(g, r, c * ga)
                for rh, gh in ghs:
                    np.add.at(g, rh, -c * gh)
        # 現況點
        m = self.match
        if m is not None:
            sel = np.where(m['pedge'] >= 0)[0]
            if len(sel):
                e = self.edges[m['pedge'][sel]]
                a = X[e[:, 0]]; b = X[e[:, 1]]; ab = b - a
                S = m['pts'][sel]
                t = np.clip(np.sum((S - a) * ab, 1) / np.maximum(np.sum(ab * ab, 1), 1e-9), 0, 1)
                q = a + ab * t[:, None]
                v = q - S
                d = np.linalg.norm(v, axis=1) + 1e-12
                h, dh = _huber(d / W.fit_sigma, 1.0)
                wt = m['pw'][sel] * W.fit
                E += np.sum(wt * h)
                gd = (wt * dh / W.fit_sigma / d)[:, None] * v
                np.add.at(g, e[:, 0], gd * (1 - t)[:, None])
                np.add.at(g, e[:, 1], gd * t[:, None])
        # 形狀平滑
        de = D[self.edges[:, 0]] - D[self.edges[:, 1]]
        E += W.lap * np.sum(self.lap_w[:, None] * de * de)
        gl = 2 * W.lap * self.lap_w[:, None] * de
        np.add.at(g, self.edges[:, 0], gl)
        np.add.at(g, self.edges[:, 1], -gl)
        # 邊翻轉／壓扁：新邊向量在原方向的投影 < 0.5 倍原長就罰
        ev = X[self.edges[:, 1]] - X[self.edges[:, 0]]
        cc = np.sum(ev * self.e0, 1) / self.L02
        bad = cc < 0.5
        if bad.any():
            u = 0.5 - cc[bad]
            E += W.flip * np.sum(u * u)
            ge = (-2 * W.flip * u / self.L02[bad])[:, None] * self.e0[bad]
            np.add.at(g, self.edges[bad, 1], ge)
            np.add.at(g, self.edges[bad, 0], -ge)
        # T 字點留在線上
        if len(self.tpts):
            v, a, b = (self.tpts[:, i].astype(int) for i in range(3)); t = self.tpts[:, 3][:, None]
            r = X[v] - ((1 - t) * X[a] + t * X[b])
            E += 100.0 * np.sum(r * r)
            gr = 200.0 * r
            np.add.at(g, v, gr); np.add.at(g, a, -gr * (1 - t)); np.add.at(g, b, -gr * t)
        # 共線點留在直線上（t 每次重算＝垂足）
        if len(self.colin):
            v, a, b = self.colin[:, 0], self.colin[:, 1], self.colin[:, 2]
            A = X[a]; B = X[b]; ab = B - A
            t = (np.sum((X[v] - A) * ab, 1) / np.maximum(np.sum(ab * ab, 1), 1e-9))[:, None]
            r = X[v] - (A + ab * t)
            E += W.colin * np.sum(r * r)
            gr = 2 * W.colin * r
            np.add.at(g, v, gr); np.add.at(g, a, -gr * (1 - t)); np.add.at(g, b, -gr * t)
        # 近點對一起動
        if len(self.near):
            dn_ = D[self.near[:, 0]] - D[self.near[:, 1]]
            E += 1000.0 * np.sum(dn_ * dn_)
            gn = 2000.0 * dn_
            np.add.at(g, self.near[:, 0], gn); np.add.at(g, self.near[:, 1], -gn)
        # 彎曲保持
        if len(self.b3):
            a, v, b = self.b3.T
            r = D[a] + D[b] - 2 * D[v]
            wb = (W.bend * self.b3_w)[:, None]
            E += np.sum(wb * r * r)
            gr = 2 * wb * r
            np.add.at(g, a, gr); np.add.at(g, b, gr); np.add.at(g, v, -2 * gr)
        # 道路宗地：三角網邊長維持（路寬不變）
        if len(self.re):
            ev = X[self.re[:, 0]] - X[self.re[:, 1]]
            Ln = np.linalg.norm(ev, axis=1) + 1e-12
            dl = Ln - self.re_L0
            E += W.road * np.sum(dl * dl / np.maximum(self.re_L0, 1.0))
            ge = (2 * W.road * dl / np.maximum(self.re_L0, 1.0) / Ln)[:, None] * ev
            np.add.at(g, self.re[:, 0], ge); np.add.at(g, self.re[:, 1], -ge)
        # 三角形不翻折
        if len(self.tris):
            ia, ib, ic = (self.tris[:, i].astype(int) for i in range(3)); A0 = self.tris[:, 3]
            pa, pb, pc = X[ia], X[ib], X[ic]
            Ar = 0.5 * ((pb[:, 0] - pa[:, 0]) * (pc[:, 1] - pa[:, 1]) - (pb[:, 1] - pa[:, 1]) * (pc[:, 0] - pa[:, 0]))
            rr = Ar / A0                    # 相對原面積（同號為正）
            bad = rr < 0.2
            if bad.any():
                u = (0.2 - rr[bad]); sA = np.abs(A0[bad])
                E += W.tri * np.sum(sA * u * u)
                c = (-2 * W.tri * sA * u / A0[bad])[:, None] * 0.5
                a_, b_, c_ = pa[bad], pb[bad], pc[bad]
                # dAr/dpa, dpb, dpc
                ga = np.c_[b_[:, 1] - c_[:, 1], c_[:, 0] - b_[:, 0]]
                gb = np.c_[c_[:, 1] - a_[:, 1], a_[:, 0] - c_[:, 0]]
                gc = np.c_[a_[:, 1] - b_[:, 1], b_[:, 0] - a_[:, 0]]
                np.add.at(g, ia[bad], c * ga); np.add.at(g, ib[bad], c * gb); np.add.at(g, ic[bad], c * gc)
        # 位移上限（軟）
        dn = np.linalg.norm(D, axis=1)
        over = dn > W.dcap
        if over.any():
            u = dn[over] - W.dcap
            E += W.cap * np.sum(u * u)
            g[over] += (2 * W.cap * u / dn[over])[:, None] * D[over]
        # 錨定：拉回錨定撐開的初始位置（段界拉回原位）
        wa = np.where(self.is_bnd, W.bnd, W.anc)[:, None]
        Dd = D - self.Dinit
        E += np.sum(wa * Dd * Dd)
        g += 2 * wa * Dd
        # 修復用錨定：拉回廠商原位（一定是有效圖形），不是拉回可能自交的錨定結果
        we = self.extra_anc[:, None]
        E += np.sum(we * D * D)
        g += 2 * we * D
        # 鎖定點：依現況分量拉向鎖定位置（房子重、道路輕 → 道路可為面積讓步）
        if self.lock_wt.any():
            r = D - self.lock_t; wl = self.lock_wt[:, None]
            E += np.sum(wl * r * r)
            g += 2 * wl * r
        return E, g.ravel()

    def make_rigid(self, keys):
        """把這些宗地的三角網邊長也鎖住（形狀維持原圖，只能整宗平移旋轉）。"""
        E = set(map(tuple, self.re.tolist()))
        for k in keys:
            for ia, ib, ic in self.tri_k.get(k, []):
                for u, v in ((ia, ib), (ib, ic), (ic, ia)):
                    E.add((min(u, v), max(u, v)))
        self.re = np.array(sorted(E), int)
        self.re_L0 = np.linalg.norm(self.X0c[self.re[:, 0]] - self.X0c[self.re[:, 1]], axis=1)

    def _bad(self, D):
        from .metrics import overlaps
        from shapely.geometry import Polygon
        X = self.X0 + D
        bad = [k for k, r in self.rings.items() if not Polygon(X[r]).is_valid and Polygon(self.X0[r]).is_valid]
        Pd = {pid: [X[j, 1], X[j, 0]] for pid, j in self.idx.items()}
        for (ka, kb), ar in overlaps(self.M, Pd).items():
            if ar > self._o0.get((ka, kb), 0) + 0.5:
                bad += [ka, kb]
        if len(self.colin):
            v, a, b = self.colin.T
            A = X[a]; B = X[b]; ab = B - A
            h = np.abs(ab[:, 0] * (X[v] - A)[:, 1] - ab[:, 1] * (X[v] - A)[:, 0]) / np.maximum(np.linalg.norm(ab, axis=1), 1e-9)
            for j in np.where(h > 0.05)[0]:
                vid = int(v[j])
                bad += [k for k, r in self.rings.items() if vid in r]
        return set(bad)

    def _project_colin(self, D):
        if len(self.colin):
            for _ in range(10):
                X = self.X0 + D
                v, a, b = self.colin.T
                A = X[a]; B = X[b]; ab = B - A
                t = (np.sum((X[v] - A) * ab, 1) / np.maximum(np.sum(ab * ab, 1), 1e-9))[:, None]
                D[v] = A + ab * t - self.X0[v]
                D[self.fix] = 0
        return D

    def run(self, log=print):
        z = np.zeros(self.X0.size)   # 從廠商位置連續移動，不從（可能自交的）錨定結果起跳
        for dm in self.cfg.match_dists:
            X = self.X0c + z.reshape(-1, 2)
            self.assign(X, dm)
            r = minimize(self.energy, z, jac=True, method='L-BFGS-B', bounds=self.bounds,
                         options=dict(maxiter=self.cfg.max_iter, maxcor=20))
            z = r.x
            log(f'  match≤{dm}m 配對 {int((self.match["edge"]>=0).sum())} 點（大範圍 {int(self.match["run"].sum())}，影像假點 {int((self.match["kind"]==1).sum())}）'
                f' E={r.fun:.1f} it={r.nit}')
        # 修復：調整後自交的宗地，其頂點加強錨定後重跑最後一輪
        from shapely.geometry import Polygon
        for rep in range(6):
            X = self.X0 + z.reshape(-1, 2)
            badv = set()
            for k, r in self.rings.items():
                if not Polygon(X[r]).is_valid and Polygon(self.X0[r]).is_valid:
                    badv.update(r.tolist())
            from .metrics import overlaps
            Pd = {pid: [X[j, 1], X[j, 0]] for pid, j in self.idx.items()}
            P0 = {pid: [self.X0[j, 1], self.X0[j, 0]] for pid, j in self.idx.items()}
            o0 = overlaps(self.M, P0)
            for (ka, kb), ar in overlaps(self.M, Pd).items():
                if ar > o0.get((ka, kb), 0) + 0.5:
                    badv.update(self.rings[ka].tolist()); badv.update(self.rings[kb].tolist())
            if not badv:
                break
            nb = set(badv)
            if rep >= 2:   # 前兩輪只錨定自交宗地本身，之後才擴到相鄰一圈
                for a, b in self.edges:
                    if a in badv: nb.add(b)
                    if b in badv: nb.add(a)
            self.extra_anc[list(nb)] += 0.5 * 3 ** rep
            r = minimize(self.energy, z, jac=True, method='L-BFGS-B', bounds=self.bounds,
                         options=dict(maxiter=self.cfg.max_iter, maxcor=20))
            z = r.x
            log(f'  修復第{rep+1}輪：{len(badv)} 個自交頂點加強錨定，E={r.fun:.1f}')
        # 共線點投影回直線（垂足），反覆數次處理連續共線鏈
        D = z.reshape(-1, 2).copy()
        if len(self.colin):
            for _ in range(10):
                X = self.X0 + D
                v, a, b = self.colin.T
                A = X[a]; B = X[b]; ab = B - A
                t = (np.sum((X[v] - A) * ab, 1) / np.maximum(np.sum(ab * ab, 1), 1e-9))[:, None]
                foot = A + ab * t
                D[v] = foot - self.X0[v]
        # 仍有問題的宗地：改成剛性（形狀照原圖、只能平移旋轉）後重解，最多 4 輪
        from .metrics import overlaps
        self._o0 = overlaps(self.M, {pid: [self.X0[j, 1], self.X0[j, 0]] for pid, j in self.idx.items()})
        self.rigid = set()
        for rep in range(4):
            bad = self._bad(D)
            if not bad:
                break
            self.rigid |= bad
            self.make_rigid(bad)
            r = minimize(self.energy, D.ravel(), jac=True, method='L-BFGS-B', bounds=self.bounds, options=dict(maxiter=self.cfg.max_iter, maxcor=20))
            D = self._project_colin(r.x.reshape(-1, 2).copy())
            from shapely.validation import explain_validity
            from shapely.geometry import Polygon as _Pg
            for k in list(bad)[:3]:
                log(f'    {k} {explain_validity(_Pg((self.X0 + D)[self.rings[k]]))[:50]} 道路={k in self.roads}')
            log(f'  剛性化第{rep+1}輪：{len(bad)} 宗改為維持原形重解')
        # 仍自交或重疊者：其頂點退回原位（人工處理清單），反覆檢查到乾淨
        self.reverted = []
        P0 = {pid: [self.X0[j, 1], self.X0[j, 0]] for pid, j in self.idx.items()}
        o0 = overlaps(self.M, P0)
        for _ in range(20):
            X = self.X0 + D
            bad = [k for k, r in self.rings.items() if not Polygon(X[r]).is_valid and Polygon(self.X0[r]).is_valid]
            Pd = {pid: [X[j, 1], X[j, 0]] for pid, j in self.idx.items()}
            for (ka, kb), ar in overlaps(self.M, Pd).items():
                if ar > o0.get((ka, kb), 0) + 0.5:
                    bad += [ka, kb]
            if len(self.colin):
                v, a, b = self.colin.T
                A = X[a]; B = X[b]; ab = B - A
                h = np.abs(ab[:, 0] * (X[v] - A)[:, 1] - ab[:, 1] * (X[v] - A)[:, 0]) / np.maximum(np.linalg.norm(ab, axis=1), 1e-9)
                for j in np.where(h > 0.05)[0]:
                    vid = int(v[j])
                    bad += [k for k, r in self.rings.items() if vid in r]
            log(f'    退回檢查：自交 {sum(1 for k, r in self.rings.items() if not Polygon(X[r]).is_valid and Polygon(self.X0[r]).is_valid)}、合計 {len(set(bad))} 宗')
            if not bad:
                break
            for k in set(bad):
                D[self.rings[k]] = 0
                if k not in self.reverted:
                    self.reverted.append(k)
        if self.reverted:
            log(f'  退回原位：{len(self.reverted)} 宗')
        D[self.fix] = 0
        self.D = D
        return self.result()

    def result(self):
        X = self.X0 + self.D
        pts = {pid: [X[j, 1], X[j, 0]] for pid, j in self.idx.items()}
        return pts
