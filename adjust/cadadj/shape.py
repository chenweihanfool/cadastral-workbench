"""形狀檢查：原本共線（直線邊上）的點，調整後偏離直線多少。"""
import numpy as np


def collinear_triples(M, P, tol=0.05, skip=()):
    """回傳 [(v, a, b)]：v 在某宗環上介於 a、b 之間，且原坐標離直線 ab ≤ tol（m）、位於 a、b 之間。"""
    out = set()
    for k in M.keys:
        if k in skip:
            continue
        r = M.kc.rings[k]; n = len(r)
        for i in range(n):
            a, v, b = r[i - 1], r[i], r[(i + 1) % n]
            if len({a, v, b}) < 3:
                continue
            A = np.array(P[a][::-1]); V = np.array(P[v][::-1]); B = np.array(P[b][::-1])
            ab = B - A; L = np.linalg.norm(ab)
            if L < 1e-6:
                continue
            t = np.dot(V - A, ab) / L ** 2
            h = abs(ab[0] * (V - A)[1] - ab[1] * (V - A)[0]) / L
            if 0 < t < 1 and h <= tol:
                out.add((v, a, b))
    return sorted(out)


def collinear_dev(triples, P):
    """每組在 P 上的偏離距離（m）。"""
    d = []
    for v, a, b in triples:
        A = np.array(P[a][::-1]); V = np.array(P[v][::-1]); B = np.array(P[b][::-1])
        ab = B - A; L = np.linalg.norm(ab)
        d.append(abs(ab[0] * (V - A)[1] - ab[1] * (V - A)[0]) / L)
    return np.array(d)
