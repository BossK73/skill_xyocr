# skill_xyocr

`xyocr` is a Windows WorkBuddy skill. It reads land-parcel coordinates (X, Y) from images or PDFs, lets the user review and correct the results, exports them to CSV, and — after the user confirms — asks the local AutoCAD to draw a closed land red line as DWG/DXF.

## How it is organized

| Part | Role |
|---|---|
| User | Supplies the source file and confirms or corrects the result. |
| Assistant | Follows the skill instructions, calls the scripts and explains the result. |
| Execution layer | Local OCR, coordinate parsing/review/export, drawing, and supporting scripts. |
| State layer | Local files, the object index and cached results. |

- Images use one local OCR path; PDF pages are rendered to images first.
- OCR issues are reported as review items and never stop the flow.
- Drawing requires the user's confirmation, unless a ready result was explicitly pre-authorized.
- The release contains instructions, documentation, license notices and scripts. At runtime, configuration, logs, OCR models, a Python environment and object state live alongside or outside the skill directory as configured; the large runtime parts can be placed elsewhere.

To install, ask WorkBuddy to read `SKILL.md` and follow its deployment document.
