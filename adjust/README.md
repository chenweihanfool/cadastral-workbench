# adjust：圖解地籍圖調整核心（錨定撐開法）

這個資料夾是 Python 參考實作，處理三件事：

- 已調整成果的再調整
- 重測舊圖的調整
- 打包成交付資料夾

**方法規格**：以 skill `cadastral-adjust-method` 的 `METHOD.md` 為準。要改方法時改那份。

## 設定

實際地籍資料、地號清單與路徑不入版控，放在 `data/`。

1. 複製 `paths.example.py` 到 `data/paths.py`，改成實際路徑。
2. 複製 `sections.example.py` 到 `data/sections.py`，填入專案名稱、段名與排除宗地。
3. 安裝套件：`pip install numpy scipy shapely opencv-python pillow requests`。

## 指令（在本資料夾執行）

```bash
python run_section.py <段>      # 調整、寫成果檔、產報告；加 --redo1 會重做第一階段
python make_report.py <段>      # 只重產報告
python package.py [段...]       # 打包成交付資料夾 out/交付/<段>/{調整前,調整後}
```

## 模組

| 檔案 | 用途 |
|---|---|
| `cadadj/kcio.py` | 讀寫 KC 檔，寫出時沒移動的點逐位元組保留。會處理三種異常：BUN 多圈、地號錯置、缺點號 |
| `cadadj/model.py` | 宗地、地中地、243 條公差 |
| `cadadj/ortho.py` | 國土測繪中心圖磚（航照、電子地圖） |
| `cadadj/stage1.py`、`zones.py`、`features.py`、`anchor.py`、`sweep.py` | 第一階段：分區、證據、錨定投票、撐開、鎖點 |
| `cadadj/roads.py` | 判定道路宗地 |
| `cadadj/adjust.py` | 第二階段最佳化。段界點用上下界鎖死 |
| `cadadj/cases.py`、`render.py`、`report.py`、`anim.py`、`annot.py` | 報告、動畫、拉開／夾掉箭頭、手繪標註 |

`data/`、`cache/`、`out/` 都不入版控。
