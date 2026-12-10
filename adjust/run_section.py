"""單一地段完整流程：調整 → 輸出成果檔 → 呼叫 make_report 產製報告。

用法：python run_section.py <段代碼>
"""
import sys, os, time, pickle, html, shutil
sys.path.insert(0, 'data'); sys.path.insert(0, '.')
from paths import *
from sections import SEC_NAMES, EXCLUDE_ALL
import numpy as np, cv2
from cadadj.kcio import *
from cadadj.model import *
from cadadj.adjust import Adjuster, Config
from cadadj.metrics import area_stats, survey_fit, validity, overlaps
from cadadj.ortho import Ortho

SEC = sys.argv[1]
SEC_NAME = SEC_NAMES.get(SEC, SEC)
# 異動未更新（地籍圖仍是異動前圖形）或疑似未登記誤填登記面積者：不設面積目標（清單放 data/sections.py，不入版控）
EXCLUDE = dict(EXCLUDE_ALL.get(SEC, {}))
OUT = f'out/{SEC}'
os.makedirs(OUT, exist_ok=True)

kc = read_kc(*vendor(SEC))
for _k, _m in kc.missing.items():
    EXCLUDE[_k] = f'廠商 BUN 引用 COA 查無的點號 {",".join(map(str, _m))}，圖形不完整，維持廠商原圖'
if kc.rekeyed:
    print(f'BUN 地號欄與 PAR 標示點不符：{kc.rekeyed} 圈依標示點改對地號')
M = Parcels(kc, exclude=set(EXCLUDE))
S = np.array([[y, x] for _, _, y, x in read_cnt(cnt(SEC))])
o = Ortho('cache')

# 航照直線段（LSD）
ys = [p[0] for p in kc.points.values()]; xs = [p[1] for p in kc.points.values()]
E0, N0, E1, N1 = min(xs) - 150, min(ys) - 150, max(xs) + 150, max(ys) + 150
lsd_path = f'cache/{SEC}_lsd05.npz'
if os.path.exists(lsd_path):
    z = np.load(lsd_path); img = z['img']
else:
    o.prefetch(E0, N0, E1, N1)
    rgb, _ = o.crop(E0, N0, E1, N1, 0.5)
    g = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (0, 0), 1.0)
    L = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(g)[0].reshape(-1, 4)
    L = L[np.hypot(L[:, 2] - L[:, 0], L[:, 3] - L[:, 1]) * 0.5 >= 8]
    img = np.c_[E0 + L[:, 0] * .5, N1 - L[:, 1] * .5, E0 + L[:, 2] * .5, N1 - L[:, 3] * .5]
    np.savez(lsd_path, img=img)

t = time.time()
from cadadj import stage1
s1p = f'{OUT}/stage1.pkl'
if os.path.exists(s1p) and '--redo1' not in sys.argv:
    ST1 = pickle.load(open(s1p, 'rb'))
else:
    ST1 = stage1.run(SEC, M, kc, np.array([[x, y] for y, x in S]), img)
    pickle.dump(ST1, open(s1p, 'wb'))
# 道路內宗地：不比面積，只維持原圖線形與路寬
from cadadj.roads import emap_road_mask, road_parcels
from cadadj import cases as _C
_XY = np.array([[p[1], p[0]] for p in kc.points.values()]); _bb = (*(_XY.min(0) - 20), *(_XY.max(0) + 20))
ROADS = road_parcels(M, kc.points, _C.adjacency(M), ST1['strips'], emap_road_mask(Ortho('cache', layer='EMAP'), _bb), _bb)
ROADS = {k: v for k, v in ROADS.items() if k not in EXCLUDE}
print('道路內宗地', len(ROADS))
EXCLUDE = {**EXCLUDE, **{k: '道路內宗地：' + v + '，維持原圖線形路寬，不比面積' for k, v in ROADS.items()}}
M.exclude = set(EXCLUDE)
cfg = Config(mode='vendor')
P0 = kc.points


def solve(keep):
    A = Adjuster(M, S, cfg, img, init=ST1['init'], locks=ST1['locks'], roads=set(ROADS), keep=keep)
    P1 = A.run()
    # 與寫檔一致：位移 ≤0.5 mm 的點視為未動（write_coa 不改這些行），坐標取到檔案精度
    P1 = {pid: (list(P0[pid]) if max(abs(v[0] - P0[pid][0]), abs(v[1] - P0[pid][1])) <= 5e-4
                else [round(v[0], 8), round(v[1], 9)]) for pid, v in P1.items()}
    return A, P1


