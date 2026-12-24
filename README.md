# xyocr

xyocr is a Windows WorkBuddy skill: it recognizes land-parcel coordinates from images or PDFs, lets the user review the result, exports CSV, and — after the user confirms — uses local AutoCAD to draw a closed land redline as DWG/DXF.

## Architecture

- The large model runs local OCR and Viewimage in parallel, then checks and corrects the readings; there is no coordinate parser that can block the flow.
- Scripts validate readings, issue review tokens, and manage revisions, confirmation receipts and caches.
- Drawing requires user confirmation; OCR and CSV still work without AutoCAD.

## Install

Ask WorkBuddy to read `SKILL.md`, then follow `DEPLOYMENT.md`. Python is not required beforehand; AutoCAD is needed only to draw DWG/DXF.
