;; Run BEAMEXPORT in AutoCAD with the source DWG open.
(defun c:BEAMEXPORT (/ file out ss i d typ p q txt rot pts closed k n item)
  (setq file (getfiled "Save beam CAD data" "beam_cad.txt" "txt" 1))
  (if file
    (progn
      (setq out (open file "w"))
      (setq ss (ssget "_X" '((410 . "Model") (0 . "TEXT,MTEXT,LINE,LWPOLYLINE"))))
      (if ss
        (progn
          (setq i 0)
          (repeat (sslength ss)
            (setq d (entget (ssname ss i)) typ (cdr (assoc 0 d)))
            (cond
              ((member typ '("TEXT" "MTEXT"))
                (setq p (cdr (assoc 10 d)) txt (cdr (assoc 1 d)) rot (cond ((cdr (assoc 50 d))) (0.0)))
                (if (and p txt)
                  (write-line (strcat "text|" (cdr (assoc 8 d)) "|" (cdr (assoc 5 d)) "|"
                    (rtos (car p) 2 6) "|" (rtos (cadr p) 2 6) "|" (rtos rot 2 10) "|"
                    (vl-string-translate "|\r\n" "   " txt)) out)))
              ((= typ "LINE")
                (setq p (cdr (assoc 10 d)) q (cdr (assoc 11 d)))
                (write-line (strcat "line|" (cdr (assoc 8 d)) "|" (cdr (assoc 5 d)) "|"
                  (rtos (car p) 2 6) "|" (rtos (cadr p) 2 6) "|"
                  (rtos (car q) 2 6) "|" (rtos (cadr q) 2 6)) out)))
              ((= typ "LWPOLYLINE")
                (setq pts nil closed (= 1 (logand 1 (cond ((cdr (assoc 70 d))) (0)))))
                (foreach item d (if (= (car item) 10) (setq pts (append pts (list (cdr item))))))
                (setq n (length pts) k 0)
                (repeat (if closed n (1- n))
                  (setq p (nth k pts) q (nth (rem (1+ k) n) pts))
                  (write-line (strcat "line|" (cdr (assoc 8 d)) "|" (cdr (assoc 5 d)) "-" (itoa k) "|"
                    (rtos (car p) 2 6) "|" (rtos (cadr p) 2 6) "|"
                    (rtos (car q) 2 6) "|" (rtos (cadr q) 2 6)) out)
                  (setq k (1+ k)))))
            (setq i (1+ i))))))
      (close out)
      (princ (strcat "\nExported " file))))
  (princ))
