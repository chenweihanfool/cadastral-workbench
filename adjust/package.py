"""交付打包：每段一個資料夾，內含
  調整前/<SEC>/  廠商原成果 6 檔（BNP BUN COA CUN PAR PUN）＋本段 CTL＋本段 CNT
  調整後/<SEC'>/ 再調整成果 6 檔＋同一份 CTL、CNT；SEC' 把段代碼第 3 碼 0 改 1（例：XX0123→XX1123），
                 資料夾、檔名與各檔第一行檔頭都換，讓 NECEXE 能同時開調整前後比對（資料行不動）
  <SEC>_圖籍再調整報告.html

CTL：從全所控制點檔依本段範圍（宗地外擴 200 m）裁切；CNT：有本段自己的檔就照抄，
否則從全所檔依本段範圍（外擴 50 m）裁切。來源檔由 data/paths.py 的 ctl_sources()／cnt_sources() 決定。檔案沿用 big5、CRLF。
用法：python package.py [段 ...]
"""
import sys, os, glob, shutil
sys.path.insert(0, 'data'); sys.path.insert(0, '.')
from paths import *
from sections import SECS as ALL_SECS
from cadadj.kcio import read_kc
from shapely.geometry import Polygon, Point
from shapely import union_all
from shapely.prepared import prep

SECS = sys.argv[1:] or ALL_SECS
EXTS = ('BNP', 'BUN', 'COA', 'CUN', 'PAR', 'PUN')
DST = 'out/交付'


def lines(p):
    return open(p, 'rb').read().decode('big5', errors='replace').replace('\r\n', '\n').split('\n')


def write(p, rows):
    with open(p, 'wb') as f:
        f.write(('\r\n'.join(rows) + '\r\n').encode('big5'))


def area_of(sec):
    kc = read_kc(*vendor(sec)); P = kc.points
    G = [Polygon([(P[i][1], P[i][0]) for i in r]).buffer(0) for r in kc.rings.values() if len(r) >= 3]
    return union_all(G)


def clip(srcs, region, sec, header):
    """srcs 各檔第一行是檔頭；資料行「點名 Y X …」，依 region 裁切、同名點只留一筆。"""
    R = prep(region); out, seen = [], set()
    for p in srcs:
        for l in lines(p)[1 if header else 0:]:
            t = l.split()
            if len(t) < 3:
                continue
            try:
                y, x = float(t[1]), float(t[2])
            except ValueError:
                continue
            if t[0] not in seen and R.contains(Point(x, y)):
                seen.add(t[0]); out.append(l.rstrip())
    return ([sec] if header else []) + out, len(out)


def main():
    os.makedirs(DST, exist_ok=True)
    summary = []
    for sec in SECS:
        rep = f'out/{sec}/{sec}_圖籍再調整報告.html'
        res = f'out/{sec}/成果檔'
        if not (os.path.exists(rep) and all(os.path.exists(f'{res}/{sec}.{e}') for e in EXTS)):
            print(sec, '尚無完整成果，略過'); continue
        reg = area_of(sec)
        ctl_src = ctl_sources(sec)
        ctl, nctl = clip(ctl_src, reg.buffer(200), sec, header=True)
        own = [p for p in glob.glob(CNT + '/*') if sec in p and p.lower().endswith('.cnt')]
        if own:
            cnt_rows = [l.rstrip() for l in lines(own[0]) if l.strip()]; ncnt = len(cnt_rows)
        else:
            cnt_rows, ncnt = clip(cnt_sources(sec), reg.buffer(50), sec, header=False)
        base = f'{DST}/{sec}'
        if os.path.exists(base):
            shutil.rmtree(base)
        alt = sec[:2] + '1' + sec[3:]
        for tag, src, nm in (('調整前', os.path.dirname(vendor(sec)[0]), sec), ('調整後', res, alt)):
            d = f'{base}/{tag}/{nm}'
            os.makedirs(d)
            for e in EXTS:
                L = open(f'{src}/{sec}.{e}', 'rb').read().split(b'\r\n', 1)
                L[0] = L[0].replace(sec.encode(), nm.encode(), 1)
                open(f'{d}/{nm}.{e}', 'wb').write(b'\r\n'.join(L))
            write(f'{d}/{nm}.CTL', [ctl[0].replace(sec, nm, 1)] + ctl[1:])
            write(f'{d}/{nm}.CNT', cnt_rows)
        shutil.copyfile(rep, f'{base}/{sec}_圖籍再調整報告.html')
        summary.append((sec, nctl, ncnt))
        print(sec, 'CTL', nctl, '點，CNT', ncnt, '點')
    return summary


if __name__ == '__main__':
    main()
