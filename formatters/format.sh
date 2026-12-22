#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# formatters/format.sh -- the front door of the width policy.
#
# ```bash
# bash formatters/format.sh --checker <prose-check.py> [--files | --all] [--width N] \
#     [--scope <glob>]... [--config-header <glob>]... [--skip <glob>]... [--] [<file>...]
# ```
#
# It asks the checker for each file's column and kind (`prose-check.py --print-width`) and dispatches to the filler
# for that kind -- `formatters/fill-comments.sh` for a source comment or a config header, `formatters/fill-markdown.py`
# for a page -- so the formatter does not hold a copy of the rule the checker resolves; a kind it has no filler for is
# reported and left. It closes by re-running the checker over what it touched, for a line over its column
# and for a paragraph line that ends on a tie word, which stands where a filler left the paragraph as written. A tie
# word stays with a code span or a link too wide to share a line with it. The checker does not measure that line
# on a page, since no wrap shortens a line of two units, and reports it in a source comment, as it does under a quote
# mark or after a list marker, which counts as a unit. What the run could not fix is reported, and it exits 1 while any
# of that remains, while a filler refused a file, or where the checker itself could not run -- a report that read
# an aborted run as a clean one would exit 0 over lines it never measured. The checker reads the tie words
# from the comment filler's list, which `--tie-list` names. A checker that does not take the option is refused
# before the first write, by a run over an empty input.
#
# A run with no file named answers for what the edit added: its closing check reports what each file holds beyond
# `HEAD`, through the checker's `--new`, so a line in a paragraph the run did not fill does not decide the exit status.
# Every other scope is read whole, as is a config header, and a repository without a commit.
#
# The checker is the `prose-check.py` that `--checker` names, and the option has no default: the checker ships inside
# the `ai-tools-technical-writing` skill, so a repository names the copy it pins rather than a path this file guesses.
# The fillers are the ones beside this file.
#
# Scope: with no file, the paragraphs a diff touched -- `git diff -U0 HEAD` over the working tree and the index, each
# filler filling only a block meeting an added line -- so the diff it produces is bounded by what was edited, and a file
# whose diff only removes lines is left. `--files` widens that to the whole of each changed file, `--all` to every
# tracked file, and a named file is filled whole, the last two after a warning. The tree formatted is the repository
# of the current directory.
#
# What it formats is the scope: each `--scope` names a path pattern the repository owns, matched against the path
# from the repository root with `*` crossing a `/`, and with none given the scope is a page (`*.md`) and a source file's
# comment prose (`*.sh`, `*.py`, `*.el`). A tracked file outside it -- a unit file, a spec, a Containerfile, a Makefile,
# a gitignore, a licence text, a signing key, a lockfile, a capture or a log -- is data another program parses,
# and a fill would rewrap what that program reads, so every scope leaves it as written: `--all` and the diff scope count
# what they left, and a file named on the command line is reported and skipped. The checker's own kinds sit inside
# the scope: a man page, a binary and a generated file (one carrying the ignore-file marker) pass the pattern and are
# left by the dispatch.
#
# `--skip` names a pattern inside the scope that is still not the repository's own text -- a vendored tree, held byte
# for byte to a pin of another project's release -- and takes it out of every scope, counted with the other files left
# as written.
#
# `--config-header` names a pattern of config files whose header is read at 72 through the checker's `--config-header`
# mode: where a repository keeps them is the one fact the checker cannot resolve from a path alone. A pattern given here
# is in the scope as well.
#
# The body is one function, called on the last line: bash parses a function whole before running it, so this file is
# among the files `--all` fills. Read a command at a time, a script that is rewritten under a running bash is read
# on from the old offset, into the middle of a line.
set -euo pipefail

usage() {
    printf 'usage: bash formatters/format.sh --checker <prose-check.py> [--files | --all] [--width N] [--scope <glob>]... [--config-header <glob>]... [--skip <glob>]... [--] [<file>...]\n' >&2
    exit 2
}

