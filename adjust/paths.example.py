"""資料路徑範本：複製成 data/paths.py，改成這台電腦的實際路徑（data/ 不入版控）。

需要提供：
  vendor(sec)       -> (CUN, BUN, PUN) 要調整的成果檔
  cnt(sec)          -> 現況點 CNT 檔路徑
  ctl_sources(sec)  -> 控制點檔清單（package.py 依段範圍裁切）
  cnt_sources(sec)  -> 沒有本段 CNT 時，用來裁切的全所 CNT 檔清單
"""
import os, glob

ROOT = r'<成果資料夾>'                 # 改成實際路徑
F9 = ROOT + r'/<地籍圖成果檔資料夾>'    # 內含 <段>.CUN/.BUN/.PUN/.COA/.BNP/.PAR
CNT = ROOT + r'/<現況點資料夾>'
CTL_DIR = ROOT + r'/<控制點資料夾>'


def vendor(sec):
    return (f'{F9}/{sec}.CUN', f'{F9}/{sec}.BUN', f'{F9}/{sec}.PUN')


def ctl_sources(sec):
    return sorted(glob.glob(f'{CTL_DIR}/*.ctl'))


def cnt_sources(sec):
    return sorted(glob.glob(f'{CNT}/*.cnt'))


def cnt(sec):
    g = [p for p in glob.glob(CNT + '/*') if sec in p and p.lower().endswith('.cnt')]
    if g:
        return g[0]
    # 全所一個檔：依本段範圍（外擴 50 m）剪出一份放 cache
    out = os.path.join(os.path.dirname(__file__), '..', 'cache', f'{sec}_cnt.cnt')
    if not os.path.exists(out):
        ys, xs = [], []
        for l in open(vendor(sec)[0], encoding='big5', errors='replace').read().splitlines()[1:]:
            try:
                ys.append(float(l[6:22])); xs.append(float(l[22:38]))
            except ValueError:
                pass
        y0, y1, x0, x1 = min(ys) - 50, max(ys) + 50, min(xs) - 50, max(xs) + 50
        keep = []
        for f in cnt_sources(sec):
            for l in open(f, encoding='big5', errors='replace').read().splitlines():
                t = l.split()
                if len(t) >= 3:
                    try:
                        y, x = float(t[1]), float(t[2])
                    except ValueError:
                        continue
                    if y0 < y < y1 and x0 < x < x1:
                        keep.append(l)
        os.makedirs(os.path.dirname(out), exist_ok=True)
        open(out, 'w', encoding='big5', newline='\r\n').write('\n'.join(keep) + '\n')
    return out
