# xyocr third-party licenses and NOTICE draft

审计日期：2026-12-16  
审计范围：运行区依赖快照（Python 3.12.16、venv 中 107 个 Python 发行包、2 个 PP-OCRv5 模型目录及其 6 个文件，xyocr 自己的脚本/资产）+ logo 用 Barlow-Bold.ttf 字体。

这是工程上的依赖与许可证清点，不是法律意见。发布/商业分发前的最终合规判断应由你或律师确认。

## 1. 可直接使用的 NOTICE（简版）

把下面文字作为发布包顶层 NOTICE（可再按需要补 URL；完整表见本文件第 2 节和第 4 节）：

```text
NOTICE

skill_xyocr (hereinafter “xyocr”)
Copyright 2026 李靖康. All rights reserved.
Licensed under the Apache License, Version 2.0; see LICENSE.

Modified first-party component:
1. AutoPolyLineLisp (Apache-2.0)
   Original source: https://github.com/BossK73/AutoPolyLineLisp
   This component has been modified in xyocr (last modified: 2026-12-15).
   A modification notice is included in BatchPolyLine.lsp: "xyocr adaptation appended 2026-12-15. Original v0.4.1 code above is preserved."
   The original work remains licensed under the Apache License, Version 2.0,
   and xyocr's modifications are likewise licensed under the Apache License,
   Version 2.0. A copy of the Apache License 2.0 is included in this distribution.
   Original copyright notices are retained in the source file (BatchPolyLine.lsp).

The xyocr installer installs third-party runtime software and models into a
local runtime environment. Those components are not bundled in the skill zip.
Their copyrights, licenses and attribution notices remain with their respective owners.

Principal runtime components (installed by the installer; not bundled in the skill zip):
1. Python 3.12.16 (PSF-2.0)
2. PaddlePaddle 3.2.0 (Apache-2.0)
3. PaddleOCR 3.8.0 (Apache-2.0)
4. PaddleX 3.8.0 (Apache-2.0)
5. PP-OCRv5_mobile_det / PP-OCRv5_mobile_rec  PaddleOCR official models (see upstream PaddleOCR model card for licensing)
6. PyMuPDF 2.2 (GNU AGPL-3.0-only or Artifex commercial)
7. Pillow 12.1.0 (MIT-CMU)
8. NumPy 2.3.5 (BSD-3-Clause)
9. psutil 7.2.2 (BSD-3-Clause)
10. openpyxl 3.1.5 (MIT)

This list identifies the principal runtime components; it is not a complete
third-party notice. Components not listed here but present in
THIRD_PARTY_INVENTORY.csv remain subject to their own licenses.

THIRD_PARTY_INVENTORY.csv is provided with this NOTICE and must accompany the
distribution. It is a snapshot, dated 2026-12-16, of all Python distributions
after installation (versions, authors, source URLs, licenses and NOTICE flags).

The following upstream NOTICE texts are retained in third_party_notices\:
1. onnxruntime 1.32.0 — third_party_notices\onnxruntime-1.32.0.ThirdPartyNotices.txt
2. propcache 0.5.4 — third_party_notices\propcache-0.5.4.NOTICE.txt
3. requests 2.34.2 — third_party_notices\requests-2.34.2.NOTICE.txt
4. yarl 1.25.1 — third_party_notices\yarl-1.25.1.NOTICE.txt
5. setuptools 84.2.1 — third_party_notices\setuptools-84.2.1.config.NOTICE.txt
6. setuptools 84.2.1 — third_party_notices\setuptools-84.2.1.validate_pyproject.NOTICE.txt

PyMuPDF is dual-licensed: GNU AGPL-3.0-only or an Artifex commercial license.
The skill zip itself does not bundle PyMuPDF; the installer installs it into the runtime environment.
xyocr imports PyMuPDF in-process (import pymupdf as fitz) to open and rasterize
input PDFs. If you distribute xyocr (including as part of an installed environment)
in a form that bundles PyMuPDF to third parties, you must comply with
GNU AGPL-3.0-only or obtain an Artifex commercial license; this applies whether
or not PyMuPDF was modified. A NOTICE entry alone is not sufficient. If you offer
a modified version over a network, also assess the source-offer obligation under
AGPL section 13.

PyMuPDF is not an external tool. xyocr's JSON, CSV, DWG, and DXF outputs are
generated from user-supplied documents; this NOTICE makes no determination
about the copyright status of those outputs and does not limit the AGPL
obligations for distributing PyMuPDF itself.

Autodesk AutoCAD and accoreconsole are NOT distributed by this project; they are
external system dependencies under the user's own Autodesk license.

Bundled logo asset:
xyocr-avatar-512.png was rendered from the text "X,Y" using Barlow-Bold.ttf
(Barlow Bold, version 1.408). Copyright 2017 The Barlow Project Authors
(https://github.com/jpt/barlow), by Jeremy Tribby / Tribby Type; licensed
under the SIL Open Font License, Version 1.1. The font file itself is not
included in the skill zip. The full license text is retained in the source
repository at logo/fonts/OFL.txt.

xyocr is provided "AS IS", without warranty of any kind, express or implied,
including but not limited to the warranties of merchantability, fitness for a
particular purpose, and non-infringement.

To the maximum extent permitted by applicable law, the author(s) and
copyright holder(s) of xyocr shall not be liable for any claim, damages, or
other liability — whether in contract, tort, or otherwise — arising from,
out of, or in connection with xyocr or the use or other dealings in xyocr.
This includes, without limitation, direct, indirect, incidental, special,
consequential, or punitive damages, loss of data, loss of profits, or
business interruption.

Users are solely responsible for:
1. determining whether their use of xyocr complies with all applicable laws,
   regulations, and third-party rights;
2. obtaining any licenses, permits, or authorizations required for their
   specific use case;
3. implementing appropriate testing, safeguards, and human oversight before
   relying on xyocr's output in any production, commercial, or high-risk
   environment.

This disclaimer does not modify the terms of any open-source license
applicable to xyocr or its third-party components. Where a conflict exists,
the applicable license terms prevail over this disclaimer.
```

