"""逐案 HTML 報告（單檔內嵌，符合 report-archive 規則）。"""
from __future__ import annotations
import base64, html, io
from datetime import date


def img_uri(pil, width=880, q=72):
    if pil.width > width:
        pil = pil.resize((width, int(pil.height * width / pil.width)))
    b = io.BytesIO(); pil.save(b, 'JPEG', quality=q)
    return 'data:image/jpeg;base64,' + base64.b64encode(b.getvalue()).decode()


def f1(v, d=2):
    return '—' if v is None else f'{v:,.{d}f}'


def ratio_cell(r, ok, short, d=None):
    if r is None or d is None:
        return '<td class="na">—</td>'
    cls = 'ok' if ok else ('short' if short else 'over')
    return f'<td class="{cls}">{d:+.1f}</td>'


def parcel_table(rows, keys):
    h = ['<table class="pt"><tr><th>地號</th><th>登記</th><th>廠商面積</th><th>調整後</th><th>公差</th>'
         '<th>較差前</th><th>較差後</th><th>最大移點</th><th>邊界測點</th><th>航照參考</th></tr>']
    for k in keys:
        r = rows[k]
        h.append(f'<tr><td>{html.escape(r["label"])}{"（排除）" if r["excluded"] else ""}</td><td>{f1(r["reg"],0) if not r["unreg"] else "—"}</td>'
                 f'<td>{f1(r["a0"])}</td><td>{f1(r["a1"])}</td><td>{f1(r["tol"])}</td>'
                 f'{ratio_cell(r["r0"], r["ok0"], r["short0"], None if r["unreg"] or r["excluded"] else r["a0"] - r["reg"])}{ratio_cell(r["r1"], r["ok1"], r["short1"], None if r["unreg"] or r["excluded"] else r["a1"] - r["reg"])}'
                 f'<td>{r["disp"]:.2f} m</td><td>{r["npts"]}</td><td>{r["nimg"]}</td></tr>')
    h.append('</table>')
    return ''.join(h)


CSS = """
body{font-family:'Microsoft JhengHei','Noto Sans TC',sans-serif;margin:0;background:#f4f5f2;color:#222;line-height:1.6}
header{background:#24443a;color:#fff;padding:28px 40px}header h1{margin:0 0 6px;font-size:26px}
main{max-width:1100px;margin:0 auto;padding:20px 28px 80px}
h2{border-left:6px solid #2f6b57;padding-left:10px;margin-top:42px}
.kpi{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:16px 0}
.kpi div{background:#fff;border-radius:10px;padding:14px 16px;box-shadow:0 1px 3px #0002}
.kpi b{display:block;font-size:24px;color:#24443a}.kpi small{color:#666}
table{border-collapse:collapse;background:#fff;font-size:14px;margin:8px 0}
th,td{border:1px solid #ccd;padding:4px 8px;text-align:right}th{background:#e7ece9}
td:first-child,th:first-child{text-align:left}
.ok{color:#11733f;font-weight:bold}.short{color:#c0262d;font-weight:bold}.over{color:#c56a00;font-weight:bold}.na{color:#888}
.case{background:#fff;border-radius:12px;padding:16px 20px;margin:18px 0;box-shadow:0 1px 4px #0002}
.case h3{margin:0 0 6px}.case img{width:100%;border-radius:6px;margin:8px 0}
.why{background:#f0f6f2;border-left:4px solid #2f6b57;padding:8px 12px;margin:8px 0}
.legend span{display:inline-block;margin-right:16px}.sw{display:inline-block;width:22px;height:4px;vertical-align:middle;margin-right:4px}
details{background:#fff;border-radius:10px;padding:10px 16px;margin:10px 0}summary{cursor:pointer;font-weight:bold}
.note{color:#555;font-size:14px}
input#q{padding:6px 10px;width:260px;margin:6px 0}
"""

LEGEND = ('<div class="legend"><span><i class="sw" style="background:#ff3c3c"></i>廠商成果</span>'
          '<span><i class="sw" style="background:#ffeb00;height:5px"></i>調整後</span>'
          '<span><i class="sw" style="background:#ff00ff;height:8px;width:8px;border-radius:4px"></i>現況點</span>'
          '<span>底圖：國土測繪中心正射影像（PHOTO2，2024）</span></div>')


def build_html(title, sec_name, stats0, stats1, fit0, fit1, disp_pct, cases_html, appendix_html, params_html, summary, project=""):
    today = date.today().isoformat()
    kpi = f"""
<div class="kpi">
<div><small>不足登記面積且超公差</small><b>{stats0['short_out']} → {stats1['short_out']}</b><small>宗</small></div>
<div><small>計算面積 &lt; 登記面積（含公差內）</small><b>{stats0['short']} → {stats1['short']}</b><small>宗</small></div>
<div><small>公差內比率（1/1200）</small><b>{stats0['ok_pct']:.1f}% → {stats1['ok_pct']:.1f}%</b><small>{stats0['ok']} → {stats1['ok']} / {stats0['n']} 宗</small></div>
<div><small>現況點距地籍線 ≤36 cm</small><b>{fit0['le36']:.1f}% → {fit1['le36']:.1f}%</b><small>中位距 {fit0['median']:.2f} → {fit1['median']:.2f} m</small></div>
</div>
<p class="note">點位移量：中位 {disp_pct[0]:.2f} m、90% {disp_pct[1]:.2f} m、99% {disp_pct[2]:.2f} m、最大 {disp_pct[3]:.2f} m。界址點數、點號、宗地組成（BUN）完全不變，只改坐標。</p>"""
    return f"""<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title>
<meta name="report:title" content="{html.escape(title)}">
<meta name="report:date" content="{today}">
<meta name="report:project" content="{html.escape(project)}">
<meta name="report:tags" content="地籍,圖解數化,圖籍調整,面積,{html.escape(sec_name)}">
<meta name="report:status" content="草稿">
<meta name="report:summary" content="{html.escape(summary)}">
<style>{CSS}</style></head><body>
<header><h1>{html.escape(title)}</h1><div>產製日期 {today}｜試辦地段：{html.escape(sec_name)}｜廠商成果再調整（vendor 模式）</div></header>
<main>
<h2>一、結果摘要</h2>{kpi}
<h2>二、調整原則與做法</h2>{params_html}
<h2>三、逐案說明</h2>{LEGEND}{cases_html}
<h2>四、附錄</h2>{appendix_html}
</main>
<script>
function filt(){{var q=document.getElementById('q').value.trim();document.querySelectorAll('#all tr').forEach(function(r,i){{if(i==0)return;r.style.display=(!q||r.cells[0].textContent.indexOf(q)>=0)?'':'none';}});}}
</script>
</body></html>"""