import make_report
# 報告逐案判定「調整後較差」的範圍：該範圍內宗地的點固定在廠商原位，其餘重新最佳化；
# 重解後可能冒出新的較差範圍，最多做 3 輪（使用者 2026-12-11：較差的地方就不要調整）
KEEP, KEPT = set(), {}
A, P1 = solve(KEEP)
for _round in range(3):
    _R = dict(P1=P1, match=A.match, reverted=A.reverted, exclude=EXCLUDE, cfg=cfg, stage1=ST1)
    _bad = [(c, ks) for c, v, ks in make_report.main(SEC, R=_R, verdict_only=True) if v == 'bad']
    _new = {k for c, ks in _bad for k in ks} - set(KEPT)
    if not _new:
        break
    for c, ks in _bad:
        for k in ks:
            KEPT.setdefault(k, c['title'])
    KEEP |= {i for k in _new for i in kc.rings[k]}
    print(f'第 {_round + 1} 輪：{len(_bad)} 處調整後較差，{len(_new)} 宗維持廠商原圖，重新最佳化')
    A, P1 = solve(KEEP)
print('調整秒數', round(time.time() - t))
_bnd = [pid for pid, j in A.idx.items() if A.is_bnd[j]]
assert all(P1[p] == list(P0[p]) for p in _bnd), '段界點有移動'
print('段界點', len(_bnd), '點，全部維持廠商原位')
P0 = kc.points

# 成果檔面積口徑（與 PUN 一致）：非圓弧宗地＝外圈鞋帶面積直接重算；圓弧宗地＝廠商 PUN 弧面積＋外圈弦面積變化量。
# 廠商 PUN 不扣地中地（L10 皆標「無地中地」），這裡沿用。廠商 PUN 為 0（未計算）者改用重算值。
ARC = {k for k in M.keys if any(i in kc.arc_mid for i in kc.rings[k])}
_geo_area = M.area
def pun_area(k, P=None):
    P = P or P0
    ring = abs(ring_area(kc.rings[k], P))
    v = kc.par.get(k, {}).get('calc', 0) or 0
    if k in ARC and v > 0:
        return round(v + ring - abs(ring_area(kc.rings[k], P0)), 2)
    return round(ring, 2)
M.area = pun_area
st0, st1 = area_stats(M, P0), area_stats(M, P1)
f0, f1_ = survey_fit(M, S, P0), survey_fit(M, S, P1)
dn = np.linalg.norm(A.D, axis=1)
disp = np.percentile(dn, [50, 90, 99, 100])
# 取到檔案精度後若有宗地自交／新增重疊（細長宗地四捨五入造成），該宗退回廠商原位再檢查
ov0 = overlaps(M, P0)
for _r in range(10):
    _bad = set(validity(M, P1))
    _bad |= {k for kk, v in overlaps(M, P1).items() if v > ov0.get(kk, 0) + 0.5 for k in kk}
    if not _bad:
        break
    print('  精度取整後退回：', [label(k) for k in _bad])
    for k in _bad:
        for i in kc.rings[k]:
            P1[i] = list(P0[i])
st1 = area_stats(M, P1); f1_ = survey_fit(M, S, P1)
assert not validity(M, P1), '有自交宗地'
ov1 = overlaps(M, P1)
new_ov = {k: v for k, v in ov1.items() if v > ov0.get(k, 0) + 0.5}
assert not new_ov, f'新增重疊 {new_ov}'
from cadadj.shape import collinear_triples, collinear_dev
_T = collinear_triples(M, P0, skip={k for k in M.keys if is_unregistered(k, M.reg[k])}); _d = collinear_dev(_T, P1)
print('共線點組', len(_T), '調整後最大偏離', round(float(_d.max()), 3))
assert (_d <= 0.05).all(), f'有 {(_d > 0.05).sum()} 組直線上的點被拉出轉折'
print(st0, st1)

# ── 輸出成果檔（BUN 不變；CUN＝COA、PUN＝PAR 同內容） ──
calc = {}
for k in M.keys:
    a1 = round(pun_area(k, P1), 2)
    if k in kc.par and abs(a1 - kc.par[k]['calc']) >= 0.005:
        calc[k] = a1
fd = f'{OUT}/成果檔'
os.makedirs(fd, exist_ok=True)
for ext in ('CUN', 'COA'):
    write_coa(kc, f'{fd}/{SEC}.{ext}', P1)
for ext in ('PUN', 'PAR'):
    write_par(kc, f'{fd}/{SEC}.{ext}', calc)
for ext in ('BUN', 'BNP'):
    shutil.copyfile(vendor(SEC)[1], f'{fd}/{SEC}.{ext}')
pickle.dump(dict(P1=P1, D=A.D, match=A.match, org=A.org, reverted=A.reverted, ntargets=len(A.targets),
                 cfg=cfg, exclude=EXCLUDE, kept=KEPT, stage1={k: ST1[k] for k in ('init', 'locks', 'diag', 'zones', 'strips')}), open(f'{OUT}/run.pkl', 'wb'))

make_report.main(SEC)

