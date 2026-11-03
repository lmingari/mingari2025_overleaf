#!/usr/bin/env python3
"""Make a single-file LaTeX manuscript Copernicus-compatible.

1. Expands user-defined macros (\\newcommand, \\renewcommand, \\providecommand,
   \\DeclareRobustCommand) and removes their definitions.
2. Resolves \\ensuremath (plain content in math mode, $...$ in text mode).
3. Resolves \\xspace (adds a space only where needed).
4. Replaces \\eqref{x} by Eq.~(\\ref{x}) or, at the beginning of a sentence,
   Equation~(\\ref{x}).  Use --no-eqref to skip this step.
"""

import argparse
import re
from pathlib import Path

DEF_RE = re.compile(
    r"\\(?:re)?newcommand\*?|\\providecommand\*?|\\DeclareRobustCommand\*?"
)
MATH_RE = re.compile(
    r"(\\begin\{(equation\*?|align\*?|eqnarray\*?|gather\*?|multline\*?)\}.*?\\end\{\2\}"
    r"|\$\$.*?\$\$|\\\[.*?\\\]|\\\(.*?\\\)|(?<!\\)\$.*?(?<!\\)\$)",
    re.S,
)
# optional preceding word (Eq., Eqs., Equation, Equations) + the \eqref itself
EQREF_RE = re.compile(
    r"(?P<pre>\b(?P<word>Eqs?\.|Equations?)(?:~|\s|\\,|\\ )*)?"
    r"\\eqref\{(?P<label>[^{}]*)\}"
)
# tokens ending in a period that do NOT end a sentence
ABBREVIATIONS = {
    "e.g.", "i.e.", "al.", "cf.", "fig.", "figs.", "eq.", "eqs.", "vs.",
    "approx.", "etc.", "resp.", "ref.", "refs.", "sec.", "no.", "tab.",
}


# ---------- helpers ----------

def skip_ws(s, i):
    while i < len(s) and s[i] in " \t\n":
        i += 1
    return i


def read_group(s, i):
    """s[i] == '{' -> (content, index after the matching '}')."""
    depth, j = 0, i
    while j < len(s):
        c = s[j]
        if c == "\\":
            j += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return s[i + 1 : j], j + 1
        j += 1
    raise ValueError("Unbalanced braces near: " + s[i : i + 60])


def in_comment(s, pos):
    line_start = s.rfind("\n", 0, pos) + 1
    return re.search(r"(?<!\\)%", s[line_start:pos]) is not None


# ---------- macro expansion ----------

def collect_and_remove_definitions(src):
    """Return (text without definitions, {name: (nargs, default, body)})."""
    macros, out, pos = {}, [], 0
    for m in DEF_RE.finditer(src):
        if m.start() < pos or in_comment(src, m.start()):
            continue
        i = skip_ws(src, m.end())
        if src[i] == "{":
            name, i = read_group(src, i)
        else:
            n = re.match(r"\\[A-Za-z@]+|\\.", src[i:])
            name, i = n.group(0), i + n.end()
        i = skip_ws(src, i)
        nargs, default = 0, None
        if src[i] == "[":
            k = src.index("]", i)
            nargs = int(src[i + 1 : k])
            i = skip_ws(src, k + 1)
            if src[i] == "[":
                k = src.index("]", i)
                default = src[i + 1 : k]
                i = skip_ws(src, k + 1)
        body, i = read_group(src, i)
        macros[name[1:]] = (nargs, default, body)
        out.append(src[pos : m.start()])
        pos = i
        while pos < len(src) and src[pos] in " \t":
            pos += 1
        if pos < len(src) and src[pos] == "\n":
            pos += 1
    out.append(src[pos:])
    return "".join(out), macros


def expand_once(text, macros):
    changed = False
    for name, (nargs, default, body) in macros.items():
        pat = re.compile(r"\\" + re.escape(name) + r"(?![A-Za-z@])")
        res, pos = [], 0
        for m in pat.finditer(text):
            if m.start() < pos or in_comment(text, m.start()):
                continue
            i, args = m.end(), []
            if nargs == 0:
                j = skip_ws(text, i)
                if text.startswith("{}", j):
                    i = j + 2
            else:
                if default is not None:
                    j = skip_ws(text, i)
                    if j < len(text) and text[j] == "[":
                        k = text.index("]", j)
                        args.append(text[j + 1 : k])
                        i = k + 1
                    else:
                        args.append(default)
                while len(args) < nargs:
                    i = skip_ws(text, i)
                    if text[i] == "{":
                        a, i = read_group(text, i)
                    else:
                        a, i = text[i], i + 1
                    args.append(a)
            rep = body
            for n in range(nargs, 0, -1):
                rep = rep.replace(f"#{n}", args[n - 1])
            res.append(text[pos : m.start()])
            res.append(rep)
            pos = i
            changed = True
        res.append(text[pos:])
        text = "".join(res)
    return text, changed


