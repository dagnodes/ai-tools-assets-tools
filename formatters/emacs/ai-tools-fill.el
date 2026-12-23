;;; ai-tools-fill.el --- fill comment prose without ending a line on a tie word  -*- lexical-binding: t -*-
;; SPDX-License-Identifier: MIT
;;
;; The formatter for the wrap rule the writing standard states: a comment is read as written, so
;; each file kind wraps at its own column, and no comment line ends on an article, a conjunction,
;; a preposition, a wh-word, or a word that negates, limits or conditions what follows. The words
;; are this file's list, and `prose-check.py' reads it to report a line a fill left that way. The
;; column is `fill-column', which `.dir-locals.el' at the repository root sets per mode.
;; `ai-tools-fill--line-ends' chooses the breaks of a paragraph, and keeps an auxiliary verb with its
;; negation where the two fit on a line with the word after them.
;;
;; Interactive use: load this file, then `M-q' on a comment block, which fills it as a batch run does
;; and leaves what one leaves. Any other text, such as a Lisp comment, Emacs fills by its own rules,
;; with a hook that keeps a line from ending on a tie word or inside a code span. Batch use over whole files:
;; `bash formatters/fill-comments.sh <file>...', which calls `ai-tools-fill-comments-file'.
;;
;; The batch filler is conservative on purpose. It fills a run of consecutive lines carrying the
;; same comment prefix, one space and text, and leaves every other shape as it finds it: a run
;; one of whose lines is indented deeper (an example command), a run drawing a table or a diagram
;; (two lines carrying a vertical rule at the same column -- the reading `formatters/align-tables.py'
;; states, and that tool puts such a table in order -- or a ` -- ' column from a line that opens
;; a sentence),
;; a line inside a string, inside a CDATA or `<pre>' region, or inside a fenced block the comment
;; carries (the commands a header shows), a line whose `#' or `//' is code in the file's language,
;; and every line `ai-tools-fill--skip-line-p' names.
;; A docstring is not a comment and is not read.
;;
;; A paragraph a code span crosses into or out of is left as well, and reported: the span opens on
;; a line the filler keeps, such as a contract line holding a column, and closes in the paragraph
;; after it, or the other way round. Read without the kept line, the paragraph's backticks pair one
;; off, so the prose between two spans is taken for a span and stays on one line. A span split
;; between two lines of one paragraph is joined by the fill.
;;
;; Three shapes are filled by rules of their own, each keeping its words in order:
;;
;; - A HANGING PARAGRAPH: a doc comment's contract head (`name <args> : text', or `-- text') and
;;   the lines under it indented by one more run of spaces. It is filled as one paragraph whose
;;   first line keeps the head's prefix and whose other lines take the continuation's.
;; - A COLUMN TABLE: rows of a first column, a gap of two spaces or more, and a second column, with
;;   any continuation of a row's second column indented to it. A table of two columns whose rows
;;   were aligned at one column and no longer are -- a first column renamed to another width -- is
;;   re-padded to the column most of its rows sit at, or wider where a first column needs it, and
;;   a row whose last column runs past the fill column is wrapped at that column's indent.
;; - A DECORATED HEADER, `# ── title ───': the trailing rule is shortened to bring the line inside
;;   the fill column, and the line is not wrapped. A rule line with no title stays as it is.

(defconst ai-tools-tie-words
  '("a" "an" "the" "and" "or" "nor" "but" "so" "yet"
    "of" "to" "in" "on" "at" "by" "for" "with" "from" "into" "onto" "upon" "over" "under"
    "above" "below" "between" "among" "through" "during" "before" "after" "about" "against"
    "along" "across" "around" "near" "off" "out" "up" "down" "via" "per" "as"
    "what" "which" "who" "whom" "whose" "that" "when" "where" "why" "how"
    "not" "no" "never" "cannot" "neither" "without" "except" "unless" "until" "if" "only" "than" "whether")
  "The words a line does not end on: they tie to the word after them.
The last line holds the words that negate, limit or condition what follows. A search prints one
line, and the text after such a word, read alone, claims what the sentence does not. A word that
leaves the next line incomplete and not wrong, such as a verb or a pronoun, is not in the list.
`formatters/fill-markdown.py' reads this list at run time, so the two formatters share it,
and `formatters/format.sh' names this file to the checker.")

(defconst ai-tools-auxiliary-verbs
  '("am" "is" "are" "was" "were" "be" "been" "has" "have" "had" "do" "does" "did"
    "can" "could" "may" "might" "must" "shall" "should" "will" "would")
  "The auxiliary verbs: a line does not end on one before a word of `ai-tools-negations'.
`formatters/fill-markdown.py' reads this list, and the two after it, as it reads the tie words.")

(defconst ai-tools-auxiliary-verbs-before-not
  '("need")
  "The verbs that are auxiliary before `not' alone: `need' is a main verb in `need no' and `need only'.")

