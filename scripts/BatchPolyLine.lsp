;;; -*- coding: us-ascii -*-
;;; ===========================================================================
;;;  BatchPolyLine  V1.0.0                                     AutoCAD AutoLISP
;;;  Copyright 2025~2026 Li Jingkang. All rights reserved.
;;;  Based on AutoPolyLineLisp (Apache-2.0):
;;;    https://github.com/BossK73/AutoPolyLineLisp
;;;  Last modified: 2026-12-17
;;;
;;;  Purpose: read survey coordinates from a TXT file and draw one closed
;;;           LWPOLYLINE in WCS. Command: BATPL.
;;;  Input: one point per line with two decimal values:
;;;           column 1 = north coordinate N (CAD Y)
;;;           column 2 = east coordinate E (CAD X)
;;;         Separators: ASCII comma/semicolon/space/tab/CR, plus full-width
;;;         comma (U+FF0C), full-width semicolon (U+FF1B), ideographic space
;;;         (U+3000), NBSP (U+00A0), BOM (U+FEFF). Blank lines are skipped.
;;;
;;;  Changes by xyocr (Apache-2.0 section 4(b) change notice):
;;;    2026-12-17: xyocr fork V1.0.0. Adapted the script for xyocr and
;;;      appended the prompt-free xyocr-draw-file entry; drawing standard:
;;;      layer arch-site (color 1), linetype ACAD_ISO05W100, closed
;;;      polyline; source converted to ASCII-only ANSI and all Chinese
;;;      comments/messages translated to English.
;;;    2026-12-26: replaced a real-survey coordinate in the batpl-decimal example
;;;      with synthetic 123456.789 (privacy cleanup; no logic change).
;;; ===========================================================================

(princ "\n[BatchPolyLine] Loaded (version V1.0.0)\n")
(princ "Copyright 2025-2026 Li Jingkang. All rights reserved.\n")
(princ "Type BATPL to draw a closed polyline.\n\n")

(vl-load-com)

;; ---------------------------------------------------------------------------

;; ---------------------------------------------------------------------------
(setq *batpl-maxerr* 20)
(setq *batpl-maxlen* 60)



(setq *batpl-seps* (strcat "," ";" (chr 9) (chr 13) " " (chr 160)
                            (chr 65292) (chr 65307) (chr 12288) (chr 65279)))

;; ---------------------------------------------------------------------------

;; ---------------------------------------------------------------------------
(setq *batpl-sys*  nil
      *batpl-port* nil
      *batpl-undo* nil)

;; ===========================================================================

;; ===========================================================================



(defun batpl-blanks (n / s)
  (setq s "")
  (repeat (if (< n 1) 0 n) (setq s (strcat s " ")))
  s)

(setq *batpl-gap* (batpl-blanks (strlen *batpl-seps*)))


(defun batpl-normalize (s)
  (vl-string-trim " " (vl-string-translate *batpl-seps* *batpl-gap* s)))


(defun batpl-tokens (s / i n ch cur out)
  (setq n (strlen s) i 0 cur "" out nil)
  (while (< i n)
    (setq ch (substr s (1+ i) 1))
    (if (= ch " ")
      (if (/= cur "") (setq out (cons cur out) cur ""))
      (setq cur (strcat cur ch)))
    (setq i (1+ i)))
  (if (/= cur "") (setq out (cons cur out)))
  (reverse out))



