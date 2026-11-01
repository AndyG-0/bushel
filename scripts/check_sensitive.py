#!/usr/bin/env python3
"""
Pre-Commit Security, Secret & Hygiene Scanner
Blocks commits containing:
  1. Private keys, API keys, tokens, or hardcoded credentials
  2. Hardcoded local machine user home paths (e.g., /Users/<real_username>/)
  3. Temporary files, logs, state files, bytecode, or generated HTML reports
"""

import os
import re
import sys
import fnmatch
import argparse
import subprocess

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Forbidden file path patterns that should never be committed
FORBIDDEN_FILE_PATTERNS = [
    ".env",
    ".env.*",
    "*.env",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa*",
    "id_ed25519*",
    "*.log",
    "*.pyc",
    "*.pyo",
    "*__pycache__*",
    ".DS_Store",
    "*.retry",
    "*.swp",
    "*.swo",
    "*.bak",
    "*.tmp",
    "*.orig",
    "reports/*.html",
    "status.json",
    "history.json",
]

# Regex patterns for sensitive content / secrets
SECRET_PATTERNS = [
    (
        "Private Key Block",
        re.compile(r"-----BEGIN\s+(?:RSA|OPENSSH|EC|DSA|PGP|ENCRYPTED)?\s*PRIVATE KEY-----"),
    ),
    (
        "GitHub Personal/OAuth Token",
        re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{40,}\b"),
    ),
    (
        "AWS Access Key ID",
        re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    ),
    (
        "OpenAI / Anthropic API Key",
        re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{24,}\b"),
    ),
    (
        "Slack Token",
        re.compile(r"\bxox[baprs]-[0-9A-Za-z\-]{10,}\b"),
    ),
    (
        "Google API Key",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
    ),
    (
        "Hardcoded Password/Secret Assignment",
        re.compile(
            r"""(?i)\b(?:api_key|apikey|secret_key|client_secret|access_token|auth_token|password|passwd)\s*[:=]\s*["'][A-Za-z0-9_\-\./+=]{8,}["']"""
        ),
    ),
    (
        "Hardcoded Local macOS User Path (/Users/<username>)",
        # Allow generic placeholder `/Users/user/` used in unit test fixtures
        re.compile(r"/Users/(?!user/|\$USERNAME)[A-Za-z0-9._-]+/"),
    ),
]


def is_forbidden_filename(rel_path):
    """Return matching forbidden pattern if rel_path is a temporary or sensitive file."""
    norm = rel_path.replace("\\", "/")
    base = os.path.basename(norm)
    for pat in FORBIDDEN_FILE_PATTERNS:
        if fnmatch.fnmatch(norm, pat) or fnmatch.fnmatch(base, pat):
            return pat
    return None


def scan_text_content(content, rel_path=""):
    """Scan text content for secret patterns and return list of findings."""
    findings = []
    for line_num, line in enumerate(content.splitlines(), start=1):
        # Allow explicit nosec comment if needed in security unit tests
        if "nosec" in line:
            continue
        for rule_name, regex in SECRET_PATTERNS:
            if regex.search(line):
                findings.append(
                    {
                        "file": rel_path,
                        "line": line_num,
                        "rule": rule_name,
                        "snippet": line.strip()[:120],
                    }
                )
    return findings


def scan_file(filepath, rel_path=None):
    """Scan a single file by path and content."""
    rel = rel_path or os.path.relpath(filepath, REPO_ROOT)
    issues = []

    forbidden_pat = is_forbidden_filename(rel)
    if forbidden_pat:
        issues.append(
            {
                "file": rel,
                "line": 0,
                "rule": f"Forbidden/Temporary File Pattern ({forbidden_pat})",
                "snippet": rel,
            }
        )
        return issues

    if not os.path.exists(filepath) or os.path.islink(filepath) or os.path.isdir(filepath):
        return issues

    try:
        with open(filepath, "rb") as f:
            raw = f.read(1024 * 1024)  # Read up to 1MB
        if b"\x00" in raw:
            # Skip binary files
            return issues
        text = raw.decode("utf-8", errors="replace")
    except Exception:
        return issues

    issues.extend(scan_text_content(text, rel_path=rel))
    return issues


def get_staged_files():
    """Return list of staged relative file paths in git."""
    res = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--diff-filter=ACMR"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return []
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def get_all_tracked_files():
    """Return list of all git-tracked and untracked non-ignored files."""
    res = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        return []
    return [line.strip() for line in res.stdout.splitlines() if line.strip()]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Scan repository for secrets and temporary files.")
    parser.add_argument("--staged", action="store_true", help="Scan only git staged files (pre-commit mode)")
    parser.add_argument("--all", action="store_true", help="Scan all tracked and non-ignored files")
    parser.add_argument("files", nargs="*", help="Specific files to scan")
    args = parser.parse_args(argv)

    if args.files:
        target_files = args.files
    elif args.staged:
        target_files = get_staged_files()
    else:
        target_files = get_all_tracked_files()

    all_issues = []
    for rel_path in target_files:
        abs_path = rel_path if os.path.isabs(rel_path) else os.path.join(REPO_ROOT, rel_path)
        rel_display = os.path.relpath(abs_path, REPO_ROOT)
        all_issues.extend(scan_file(abs_path, rel_path=rel_display))

    if all_issues:
        print("❌ SECURITY / PRE-COMMIT CHECK FAILED: Sensitive data or forbidden files detected!", file=sys.stderr)
        print("=" * 80, file=sys.stderr)
        for issue in all_issues:
            loc = f"{issue['file']}:{issue['line']}" if issue["line"] else issue["file"]
            print(f"  • [{issue['rule']}] in {loc}", file=sys.stderr)
            print(f"    Snippet: {issue['snippet']}", file=sys.stderr)
        print("=" * 80, file=sys.stderr)
        return 1

    print(f"✅ Security & hygiene check passed ({len(target_files)} files scanned, 0 issues).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