# The patterns the options fill in main; a page and a source file's comment prose are the scope where none is named.
DEFAULT_SCOPE_PATTERNS=('*.md' '*.sh' '*.py' '*.el')
# A finding of the checker, `<path>:<line>: <label> [<what>] -- ...`, by its label. The line it quotes is indented,
# so one that holds such a text is not read as a finding.
WIDTH_FINDING_RE='^[^ ].*:[0-9]+: [a-z]+-width \['
TIE_FINDING_RE='^[^ ].*:[0-9]+: tie-ending \['
# The first release of the asset set `core` whose checker takes `--tie-list`.
TIE_LIST_CORE_RELEASE=0.5.0
scope_patterns=()
skip_patterns=()
config_header_patterns=()

# in_scope <path>: 0 when the root-relative <path> matches a scope pattern and no skip pattern.
in_scope() {
    local pattern
    for pattern in "${skip_patterns[@]}"; do
        # shellcheck disable=SC2053  # the pattern side is the caller's glob
        [[ "$1" == ${pattern} ]] && return 1
    done
    for pattern in "${scope_patterns[@]}"; do
        # shellcheck disable=SC2053  # the pattern side is the caller's glob
        [[ "$1" == ${pattern} ]] && return 0
    done
    return 1
}

# is_config_header <path>: 0 when the root-relative <path> matches a `--config-header` pattern.
is_config_header() {
    local pattern
    for pattern in "${config_header_patterns[@]}"; do
        # shellcheck disable=SC2053  # the pattern side is the caller's glob
        [[ "$1" == ${pattern} ]] && return 0
    done
    return 1
}

# added_ranges <file>: the ranges of lines the working tree adds against HEAD, from the hunk headers of a zero-context
# diff; a hunk that only removes lines adds none.
added_ranges() {
    git diff -U0 HEAD -- "$1" 2>/dev/null | awk '
        /^@@/ { split($3, plus, ","); start = substr(plus[1], 2); count = (plus[2] == "" ? 1 : plus[2])
                if (count > 0) out = out (out == "" ? "" : ",") start "-" (start + count - 1) }
        END { printf "%s", out }'
}

