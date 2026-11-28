#!/usr/bin/env python3
"""
Disk Scanner Utility
Provides categorized disk usage estimates and large file information.
"""

import os
import sys
import shutil
import subprocess
import json

HOME = os.path.expanduser("~")

def format_bytes(size_bytes):
    if size_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    size = float(size_bytes)
    while size >= 1024.0 and i < len(units) - 1:
        size /= 1024.0
        i += 1
    return f"{size:.2f} {units[i]}"

def get_folder_size_fast(path):
    if not os.path.exists(path) or os.path.islink(path):
        return 0
    try:
        res = subprocess.run(["du", "-sk", path], capture_output=True, text=True, timeout=2)
        for line in reversed(res.stdout.splitlines()):
            parts = line.strip().split()
            if parts and parts[0].isdigit():
                return int(parts[0]) * 1024
    except Exception:
        pass
    return 0

def get_category_sizes(with_sizes=True):
    """Calculate disk usage by cleanable categories (``with_sizes=False`` skips the du scan)."""
    categories = [
        {
            "id": "lume",
            "tag": "lume",
            "name": "🗑️  Lume Residual VM & Caches",
            "paths": [os.path.join(HOME, ".lume"), os.path.join(HOME, "Library", "Caches", "lume")],
            "safe": True,
            "selected": True,
        },
        {
            "id": "containers",
            "tag": "containers",
            "name": "🐳 Podman / Docker Images & Volumes",
            "paths": [os.path.join(HOME, ".local", "share", "containers")],
            "safe": True,
            "selected": True,
        },
        {
            "id": "xcode",
            "tag": "xcode",
            "name": "🛠️  Xcode DerivedData & Simulator Caches",
            "paths": [
                os.path.join(HOME, "Library", "Developer", "Xcode", "DerivedData"),
                os.path.join(HOME, "Library", "Developer", "CoreSimulator", "Caches"),
            ],
            "safe": True,
            "selected": True,
        },
        {
            "id": "dev",
            "tag": "dev",
            "name": "📦 Package Manager Caches (uv, pip, npm, gradle, etc.)",
            "paths": [
                os.path.join(HOME, ".gradle", "caches"),
                os.path.join(HOME, ".cache", "uv"),
                os.path.join(HOME, ".npm", "_cacache"),
                os.path.join(HOME, "Library", "Caches", "ms-playwright"),
                os.path.join(HOME, ".cache", "puppeteer"),
                os.path.join(HOME, ".cache", "pre-commit"),
            ],
            "safe": True,
            "selected": True,
        },
        {
            "id": "tmp",
            "tag": "tmp",
            "name": "🧹 Stale /tmp, $TMPDIR & Test Artifacts (>3 days)",
            "paths": [
                os.path.join(HOME, "tmp"),
                "/private/tmp",
            ],
            "safe": True,
            "selected": True,
        },
        {
            "id": "apps",
            "tag": "apps",
            "name": "🌐 Browser Disk Caches & App Updaters",
            "paths": [
                os.path.join(HOME, "Library", "Caches", "Chromium"),
                os.path.join(HOME, "Library", "Caches", "Google"),
                os.path.join(HOME, "Library", "Caches", "Microsoft Edge"),
                os.path.join(HOME, "Library", "Application Support", "Claude", "Cache"),
            ],
            "safe": True,
            "selected": True,
        },
        {
            "id": "system",
            "tag": "system",
            "name": "📜 System Logs (>7 days) & User Trash",
            "paths": [
                os.path.join(HOME, ".Trash"),
                os.path.join(HOME, "Library", "Logs"),
            ],
            "safe": True,
            "selected": True,
        },
    ]

    if not with_sizes:
        return categories

    for cat in categories:
        total_size = sum(get_folder_size_fast(p) for p in cat["paths"])
        cat["size_bytes"] = total_size
        cat["size_human"] = format_bytes(total_size)

    return categories

def get_disk_summary():
    total, used, free = shutil.disk_usage("/")
    return {
        "total": format_bytes(total),
        "total_bytes": total,
        "used": format_bytes(used),
        "used_bytes": used,
        "free": format_bytes(free),
        "free_bytes": free,
        "percent_used": round((used / total) * 100, 1),
    }

if __name__ == "__main__":
    if "--json" in sys.argv:
        print(json.dumps({
            "disk": get_disk_summary(),
            "categories": get_category_sizes()
        }, indent=2))
    else:
        disk = get_disk_summary()
        print(f"Disk Capacity: {disk['total']} | Used: {disk['used']} ({disk['percent_used']}%) | Free: {disk['free']}")
        print("\nCleanable Categories:")
        for cat in get_category_sizes():
            print(f" - {cat['name']}: {cat['size_human']}")
