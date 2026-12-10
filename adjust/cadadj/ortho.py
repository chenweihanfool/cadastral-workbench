"""國土測繪中心正射影像（WMTS PHOTO2, GoogleMapsCompatible）圖磚快取與 TWD97 裁切。"""
from __future__ import annotations
import math, os, ssl, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import cv2
from pyproj import Transformer

URL = 'https://wmts.nlsc.gov.tw/wmts/{layer}/default/GoogleMapsCompatible/{z}/{y}/{x}'
_T = Transformer.from_crs(3826, 4326, always_xy=True)
_CTX = ssl.create_default_context()
_CTX.verify_flags &= ~ssl.VERIFY_X509_STRICT   # 政府憑證缺 SKI，Python 3.13+ 嚴格模式會拒絕；仍驗證憑證鏈


def _tile_xy(lon, lat, z):
    n = 2 ** z
    x = (lon + 180) / 360 * n
    y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * n
    return x, y


class Ortho:
    def __init__(self, cache_dir, z=19, layer='PHOTO2'):
        self.layer = layer; self.ext = 'jpg' if layer == 'PHOTO2' else 'png'
        self.dir = os.path.join(cache_dir, f'{layer.lower()}_z{z}')
        os.makedirs(self.dir, exist_ok=True)
        self.z = z

    def _path(self, x, y):
        return os.path.join(self.dir, f'{y}_{x}.{self.ext}')

    def _fetch(self, xy):
        x, y = xy
        p = self._path(x, y)
        if os.path.exists(p):
            return True
        url = URL.format(layer=self.layer, z=self.z, x=x, y=y)
        for _ in range(3):
            try:
                r = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}),
                                           timeout=30, context=_CTX)
                b = r.read()
                with open(p, 'wb') as f:
                    f.write(b)
                return True
            except Exception:
                continue
        return False

    def tiles_for(self, e0, n0, e1, n1):
        xs, ys = [], []
        for e, n in [(e0, n0), (e1, n0), (e0, n1), (e1, n1)]:
            lon, lat = _T.transform(e, n)
            x, y = _tile_xy(lon, lat, self.z)
            xs.append(x); ys.append(y)
        return [(x, y) for x in range(int(min(xs)), int(max(xs)) + 1) for y in range(int(min(ys)), int(max(ys)) + 1)]

    def prefetch(self, e0, n0, e1, n1, workers=6):
        t = self.tiles_for(e0, n0, e1, n1)
        with ThreadPoolExecutor(workers) as ex:
            ok = list(ex.map(self._fetch, t))
        return len(t), sum(ok)

    def crop(self, e0, n0, e1, n1, res=0.25):
        """回傳 (RGB uint8 影像, 仿射)；影像列 0 在北邊。像素 (c, r) 中心 → E=e0+(c+.5)res, N=n1-(r+.5)res。"""
        t = self.tiles_for(e0, n0, e1, n1)
        for xy in t:
            self._fetch(xy)
        tx0 = min(x for x, _ in t); ty0 = min(y for _, y in t)
        tx1 = max(x for x, _ in t); ty1 = max(y for _, y in t)
        mos = np.zeros(((ty1 - ty0 + 1) * 256, (tx1 - tx0 + 1) * 256, 3), np.uint8)
        for x, y in t:
            im = cv2.imread(self._path(x, y))
            if im is not None:
                mos[(y - ty0) * 256:(y - ty0 + 1) * 256, (x - tx0) * 256:(x - tx0 + 1) * 256] = im[:, :, ::-1]
        W = int(round((e1 - e0) / res)); H = int(round((n1 - n0) / res))
        cs, rs = np.meshgrid(np.arange(W), np.arange(H))
        E = e0 + (cs + .5) * res; N = n1 - (rs + .5) * res
        lon, lat = _T.transform(E.ravel(), N.ravel())
        n = 2 ** self.z
        X = (np.asarray(lon) + 180) / 360 * n
        latr = np.radians(np.asarray(lat))
        Y = (1 - np.log(np.tan(latr) + 1 / np.cos(latr)) / np.pi) / 2 * n
        mx = ((X - tx0) * 256 - .5).reshape(H, W).astype(np.float32)
        my = ((Y - ty0) * 256 - .5).reshape(H, W).astype(np.float32)
        out = cv2.remap(mos, mx, my, cv2.INTER_LINEAR)
        return out, (e0, n1, res)