说明：以上 NOTICE 只解决第三方归属披露，不授予 xyocr 自己代码的版权许可；如果你的项目也要开源或被第三方分发，请另加自己的 LICENSE（发布仓库根目录已有 LICENSE 与 NOTICE；运行区不含它们）。

## 2. Principal runtime components（安装器安装；不在 skill zip 内）

以下列表与 NOTICE 中的 Principal runtime components 对应；这些依赖由安装器安装，不在 skill zip 内。

| 组件 | 版本 | 作者/版权方（metadata） | 源代码/官方地址 | 许可证 | NOTICE 文件 |
|---|---:|---|---|---|---|
| Python | 3.12.16 | Python Software Foundation；Guido van Rossum 等 | https://github.com/python/cpython | PSF-2.0；随 Python base 的 LICENSE.txt（含历史许可） | 无单独 NOTICE（LICENSE.txt 内有历史 notices） |
| PaddleOCR | 3.8.0 | PaddlePaddle <paddleocr@baidu.com> | https://github.com/PaddlePaddle/PaddleOCR | Apache-2.0 | 否（有 LICENSE） |
| PaddlePaddle | 3.2.0 | PaddlePaddle 社区 | https://github.com/PaddlePaddle/Paddle | Apache-2.0 | 否（有 LICENSE） |
| PaddleX | 3.8.0 | PaddlePaddle Authors | https://github.com/PaddlePaddle/PaddleX | Apache-2.0 | 否（有 LICENSE） |
| PP-OCRv5_mobile_det | model files (inference.yml) | PaddlePaddle/PaddleOCR | https://github.com/PaddlePaddle/PaddleOCR | 参见上游 PaddleOCR model card（模型目录内无独立 LICENSE） | 否（模型目录无 LICENSE/NOTICE） |
| PP-OCRv5_mobile_rec | model files (inference.yml) | PaddlePaddle/PaddleOCR | 同上 | 同上 | 否（模型目录无 LICENSE/NOTICE） |
| PyMuPDF | 2.2 | Artifex Software, Inc. <support@artifex.com> | https://github.com/pymupdf/pymupdf | **GNU AGPL-3.0-only OR Artifex Commercial（双许可）** | 否；有 COPYING 和 GNU_AFFERO_GPL_3.0.txt |
| pymupdf4llm | 2.2 | Artifex（PyMuPDF 兼容空包） | https://github.com/pymupdf/pymupdf | 随 PyMuPDF（无独立许可证 metadata，也无 license 文件） | 否 |
| pymupdf_layout | 2.2 | Artifex（PyMuPDF 兼容空包） | https://github.com/pymupdf/pymupdf | 随 PyMuPDF（无独立许可证 metadata，也无 license 文件） | 否 |
| Pillow（PIL） | 12.1.0 | Jeffrey A. Clark / Python Pillow contributors | https://github.com/python-pillow/Pillow | MIT-CMU | 否（有 LICENSE） |
| NumPy | 2.3.5 | Travis E. Oliphant et al. / NumPy Developers | https://github.com/numpy/numpy | BSD-3-Clause | 否（有 LICENSE） |
| psutil | 7.2.2 | Giampaolo Rodola | https://github.com/giampaolo/psutil | BSD-3-Clause | 否（有 LICENSE） |
| openpyxl | 3.1.5 | openpyxl AUTHORS | https://foss.heptapod.net/openpyxl/openpyxl | MIT | 否（有 LICENCE.rst） |