def expand_macros(text, macros, max_passes=20):
    for _ in range(max_passes):
        text, changed = expand_once(text, macros)
        if not changed:
            break
    return text


# ---------- \ensuremath and \xspace ----------

def fix_ensuremath(seg, in_math):
    key = r"\ensuremath"
    while (i := seg.find(key)) >= 0:
        j = skip_ws(seg, i + len(key))
        content, end = read_group(seg, j)
        seg = seg[:i] + (content if in_math else f"${content}$") + seg[end:]
    return seg


def resolve_ensuremath(text):
    parts, last = [], 0
    for m in MATH_RE.finditer(text):
        parts.append(fix_ensuremath(text[last : m.start()], False))
        parts.append(fix_ensuremath(m.group(0), True))
        last = m.end()
    parts.append(fix_ensuremath(text[last:], False))
    return "".join(parts)


def resolve_xspace(text):
    def xs(m):
        nxt = m.string[m.end() : m.end() + 1]
        return "" if (not nxt or nxt in " \t\n,.'/?;:!~-)\\{}") else " "

    return re.sub(r"\\xspace", xs, text)


# ---------- \eqref ----------

def starts_sentence(before):
    """True if the text `before` ends right where a new sentence begins."""
    gap = re.search(r"[\s~]*$", before).group(0)
    s = before[: len(before) - len(gap)]

    if not s.strip():                                  # start of the file
        return True
    if re.search(r"\n[ \t]*\n", gap):                  # new paragraph
        return True
    if re.search(r"\\(?:item(?:\[[^\]]*\])?|par|noindent)$", s):
        return True
    if re.search(
        r"\\(?:caption|footnote|section|subsection|subsubsection|paragraph)"
        r"\*?(?:\[[^\]]*\])?\{$",
        s,
    ):
        return True
    if gap and re.search(r"[.?!][)\]'\"’”]*$", s):     # previous sentence ended
        token = re.split(r"[~\s]", s)[-1].lstrip("([{").lower()
        token = token.rstrip(")]'\"’”")
        return token not in ABBREVIATIONS
    return False


def fix_eqref(text):
    """Return (new_text, list of (line, kind, label))."""
    log = []

    def repl(m):
        if in_comment(text, m.start()):
            return m.group(0)
        label = m.group("label")
        line = text.count("\n", 0, m.start()) + 1

        if m.group("pre"):                              # author already wrote Eq./Equation
            word = m.group("word")
            log.append((line, f"kept '{word}'", label))
            return f"{word}~(\\ref{{{label}}})"

        if starts_sentence(text[: m.start()]):
            log.append((line, "Equation (sentence start)", label))
            return f"Equation~(\\ref{{{label}}})"

        log.append((line, "Eq.", label))
        return f"Eq.~(\\ref{{{label}}})"

    return EQREF_RE.sub(repl, text), log


# ---------- main ----------

def main(src_path, dst_path, do_eqref=True):
    src = Path(src_path).read_text(encoding="utf-8")

    text, macros = collect_and_remove_definitions(src)
    print(f"Found {len(macros)} macros:", ", ".join("\\" + k for k in macros))

    text = expand_macros(text, macros)
    text = resolve_ensuremath(text)
    text = resolve_xspace(text)

    if do_eqref:
        text, log = fix_eqref(text)
        # line numbers refer to the text after the definitions were removed
        for line, kind, label in log:
            print(f"  eqref line {line:5d}: {kind:28s} {label}")
        print(f"{len(log)} \\eqref replaced")
        for n, l in enumerate(text.splitlines(), 1):
            if r"\eqref" in l:
                print(f"WARNING line {n}: \\eqref still present: {l.strip()[:80]}")

    Path(dst_path).write_text(text, encoding="utf-8")
    print("Written", dst_path)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Expand \\newcommand macros and replace \\eqref{} in a "
        "single LaTeX file (Copernicus submission)."
    )
    parser.add_argument("src", help="input .tex file, e.g. manuscript.tex")
    parser.add_argument(
        "dst",
        nargs="?",
        help="output .tex file (default: <input>_final.tex)",
    )
    parser.add_argument(
        "--no-eqref",
        action="store_true",
        help="do not replace \\eqref{} by Eq.~(\\ref{}) / Equation~(\\ref{})",
    )
    args = parser.parse_args()

    SRC = args.src
    DST = args.dst or str(Path(SRC).with_name(Path(SRC).stem + "_final.tex"))
    main(SRC, DST, do_eqref=not args.no_eqref)
