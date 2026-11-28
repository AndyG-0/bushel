#!/usr/bin/env python3
"""
Gitignore-style pattern matching (stdlib only).

Used for the dependency excludes file, per-folder `.bushelignore` files and the
home-relative `paths.exclude` list. Semantics follow gitignore:

  * blank lines and lines starting with '#' are ignored ('\\#' escapes)
  * '!' negates (re-includes) a previously excluded path
  * a trailing '/' matches directories only
  * a pattern containing '/' (other than trailing) is anchored to the rule's base
    directory; otherwise it matches at any depth
  * '*' and '?' never cross '/', '**' does; '[...]' character classes are supported
  * the last matching rule wins
"""

import fnmatch
import re


def _translate(pat):
    """Translate a gitignore glob (without anchoring/dir markers) to a regex body."""
    i, n, out = 0, len(pat), []
    while i < n:
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                # '**/' → zero or more directories; trailing '/**' or bare '**' → anything
                if pat[i + 2:i + 3] == "/":
                    out.append("(?:.*/)?")
                    i += 3
                else:
                    out.append(".*")
                    i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c == "[":
            j = pat.find("]", i + 2 if pat[i + 1:i + 2] in ("!", "]") else i + 1)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = pat[i + 1:j]
                if body.startswith("!"):
                    body = "^" + body[1:]
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = j
        elif c == "\\" and i + 1 < n:
            i += 1
            out.append(re.escape(pat[i]))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


class Rule:
    __slots__ = ("pattern", "negate", "dir_only", "regex")

    def __init__(self, line):
        p = line.rstrip("\n")
        # trailing unescaped spaces are ignored
        while p.endswith(" ") and not p.endswith("\\ "):
            p = p[:-1]
        self.negate = p.startswith("!")
        if self.negate:
            p = p[1:]
        if p.startswith("\\#") or p.startswith("\\!"):
            p = p[1:]
        self.dir_only = p.endswith("/")
        p = p.rstrip("/")
        anchored = "/" in p
        p = p.lstrip("/")
        self.pattern = p
        body = _translate(p)
        self.regex = re.compile(("^" if anchored else "^(?:.*/)?") + body + "$")


def parse_lines(lines):
    rules = []
    for ln in lines:
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        r = Rule(ln.strip("\r\n").lstrip())
        if r.pattern:
            rules.append(r)
    return rules


class RuleSet:
    """Rules with the directory (relative path, '' for the walk root) they are relative to."""

    def __init__(self, rules, base=""):
        self.rules = rules
        self.base = base.strip("/")

    @classmethod
    def from_lines(cls, lines, base=""):
        return cls(parse_lines(lines), base)

    @classmethod
    def from_file(cls, path, base=""):
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                return cls.from_lines(f.readlines(), base)
        except OSError:
            return cls([], base)

    def decide(self, rel, is_dir):
        """Return True (ignored), False (re-included) or None (no rule matched)."""
        if self.base:
            prefix = self.base + "/"
            if not rel.startswith(prefix):
                return None
            rel = rel[len(prefix):]
        verdict = None
        for r in self.rules:
            if r.dir_only and not is_dir:
                continue
            if r.regex.match(rel):
                verdict = not r.negate
        return verdict


def is_ignored(rulesets, rel, is_dir):
    """Evaluate rule sets in order (later/deeper sets override earlier ones)."""
    verdict = False
    for rs in rulesets:
        v = rs.decide(rel, is_dir)
        if v is not None:
            verdict = v
    return verdict


def matches_any(name, patterns):
    """Simple basename glob match (used for secret file patterns)."""
    return any(fnmatch.fnmatchcase(name, p) for p in patterns)