以下不在 venv 中：**uv 0.13.9** — Astral Software Inc.，https://github.com/astral-sh/uv ，MIT OR Apache-2.0（安装阶段使用）；**AutoCAD 2024 的 accoreconsole** — 商业软件，不随项目分发；**BatchPolyLine.lsp** — 修改自上游 AutoPolyLineLisp（Apache-2.0），Original source https://github.com/BossK73/AutoPolyLineLisp，Copyright 2025-2026 李靖康；**Barlow-Bold.ttf** — Barlow Bold 1.408，Copyright 2017 The Barlow Project Authors，Jeremy Tribby / Tribby Type，SIL Open Font License 1.1，https://github.com/jpt/barlow（仅用于生成发行包顶层 xyocr-avatar-512.png，字体本身不随包；OFL 原文见 logo/fonts/OFL.txt）；见 NOTICE 与 LICENSE。

## 3. 许可证注意事项（必须看）

1. **PyMuPDF 是 AGPL-3.0-only 或 Artifex 商业许可，不是 MIT/Apache。** xyocr 在进程内 import pymupdf as fitz 读取并渲染输入 PDF，不是 external tool。若分发物捆绑了 PyMuPDF（例如随附 venv 或 site-packages），需遵守 AGPL 的源码/许可义务；若以网络服务方式提供修改版，还要评估 AGPL 第13条。只写 NOTICE 不能替代 AGPL 合规义务。
2. **LGPL**（随包至少包括 crc32c、cssutils、encutils、python-bidi）需要保留许可证、版权声明，并确保用户可替换该库；不要只把它们列在 NOTICE 里而不分发许可证文本。
3. **复合/多许可证**：opencv-contrib-python 有 wrapper 的 MIT LICENSE、OpenCV 的 Apache-2.0 以及 155KB 的 LICENSE-3RD-PARTY.txt；pypdfium2 随包有 PDFium/FreeType/ICU/OpenH264 等大量 BUILD_LICENSES；pycryptodome、regex、ujson、tqdm 等为 AND 复合许可。请保留各自 dist-info / package 里的全套文件，不能只写一个许可证名。
4. **缺独立 license 文件的 6 个包**：bce-python-sdk、latex2mathml、pymupdf4llm、pymupdf_layout、sentencepiece、tokenizers。它们 metadata/classifier 有许可证线索；发布前建议从对应上游仓库补齐 LICENSE 原文。pymupdf4llm/pymupdf_layout 是空兼容包，法律上随 PyMuPDF；其余请以上游/律师为准。
5. 版本是 2026-12-16 安装快照；requirements.lock.txt 是锁定依赖的基准。分发前请以实际打包的 wheel 为准重新生成清单。

## 4. 必须保留的上游 NOTICE 文件（Apache-2.0 Section 4(d)）

5 个发行包共包含 6 个实际 NOTICE 文件；请原样保留（不可只写“见上游”）：

- onnxruntime 1.32.0：third_party_notices\onnxruntime-1.32.0.ThirdPartyNotices.txt（341,120 bytes，含大量第三方软件归属）
- propcache 0.5.4：third_party_notices\propcache-0.5.4.NOTICE.txt
- requests 2.34.2：third_party_notices\requests-2.34.2.NOTICE.txt
- yarl 1.25.1：third_party_notices\yarl-1.25.1.NOTICE.txt
- setuptools 84.2.1：third_party_notices\setuptools-84.2.1.config.NOTICE.txt
- setuptools 84.2.1：third_party_notices\setuptools-84.2.1.validate_pyproject.NOTICE.txt

（requests 的 NOTICE 为 “Requests / Copyright 2019 Kenneth Reitz”；propcache 与 yarl 为 Andrew Svetlov and aio-libs team 的 Apache-2.0 声明；setuptools 的两份 NOTICE 引用 validate-pyproject 等第三方代码。）

## 5. 完整依赖清单

- THIRD_PARTY_INVENTORY.csv：107 个已安装 Python 发行包，逐项列 name、version、author、source_url、归一化 license、notice 是否有、license_files、dist-info 目录，以及 principal_runtime_component（是否 NOTICE 列出的主要运行时组件）与 bundled_in_skill_zip（当前均为 no）两个英文标记列。
- 审计数据源：每个 dist 的 METADATA（PEP 639 License-Expression / 旧 License / License classifier）、dist-info 中的 LICENSE/COPYING/NOTICE 文件、以及 PyPI/官方仓库补充（aistudio-sdk 缺仓库 URL，仅能给出 PyPI 页面）。
- 5 个包有 NOTICE；101 个有独立 LICENSE/COPYING 文件；6 个无独立 license 文件（见上）。
- 许可证以 MIT、BSD-3-Clause、Apache-2.0 为主，另有 MPL、LGPL、PSF、AGPL 及复合/多许可证；不要用汇总统计代替逐包文本。
- 另有系统/外部工具 Python 3.12.16（PSF-2.0，UV-managed CPython，LICENSE.txt）与 uv 0.13.9（MIT OR Apache-2.0，仅安装器使用）；它们不在这 107 个 pip 包里。