(defconst ai-tools-negations
  '("not" "no" "never" "neither" "only")
  "The words that negate or limit the auxiliary verb before them.
A search for the subject prints the line the verb is on, and a negation on the next line is not in it.")

(defconst ai-tools-fill--contraction "\\`[a-z]+n['’]t\\'"
  "A contraction of `not', which a line does not end on, as it does not on `not'.
It is a rule on the ending, since the checker refuses a tie list that holds an apostrophe.")

(defconst ai-tools-fill--word-opens "[(\"'“‘*_]+"
  "What stands before a word without being part of it: emphasis, a quotation mark, a parenthesis.
A backtick marks a literal and is not one of them. `formatters/fill-markdown.py' states these sets
again.")

(defconst ai-tools-fill--word-closes "[\"'”’*_]+"
  "What stands after a word without being part of it and without ending its phrase.")

(defun ai-tools-fill--tie-p (word)
  "Non-nil when a line may not end on WORD: a tie word or a contraction of `not'.
A mark that closes a sentence stays on the word and keeps it out. The last word of a code span
reads as prose here, as the checker reads a comment."
  (let ((bare (downcase (string-trim word ai-tools-fill--word-opens "[\"'”’*_,;:)`]+"))))
    (or (member bare ai-tools-tie-words)
        (string-match-p ai-tools-fill--contraction bare))))

(defun ai-tools-fill--auxiliary-pair-p (word following-word)
  "Non-nil when WORD is an auxiliary verb and FOLLOWING-WORD the negation that completes it.
A comma or a closing parenthesis after the verb ends its phrase, so the break after `it is,'
stays allowed. A word with a backtick is a literal, and is neither."
  (let ((verb (downcase (string-trim word ai-tools-fill--word-opens ai-tools-fill--word-closes)))
        (negation (downcase (string-trim following-word ai-tools-fill--word-opens "[\"'”’*_.,;:!?)]+"))))
    (or (and (member verb ai-tools-auxiliary-verbs) (member negation ai-tools-negations))
        (and (member verb ai-tools-auxiliary-verbs-before-not) (equal negation "not")))))

(defconst ai-tools-fill--code-span "\\(```+\\)[^`]*?\\1\\|``[^`]*\\(?:`[^`]+\\)*``\\|`[^`]+`"
  "An inline code span: a backtick run, content without a run of that length, and a matching run.
`formatters/fill-markdown.py' reads the checker's `BACKTICK_SPAN' for the same rule, which elisp
cannot read, so this states it again -- narrower in one way, since the content of a span that opens
on three backticks or more does not hold any.")

(defconst ai-tools-fill--prose-line "^\\([ \t]*\\(?:#\\|//\\)\\) \\([^ \t].*\\)$"
  "A comment line the batch filler may fill: prefix, one space, text.")

(defconst ai-tools-fill--verbatim-open "<!\\[CDATA\\[\\|<pre\\b"
  "What opens a region a reader gets byte for byte: a CDATA section, a `<pre>' block.")

(defconst ai-tools-fill--verbatim-close "\\]\\]>\\|</pre>"
  "What closes the region `ai-tools-fill--verbatim-open' opens.")

(defconst ai-tools-fill--skip-line
  (concat "^[ \t]*\\(?:#\\|//\\)[ \t]*"
          "\\(?:!\\|shellcheck\\b\\|noqa\\b\\|pylint:\\|type:\\|pragma\\b\\|SPDX-"
          "\\|ref-index:\\|prose-check:\\|ai-tools-admin-[a-z-]*:"
          "\\|args:\\|stdout:\\|stderr:\\|returns?:\\|\\$[0-9]+[ \t]\\|Values:\\|Defaults?:"
          ;; The column rule excludes the newline from both sides: `[^ ]' matches one, so the
          ;; unanchored form read a line as holding a column whenever the NEXT line was indented
          ;; three spaces or more -- every comment block inside a function body. Two spaces after
          ;; a sentence end are sentence spacing, not a column.
          "\\|[A-Za-z_][A-Za-z0-9_]*=\\|[^ \t\n]+$\\|.*[^ \t\n.!?] \\{2,\\}[^ \t\n]"
          "\\|.*\\(?:" ai-tools-fill--verbatim-open "\\|" ai-tools-fill--verbatim-close "\\)\\)")
  "A comment line the batch filler leaves alone, and that ends the run before it: a shebang,
a linter directive, an SPDX header, a checker marker (`ref-index: ignore-file', `prose-check:
ignore'), a declaration another tool reads (`# ai-tools-admin-verbs: …', which `ai-tools-admin'
parses out of a contributed command's header), a commented default, a lone token (a path, a URL,
a name on a line of its own), a doc comment's contract line (`args:', `stdout:', `$1 path'),
a config header's field line (`Values:', `Default:'), and a line holding a column. The last two
are code rather than prose -- a signature, a parameter table, an example rule -- and a fill reads
them as a sentence and wraps the columns away; a field line states one value, which does not
wrap, and a field joined into the description above it stops being a field. A marker joined into
the paragraph above it stops marking. A column is a gap of two spaces or more that does not
follow a sentence end: `read_user <user>  -- …' over `read_here         -- …' is a table whose
first row a fill would otherwise join to the prose above. A rule or banner line is the other
line left alone, which `ai-tools-fill--skip-line-p' reads outside the code spans.")

(defconst ai-tools-fill--rule-run "[-=_*─━]\\{3,\\}"
  "A run of rule characters, the mark of a rule or banner line.")

(defun ai-tools-fill--skip-line-p ()
  "Non-nil when the line at point is one the batch filler leaves alone.
That is a line `ai-tools-fill--skip-line' matches, a fence marker, which may name a language after
a space, or a line carrying `ai-tools-fill--rule-run' outside its code spans: a span holds a literal
such as `*** ... File:', which a banner does not, and read as a banner it left the paragraph holding
it over the column."
  (or (looking-at ai-tools-fill--skip-line)
      (looking-at-p ai-tools-fill--comment-fence)
      (let ((text (buffer-substring-no-properties (line-beginning-position) (line-end-position))))
        (save-match-data
          (string-match-p ai-tools-fill--rule-run
                          (replace-regexp-in-string ai-tools-fill--code-span " " text))))))

(defconst ai-tools-fill--vertical-rule "[|│┃║]"
  "A character drawing a vertical rule in an ASCII diagram or a comment table.")

(defconst ai-tools-fill--dash-column " -- "
  "The separator between a name and its description in a two-column list.
Prose uses it as a dash too, and a wrapped paragraph can put two of those at one column, so
`ai-tools-fill-comments' reads it as a column only where the list's first line opens a sentence.")

(defconst ai-tools-fill--sentence-end "[.:!?][])\"'`]*[ \t]*\\'"
  "The end of a line that ends a sentence, closing quotes and brackets included.")

