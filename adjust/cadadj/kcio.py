"""KC 文字檔（COA/CUN、BNP/BUN、PAR/PUN）與現況點 CNT 的讀寫。

坐標慣例：y＝縱坐標（北），x＝橫坐標（東），TWD97 TM2。
欄寬依 cadastral-resurvey-workstation/src/core.js 的 parseCoa/parseBnp/parsePar。
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field


def _lines(path):
    with open(path, 'rb') as f:
        raw = f.read()
    txt = raw.decode('big5', errors='replace')
    return txt.replace('\r\n', '\n').split('\n')


@dataclass
class KC:
    name: str
    header_coa: str = ''
    header_bnp: str = ''
    header_par: str = ''
    points: dict = field(default_factory=dict)      # id -> [y, x]
    point_flag: dict = field(default_factory=dict)  # id -> 第 6 欄旗標字元
    rings: dict = field(default_factory=dict)       # (mother, sub) -> [ids]
    par: dict = field(default_factory=dict)         # (mother, sub) -> dict(reg, calc, line)
    par_order: list = field(default_factory=list)
    bnp_lines: list = field(default_factory=list)
    coa_order: list = field(default_factory=list)
    arc_mid: set = field(default_factory=set)
    coa_lines: dict = field(default_factory=dict)
    missing: dict = field(default_factory=dict)     # 地號 -> COA 查無的點號
    rekeyed: int = 0                                # BUN 地號欄與 PAR 標示點不符、依標示點改對的圈數


def read_kc(coa, bnp, par, name='KC') -> KC:
    kc = KC(name)
    L = _lines(coa)
    kc.header_coa = L[0]
    for l in L[1:]:
        if len(l) < 37:
            continue
        try:
            pid = int(l[0:5]); y = float(l[6:22]); x = float(l[22:37])
        except ValueError:
            continue
        kc.points[pid] = [y, x]
        kc.point_flag[pid] = l[5]
        kc.coa_lines[pid] = l
        kc.coa_order.append(pid)
    L = _lines(bnp)
    kc.header_bnp = L[0]
    raw = []   # [(key, ids)]，序號回到 1 就是新的一圈（同地號可能多圈）
    for l in L[1:]:
        if len(l.strip()) < 15:
            continue
        kc.bnp_lines.append(l)
        m, s, q = int(l[0:4]), int(l[4:8]), int(l[8:11])
        ids = []
        for j in range(15, len(l), 6):
            f = l[j:j + 6]
            if not f.strip():
                continue
            if '+' in f or '-' in f:   # '+'／'-' 標記圓弧中點（方向）
                kc.arc_mid.add(int(f.replace('+', '').replace('-', '')))
            ids.append(int(f.replace('+', '').replace('-', '')))
        if q == 1 or not raw or raw[-1][0] != (m, s):
            raw.append([(m, s), []])
        raw[-1][1] += ids
    L = _lines(par)
    kc.header_par = L[0]
    for l in L[1:]:
        if len(l) < 40:
            continue
        m, s = int(l[0:4]), int(l[4:8])
        kc.par[(m, s)] = dict(reg=float(l[12:22]), calc=float(l[30:40]), line=l)
        kc.par_order.append((m, s))
    _key_rings(kc, raw)
    # BUN 引用了 COA 沒有的點號（廠商資料缺點）：先從圈中拿掉，記下來由流程排除比對
    for k, ids in kc.rings.items():
        miss = [i for i in ids if i not in kc.points]
        if miss:
            kc.missing[k] = miss
    for k in kc.missing:      # 圖形不完整：整宗不參與調整（拿掉缺點會變成蓋到鄰地的錯誤圖形）
        del kc.rings[k]
    return kc


def _key_rings(kc, raw):
    """BUN 的地號欄正常就照用；若有同地號多圈或標示點不在自己圈內（廠商 BUN 地號欄錯置），
    且每圈恰含一個 PAR 標示點、一對一，就依標示點改對地號。"""
    keys = [k for k, _ in raw]
    if len(set(keys)) == len(keys):
        kc.rings = {k: ids for k, ids in raw}
        if not kc.par:
            return
    from shapely.geometry import Polygon, Point
    from shapely.strtree import STRtree
    P = kc.points
    if any(i not in P for _, ids in raw for i in ids):
        kc.rings = {}
        for k, ids in raw:
            kc.rings.setdefault(k, []).extend(ids)
        return
    G = [Polygon([(P[i][1], P[i][0]) for i in ids]).buffer(0) for _, ids in raw]
    lab = {k: Point(float(v['line'][52:60]), float(v['line'][43:52])) for k, v in kc.par.items()}
    wrong = sum(1 for (k, _), g in zip(raw, G) if k in lab and g.distance(lab[k]) > 1.0)
    if len(set(keys)) == len(keys) and wrong <= 0.02 * len(raw):
        return
    T = STRtree(G); own = {}
    for k, p in lab.items():
        for j in T.query(p, predicate='within'):
            own.setdefault(int(j), []).append(k)
    if all(len(own.get(j, [])) == 1 for j in range(len(raw))) and len({own[j][0] for j in own}) == len(raw):
        kc.rings = {own[j][0]: ids for j, (_, ids) in enumerate(raw)}
        kc.rekeyed = sum(1 for j, (k, _) in enumerate(raw) if own[j][0] != k)
    else:
        kc.rings = {}
        for k, ids in raw:
            kc.rings.setdefault(k, []).extend(ids)


def label(k):
    m, s = k
    return f'{m}-{s}' if s else f'{m}'


def read_cnt(path):
    """現況點：'點號.編碼  Y  X'。回傳 list of (name, code, y, x)。"""
    out = []
    for l in _lines(path):
        p = l.split()
        if len(p) < 3:
            continue
        try:
            y, x = float(p[1]), float(p[2])
        except ValueError:
            continue
        nm = p[0]
        code = nm.split('.')[-1] if '.' in nm else ''
        out.append((nm, code, y, x))
    return out


def write_coa(kc: KC, path, points=None, eps=5e-4):
    """只改有移動（>eps m）的點的坐標欄（Y 16 字 8 位小數、X 16 字 9 位小數），其餘行原樣保留。"""
    pts = points or kc.points
    rows = [kc.header_coa]
    for pid in kc.coa_order:
        l = kc.coa_lines[pid]
        y, x = pts.get(pid, kc.points[pid])
        y0, x0 = kc.points[pid]
        if abs(y - y0) > eps or abs(x - x0) > eps:
            l = l[:6] + f'{y:16.8f}' + f'{x:16.9f}' + l[38:]
        rows.append(l)
    with open(path, 'w', encoding='big5', newline='\r\n') as f:
        f.write('\n'.join(rows) + '\n')


def write_par(kc: KC, path, calc: dict):
    rows = [kc.header_par]
    for k in kc.par_order:
        l = kc.par[k]['line']
        if k in calc:
            l = l[:30] + f'{calc[k]:10.2f}' + l[40:]
        rows.append(l)
    with open(path, 'w', encoding='big5', newline='\r\n') as f:
        f.write('\n'.join(rows) + '\n')