main() {
    local tools tie_list checker="" root scope=touched status=0 outside=0 warned=0 f rel r header column kind
    local -a width=() named=() files=() tracked=() changed=() untracked=() present=()
    local -a documents=() sources=() headers=() lines=() baseline_args=()
    tools="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
    tie_list="${tools}/emacs/ai-tools-fill.el"
    while (( $# )); do
        case "$1" in
            --checker) [[ -n "${2:-}" ]] || usage; checker="$2"; shift 2 ;;
            --scope) [[ -n "${2:-}" ]] || usage; scope_patterns+=("$2"); shift 2 ;;
            --skip) [[ -n "${2:-}" ]] || usage; skip_patterns+=("$2"); shift 2 ;;
            --config-header) [[ -n "${2:-}" ]] || usage; config_header_patterns+=("$2"); shift 2 ;;
            --files) scope=files; shift ;;
            --all) scope=all; shift ;;
            --width) [[ "${2:-}" =~ ^[0-9]+$ ]] || usage; width=(--width "$2"); shift 2 ;;
            -h|--help) usage ;;
            --) shift; named+=("$@"); break ;;
            -*) usage ;;
            *) named+=("$1"); shift ;;
        esac
    done
    [[ -n "${checker}" ]] || { printf 'format: --checker <prose-check.py> is required and has no default\n' >&2; usage; }
    (( ${#scope_patterns[@]} )) || scope_patterns=("${DEFAULT_SCOPE_PATTERNS[@]}")
    scope_patterns+=("${config_header_patterns[@]}")
    command -v python3 >/dev/null 2>&1 || { printf 'format: python3 is not installed\n' >&2; exit 1; }
    [[ -r "${checker}" ]] || { printf 'format: the checker is not at %s\n' "${checker}" >&2; exit 1; }
    # The scope step changes directory to the repository root, so a checker named relative to the working directory is
    # resolved here, while that directory is still the caller's.
    checker="$(realpath -- "${checker}")"
    root="$(git rev-parse --show-toplevel 2>/dev/null)" || { printf 'format: not inside a git repository\n' >&2; exit 1; }

    # ── Scope: which files, and which of their lines ──────────────────────────────────────────
    # `ranges[<file>]` holds the added-line ranges of a touched file as `A-B,C-D`, or is unset where the file is filled
    # whole. Every path in `files` is relative to the repository root.
    local -A ranges=()

    # scoped <path>...: the paths in FORMAT_SCOPE, appended to `files`; the others are counted.
    scoped() {
        local f
        for f in "$@"; do
            if in_scope "${f}"; then files+=("${f}"); else outside=$((outside + 1)); fi
        done
    }

    # A named path is read from where the command was run and taken to the root, without resolving a symlink:
    # the vetting in each filler refuses one, and a path it names must be the path it
    # read.
    for f in "${named[@]}"; do
        rel="$(realpath -s --relative-to="${root}" -- "${f}" 2>/dev/null)" || rel="${f}"
        if [[ "${rel}" == /* || "${rel}" == ../* || "${rel}" == .. ]]; then
            printf 'format: skipped %s (outside the repository)\n' "${f}"
        elif ! in_scope "${rel}"; then
            printf 'format: skipped %s (outside the scope)\n' "${f}"
        else
            files+=("${rel}")
        fi
    done
    cd "${root}"

    if (( ${#named[@]} )); then
        :
    elif [[ "${scope}" == all ]]; then
        printf 'format: --all reflows every tracked file in the scope; review the diff by domain\n' >&2
        mapfile -d '' -t tracked < <(git ls-files -z)
        scoped "${tracked[@]}"
    else
        # The changed tracked files and the untracked ones; an untracked file is filled whole either
        # way.
        if git rev-parse --verify -q HEAD >/dev/null 2>&1; then
            mapfile -d '' -t changed < <(git diff --name-only -z HEAD --diff-filter=AM)
            if [[ "${scope}" == touched ]]; then baseline_args=(--new HEAD); fi
        fi
        mapfile -d '' -t untracked < <(git ls-files -z --others --exclude-standard)
        for f in "${changed[@]}"; do
            [[ -f "${f}" ]] || continue
            if [[ "${scope}" == touched ]] && in_scope "${f}"; then
                r="$(added_ranges "${f}")"
                # A file without ranges is filled whole, so one the diff did not add a line to is left out here.
                [[ -n "${r}" ]] || continue
                ranges["${f}"]="${r}"
            fi
            present+=("${f}")
        done
        scoped "${present[@]}" "${untracked[@]}"
    fi
    (( outside == 0 )) || printf 'format: %d file(s) outside the scope left as written\n' "${outside}"
    (( ${#files[@]} )) || { printf 'format: no file to format\n'; exit 0; }

    # ── Probe: a checker that cannot run the closing check is refused before the first write ───
    # checker_message: the checker's message on stdin, without the usage text or the traceback around it.
    checker_message() { grep -v '^usage: \|^ ' | head -c 300; }

    # An empty input is clean, so the checker exits 0 and prints nothing: any other answer is a release
    # before the option, or a tie list it does not read.
    local answer
    if ! answer="$(python3 "${checker}" --wrap --tie-list "${tie_list}" -- /dev/null 2>&1)" || [[ -n "${answer}" ]]; then
        printf 'format: the checker failed over an empty input: %s\n' "$(printf '%s\n' "${answer}" | checker_message)" >&2
        printf 'format: no file was written: the closing check needs a checker that takes --tie-list, as the asset set core does from %s on\n' "${TIE_LIST_CORE_RELEASE}" >&2
        exit 1
    fi

    # ── Dispatch: the checker names the column and the kind, the filler for the kind fills ─────
    # A file a filler refused is counted in the exit status and kept out of the closing report, which measures only
    # what was read whole.

    # warn_named_files: the warning, once and before the first filler runs, so a run whose named files are all skipped
    # does not print it.
    warn_named_files() {
        (( ${#named[@]} && ! warned )) || return 0
        warned=1
        printf 'format: a named file is filled whole, not only the paragraphs a diff touched; review the diff\n' >&2
    }
    for f in "${files[@]}"; do
        header=()
        is_config_header "${f}" && header=(--config-header)
        IFS=$'\t' read -r _ column kind < <(python3 "${checker}" --print-width "${header[@]}" "${width[@]}" -- "${f}" 2>/dev/null || true)
        lines=()
        [[ -n "${ranges[${f}]:-}" ]] && lines=(--lines "${ranges[${f}]}")
        case "${kind:-missing}" in
            document)
                warn_named_files
                if python3 "${tools}/fill-markdown.py" --checker "${checker}" --width "${column}" "${lines[@]}" -- "${f}"; then
                    documents+=("${f}")
                else
                    status=1
                fi ;;
            source|header)
                warn_named_files
                # Emacs reports each file on stderr; a filler that could not run, or a file it refused, is reported
                # there too.
                if bash "${tools}/fill-comments.sh" --width "${column}" "${lines[@]}" -- "${f}"; then
                    if [[ "${kind}" == header ]]; then headers+=("${f}"); else sources+=("${f}"); fi
                else
                    status=1
                fi ;;
            *)
                printf 'format: skipped %s (%s)\n' "${f}" "${kind:-missing}" ;;
        esac
    done

    # ── Report: what the fillers could not fix, measured by the checker ──────────────────────
    # The width and the tie findings alone, each with the line it names; `--wrap` also runs the default checks,
    # which are a writing matter and not the formatter's. A config header is read whole and for its width: the checker's
    # mode for one takes neither the tie list nor a baseline.

    # checker_report <finding-pattern> <checker-argument>...: the findings matching the pattern, or a failure
    # where the checker could not run -- an exit other than 0 or 1 (its findings status), or anything on stderr. Bash
    # does not stop at a failed command in a function whose status the caller tests, so the capture file is checked.
    checker_report() {
        local pattern="$1" out rc=0 err
        shift
        err="$(mktemp)" || return 1
        out="$(python3 "${checker}" "$@" 2>"${err}")" || rc=$?
        if (( rc > 1 )) || [[ -s "${err}" ]]; then
            printf 'format: the checker failed (exit %d): %s\n' "${rc}" "$(checker_message < "${err}")" >&2
            rm -f "${err}"
            return 1
        fi
        rm -f "${err}"
        grep -E -A1 -- "${pattern}" <<< "${out}" || true
    }
    local report="" part="" over_width_lines tie_endings
    if (( ${#documents[@]} + ${#sources[@]} )); then
        report+="$(checker_report "${WIDTH_FINDING_RE}|${TIE_FINDING_RE}" --wrap --tie-list "${tie_list}" \
            "${baseline_args[@]}" "${width[@]}" -- "${documents[@]}" "${sources[@]}")" || status=1
    fi
    if (( ${#headers[@]} )); then
        part="$(checker_report "${WIDTH_FINDING_RE}" --config-header "${width[@]}" -- "${headers[@]}")" || status=1
        report+="${report:+$'\n'}${part}"
    fi
    over_width_lines="$(grep -cE -- "${WIDTH_FINDING_RE}" <<< "${report}" || true)"
    tie_endings="$(grep -cE -- "${TIE_FINDING_RE}" <<< "${report}" || true)"
    [[ -n "${report}" ]] && printf '%s\n' "${report}"
    printf 'format: %d file(s) read, %d over-width line(s) left, %d tie ending(s) left\n' \
        "${#files[@]}" "${over_width_lines}" "${tie_endings}"
    (( over_width_lines == 0 && tie_endings == 0 && status == 0 )) || exit 1
    exit 0
}

main "$@"
