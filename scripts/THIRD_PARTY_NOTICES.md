# xyocr third-party licenses and NOTICE audit (1.1.0)

审计日期：2026-12-23
审计范围：1.1.0 运行区（Python 3.12.16；UV 锁定的 15 个 Python 发行包；PP-OCRv6 small 的 3 个 Apache-2.0 模型文件；xyocr 自己的脚本/资产；logo 用 Barlow-Bold.ttf）。

本文件是工程上的依赖与许可证清点，不是法律意见。

## 1. 1.1.0 变更摘要

- 执行层 OCR 由 PaddlePaddle/PaddleOCR/PaddleX + PP-OCRv5 改为 RapidOCRLite 5.0.0a18 + PP-OCRv6 small。
- 删除了 Paddle 生态及其连带依赖（onnxruntime、OpenCV、SciPy、pandas、scikit-learn 等）；依赖从 107 个 Python 发行包降为 15 个（另做 PII 扫除）。
- PDF 渲染由 PyMuPDF 改为 pypdfium2 5.16.0（Apache-2.0 代码 + BSD-3-Clause 绑定/PDFium；附带第三方许可证）。移除 PyMuPDF/PyMuPDFb，消除 AGPL 商用风险并减少体积。
- PP-OCRv6 small 模型（Apache-2.0）：`PP-OCRv6_det_small.onnx`、`PP-OCRv6_rec_small.onnx`、`ppocrv6_dict.txt`；由 `scripts/ocr_models.py` 下载并做 SHA-256 校验，不进入 skill zip。
- RapidOCRLite wheel 自带的可选 `rapidocr/models/lite`（Indra OCR，modified OpenRAIL-M，**不是 Apache-2.0**）从未被 xyocr 选择；`install_skill.ps1` 在 `uv sync` 后删除该目录。xyocr 只使用 Apache-2.0 的 PP-OCRv6 官方模型。

## 2. 主要运行时组件（安装器安装，不在 skill zip 内）

| 组件 | 版本 | 许可证 | 来源 |
|---|---:|---|---|
| Python | 3.12.16 | PSF-2.0 | https://github.com/python/cpython |
| RapidOCRLite | 5.0.0a18 | Apache-2.0 | https://github.com/RapidAI/RapidOCRLite |
| PP-OCRv6_det_small / PP-OCRv6_rec_small / ppocrv6_dict.txt | v3.10.0 模型 | Apache-2.0 | PaddlePaddle/PaddleOCR model cards; RapidAI/RapidOCR v3.10.0 files on ModelScope |
| pypdfium2 | 5.16.0 | Apache-2.0 / BSD-3-Clause（含 PDFium 与第三方 licenses） | https://github.com/pypdfium2-team/pypdfium2 |
| Pillow | 12.1.0 | MIT-CMU | https://github.com/python-pillow/Pillow |
| NumPy | 2.3.5 | BSD-3-Clause | https://github.com/numpy/numpy |
| psutil | 7.2.2 | BSD-3-Clause | https://github.com/giampaolo/psutil |
| openpyxl | 3.1.5 | MIT | https://foss.heptapod.net/openpyxl/openpyxl |

其余已锁定的传递依赖：certifi 2026.11.20 (MPL-2.0)、charset-normalizer 3.5.3 (MIT)、colorama 0.4.6 (BSD-3-Clause)、et_xmlfile 2.0.0 (MIT)、idna 3.22 (BSD-3-Clause)、PyYAML 6.0.2 (MIT)、requests 2.34.2 (Apache-2.0)、tqdm 4.70.1 (MPL-2.0 AND MIT)、urllib3 2.8.1 (MIT)。

## 3. 必须注意的许可证事项

1. RapidOCRLite 的 Python 包许可证为 Apache-2.0；wheel 中可选 Indra `model_type="lite"` 权重是修改版 OpenRAIL-M（有使用限制），**不属于 Apache-2.0**。`ocr_models.py` 只列 PP-OCRv6 Apache-2.0 模型，安装器安装后删除 `rapidocr/models/lite`。若有人自行运行 `model_type="lite"` 或使用该权重，不属于 xyocr 的支持范围。
2. PP-OCRv6 模型卡在 Hugging Face 标注 `license: apache-2.0`（PaddlePaddle/PP-OCRv6_small_det、PaddlePaddle/PP-OCRv6_small_rec）。本仓库从 RapidAI/RapidOCR v3.10.0 的 ModelScope 分发地址下载同名 ONNX，并对 det/rec/字典三个文件做 SHA-256 校验。
3. pypdfium2 是 Apache-2.0；其绑定与 PDFium 部分涉及 BSD-3-Clause，并包含 ICU、FreeType、libjpeg-turbo 等第三方许可证（随 wheel 的 dist-info licenses 提供，另汇总在 `third_party_notices/pypdfium2-5.16.0.LICENSES.txt`）。这些都是宽松/兼容许可；分发时需保留全部许可证文本与归属。
4. requests 的 NOTICE 原文保留在 `third_party_notices/requests-2.34.2.NOTICE.txt`（Apache-2.0 Section 4(d)）。1.0.3 的 onnxruntime/propcache/setuptools/yarl NOTICE 随相应依赖一并移除，不再适用。
5. certifi 为 MPL-2.0，tqdm 为 MPL-2.0 AND MIT；这些包的许可证全文随各自 dist-info 保留在 venv 中。
6. uv（MIT OR Apache-2.0）和 uv 托管的 CPython 只在安装阶段使用/提供，不计入上述 Python 发行包。AutoCAD 的 accoreconsole.exe 是用户自有商业软件，不随项目分发。
7. 字体 Barlow-Bold.ttf（SIL OFL 1.1，仅用于生成 `xyocr-avatar-512.png`，字体不随包）与修改自 AutoPolyLineLisp 的 `BatchPolyLine.lsp`（Apache-2.0）的声明见根 NOTICE。

## 4. 清单与来源

- `THIRD_PARTY_INVENTORY.csv`：2026-12-23 快照，15 个已安装 Python 发行包 + 1 行 Barlow-Bold.ttf。字段为 name、version、author、source_url、license、notice、notice_files、license_files_count、license_files、dist_info_dir、principal_runtime_component、bundled_in_skill_zip。
- 数据源：每个 dist 的 METADATA（PEP 639 License-Expression / License / classifiers）、dist-info 中 LICENSE/COPYING/NOTICE 文件；以及 PyPI/上游仓库补充的 source_url。
- 许可证全文（dist-info）随 `uv sync --locked` 安装到验证环境中；skill zip 本身只带根 NOTICE、LICENSE、本文件与 `third_party_notices/`。
- 与 1.0.3 相比的 Python 包数量：107 → 15。已在实机按锁文件复现（`uv sync --locked`）。
