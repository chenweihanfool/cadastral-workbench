"""宗地三角網（耳切法），用來防止調整時圖形翻折、重疊。"""
import numpy as np


def ear_clip(P):
    """P: (n,2) 簡單多邊形頂點。回傳三角形索引 list[(i,j,k)]，方向與多邊形相同。"""
    n = len(P)
    if n < 3:
        return []
    area = 0.5 * np.sum(P[:, 0] * np.roll(P[:, 1], -1) - np.roll(P[:, 0], -1) * P[:, 1])
    s = 1.0 if area >= 0 else -1.0
    V = list(range(n)); T = []
    def cross(a, b, c):
        return ((P[b, 0] - P[a, 0]) * (P[c, 1] - P[a, 1]) - (P[b, 1] - P[a, 1]) * (P[c, 0] - P[a, 0])) * s
    guard = 0
    while len(V) > 3 and guard < 10 * n:
        guard += 1
        m = len(V); found = False
        best = None
        for i in range(m):
            a, b, c = V[i - 1], V[i], V[(i + 1) % m]
            cr = cross(a, b, c)
            if cr <= 1e-9:
                continue
            ok = True
            for q in V:
                if q in (a, b, c):
                    continue
                if cross(a, b, q) >= -1e-12 and cross(b, c, q) >= -1e-12 and cross(c, a, q) >= -1e-12:
                    if not (np.allclose(P[q], P[a]) or np.allclose(P[q], P[b]) or np.allclose(P[q], P[c])):
                        ok = False; break
            if ok:
                # 選最「胖」的耳朵，避免細長三角形
                L = max(np.sum((P[a] - P[b]) ** 2), np.sum((P[b] - P[c]) ** 2), np.sum((P[c] - P[a]) ** 2))
                q_ = cr / max(L, 1e-12)
                if best is None or q_ > best[0]:
                    best = (q_, i)
        if best is None:
            break
        i = best[1]
        T.append((V[i - 1], V[i], V[(i + 1) % m]))
        V.pop(i)
    if len(V) == 3 and cross(*V) > 1e-9:
        T.append(tuple(V))
    return T