(defun batpl-decimal (tok / i n ch ok dots digits)
  (setq n (strlen tok) i 0 ok T dots 0 digits 0)
  (if (< n 1)
    nil
    (progn
      (while (and ok (< i n))
        (setq ch (substr tok (1+ i) 1))
        (cond
          ((= ch ".") (setq dots (1+ dots)) (if (> dots 1) (setq ok nil)))
          ((member ch '("0" "1" "2" "3" "4" "5" "6" "7" "8" "9"))
           (setq digits (1+ digits)))
          ((and (= i 0) (or (= ch "+") (= ch "-"))) nil)
          (T (setq ok nil)))
        (setq i (1+ i)))
      (if (and ok (> digits 0)) (distof tok 1) nil))))





(defun batpl-parse-line (raw / s toks a b)
  (setq s (batpl-normalize raw))
  (setq toks (batpl-tokens s))
  (cond
    ((= (length toks) 0) (list 'SKIP))
    ((= (length toks) 1) (list 'BAD "only one numeric value"))
    ((> (length toks) 2)
     (list 'BAD (strcat "got " (itoa (length toks)) " numeric values; exactly two columns are required (north east)")))
    (T
     (setq a (batpl-decimal (car toks))
           b (batpl-decimal (cadr toks)))
     (cond
       ((null a) (list 'BAD (strcat "\"" (car toks) "\" is not a decimal number")))
       ((null b) (list 'BAD (strcat "\"" (cadr toks) "\" is not a decimal number")))
       (T (list 'OK b a))))))



(defun batpl-parse-lines (lines / n r pts ok bad errs)
  (setq n 0 pts nil ok 0 bad 0 errs nil)
  (foreach ln lines
    (setq n (1+ n))
    (setq r (batpl-parse-line ln))
    (cond
      ((= (car r) 'SKIP) nil)
      ((= (car r) 'OK)
       (setq ok (1+ ok)
             pts (cons (list (cadr r) (caddr r)) pts)))
      (T
       (setq bad (1+ bad))
       (if (<= bad *batpl-maxerr*)
         (setq errs (cons (list n ln (cadr r)) errs))))))
  (list (reverse pts) ok bad n (reverse errs)))


(defun batpl-parse-file (f / ln lines)
  (setq lines nil)
  (while (setq ln (read-line f))
    (setq lines (cons ln lines)))
  (batpl-parse-lines (reverse lines)))

;; ---------------------------------------------------------------------------

;; ---------------------------------------------------------------------------



(defun batpl-same-pt (a b)
  (and (= (car a) (car b)) (= (cadr a) (cadr b))))







(defun batpl-dedupe (pts / out n)
  (setq out nil n 0)
  (foreach p pts
    (if (or (null out) (not (batpl-same-pt p (car out))))
      (setq out (cons p out))
      (setq n (1+ n))))
  (setq out (reverse out))

  (if (and (> (length out) 1) (batpl-same-pt (car out) (last out)))
    (progn
      (setq out (reverse (cdr (reverse out))))
      (setq n (1+ n))))
  (list out n))

;; ===========================================================================

;; ===========================================================================


(defun batpl-sys-freeze (names / lst)
  (setq lst nil)
  (foreach nm names
    (setq lst (cons (cons nm (getvar nm)) lst)))
  (setq *batpl-sys* lst)
  (foreach nm names
    (setvar nm 0))
  (princ))


(defun batpl-sys-thaw ()
  (foreach itm *batpl-sys*
    (setvar (car itm) (cdr itm)))
  (setq *batpl-sys* nil)
  (princ))





(defun batpl-restore ()
  (batpl-sys-thaw)
  (if *batpl-port*
    (progn (close *batpl-port*) (setq *batpl-port* nil)))
  (if *batpl-undo*
    (progn (setq *batpl-undo* nil)
           (command "_.undo" "_end")))
  (princ))


(defun batpl-abort (msg)
  (batpl-restore)
  (if (and msg (/= msg ""))
    (princ (strcat "\n[ABORTED] " msg))
    (princ "\n[CANCELLED]"))
  (princ))

;; ===========================================================================

;; ===========================================================================


(defun batpl-print-errors (errs / itm txt)
  (foreach itm errs
    (setq txt (cadr itm))
    (if (> (strlen txt) *batpl-maxlen*)
      (setq txt (strcat (substr txt 1 *batpl-maxlen*) "...")))
    (princ (strcat "\n[ERROR] Line " (itoa (car itm)) " is invalid: \"" txt "\""
                   "  (reason: " (caddr itm) ")"))))


(defun batpl-draw (pts / newent)

  (batpl-sys-freeze '("OSMODE" "ORTHOMODE" "SNAPMODE" "CMDECHO"))
  (command "_.undo" "_begin")
  (setq *batpl-undo* T)
  (if (entmake (append (list '(0 . "LWPOLYLINE")
                             '(100 . "AcDbEntity")
                             '(100 . "AcDbPolyline")
                             (cons 90 (length pts))
                             '(70 . 1)
                             '(210 0.0 0.0 1.0)
                             '(38 . 0.0))
                       (mapcar '(lambda (q) (cons 10 q)) pts)))
    (progn
      (setq newent (entlast))







      (command "_.zoom" "_o" newent "")
      (if *batpl-undo*
        (progn (command "_.undo" "_end")
               (setq *batpl-undo* nil)))
      T)
    (progn

      (if *batpl-undo*
        (progn (command "_.undo" "_end")
               (setq *batpl-undo* nil)))
      nil)))



(defun batpl-run (file / f res pts ok bad n npts ded ndup result)
  (setq f (open file "r"))
  (if (null f)
    (progn
      (princ (strcat "\n[FAIL] Cannot open file: " file))
      nil)
    (progn
      (setq *batpl-port* f)
      (setq res (batpl-parse-file f))
      (close f)
      (setq *batpl-port* nil
            f nil)
      (setq pts (car res) ok (cadr res) bad (caddr res) n (cadddr res))
      (batpl-print-errors (nth 4 res))
      (if (> bad *batpl-maxerr*)
        (princ (strcat "\n[INFO] " (itoa (- bad *batpl-maxerr*))
                       " more invalid line(s) not shown.")))



      (setq ded (batpl-dedupe pts)
            pts (car ded)
            ndup (cadr ded))
      (if (> ndup 0)
        (princ (strcat "\n[INFO] Merged duplicate vertices: " (itoa ndup)
                       " (valid coordinates: " (itoa ok) " -> " (itoa (length pts)) ").")))
      (setq npts (length pts))
      (setq result
        (cond
          ((< npts 3)
           (princ (strcat "\n[INFO] Only " (itoa npts)
                          " valid points; at least 3 are required for a closed polyline. Not drawn."
                          "\n        valid " (itoa ok) " lines, invalid " (itoa bad)
                          " lines, total " (itoa n) " lines."))
           (if (and (= ok 0) (> bad 0))
             (princ "\n[INFO] No valid points were parsed. Check the file encoding (UTF-8) and separators (comma/space/Tab/semicolon)."))
           nil)
          ((batpl-draw pts)
           (princ (strcat "\n[OK] Drew closed polyline: vertices " (itoa npts)
                          ". valid " (itoa ok) " lines, invalid " (itoa bad)
                          " lines, total " (itoa n) " lines."))
           T)
          (T


           (princ (strcat "\n[FAIL] entmake failed to create the polyline (current layer = " (getvar "CLAYER")
                          "). Drawing not modified; please send the full command output."))
           nil)))
      (batpl-restore)
      result)))

;; ===========================================================================

;; ===========================================================================






(defun batpl-getfiled (title default ext flags / saved res)
  (setq saved (getvar "FILEDIA"))
  (setq res (getfiled title default ext flags))
  (setvar "FILEDIA" saved)
  res)

;; ===========================================================================

;; ===========================================================================
(defun c:BATPL (/ *error* file)


  (setq *error* batpl-abort)

  (princ "\n[BatchPolyLine] Coordinate file: one point per line, two decimal values")
  (princ "\n                Column 1 = north (CAD Y), column 2 = east (CAD X)")
  (princ "\n                Separators: comma / space / Tab / semicolon (full-width accepted too); blank lines skipped\n")

  (setq file (batpl-getfiled "Select coordinate file (north east)" "" "txt" 0))

  (if (null file)

    (princ "\n[CANCELLED] No file selected; command not executed.")
    (batpl-run file))

  (batpl-restore)
  (princ))

;; ===========================================================================

;;    (batpl-parse-lines '("1200,300" "400;900" "   " "abc,def" "1,2,3" "1e3,2e3"))




;;    (batpl-decimal "123456.789") => 123456.789
;;    (batpl-dedupe '((0.0 0.0) (0.0 0.0) (1200.0 0.0) (0.0 0.0)))

;;    (batpl-dedupe '((0.0 0.0) (0.0 0.0)))                    => (((0.0 0.0)) 1)


;; ===========================================================================
(princ)


;;; xyocr addition: prompt-free drawing entry and drawing-standard updates (last updated 2026-12-17).
;;; Adapted from upstream AutoPolyLineLisp; original logic retained.
;;; Adds a prompt-free entry for accoreconsole: xyocr-draw-file <pts.txt> <closed> <status.txt>
;;; The input is still North(Y) East(X), one point per line.
;;; 2026-12-17: per AGENTS.md drawing standard, layer arch-site (color 1), linetype ACAD_ISO05W100.
;;; The polyline stays closed (ISO long-dash-double-dot).
;;; ===========================================================================
(defun xyocr-ensure-layer (/ lt lyr)
  (if (not (tblsearch "LTYPE" "ACAD_ISO05W100"))
    (command "_.-LINETYPE" "_Load" "ACAD_ISO05W100" "acadiso.lin" ""))
  (if (not (tblsearch "LAYER" "arch-site"))
    (entmake '((0 . "LAYER") (100 . "AcDbSymbolTableRecord") (100 . "AcDbLayerTableRecord")
               (2 . "arch-site") (70 . 0) (62 . 1) (6 . "ACAD_ISO05W100"))))
  (if (setq lyr (tblobjname "LAYER" "arch-site"))
    (progn
      (setq lt (entget lyr))
      (setq lt (subst (cons 6 "ACAD_ISO05W100") (assoc 6 lt) lt))
      (setq lt (subst (cons 62 1) (assoc 62 lt) lt))
      (entmod lt)))
  (setvar "CLAYER" "arch-site")
  T)

(defun xyocr-status (outfile line / fp)
  (setq fp (open outfile "w"))
  (if fp (progn (write-line line fp) (close fp)))
  T)

(defun xyocr-draw-file (infile closed outfile / fp res pts ok bad n npts ded ndup ent)
  (setq fp (open infile "r"))
  (if (null fp)
    (progn (xyocr-status outfile "ERR=cannot open coordinate file") nil)
    (progn
      (setq *batpl-port* fp)
      (setq res (batpl-parse-file fp))
      (close fp)
      (setq *batpl-port* nil)
      (setq pts (car res) ok (cadr res) bad (caddr res) n (cadddr res))
      (batpl-print-errors (nth 4 res))
      (setq ded (batpl-dedupe pts) pts (car ded) ndup (cadr ded))
      (setq npts (length pts))
      (cond
        ((< npts (if (= closed 1) 3 2))
         (xyocr-status outfile (strcat "ERR=too few unique points: " (itoa npts)))
         nil)
        (T
         (xyocr-ensure-layer)
         (if (entmake (append (list '(0 . "LWPOLYLINE")
                                     '(100 . "AcDbEntity")
                                     '(8 . "arch-site")
                                     '(6 . "ACAD_ISO05W100")
                                     '(100 . "AcDbPolyline")
                                     (cons 90 npts)
                                     (cons 70 (if (= closed 1) 1 0))
                                     '(210 0.0 0.0 1.0)
                                     '(38 . 0.0))
                               (mapcar '(lambda (q) (cons 10 q)) pts)))
           (progn
             (setq ent (entlast))
             (if ent (command "_.zoom" "_o" ent ""))
             (xyocr-status outfile (strcat "OK vertices=" (itoa npts) " closed=" (itoa (if (= closed 1) 1 0)) " parsed=" (itoa ok) " bad=" (itoa bad) " dedup=" (itoa ndup)))
             T)
           (progn
             (xyocr-status outfile "ERR=entmake failed")
             nil)))))))
(princ)
