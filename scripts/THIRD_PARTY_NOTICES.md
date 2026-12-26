# xyocr third-party licenses and NOTICE audit (1.2.3)

工程依赖清点，不是法律意见。运行环境由 `uv sync --locked` 按 `scripts/uv.lock` 建立（Python 3.12.16，15 个 Python 发行包）；模型与 venv 不随 skill zip 分发。完整字段见 `THIRD_PARTY_INVENTORY.csv`。

## 主要运行时组件

| 组件 | 版本 | 许可证 | 来源 |
|---|---:|---|---|
| Python | 3.12.16 | PSF-2.0 | https://github.com/python/cpython |
| RapidOCRLite | 5.0.0a18 | Apache-2.0 | https://github.com/RapidAI/RapidOCRLite |
| PP-OCRv6_det_small / PP-OCRv6_rec_small / ppocrv6_dict.txt | v3.10.0 模型 | Apache-2.0 | PaddlePaddle/PaddleOCR model cards; RapidAI/RapidOCR v3.10.0 (ModelScope) |
| pypdfium2 | 5.16.0 | Apache-2.0 / BSD-3-Clause（含 PDFium 等） | https://github.com/pypdfium2-team/pypdfium2 |
| Pillow | 12.1.0 | MIT-CMU | https://github.com/python-pillow/Pillow |
| NumPy | 2.3.5 | BSD-3-Clause | https://github.com/numpy/numpy |
| psutil | 7.2.2 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| openpyxl | 3.1.5 | MIT | https://foss.heptapod.net/openpyxl/openpyxl |

其余锁定依赖：certifi 2026.11.20 (MPL-2.0)、charset-normalizer 3.5.3 (MIT)、colorama 0.4.6 (BSD-3-Clause)、et_xmlfile 2.0.0 (MIT)、idna 3.22 (BSD-3-Clause)、PyYAML 6.0.2 (MIT)、requests 2.34.2 (Apache-2.0)、tqdm 4.70.1 (MPL-2.0 AND MIT)、urllib3 2.8.1 (MIT)。

## 许可证注意事项

1. RapidOCRLite 包为 Apache-2.0；wheel 可选 Indra `model_type="lite"` 权重是修改版 OpenRAIL-M，**不是 Apache-2.0**，xyocr 不使用它（安装器删除 `rapidocr/models/lite` 与 `rapidocr/_skills`）。
2. PP-OCRv6 模型为 Apache-2.0；从 RapidAI/RapidOCR v3.10.0 的 ModelScope 地址下载同名 ONNX，并对 det、rec、字典三件做 SHA-256 校验。
3. pypdfium2 的 Apache-2.0 代码及 PDFium 的 BSD-3-Clause 等第三方许可证随 wheel 的 dist-info 提供，另汇总于 `third_party_notices/pypdfium2-5.16.0.LICENSES.txt`；分发时保留全部许可证与归属。
4. requests 的 NOTICE 原文在 `third_party_notices/requests-2.34.2.NOTICE.txt`（Apache-2.0 §4(d)）。certifi 与 tqdm 的 MPL-2.0 文件随各自 dist-info 保留。
5. uv（MIT OR Apache-2.0）与 uv 托管的 CPython 只用于安装；AutoCAD 的 accoreconsole.exe 是用户自有商业软件，不随项目分发。
6. 字体 Barlow-Bold.ttf（SIL OFL 1.1，仅用于生成 xyocr-avatar-512.png，不随包）与修改自 AutoPolyLineLisp 的 `BatchPolyLine.lsp`（Apache-2.0）的声明见根 NOTICE。

## 来源

`THIRD_PARTY_INVENTORY.csv` 快照含 15 个已安装 Python 发行包与 Barlow-Bold.ttf。数据取自各 dist 的 METADATA（PEP 639 License-Expression / License / classifiers）及 LICENSE/COPYING/NOTICE 文件，并以上游仓库补充 source_url。skill zip 只带根 NOTICE、LICENSE、本文件与 `third_party_notices/`。
