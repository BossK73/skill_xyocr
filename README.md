# skill_xyocr

A skill designed for Windows version WorkBuddy, extracts land coordinates from PDFs or screenshots and draws the land red line.

All inputs are processed uniformly by local-CPU image OCR. Recognition results, issues and a candidate coordinate CSV are returned to the Skill user layer for review or correction. After the user explicitly confirms—or explicitly preauthorizes drawing of ready results without open issues—the local AutoCAD generates .dwg and .dxf. CSV, DWG and DXF are delivered to the WorkBuddy session workspace (or a user-specified directory via --deliver-dir); objects keeps only source files, hashes and indexes.

Just let WorkBuddy read SKILL.md to install.

Tested successfully on Windows 11 and AutoCAD 2024 in a Chinese-language environment.