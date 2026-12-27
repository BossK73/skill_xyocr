# xyocr

A Windows WorkBuddy skill that reads land-parcel coordinates (X, Y) from
images or PDFs and lets the user review and export to CSV. After confirmation,
it draws a closed redline in local AutoCAD and saves the result as DWG/DXF.

## Architecture

- The main agent races a ViewImage subagent against local OCR and takes the first trusted reading; corrections come from the user, with no coordinate parser on the critical path.
- Scripts handle validation, review tokens, revisions, confirmation receipts, and caches.
- Drawing requires user confirmation; OCR and CSV export work without AutoCAD.

## Install

Install from the WorkBuddy Skill Marketplace, or upload the offline release
package to the WorkBuddy Skills page. Then select the skill in a conversation
and send a prompt or attach a file to get started.

Local Python is not required; AutoCAD is needed only for drawing.