(defun ai-tools-fill--vertical-columns (line &optional regexp)
  "The columns LINE carries REGEXP at, `ai-tools-fill--vertical-rule' by default.
`string-match' sets the match data, so the caller's own match is saved around it."
  (save-match-data
    (let ((columns nil) (start 0))
      (while (string-match (or regexp ai-tools-fill--vertical-rule) line start)
        (push (match-beginning 0) columns)
        (setq start (match-end 0)))
      columns)))

(defun ai-tools-fill--join-run (beg end)
  "Join the lines between BEG and END into one, dropping the `fill-prefix' from each.
Every pass then reads the same input, so where the breaks fall does not depend on where they fell
last time. A run of spaces inside a line stays, since it is an aligned fragment's column spacing."
  (save-excursion
    (goto-char beg)
    (while (re-search-forward (concat "\n" (regexp-quote fill-prefix)) end t)
      (replace-match " "))))

(defvar ai-tools-fill--verbatim-present nil
  "Non-nil while the buffer being filled holds a verbatim opener.
`ai-tools-fill-comments' binds it, so the scan behind `ai-tools-fill--in-verbatim-p' runs only
over a buffer that has one.")

(defun ai-tools-fill--in-verbatim-p ()
  "Non-nil when the line at point sits inside a CDATA section or a `<pre>' block.
Both hold text a reader gets byte for byte -- an XML payload, preformatted output -- so a line
break inside one is content, whatever comment marker the line carries."
  (and ai-tools-fill--verbatim-present
       (save-match-data
         (save-excursion
           (let ((limit (line-beginning-position))
                 (depth 0)
                 (either (concat ai-tools-fill--verbatim-open "\\|"
                                 ai-tools-fill--verbatim-close)))
             (goto-char (point-min))
             (while (re-search-forward either limit t)
               (setq depth (if (string-match-p ai-tools-fill--verbatim-close (match-string 0))
                               (max 0 (1- depth))
                             (1+ depth))))
             (> depth 0))))))

(defconst ai-tools-fill--comment-fence "^[ \t]*\\(?:#\\|//\\)[ \t]*\\(?:```\\|~~~\\)"
  "A fence marker on a comment line: what a header shows a command between.")

(defvar ai-tools-fill--fence-present nil
  "Non-nil while the buffer being filled holds a fence marker on a comment line.
`ai-tools-fill-comments' binds it, so the scan behind `ai-tools-fill--in-comment-fence-p' runs
only over a buffer that has one.")

(defun ai-tools-fill--in-comment-fence-p ()
  "Non-nil when the line at point sits inside a fenced block a comment carries.
A header shows a command, or several, between two fence markers, and each line of it is one a
reader copies whole: a fill that read them as a paragraph would join two commands into one, or
wrap one that runs past the column. The checker skips the same lines. A marker on a line of its
own is a lone token, which ends a run, so this decides only where a run may start."
  (and ai-tools-fill--fence-present
       (save-match-data
         (save-excursion
           (let ((limit (line-beginning-position))
                 (count 0))
             (goto-char (point-min))
             (while (re-search-forward ai-tools-fill--comment-fence limit t)
               (setq count (1+ count)))
             (= 1 (% count 2)))))))

(defun ai-tools-fill--in-string-p ()
  "Non-nil when the line at point sits inside a string, which the mode's syntax decides.
A heredoc body is the case that matters: the text is data this file writes or feeds elsewhere --
a seeded config header, a fixture, an embedded script -- so a comment marker in it belongs to
that text rather than to this file, and filling it rewrites what the file emits.
`syntax-ppss' searches, so the caller's `looking-at' match is saved around it."
  (save-match-data (nth 3 (syntax-ppss (line-beginning-position)))))

(defun ai-tools-fill--opens-comment-p (marker)
  "Non-nil when MARKER, `#' or `//', opens a comment by the syntax table of the buffer's mode.
`comment-start' does not answer this: it names one marker, which is `/* ' in C."
  (let ((table (syntax-table)))
    (with-temp-buffer
      (set-syntax-table table)
      (insert marker " ")
      (nth 4 (parse-partial-sexp (point-min) (point-max))))))

(defun ai-tools-fill--in-code-p ()
  "Non-nil when the `#' or `//' the line at point starts with is code: the language comments with the other.
A line of Python may start with the operator `//', and one of C with a `#' of the preprocessor. Where the
mode knows neither marker, as for a script in a page of HTML or a file of a kind Emacs does not know,
each one is taken for a comment."
  (save-match-data
    (and (looking-at "[ \t]*\\(#\\|//\\)")
         (let ((marker (match-string-no-properties 1)))
           (and (not (ai-tools-fill--opens-comment-p marker))
                (ai-tools-fill--opens-comment-p (if (equal marker "#") "//" "#")))))))

(defun ai-tools-fill--range-markers (ranges)
  "RANGES, a list of (FIRST . LAST) line-number pairs, as (START . END) marker pairs.
Filling a paragraph shortens the buffer, so a line number read after the first fill names a line
the caller did not ask for. The numbers are resolved once, before any fill, and the markers then
move with the text they cover."
  (mapcar (lambda (range)
            (cons (save-excursion (goto-char (point-min))
                                  (forward-line (1- (car range)))
                                  (point-marker))
                  (save-excursion (goto-char (point-min))
                                  (forward-line (cdr range))
                                  (point-marker))))
          ranges))

(defun ai-tools-fill--run-in-ranges (beg end ranges)
  "Non-nil when the region from BEG to END meets a range in RANGES.
RANGES is the marker list `ai-tools-fill--range-markers' builds; nil means every run."
  (or (null ranges)
      (seq-some (lambda (range) (and (< (marker-position (car range)) end)
                                     (> (marker-position (cdr range)) beg)))
                ranges)))

(defun ai-tools-fill--block-around (beg end prefix)
  "The comment block a run of lines under PREFIX from BEG to END stands in, as (START . END).
It ends at a blank comment line, a fence marker, or a line under another prefix. A line the filler
keeps is read in it with the run beside it, so where the lines break does not change what is read."
  (save-match-data
    (save-excursion
      (let* ((neighbour-re (concat "^" (regexp-quote prefix) "[ \t]*[^ \t\n]"))
             (in-block-p (lambda () (and (looking-at neighbour-re)
                                         (not (looking-at ai-tools-fill--comment-fence)))))
             (block-start beg)
             (block-end end))
        (goto-char beg)
        (while (and (zerop (forward-line -1)) (funcall in-block-p))
          (setq block-start (point)))
        (goto-char end)
        (while (and (not (eobp)) (funcall in-block-p))
          (forward-line 1)
          (setq block-end (point)))
        (cons block-start block-end)))))

(defun ai-tools-fill--span-crossing-run (beg end prefix)
  "The lines (OPENS . CLOSES) of a code span that crosses BEG or END, or nil.
BEG and END bound a run of comment lines under PREFIX."
  (save-match-data
    (save-excursion
      (let ((block (ai-tools-fill--block-around beg end prefix))
            (crossing nil))
        (goto-char (car block))
        (while (and (not crossing) (re-search-forward ai-tools-fill--code-span (cdr block) t))
          (let ((opens (match-beginning 0))
                (closes (match-end 0)))
            (when (or (< opens beg closes) (< opens end closes))
              (setq crossing (cons (line-number-at-pos opens) (line-number-at-pos closes))))))
        crossing))))

(defconst ai-tools-fill--contract-head
  "\\`[A-Za-z_][^ \t]*\\(?: [^ \t]+\\)*? \\(?::\\|--\\) [^ \t]"
  "The text of a doc comment's contract head, `name <args> : text' or `name <args> -- text'.
A hanging paragraph opens on one. A line introducing an indented example (`Usage:', `Run it
as:') does not, so the commands under it are not joined to it.")

(defvar ai-tools-fill--cell-column nil
  "The column a column table's second column starts at, while one of its cells is filled.
A line does not end left of it, so the first column stays as it is.")

(defconst ai-tools-fill--comment-line "^\\([ \t]*\\(?:#\\|//\\)\\)\\( *\\)\\([^ \t\n].*\\)$"
  "A comment line read as a column table reads it: the marker, the spaces after it, the text.")

(defun ai-tools-fill--units (beg end)
  "The units between BEG and END, on one line, as a list of (START END FIRST-END LAST-START).
A unit is a word, or the words a code span joins: a span holds a literal a reader searches for whole
-- a command line, an owner and mode, a flag with its operand -- and `grep' finds one only while it
is on one line. FIRST-END is where the unit's first word ends, and LAST-START where its last begins."
  (save-excursion
    (let ((spans nil) (units nil))
      (goto-char beg)
      (while (re-search-forward ai-tools-fill--code-span end t)
        (push (cons (match-beginning 0) (match-end 0)) spans))
      (setq spans (nreverse spans))
      (goto-char beg)
      (while (progn (skip-chars-forward " \t" end) (< (point) end))
        (let ((start (point)))
          (skip-chars-forward "^ \t" end)
          (while (and spans (<= (cdar spans) start))
            (setq spans (cdr spans)))
          (if (and units spans (< (caar spans) start))
              (setcar units (list (nth 0 (car units)) (point) (nth 2 (car units)) start))
            (push (list start (point) (point) start) units))))
      (nreverse units))))

(defun ai-tools-fill--line-ends (beg end)
  "Where the lines of the paragraph between BEG and END, on one line, end, the last line left out.
The positions come last to first. Of every way to break the paragraph, this is the one with
the fewest columns past `fill-column', then the fewest auxiliary verbs parted from their negation,
then the longest first line, and so on down. No line ends on a tie word, inside a code span,
at a gap of two spaces or left of a cell's column. `wrap' of `formatters/fill-markdown.py' chooses
by the same order.
BEG is where the text of the first line starts, and the other lines start with the `fill-prefix'.
A column is a character, as the checker counts it."
  ;; HELD is non-nil after a unit a line may not end on, and PARTS is 1 after a verb its negation follows.
  ;; EXCESS, PARTED and STOPS hold, for the text from each unit on, the best way to break it: its columns
  ;; past `fill-column', the verbs it parts, and the unit its second line starts with.
  (let* ((units (vconcat (ai-tools-fill--units beg end)))
         (count (length units))
         (line-start (save-excursion (goto-char beg) (line-beginning-position)))
         (first-indent (- beg line-start))
         (indent (length fill-prefix))
         (held (make-vector count nil))
         (parts (make-vector count 0))
         (excess (make-vector (1+ count) 0))
         (parted (make-vector (1+ count) 0))
         (stops (make-vector (1+ count) count))
         (start (1- count)))
    (dotimes (index (1- count))
      (let* ((unit (aref units index))
             (next (aref units (1+ index)))
             (word (buffer-substring-no-properties (nth 3 unit) (nth 1 unit)))
             (next-word (buffer-substring-no-properties (car next) (nth 2 next)))
             (next-column (- (car next) line-start))
             (cell-column (or ai-tools-fill--cell-column 0)))
        (aset held index (or (ai-tools-fill--tie-p word)
                             (< next-column cell-column)
                             (and (> next-column cell-column) (> (- (car next) (nth 1 unit)) 1))))
        (when (ai-tools-fill--auxiliary-pair-p word next-word)
          (aset parts index 1))))
    (while (>= start 0)
      (let ((stop (1+ start))
            (from (- (car (aref units start)) (if (= start 0) first-indent indent)))
            (best-excess most-positive-fixnum)
            (best-parted 0)
            (best-stop count)
            (over 0))
        (while (and (<= stop count)
                    (<= (setq over (max 0 (- (nth 1 (aref units (1- stop))) from fill-column))) best-excess))
          (unless (aref held (1- stop))
            (let ((total (+ over (aref excess stop)))
                  (splits (+ (aref parts (1- stop)) (aref parted stop))))
              (when (or (< total best-excess) (and (= total best-excess) (<= splits best-parted)))
                (setq best-excess total best-parted splits best-stop stop))))
          (setq stop (1+ stop)))
        (aset excess start best-excess)
        (aset parted start best-parted)
        (aset stops start best-stop))
      (setq start (1- start)))
    (let ((index 0) (ends nil))
      (while (< (setq index (aref stops index)) count)
        (push (nth 1 (aref units (1- index))) ends))
      ends)))

(defun ai-tools-fill--text-start ()
  "Where the text of the line at point starts, after a comment marker and the spaces around it."
  (save-excursion
    (beginning-of-line)
    (if (looking-at ai-tools-fill--comment-line)
        (match-beginning 3)
      (skip-chars-forward " \t")
      (point))))

(defconst ai-tools-fill--contraction-mark "[[:alpha:]]'\\(?:s\\|t\\|re\\|ve\\|ll\\|d\\|m\\|ing\\|ed\\)\\b"
  "The apostrophe of a word such as `it's', `don't' or `exec'ing', which is no quotation mark.")

(defun ai-tools-fill--quotes-p (beg end)
  "Non-nil when the text between BEG and END holds a quotation mark, single or double."
  (string-match-p "[\"']" (replace-regexp-in-string ai-tools-fill--contraction-mark ""
                                                    (buffer-substring-no-properties beg end))))

(defun ai-tools-fill--single-sentence-spaces (beg)
  "Leave one space after each sentence between BEG and the end of its line.
A fill puts one space where it joins two lines, so a second one would give the next fill another
text to break. The gap after a contract's `<args>...' and the one before its `--' separate columns
and stay, as do the spaces in a code span. A comment block that holds a quotation mark keeps every
gap: the text may be a command, whose argument the mark delimits by the rules of a shell."
  (let* ((next nil)
         (start (line-beginning-position))
         (prefix (nth 0 (save-excursion (goto-char start) (ai-tools-fill--table-line))))
         (block (ai-tools-fill--block-around start (line-beginning-position 2) prefix)))
    (unless (ai-tools-fill--quotes-p (car block) (cdr block))
      (dolist (unit (nreverse (ai-tools-fill--units beg (line-end-position))))
        (let ((word (buffer-substring-no-properties (nth 3 unit) (nth 1 unit))))
          (when (and next
                     (string-match-p "[.!?]\\'" word)
                     (not (string-match-p "\\.\\.\\'" word))
                     (string-match-p "[[:alnum:]]" (buffer-substring-no-properties (car next) (nth 1 next))))
            (delete-region (1+ (nth 1 unit)) (car next))))
        (setq next unit)))))

(defun ai-tools-fill--break-line ()
  "Break the paragraph on the line at point into lines, each after the first with the `fill-prefix'.
The spaces of a table's row stay, since a row may be a command and its argument: a gap of two in
one is not broken, so a second fill reads the same text."
  (let ((beg (ai-tools-fill--text-start)))
    (unless ai-tools-fill--cell-column
      (ai-tools-fill--single-sentence-spaces beg))
    (dolist (end (ai-tools-fill--line-ends beg (line-end-position)))
      (goto-char end)
      (delete-horizontal-space)
      (insert "\n" fill-prefix))))

(defun ai-tools-no-break-here ()
  "Non-nil when a line does not end at point: after a tie word, or inside a code span.
This is for the text Emacs fills by its own rules, such as a Lisp comment or a paragraph of a mail."
  (save-match-data
    (save-excursion
      (skip-chars-backward " \t")
      (let ((break (point))
            (inside nil))
        (goto-char (line-beginning-position))
        (while (and (not inside) (re-search-forward ai-tools-fill--code-span (line-end-position) t))
          (setq inside (< (match-beginning 0) break (match-end 0))))
        (goto-char break)
        (skip-chars-backward "^ \t\n")
        (or inside (ai-tools-fill--tie-p (buffer-substring-no-properties (point) break)))))))

(add-hook 'fill-nobreak-predicate #'ai-tools-no-break-here)

(defconst ai-tools-fill--not-a-row
  (concat "[|│┃║]\\|[-=_*─━]\\{3,\\}"
          "\\|\\`\\(?:!\\|shellcheck\\b\\|noqa\\b\\|pylint:\\|type:\\|pragma\\b\\|SPDX-"
          "\\|ref-index:\\|prose-check:\\|ai-tools-admin-[a-z-]*:\\|[A-Za-z_][A-Za-z0-9_]*="
          "\\|args:\\|stdout:\\|stderr:\\|returns?:\\|\\$[0-9]+[ \t]\\|Values:\\|Defaults?:\\)")
  "Comment text that is not a column table's row although it may hold a gap: a pipe table or a
diagram, which `formatters/align-tables.py' aligns, a rule or banner line, a directive or a
commented default, whose spacing another tool reads, and a doc comment's contract line or a
config header's field line, which `ai-tools-fill--skip-line' leaves as written.")

(defconst ai-tools-fill--column-gap "[^ \t.!?]\\( \\{2,\\}\\)[^ \t]"
  "The gap that ends a column table's first column; group 1 is the gap.")

(defun ai-tools-fill--table-line ()
  "The comment line at point as a column table reads it, or nil where it is not a comment line.
A list (MARKER INDENT TEXT KEY-END TEXT-START LAST-START): INDENT counts the spaces after
MARKER; on a row, KEY-END and TEXT-START index TEXT at the first column's end and the second
column's start, and LAST-START at the start of the last column, which differs from TEXT-START
on a row of three columns or more. All three are nil on any other line."
  (when (looking-at ai-tools-fill--comment-line)
    (let ((marker (match-string-no-properties 1))
          (indent (length (match-string-no-properties 2)))
          (text (match-string-no-properties 3)))
      (save-match-data
        (if (and (not (string-match-p ai-tools-fill--not-a-row text))
                 (string-match ai-tools-fill--column-gap text))
            (let ((key-end (match-beginning 1))
                  (start (match-end 1))
                  (last (match-end 1)))
              (while (string-match ai-tools-fill--column-gap text last)
                (setq last (match-end 1)))
              (list marker indent text key-end start last))
          (list marker indent text nil nil nil))))))

(defun ai-tools-fill--line-column (line)
  "The column LINE, an entry of `ai-tools-fill--table-line', puts its second column at."
  (+ (length (nth 0 line)) (nth 1 line) (or (nth 4 line) 0)))

(defun ai-tools-fill--majority (columns)
  "The most frequent of COLUMNS, the smallest on a tie, and how often it occurs, as a cons."
  (let ((best nil) (best-count 0))
    (dolist (column (sort (copy-sequence columns) #'<))
      (let ((count (seq-count (lambda (other) (= other column)) columns)))
        (when (> count best-count) (setq best column best-count count))))
    (cons best best-count)))

(defun ai-tools-fill--replace-line (text)
  "Replace the text of the line at point with TEXT, leaving point at its start."
  (let ((start (line-beginning-position)))
    (delete-region start (line-end-position))
    (goto-char start)
    (insert text)
    (goto-char start)))

(defun ai-tools-fill--table-at-point ()
  "The column table starting at the row at point, as a list of (MARKER-POSITION . LINE), or nil.
A table is a row and the rows and continuation lines after it under the same marker and indent:
a continuation sits deeper than the rows and no further left than the leftmost second column so
far, and is not a fence marker. It takes two rows, or a row with a continuation, since one row
alone is as likely an example command. Point ends on the line after the last line read."
  (let* ((first (ai-tools-fill--table-line))
         (marker (nth 0 first))
         (indent (nth 1 first))
         (leftmost (ai-tools-fill--line-column first))
         (lines nil)
         (rows 0))
    (catch 'done
      (while (not (eobp))
        (let ((line (ai-tools-fill--table-line)))
          (cond ((or (null line) (not (equal (nth 0 line) marker)))
                 (throw 'done nil))
                ((and (= (nth 1 line) indent) (nth 3 line))
                 (setq rows (1+ rows)
                       leftmost (min leftmost (ai-tools-fill--line-column line)))
                 (push (cons (point-marker) line) lines))
                ((and (> (nth 1 line) indent)
                      (>= (+ (length marker) (nth 1 line)) leftmost)
                      (not (looking-at ai-tools-fill--comment-fence)))
                 (push (cons (point-marker) (list marker (nth 1 line) (nth 2 line) nil nil nil)) lines))
                (t (throw 'done nil))))
        (forward-line 1)))
    (and (or (>= rows 2) (> (length lines) rows)) (nreverse lines))))

(defun ai-tools-fill--full-line (line)
  "LINE, an entry of `ai-tools-fill--table-line', as the text of the buffer line it was read from."
  (concat (nth 0 line) (make-string (nth 1 line) ?\s) (nth 2 line)))

(defun ai-tools-fill--starts-word-at (line column)
  "Non-nil when a word of LINE, an entry of `ai-tools-fill--table-line', starts at COLUMN."
  (let ((full (ai-tools-fill--full-line line)))
    (and (< column (length full))
         (eq (aref full (1- column)) ?\s)
         (not (eq (aref full column) ?\s)))))

(defun ai-tools-fill--last-column (line)
  "The column LINE, a row read by `ai-tools-fill--table-line', puts its last column at."
  (+ (length (nth 0 line)) (nth 1 line) (nth 5 line)))

(defun ai-tools-fill--realign-table (lines)
  "Re-pad LINES, a table from `ai-tools-fill--table-at-point', when a row has left its column.
Only a table of two columns is re-padded: where a row holds a second wide gap, which gap ends the
first column is a guess -- `name = value  -- text' pads the name with one space or several -- and
a wrong guess moves a column the author placed. The table's column is the one most rows start
their second column at, and it is read only where two rows agree on it, since rows that agree on
no column were not aligned to begin with. A row a word of which starts at that column is aligned.
A row that is not aligned is one whose first column was renamed to another width: every row is
re-padded to the table's column, widened where such a row's first column needs it plus a gap of
two, and a continuation line at or right of the column moves by the same amount. Returns
\(ROW-MARKER . COLUMN) for each row, COLUMN being where its last column starts."
  (let* ((rows (seq-filter (lambda (entry) (nth 3 (cdr entry))) lines))
         (majority (ai-tools-fill--majority
                    (mapcar (lambda (entry) (ai-tools-fill--line-column (cdr entry))) rows)))
         (two-columns (seq-every-p (lambda (entry) (= (nth 4 (cdr entry)) (nth 5 (cdr entry)))) rows))
         (column (and two-columns (>= (cdr majority) 2) (car majority)))
         (broken (and column (seq-remove (lambda (entry)
                                           (ai-tools-fill--starts-word-at (cdr entry) column))
                                         rows)))
         (target column))
    (when broken
      (dolist (entry broken)
        (let ((line (cdr entry)))
          (setq target (max target (+ 2 (length (nth 0 line)) (nth 1 line) (nth 3 line))))))
      (dolist (entry lines)
        (let* ((line (cdr entry))
               (full (ai-tools-fill--full-line line))
               (marker (nth 0 line)))
          (goto-char (car entry))
          (cond ((memq entry broken)
                 (let ((lead (substring full 0 (+ (length marker) (nth 1 line) (nth 3 line)))))
                   (ai-tools-fill--replace-line
                    (concat lead (make-string (- target (length lead)) ?\s)
                            (substring full (+ (length marker) (nth 1 line) (nth 4 line)))))))
                ((nth 3 line)
                 (let ((lead (string-trim-right (substring full 0 column))))
                   (ai-tools-fill--replace-line
                    (concat lead (make-string (- target (length lead)) ?\s) (substring full column)))))
                ((>= (ai-tools-fill--line-column line) column)
                 (ai-tools-fill--replace-line
                  (concat marker (make-string (+ (nth 1 line) (- target column)) ?\s) (nth 2 line))))))))
    (mapcar (lambda (entry)
              (let ((line (cdr entry)))
                (cons (car entry)
                      (cond (broken target)
                            ((and column (ai-tools-fill--starts-word-at line column)) column)
                            (t (ai-tools-fill--last-column line))))))
            rows)))

(defun ai-tools-fill--wrap-cells (lines cells end)
  "Fill each cell of a column table whose lines run past `fill-column'.
LINES is the table from `ai-tools-fill--table-at-point', CELLS the (ROW-MARKER . COLUMN) pairs
`ai-tools-fill--realign-table' returns, and END a marker after the table's last line. A cell is
its row and the continuation lines up to the next row; it is joined into one line and filled
with the indent of its first continuation line, or of its last column where it has none, as the
prefix of every line after the first."
  (let ((filled 0)
        (remaining cells))
    (while remaining
      (let* ((row (car (car remaining)))
             (column (cdr (car remaining)))
             (next (if (cdr remaining) (car (car (cdr remaining))) end))
             (marker (nth 0 (cdr (assq row lines))))
             (over nil))
        (save-excursion
          (goto-char row)
          (while (< (point) next)
            (end-of-line)
            (when (> (- (point) (line-beginning-position)) fill-column) (setq over t))
            (forward-line 1)))
        (when over
          ;; The cell stops before the newline that ends its last line, or at the buffer's end. A cell
          ;; that already has a continuation line keeps its indent, which may hang under a later word
          ;; than the second column's first.
          (let* ((stop (copy-marker (if (eq (char-before next) ?\n) (1- next) next)))
                 (indent (save-excursion
                           (goto-char row)
                           (forward-line 1)
                           (if (and (< (point) next)
                                    (looking-at (concat (regexp-quote marker) "\\( *\\)[^ \t\n]")))
                               (+ (length marker) (length (match-string 1)))
                             column)))
                 (fill-prefix (concat marker (make-string (- indent (length marker)) ?\s)))
                 (ai-tools-fill--cell-column column))
            (save-excursion
              (goto-char row)
              (while (re-search-forward (concat "\n" (regexp-quote marker) " *") stop t)
                (replace-match " ")))
            (goto-char row)
            (ai-tools-fill--break-line)
            (setq filled (1+ filled))))
        (setq remaining (cdr remaining))))
    filled))

(defun ai-tools-fill--tables (ranges)
  "Realign and wrap every column table in the buffer that meets RANGES; returns the count."
  (let ((count 0))
    (goto-char (point-min))
    (while (not (eobp))
      (let ((first (ai-tools-fill--table-line)))
        (if (and first (nth 3 first)
                 (not (ai-tools-fill--in-code-p))
                 (not (ai-tools-fill--in-string-p))
                 (not (ai-tools-fill--in-verbatim-p))
                 (not (ai-tools-fill--in-comment-fence-p)))
            (let* ((beg (point))
                   (lines (ai-tools-fill--table-at-point))
                   (end (point-marker)))
              (if (not (and lines (ai-tools-fill--run-in-ranges beg end ranges)))
                  (unless lines (goto-char beg) (forward-line 1))
                (let ((cells (ai-tools-fill--realign-table lines)))
                  (ai-tools-fill--wrap-cells lines cells end)
                  (setq count (1+ count)))
                (goto-char end)))
          (forward-line 1))))
    count))

(defconst ai-tools-fill--decorated-header
  "^[ \t]*\\(?:#\\|//\\)[ \t]+\\([-=_*─━]\\)\\1+ [^ \t\n].*[^ \t\n] \\1\\{3,\\}[ \t]*$"
  "A decorated header: a rule, a title, and a rule of the same character to the line end.")

(defun ai-tools-fill--trim-headers (ranges)
  "Shorten the trailing rule of every decorated header past `fill-column' that meets RANGES.
The rule keeps three characters at least, so a title too long for the column leaves the line
over it, which the closing width report names. The line is never wrapped."
  (let ((count 0))
    (goto-char (point-min))
    (while (not (eobp))
      (when (and (looking-at ai-tools-fill--decorated-header)
                 (not (ai-tools-fill--in-string-p))
                 (not (ai-tools-fill--in-comment-fence-p))
                 (ai-tools-fill--run-in-ranges (point) (line-end-position) ranges))
        (let ((rule (match-string 1)))
          (end-of-line)
          (skip-chars-backward " \t")
          (let* ((rule-end (point))
                 (rule-start (progn (skip-chars-backward rule) (point)))
                 (excess (- rule-end (line-beginning-position) fill-column))
                 (removable (- rule-end rule-start 3)))
            (when (and (> excess 0) (> removable 0))
              (delete-region (- rule-end (min excess removable)) rule-end)
              (setq count (1+ count))))))
      (forward-line 1))
    count))

(defun ai-tools-fill-comments (&optional ranges report-split-span)
  "Fill every comment paragraph, column table and decorated header in the buffer at `fill-column'.
With RANGES, a list of (FIRST . LAST) line-number pairs, fill only a paragraph meeting one,
which is how `formatters/format.sh' fills what a diff touched. REPORT-SPLIT-SPAN is called
with the line a code span opens on and the line it closes on, for each paragraph left as written
because the span crosses its first or last line. Returns the number of paragraphs, tables
and headers filled. See the file header for what is left alone and for the shapes filled
by rules of their own."
  (let ((filled 0)
        (ranges (and ranges (ai-tools-fill--range-markers ranges)))
        (ai-tools-fill--verbatim-present
         (save-excursion (goto-char (point-min))
                         (re-search-forward ai-tools-fill--verbatim-open nil t)))
        (ai-tools-fill--fence-present
         (save-excursion (goto-char (point-min))
                         (re-search-forward ai-tools-fill--comment-fence nil t))))
    (save-excursion
      (setq filled (+ (ai-tools-fill--tables ranges) (ai-tools-fill--trim-headers ranges)))
      (goto-char (point-min))
      (while (not (eobp))
        (if (and (looking-at ai-tools-fill--prose-line)
                 (not (ai-tools-fill--skip-line-p))
                 (not (ai-tools-fill--in-code-p))
                 (not (ai-tools-fill--in-string-p))
                 (not (ai-tools-fill--in-verbatim-p))
                 (not (ai-tools-fill--in-comment-fence-p)))
            (let* ((prefix (match-string 1))
                   (head-text (match-string 2))
                   (beg (point))
                   (lines 0)
                   (plain t)
                   (hang nil)
                   (drawn nil)
                   (verticals nil)
                   (dashes nil)
                   (opens nil)
                   (run-re (concat "^" (regexp-quote prefix) " "))
                   (line-re (concat "^" (regexp-quote prefix) " [^ \t]"))
                   (deeper-re (concat "^" (regexp-quote prefix) "\\( \\{2,\\}\\)[^ \t]")))
              (while (and (not (eobp))
                          (looking-at run-re)
                          (not (ai-tools-fill--skip-line-p)))
                (setq lines (1+ lines))
                (cond ((looking-at line-re)
                       (when (> lines 1) (setq hang 'no)))
                      ((and (> lines 1) (looking-at deeper-re)
                            (member hang (list nil (match-string 1))))
                       (setq plain nil hang (if (eq hang 'no) 'no (match-string 1))))
                      (t (setq plain nil hang 'no)))
                ;; A ` -- ' column counts from a line that opens a sentence, and on from there while each
                ;; line keeps it, so a list is drawn and a dash a wrap put above another is not.
                (let* ((text (buffer-substring-no-properties (point) (line-end-position)))
                       (columns (ai-tools-fill--vertical-columns text))
                       (dash-all (ai-tools-fill--vertical-columns text ai-tools-fill--dash-column))
                       (dash (if (or (= lines 1) opens) dash-all (seq-intersection dash-all dashes))))
                  (when (or (seq-intersection columns verticals) (seq-intersection dash dashes))
                    (setq drawn t))
                  (setq verticals columns
                        dashes dash
                        opens (string-match-p ai-tools-fill--sentence-end text)))
                (forward-line 1))
              ;; A hanging paragraph is a contract head and continuation lines that all share one
              ;; deeper indent; any other run holding a deeper line is left as written.
              (let ((continuation
                     (cond (plain " ")
                           ((and (stringp hang)
                                 (save-match-data
                                   (string-match-p ai-tools-fill--contract-head head-text)))
                            hang))))
                (when (and continuation (not drawn)
                           (ai-tools-fill--run-in-ranges beg (point) ranges))
                  (let ((crossing (ai-tools-fill--span-crossing-run beg (point) prefix))
                        (end (point-marker))
                        (fill-prefix (concat prefix continuation)))
                    (if crossing
                        (when report-split-span
                          (funcall report-split-span (car crossing) (cdr crossing)))
                      (ai-tools-fill--join-run beg end)
                      (goto-char beg)
                      (ai-tools-fill--break-line)
                      (goto-char end)
                      (setq filled (1+ filled)))))))
          (forward-line 1))))
    filled))

(defun ai-tools-fill-comments-file (file &optional width ranges)
  "Fill the comment paragraphs, column tables and decorated headers of FILE in place and save it.
The mode and `fill-column' come from the file's extension and the repository's .dir-locals.el;
WIDTH overrides the column, and RANGES confines the fill as in `ai-tools-fill-comments'.
Reports each paragraph left because of a split code span, by the line the span opens on.
Writes no backup and no lock file. FILE is read and written as UTF-8 with Unix line ends, so
every byte a fill does not touch comes back as it was. A file-local variable is applied only
where Emacs marks it safe and an `eval:' form never is: the text a formatter reads is not a place
it takes instructions from. A symlink, or anything but a regular file, is an error rather than a
fill, since the write would land where the link points."
  (unless (and (file-regular-p file) (not (file-symlink-p file)))
    (error "%s: not a regular file, or a symlink" file))
  (let ((create-lockfiles nil)
        (make-backup-files nil)
        (enable-local-variables :safe)
        (enable-local-eval nil)
        (coding-system-for-read 'utf-8-unix)
        (coding-system-for-write 'utf-8-unix))
    (with-current-buffer (find-file-noselect file)
      (let ((fill-column (or width fill-column))
            (require-final-newline nil))
        (let ((count (ai-tools-fill-comments
                      ranges
                      (lambda (open-line close-line)
                        (message "fill-comments: %s:%d: a code span opens here and closes on line %d, \
across a line the filler keeps; the paragraph is left as written until the span is on one line"
                                 file open-line close-line)))))
          (when (buffer-modified-p)
            (save-buffer))
          (message "%s: %d comment paragraph(s) filled at %d columns" file count fill-column))))))

(defun ai-tools-fill-comment-at-point (&optional _justify region)
  "Do for the comment line at point what a batch run does; nil where Emacs is to fill the text.
That is a marked REGION, any line that does not start with `#' or `//', and any line of a language
that comments with neither.
A line a batch run leaves as written stays, with a message: Emacs would join a comment to the paragraph
beside it, or to the code after it where it reads the comment as part of a string, and a line of code
or of a heredoc that starts with the other marker to the lines around it. A hook on Emacs's
own fill cannot choose the breaks either, since Emacs does not offer it each one: it passes over
the end of a sentence that one space follows."
  (when (and (not (and region transient-mark-mode mark-active))
             (save-excursion
               (beginning-of-line)
               (and (looking-at "[ \t]*\\(#\\|//\\)")
                    (or (string-match-p "\\`\\(?:#\\|//\\)" (or comment-start ""))
                        (ai-tools-fill--opens-comment-p (match-string-no-properties 1))))))
    (let ((line (line-number-at-pos)))
      (when (zerop (ai-tools-fill-comments (list (cons line line))))
        (message "This comment line is one the filler leaves as written")))
    t))

(advice-add 'fill-paragraph :before-until #'ai-tools-fill-comment-at-point)

(provide 'ai-tools-fill)
;;; ai-tools-fill.el ends here
