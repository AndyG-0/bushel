#!/usr/bin/env python3
"""
macOS Disk Usage, Large Folders & Large Files HTML Report Generator
Fast concurrent scanner with responsive HTML generation, customizable macOS exclusions, and 5-day retention.
"""

import os
import sys
import json
import html
import re
import shutil
import glob
import fnmatch
import subprocess
from datetime import datetime, timedelta
from concurrent.futures import ThreadPoolExecutor

HOME = os.path.expanduser("~")
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_CONFIG_PATH = os.path.join(REPO_ROOT, "group_vars", "all.yml")

REPORTS_DIR = os.path.join(HOME, ".local", "share", "bushel", "reports")
RETENTION_DAYS = 5
LARGE_FILE_THRESHOLD_MB = 100
LARGE_FOLDER_THRESHOLD_MB = 500

DEFAULT_FILTER_RULES = [
    {
        "pattern": "/Applications",
        "category": "Applications & App Bundles",
        "reason": "System-wide and user application binaries (managed via App Store, Homebrew, or installer PKGs).",
    },
    {
        "pattern": "/System/Applications",
        "category": "Applications & App Bundles",
        "reason": "Built-in macOS default applications.",
    },
    {
        "pattern": "{{ user_home }}/Applications",
        "category": "Applications & App Bundles",
        "reason": "User-specific application bundles (e.g. Chrome Apps, user-installed .app bundles).",
    },
    {
        "pattern": "**/*.app",
        "category": "Applications & App Bundles",
        "reason": "Application bundle packages (.app).",
    },
    {
        "pattern": "**/*.framework",
        "category": "Applications & App Bundles",
        "reason": "macOS shared dynamic frameworks.",
    },
    {
        "pattern": "**/*.kext",
        "category": "Applications & App Bundles",
        "reason": "macOS Kernel Extension bundles.",
    },
    {
        "pattern": "/System",
        "category": "macOS Core OS & System",
        "reason": "Core macOS Operating System root and system runtime (protected by System Integrity Protection / SIP).",
    },
    {
        "pattern": "/Library",
        "category": "macOS Core OS & System",
        "reason": "System-wide library, core drivers, and system daemon support.",
    },
    {
        "pattern": "/usr",
        "category": "macOS Core OS & System",
        "reason": "System binaries, header files, and shared system libraries.",
    },
    {
        "pattern": "/bin",
        "category": "macOS Core OS & System",
        "reason": "Fundamental macOS system binaries.",
    },
    {
        "pattern": "/sbin",
        "category": "macOS Core OS & System",
        "reason": "System administration and boot binaries.",
    },
    {
        "pattern": "/var",
        "category": "macOS Core OS & System",
        "reason": "System logs, spools, and variable runtime state.",
    },
    {
        "pattern": "/private",
        "category": "macOS Core OS & System",
        "reason": "Underlying macOS private system mount points.",
    },
    {
        "pattern": "/Volumes",
        "category": "External Storage & Mounts",
        "reason": "External drives, network shares, and temporary disk image mounts.",
    },
    {
        "pattern": "{{ user_home }}/Library/Safari",
        "category": "Privacy & TCC Protected Directories",
        "reason": "Apple Safari private browser database (protected by Transparency, Consent, & Control / TCC).",
    },
    {
        "pattern": "{{ user_home }}/Library/Mail",
        "category": "Privacy & TCC Protected Directories",
        "reason": "Apple Mail database and mailbox storage (TCC protected).",
    },
    {
        "pattern": "{{ user_home }}/Library/Messages",
        "category": "Privacy & TCC Protected Directories",
        "reason": "iMessage conversation database and attachments (TCC protected).",
    },
    {
        "pattern": "{{ user_home }}/Library/Biome",
        "category": "Privacy & TCC Protected Directories",
        "reason": "macOS system intelligence and user activity telemetry streams (TCC protected).",
    },
    {
        "pattern": "{{ user_home }}/Library/IntelligencePlatform",
        "category": "Privacy & TCC Protected Directories",
        "reason": "Apple Intelligence on-device semantic database (TCC protected).",
    },
    {
        "pattern": "{{ user_home }}/Library/Suggestions",
        "category": "Privacy & TCC Protected Directories",
        "reason": "Siri proactive suggestions and search indexing data.",
    },
    {
        "pattern": "{{ user_home }}/Library/Photos",
        "category": "Privacy & TCC Protected Directories",
        "reason": "Apple Photos library database and photo assets.",
    },
    {
        "pattern": "{{ user_home }}/Library/HomeKit",
        "category": "Privacy & TCC Protected Directories",
        "reason": "Apple HomeKit encrypted configuration database.",
    },
    {
        "pattern": "{{ user_home }}/Library/Containers",
        "category": "App Sandboxes & Containers",
        "reason": "macOS App Sandbox isolated containers managed by Apple sandbox daemon.",
    },
    {
        "pattern": "{{ user_home }}/Library/Group Containers",
        "category": "App Sandboxes & Containers",
        "reason": "macOS App Group Shared Containers managed by sandbox subsystem.",
    },
    {
        "pattern": "**/.git",
        "category": "VCS & Metadata",
        "reason": "Git version control internal objects and metadata directories.",
    },
    {
        "pattern": "**/.Trash",
        "category": "VCS & Metadata",
        "reason": "macOS user trash storage (managed separately in cleanup tasks).",
    },
]


def load_config_from_yaml(filepath):
    """Parse YAML configuration using a lightweight built-in reader (zero external dependencies)."""
    if not filepath or not os.path.exists(filepath):
        return {}
    config = {}
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            current_list_key = None
            for line in f:
                line_str = line.strip()
                if not line_str or line_str.startswith("#"):
                    continue
                
                # Check for list items
                if current_list_key and line_str.startswith("- "):
                    val = line_str[2:].strip().strip("\"'")
                    config[current_list_key].append(val)
                    continue
                else:
                    current_list_key = None

                # Key-value pair
                if ":" in line_str:
                    parts = line_str.split(":", 1)
                    k = parts[0].strip()
                    v = parts[1].split("#")[0].strip()
                    if v == "" or v is None:
                        current_list_key = k
                        config[k] = []
                    elif v.lower() == "true":
                        config[k] = True
                    elif v.lower() == "false":
                        config[k] = False
                    elif v.isdigit():
                        config[k] = int(v)
                    else:
                        config[k] = v.strip("\"'")
    except Exception:
        pass
    return config


def get_active_config():
    """Load configuration from all.yml and environment with fallback to defaults."""
    cfg = load_config_from_yaml(DEFAULT_CONFIG_PATH)
    cli_dir = os.path.join(REPO_ROOT, "cli")
    if cli_dir not in sys.path:
        sys.path.insert(0, cli_dir)
    try:
        import user_settings

        cfg.update(user_settings.user_values())
    except (ImportError, OSError) as e:
        print(f"Could not read user settings: {e}", file=sys.stderr)

    if os.environ.get("BUSHEL_REPORTS_DIR"):
        reports_dir = os.path.expanduser(os.environ["BUSHEL_REPORTS_DIR"])
    else:
        reports_dir = cfg.get("reports_dir", REPORTS_DIR)
        if isinstance(reports_dir, str):
            reports_dir = reports_dir.replace("{{ user_home }}", HOME).replace("$HOME", HOME)
            reports_dir = os.path.expanduser(reports_dir)
        # If running from a local dev checkout (not ~/.local/share/bushel/channels), isolate reports in .bushel/reports
        global_ch_root = os.path.realpath(os.path.join(HOME, ".local", "share", "bushel", "channels"))
        real_repo = os.path.realpath(REPO_ROOT)
        if os.environ.get("BUSHEL_ENV") == "local" or not (
            real_repo.startswith(global_ch_root + os.sep) or real_repo == global_ch_root
        ):
            if os.environ.get("BUSHEL_ENV") != "global":
                reports_dir = os.path.join(REPO_ROOT, ".bushel", "reports")
        
    retention_days = int(cfg.get("report_retention_days", RETENTION_DAYS))
    file_threshold = int(cfg.get("large_file_threshold_mb", LARGE_FILE_THRESHOLD_MB))
    folder_threshold = int(cfg.get("large_folder_threshold_mb", LARGE_FOLDER_THRESHOLD_MB))
    
    filter_list = cfg.get("report_folder_filter_list")
    if not filter_list or not isinstance(filter_list, list):
        filter_list = [r["pattern"] for r in DEFAULT_FILTER_RULES]

    include_upgrades = cfg.get("report_include_upgrades", True)
    if isinstance(include_upgrades, str):
        include_upgrades = include_upgrades.lower() == "true"
    upgrade_timeout = int(cfg.get("report_upgrade_timeout_seconds", 15))

    return {
        "reports_dir": reports_dir,
        "retention_days": retention_days,
        "large_file_threshold_mb": file_threshold,
        "large_folder_threshold_mb": folder_threshold,
        "folder_filter_list": filter_list,
        "include_upgrades": bool(include_upgrades),
        "upgrade_timeout_seconds": upgrade_timeout,
    }


def format_bytes(size_bytes):
    """Format bytes into human-readable string."""
    if size_bytes <= 0:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB", "PB"]
    i = 0
    size = float(size_bytes)
    while size >= 1024.0 and i < len(units) - 1:
        size /= 1024.0
        i += 1
    return f"{size:.2f} {units[i]}"


def get_disk_stats():
    """Get root disk statistics."""
    total, used, free = shutil.disk_usage("/")
    percent_used = (used / total) * 100 if total > 0 else 0
    return {
        "total": format_bytes(total),
        "total_bytes": total,
        "used": format_bytes(used),
        "used_bytes": used,
        "free": format_bytes(free),
        "free_bytes": free,
        "percent_used": round(percent_used, 1),
    }


def is_folder_filtered(path, filter_patterns=None):
    """Check whether a folder path matches the exclusion filter list."""
    if not path:
        return True
        
    if filter_patterns is None:
        filter_patterns = [r["pattern"] for r in DEFAULT_FILTER_RULES]
        
    p = os.path.abspath(path)
    base = os.path.basename(p)
    
    # Fast basename checks for macOS application bundles & metadata
    if base.endswith(".app") or base.endswith(".framework") or base.endswith(".kext") or base == ".git" or base == ".Trash":
        return True
        
    for pat in filter_patterns:
        pat_clean = pat.replace("{{ user_home }}", HOME).replace("$HOME", HOME).strip()
        if pat_clean.startswith("*"):
            if fnmatch.fnmatch(p, pat_clean) or fnmatch.fnmatch(base, pat_clean):
                return True
        else:
            pat_abs = os.path.abspath(os.path.expanduser(pat_clean))
            if p == pat_abs or p.startswith(pat_abs.rstrip("/") + "/"):
                return True
                
    return False


def get_file_category(file_path):
    """Categorize file based on extension or location."""
    path_str = str(file_path).lower()
    ext = os.path.splitext(path_str)[1]
    
    if ext in [".dmg", ".iso", ".img", ".vmdk", ".qcow2", ".bundle"]:
        return "Virtual Machine / Disk Image", "badge-vm"
    elif ext in [".zip", ".tar", ".gz", ".tgz", ".bz2", ".xz", ".7z", ".pkg"]:
        return "Archive / Package", "badge-archive"
    elif ext in [".mp4", ".mov", ".mkv", ".avi", ".ts", ".m4v", ".mp3", ".flac"]:
        return "Video / Media", "badge-media"
    elif ext in [".bin", ".gguf", ".safetensors", ".onnx", ".pt", ".pth"]:
        return "AI Model / Weights", "badge-ai"
    elif "deriveddata" in path_str or "coresimulator" in path_str or ext in [".a", ".o", ".dylib", ".duckdb"]:
        return "Developer / Build Artifact", "badge-dev"
    elif "caches" in path_str or "cache" in path_str:
        return "Cache / Temp", "badge-cache"
    else:
        return "Other", "badge-other"


def get_folder_category(folder_path):
    """Categorize folder based on directory structure and name."""
    p_lower = str(folder_path).lower()
    
    if any(k in p_lower for k in [".lmstudio", ".ollama", "huggingface", "anthropic", "models", "checkpoints"]):
        return "AI Models & Weights", "badge-ai"
    elif any(k in p_lower for k in ["deriveddata", "coresimulator", ".gradle", ".android", ".cargo", "node_modules", "workspaces", "developer", "projects", "rustup", "pyenv"]):
        return "Development & Build", "badge-dev"
    elif any(k in p_lower for k in ["containers", "docker", "colima", "lima", "podman", "virtual machines", "parallels", ".lume"]):
        return "Containers & VMs", "badge-vm"
    elif "caches" in p_lower or "cache" in p_lower or "_cacache" in p_lower:
        return "Browser & App Caches", "badge-cache"
    elif "application support" in p_lower or ".config" in p_lower or "claude" in p_lower or "discord" in p_lower:
        return "Application Data", "badge-app"
    elif any(k in p_lower for k in ["downloads", "movies", "pictures", "music", "photos"]):
        return "Media & Downloads", "badge-media"
    elif "tmp" in p_lower or "logs" in p_lower or "diagnostics" in p_lower:
        return "System & Temp", "badge-system"
    else:
        return "Other Storage", "badge-other"


def get_folder_size_bytes(path, timeout=3.0):
    """Calculate directory size in bytes using du -sk with robust parsing."""
    if not os.path.exists(path) or os.path.islink(path):
        return 0
    try:
        res = subprocess.run(["du", "-sk", path], capture_output=True, text=True, timeout=timeout)
        for line in reversed(res.stdout.splitlines()):
            parts = line.strip().split()
            if parts and parts[0].isdigit():
                return int(parts[0]) * 1024
    except Exception:
        pass
    return 0


def scan_large_files(threshold_mb=LARGE_FILE_THRESHOLD_MB, max_files=100):
    """Scan for large files using macOS Spotlight index (mdfind) with fallback scanning."""
    threshold_bytes = threshold_mb * 1024 * 1024
    large_files = []
    
    # Fast path: use mdfind
    try:
        cmd = [
            "mdfind",
            f"kMDItemFSSize >= {threshold_bytes} && kMDItemContentType != 'com.apple.application-bundle'",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
        if res.returncode == 0 and res.stdout:
            for line in res.stdout.strip().splitlines():
                path = line.strip()
                if not path or path.startswith("/Volumes/") or path.startswith("/System/"):
                    continue
                try:
                    stat = os.lstat(path)
                    if not os.path.islink(path) and stat.st_size >= threshold_bytes:
                        cat_name, cat_badge = get_file_category(path)
                        mtime = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d %H:%M")
                        large_files.append({
                            "name": os.path.basename(path),
                            "path": path,
                            "size": format_bytes(stat.st_size),
                            "size_bytes": stat.st_size,
                            "category": cat_name,
                            "badge": cat_badge,
                            "modified": mtime,
                        })
                except (PermissionError, FileNotFoundError, OSError):
                    continue
    except Exception:
        pass
        
    # Also check ~/.lume and ~/tmp specifically if missed by spotlight
    special_dirs = [os.path.join(HOME, ".lume"), os.path.join(HOME, "tmp")]
    for s_dir in special_dirs:
        if os.path.exists(s_dir):
            try:
                for root, _, files in os.walk(s_dir):
                    for f in files:
                        p = os.path.join(root, f)
                        try:
                            st = os.lstat(p)
                            if st.st_size >= threshold_bytes and not any(x["path"] == p for x in large_files):
                                cat_name, cat_badge = get_file_category(p)
                                mtime = datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")
                                large_files.append({
                                    "name": f,
                                    "path": p,
                                    "size": format_bytes(st.st_size),
                                    "size_bytes": st.st_size,
                                    "category": cat_name,
                                    "badge": cat_badge,
                                    "modified": mtime,
                                })
                        except OSError:
                            continue
            except OSError:
                continue

    large_files.sort(key=lambda x: x["size_bytes"], reverse=True)
    return large_files[:max_files]


def scan_large_folders(threshold_mb=LARGE_FOLDER_THRESHOLD_MB, filter_patterns=None, max_folders=100, candidate_large_files=None):
    """
    Scan for large directories exceeding threshold_mb concurrently.
    Filters out obvious macOS system, application, and protected directories.
    """
    threshold_bytes = threshold_mb * 1024 * 1024
    if filter_patterns is None:
        filter_patterns = [r["pattern"] for r in DEFAULT_FILTER_RULES]
        
    candidate_paths = set()

    # 1. Primary user home directories
    if os.path.exists(HOME):
        try:
            for item in os.listdir(HOME):
                p = os.path.join(HOME, item)
                if os.path.isdir(p) and not os.path.islink(p) and not is_folder_filtered(p, filter_patterns):
                    candidate_paths.add(p)
        except OSError:
            pass

    # 2. Key high-density subdirectories in ~/Library
    lib_dir = os.path.join(HOME, "Library")
    for sub in ["Application Support", "Caches", "Developer"]:
        p = os.path.join(lib_dir, sub)
        if os.path.exists(p) and not is_folder_filtered(p, filter_patterns):
            try:
                for item in os.listdir(p):
                    subp = os.path.join(p, item)
                    if os.path.isdir(subp) and not os.path.islink(subp) and not is_folder_filtered(subp, filter_patterns):
                        candidate_paths.add(subp)
            except OSError:
                pass

    # 3. Developer & local storage subdirectories
    for d in [os.path.join(HOME, "workspaces"), os.path.join(HOME, "Projects"), os.path.join(HOME, ".local", "share"), os.path.join(HOME, ".cache")]:
        if os.path.exists(d) and not is_folder_filtered(d, filter_patterns):
            try:
                for item in os.listdir(d):
                    subp = os.path.join(d, item)
                    if os.path.isdir(subp) and not os.path.islink(subp) and not is_folder_filtered(subp, filter_patterns):
                        candidate_paths.add(subp)
            except OSError:
                pass

    # 4. Containing folders from large files
    if candidate_large_files:
        for f in candidate_large_files:
            fpath = f.get("path")
            if fpath:
                parent = os.path.dirname(fpath)
                if parent and os.path.exists(parent) and not is_folder_filtered(parent, filter_patterns):
                    candidate_paths.add(parent)

    # 5. Global candidate locations
    for global_path in ["/tmp", "/private/tmp", "/Users/Shared"]:
        if os.path.exists(global_path) and not is_folder_filtered(global_path, filter_patterns):
            candidate_paths.add(global_path)

    # Size candidate folders concurrently
    def _size_worker(path):
        return path, get_folder_size_bytes(path, timeout=3.0)

    large_folders = []
    with ThreadPoolExecutor(max_workers=16) as executor:
        for p, sz in executor.map(_size_worker, list(candidate_paths)):
            if sz >= threshold_bytes:
                cat_name, cat_badge = get_folder_category(p)
                large_folders.append({
                    "name": os.path.basename(p) if os.path.basename(p) else p,
                    "path": p,
                    "size": format_bytes(sz),
                    "size_bytes": sz,
                    "category": cat_name,
                    "badge": cat_badge,
                })

    large_folders.sort(key=lambda x: x["size_bytes"], reverse=True)
    return large_folders[:max_folders]


def scan_top_directories():
    """Get size summary of prominent directories in user home using fast concurrent 1-depth scan."""
    top_candidates = [
        os.path.join(HOME, "workspaces"),
        os.path.join(HOME, "Library"),
        os.path.join(HOME, "Applications"),
        os.path.join(HOME, ".lmstudio"),
        os.path.join(HOME, ".lume"),
        os.path.join(HOME, ".local"),
        os.path.join(HOME, ".cache"),
        os.path.join(HOME, ".android"),
        os.path.join(HOME, ".gradle"),
        os.path.join(HOME, "docker"),
        os.path.join(HOME, ".npm"),
        os.path.join(HOME, "Downloads"),
        os.path.join(HOME, "Pictures"),
        os.path.join(HOME, "Movies"),
    ]
    
    def _size_candidate(d):
        if os.path.exists(d):
            bytes_size = get_folder_size_bytes(d, timeout=2.0)
            if bytes_size > 0:
                return {
                    "name": os.path.basename(d) if os.path.basename(d) else d,
                    "path": d,
                    "size": format_bytes(bytes_size),
                    "size_bytes": bytes_size,
                }
        return None

    dir_stats = []
    with ThreadPoolExecutor(max_workers=14) as executor:
        for res in executor.map(_size_candidate, top_candidates):
            if res:
                dir_stats.append(res)
                
    dir_stats.sort(key=lambda x: x["size_bytes"], reverse=True)
    return dir_stats


def enforce_retention(reports_dir=REPORTS_DIR, days=RETENTION_DAYS):
    """Remove HTML reports older than specified days."""
    if not os.path.exists(reports_dir):
        return []
    
    cutoff = datetime.now() - timedelta(days=days)
    purged = []
    for filepath in glob.glob(os.path.join(reports_dir, "disk_report_*.html")):
        try:
            mtime = datetime.fromtimestamp(os.path.getmtime(filepath))
            if mtime < cutoff:
                os.remove(filepath)
                purged.append(os.path.basename(filepath))
        except OSError:
            pass
    return purged


def get_filter_rules_for_display(active_filter_patterns):
    """Build structured filter rules with categories and explanations for the HTML report."""
    display_rules = []
    default_lookup = {r["pattern"]: r for r in DEFAULT_FILTER_RULES}
    
    for pat in active_filter_patterns:
        if pat in default_lookup:
            display_rules.append(default_lookup[pat])
        else:
            # Custom user rule
            display_rules.append({
                "pattern": pat,
                "category": "User-Defined Exclusion",
                "reason": "Custom directory path or pattern configured by user in group_vars/all.yml.",
            })
            
    # Group by category
    categories = {}
    for rule in display_rules:
        cat = rule["category"]
        if cat not in categories:
            categories[cat] = []
        categories[cat].append(rule)
        
    return categories


def scan_brew_upgrades(timeout=15):
    """Scan for outdated Homebrew formulae and greedy casks with target versions."""
    if not shutil.which("brew"):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            ["brew", "outdated", "--greedy", "--json=v2"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = res.stdout
        idx = out.find("{")
        if idx != -1:
            data = json.loads(out[idx:])
            for f in data.get("formulae", []):
                inst = ", ".join(f.get("installed_versions", [])) or "Installed"
                curr = f.get("current_version", "Latest")
                name = f.get("name", "Unknown")
                pinned = f.get("pinned", False)
                upgrades.append({
                    "name": name,
                    "manager": "Homebrew Formula",
                    "badge": "badge-brew",
                    "installed_version": inst,
                    "latest_version": curr,
                    "pinned": pinned,
                    "action_cmd": f"brew upgrade {name}",
                })
            for c in data.get("casks", []):
                inst = c.get("installed_version", "Installed")
                curr = c.get("current_version", "Latest")
                raw_name = c.get("name")
                token = c.get("token") or "cask"
                display_name = (raw_name[0] if isinstance(raw_name, list) and raw_name else raw_name) or token
                upgrades.append({
                    "name": display_name,
                    "manager": "Homebrew Cask",
                    "badge": "badge-cask",
                    "installed_version": inst,
                    "latest_version": curr,
                    "pinned": False,
                    "action_cmd": f"brew upgrade --cask {token}",
                })
    except Exception:
        pass
    return upgrades


def scan_mas_upgrades(timeout=10):
    """Scan for outdated Mac App Store applications with target versions."""
    if not shutil.which("mas"):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            ["mas", "outdated"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.strip().splitlines():
                m = re.match(r"^\s*(\d+)\s+(.+?)\s+\(([^)]+?)\s*->\s*([^)]+?)\)\s*$", line)
                if m:
                    app_id, name, cur_v, new_v = m.groups()
                    upgrades.append({
                        "name": f"{name.strip()} (ID: {app_id.strip()})",
                        "manager": "Mac App Store",
                        "badge": "badge-mas",
                        "installed_version": cur_v.strip(),
                        "latest_version": new_v.strip(),
                        "pinned": False,
                        "action_cmd": f"mas upgrade {app_id.strip()}",
                    })
    except Exception:
        pass
    return upgrades


def scan_npm_upgrades(timeout=10):
    """Scan for outdated global npm packages with target versions."""
    if not shutil.which("npm"):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            ["npm", "outdated", "-g", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = res.stdout.strip()
        idx = out.find("{")
        if idx != -1:
            data = json.loads(out[idx:])
            for pkg, info in data.items():
                if isinstance(info, dict):
                    upgrades.append({
                        "name": pkg,
                        "manager": "npm Global",
                        "badge": "badge-npm",
                        "installed_version": info.get("current", "Unknown"),
                        "latest_version": info.get("latest", info.get("wanted", "Latest")),
                        "pinned": False,
                        "action_cmd": f"npm update -g {pkg}",
                    })
    except Exception:
        pass
    return upgrades


def scan_pnpm_upgrades(timeout=10):
    """Scan for outdated global pnpm packages with target versions."""
    if not shutil.which("pnpm"):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            ["pnpm", "outdated", "-g", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = res.stdout.strip()
        idx = out.find("{")
        if idx != -1:
            data = json.loads(out[idx:])
            for pkg, info in data.items():
                if isinstance(info, dict):
                    upgrades.append({
                        "name": pkg,
                        "manager": "pnpm Global",
                        "badge": "badge-pnpm",
                        "installed_version": info.get("current", "Unknown"),
                        "latest_version": info.get("latest", info.get("wanted", "Latest")),
                        "pinned": False,
                        "action_cmd": f"pnpm update -g {pkg}",
                    })
    except Exception:
        pass
    return upgrades


def scan_pipx_upgrades(timeout=15):
    """Scan for outdated pipx packages with target versions."""
    if not shutil.which("pipx"):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            ["pipx", "list", "--json"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if res.returncode == 0 and res.stdout.strip():
            data = json.loads(res.stdout)
            venvs = data.get("venvs", {})
            for pkg_name, pkg_data in venvs.items():
                main_pkg = pkg_data.get("metadata", {}).get("main_package", {})
                inst_ver = main_pkg.get("package_version", "Unknown")
                pinned = main_pkg.get("pinned", False)
                try:
                    pip_res = subprocess.run(
                        ["pipx", "runpip", pkg_name, "list", "--outdated", "--format=json"],
                        capture_output=True,
                        text=True,
                        timeout=min(timeout, 8),
                    )
                    if pip_res.returncode == 0 and pip_res.stdout.strip():
                        outdated = json.loads(pip_res.stdout)
                        for item in outdated:
                            if item.get("name", "").lower() == pkg_name.lower():
                                upgrades.append({
                                    "name": pkg_name,
                                    "manager": "Python pipx",
                                    "badge": "badge-pipx",
                                    "installed_version": item.get("version", inst_ver),
                                    "latest_version": item.get("latest_version", "Latest"),
                                    "pinned": pinned,
                                    "action_cmd": f"pipx upgrade {pkg_name}",
                                })
                except Exception:
                    pass
    except Exception:
        pass
    return upgrades


def scan_uv_upgrades(timeout=10):
    """Scan for uv-managed tools."""
    if not shutil.which("uv"):
        return []
    return []


def scan_msupdate_upgrades(timeout=10):
    """Scan for outdated Microsoft apps via MAU CLI."""
    msupdate_path = "/Library/Application Support/Microsoft/MAU2.0/Microsoft AutoUpdate.app/Contents/MacOS/msupdate"
    if not os.path.exists(msupdate_path):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            [msupdate_path, "--list"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = res.stdout.strip()
        if out and "No updates available" not in out:
            for line in out.splitlines():
                line_str = line.strip()
                if line_str and not line_str.startswith("Checking") and not line_str.startswith("Microsoft AutoUpdate"):
                    upgrades.append({
                        "name": line_str,
                        "manager": "Microsoft AutoUpdate",
                        "badge": "badge-app",
                        "installed_version": "Installed",
                        "latest_version": "Available Update",
                        "pinned": False,
                        "action_cmd": "msupdate --install",
                    })
    except Exception:
        pass
    return upgrades


def scan_system_upgrades(timeout=15):
    """Scan for available macOS system updates via softwareupdate -l."""
    if not shutil.which("softwareupdate"):
        return []
    upgrades = []
    try:
        res = subprocess.run(
            ["softwareupdate", "-l"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        out = res.stdout + "\n" + res.stderr
        if "No new software available" not in out:
            matches = re.findall(r"\*\s*([^\n\r]+)(?:\n\t([^\n\r]+))?", out)
            for title, desc in matches:
                title_clean = title.strip()
                if not title_clean or "Finding available software" in title_clean:
                    continue
                version_str = "Available Update"
                if desc:
                    version_str = desc.strip()
                upgrades.append({
                    "name": title_clean,
                    "manager": "macOS Apple System",
                    "badge": "badge-system",
                    "installed_version": "Current OS",
                    "latest_version": version_str,
                    "pinned": False,
                    "action_cmd": "softwareupdate -ia",
                })
    except Exception:
        pass
    return upgrades


def scan_all_upgrades(timeout=15):
    """Run all software upgrade scanners concurrently."""
    scanners = [
        scan_brew_upgrades,
        scan_mas_upgrades,
        scan_npm_upgrades,
        scan_pnpm_upgrades,
        scan_pipx_upgrades,
        scan_uv_upgrades,
        scan_msupdate_upgrades,
        scan_system_upgrades,
    ]
    all_upgrades = []
    with ThreadPoolExecutor(max_workers=len(scanners)) as executor:
        futures = [executor.submit(s, timeout=timeout) for s in scanners]
        for f in futures:
            try:
                res = f.result()
                if res:
                    all_upgrades.extend(res)
            except Exception:
                pass
    return all_upgrades


def generate_html(disk_stats, large_files, large_folders, top_dirs, filtered_categories, timestamp_str, folder_threshold_mb=LARGE_FOLDER_THRESHOLD_MB, file_threshold_mb=LARGE_FILE_THRESHOLD_MB, upgrades=None):
    """Render the standalone interactive HTML document with storage analytics, software upgrade stats, and interactive path copy modal."""
    
    # Calculate upgrade statistics
    total_upgrades = len(upgrades) if upgrades else 0
    brew_count = sum(1 for u in (upgrades or []) if "Homebrew" in u.get("manager", ""))
    mas_count = sum(1 for u in (upgrades or []) if "Mac App Store" in u.get("manager", ""))
    node_count = sum(1 for u in (upgrades or []) if "npm" in u.get("manager", "") or "pnpm" in u.get("manager", ""))
    py_count = sum(1 for u in (upgrades or []) if "pipx" in u.get("manager", "") or "uv" in u.get("manager", ""))
    sys_count = sum(1 for u in (upgrades or []) if "System" in u.get("manager", "") or "Microsoft" in u.get("manager", ""))

    upgrade_chips = f"""
    <div class="upgrade-summary-chips">
        <span class="chip {'chip-alert' if total_upgrades > 0 else ''}">Total Upgrades: <strong>{total_upgrades}</strong></span>
        <span class="chip">🍺 Homebrew: <strong>{brew_count}</strong></span>
        <span class="chip">🍎 Mac App Store: <strong>{mas_count}</strong></span>
        <span class="chip">📦 Node (npm/pnpm): <strong>{node_count}</strong></span>
        <span class="chip">🐍 Python (pipx/uv): <strong>{py_count}</strong></span>
        <span class="chip">🛡️ macOS &amp; Standalone: <strong>{sys_count}</strong></span>
    </div>
    """

    # Render software upgrades rows
    upgrade_rows = ""
    if upgrades:
        for u in upgrades:
            pinned_html = ' <span class="badge badge-pinned">Pinned</span>' if u.get('pinned') else ''
            action_cmd = u.get('action_cmd', 'make update')
            safe_action_cmd = html.escape(action_cmd, quote=True)
            safe_name = html.escape(str(u['name']))
            upgrade_rows += f"""
            <tr>
                <td class="filename"><strong>📦 {safe_name}</strong>{pinned_html}</td>
                <td><span class="badge {u.get('badge', 'badge-other')}">{html.escape(str(u['manager']))}</span></td>
                <td><span class="version-old">{html.escape(str(u['installed_version']))}</span></td>
                <td>
                    <span class="version-old">{html.escape(str(u['installed_version']))}</span>
                    <span class="version-arrow">➔</span>
                    <span class="version-new">{html.escape(str(u['latest_version']))}</span>
                </td>
                <td>
                    <div class="code-copy-wrapper" onclick="copySnippet(this, '{safe_action_cmd}')" title="Click to copy upgrade command">
                        <code class="action-code">{safe_action_cmd}</code>
                        <button class="inline-copy-icon" type="button" aria-label="Copy command">📋</button>
                    </div>
                </td>
            </tr>
            """
    else:
        upgrade_rows = f"""
        <tr>
            <td colspan="5" style="text-align: center; color: var(--accent-green); padding: 2rem; font-weight: 500;">
                ✨ All software and package managers are up to date! No pending upgrades detected.
            </td>
        </tr>
        """

    # Render large folders rows
    folder_rows = ""
    if large_folders:
        for f in large_folders:
            safe_path = html.escape(str(f['path']), quote=True)
            safe_name = html.escape(str(f['name']), quote=True)
            safe_cat = html.escape(str(f['category']), quote=True)
            folder_rows += f"""
            <tr>
                <td class="filename"><strong>📁 {html.escape(str(f['name']))}</strong></td>
                <td><span class="badge {f['badge']}">{html.escape(str(f['category']))}</span></td>
                <td class="filesize" data-bytes="{f['size_bytes']}">{f['size']}</td>
                <td>
                    <div class="filepath" data-full-path="{safe_path}" data-name="{safe_name}" data-category="{safe_cat}" data-size="{f['size']}" data-type="folder" onclick="handlePathClick(this)" title="Click to view full path &amp; copy">
                        <span class="path-text">{html.escape(str(f['path']))}</span>
                        <button class="path-copy-btn" type="button" onclick="handleInlineCopy(event, '{safe_path}')" title="Copy full path">📋</button>
                    </div>
                </td>
            </tr>
            """
    else:
        folder_rows = f"""
        <tr>
            <td colspan="4" style="text-align: center; color: var(--text-muted); padding: 2rem;">
                No large folders detected exceeding {folder_threshold_mb} MB (outside excluded paths).
            </td>
        </tr>
        """

    # Render large files rows
    file_rows = ""
    if large_files:
        for f in large_files:
            safe_path = html.escape(str(f['path']), quote=True)
            safe_name = html.escape(str(f['name']), quote=True)
            safe_cat = html.escape(str(f['category']), quote=True)
            safe_mod = html.escape(str(f['modified']), quote=True)
            file_rows += f"""
            <tr>
                <td class="filename"><strong>📄 {html.escape(str(f['name']))}</strong></td>
                <td><span class="badge {f['badge']}">{html.escape(str(f['category']))}</span></td>
                <td class="filesize" data-bytes="{f['size_bytes']}">{f['size']}</td>
                <td class="filetime">{f['modified']}</td>
                <td>
                    <div class="filepath" data-full-path="{safe_path}" data-name="{safe_name}" data-category="{safe_cat}" data-size="{f['size']}" data-modified="{safe_mod}" data-type="file" onclick="handlePathClick(this)" title="Click to view full path &amp; copy">
                        <span class="path-text">{html.escape(str(f['path']))}</span>
                        <button class="path-copy-btn" type="button" onclick="handleInlineCopy(event, '{safe_path}')" title="Copy full path">📋</button>
                    </div>
                </td>
            </tr>
            """
    else:
        file_rows = f"""
        <tr>
            <td colspan="5" style="text-align: center; color: var(--text-muted); padding: 2rem;">
                No large files detected exceeding {file_threshold_mb} MB.
            </td>
        </tr>
        """

    # Prominent directories cards
    dir_cards = ""
    for d in top_dirs:
        safe_path = html.escape(str(d['path']), quote=True)
        safe_name = html.escape(str(d['name']), quote=True)
        dir_cards += f"""
        <div class="dir-item" data-full-path="{safe_path}" data-name="{safe_name}" data-category="Prominent Directory" data-size="{d['size']}" data-type="folder" onclick="handlePathClick(this)" title="Click to view full path &amp; copy">
            <div class="dir-name">{html.escape(str(d['name']))}</div>
            <div class="dir-size">{d['size']}</div>
        </div>
        """

    # Filtered exclusions sections
    exclusion_cards = ""
    for cat_name, rules in filtered_categories.items():
        rules_html = ""
        for r in rules:
            pat_display = r['pattern'].replace("{{ user_home }}", "~").replace("$HOME", "~")
            rules_html += f"""
            <div class="exclusion-row">
                <code class="exclusion-pattern">{html.escape(pat_display)}</code>
                <span class="exclusion-reason">{html.escape(r['reason'])}</span>
            </div>
            """
        exclusion_cards += f"""
        <div class="exclusion-card">
            <h4>{html.escape(cat_name)}</h4>
            <div class="exclusion-list">
                {rules_html}
            </div>
        </div>
        """

    html_content = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>macOS Storage, Upgrades &amp; Maintenance Report - {timestamp_str}</title>
    <style>
        :root {{
            --bg-color: #0f172a;
            --card-bg: #1e293b;
            --card-bg-light: #243248;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
            --accent: #38bdf8;
            --accent-green: #4ade80;
            --accent-orange: #fb923c;
            --accent-purple: #c084fc;
            --accent-red: #f87171;
            --border: #334155;
            --border-highlight: #475569;
            --table-hover: #33415566;
        }}
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        body {{
            font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
            background-color: var(--bg-color);
            color: var(--text-main);
            padding: 2rem;
            line-height: 1.5;
        }}
        .container {{ max-width: 1350px; margin: 0 auto; }}
        header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 2rem;
            border-bottom: 1px solid var(--border);
            padding-bottom: 1.25rem;
        }}
        h1 {{ font-size: 1.75rem; font-weight: 700; color: #fff; }}
        .timestamp {{ color: var(--text-muted); font-size: 0.9rem; margin-top: 0.25rem; }}
        
        .grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
            gap: 1.25rem;
            margin-bottom: 2rem;
        }}
        .card {{
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 1.25rem;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
        }}
        .card h3 {{ font-size: 0.82rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 0.5rem; }}
        .card .value {{ font-size: 1.65rem; font-weight: 700; color: #fff; }}
        
        .progress-container {{
            margin-top: 0.75rem;
            background: #334155;
            border-radius: 9999px;
            height: 10px;
            overflow: hidden;
        }}
        .progress-bar {{
            height: 100%;
            border-radius: 9999px;
            background: linear-gradient(90deg, #38bdf8, #818cf8);
        }}
        
        .section-header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin: 2rem 0 1rem 0;
        }}
        .section-title {{ font-size: 1.25rem; font-weight: 600; color: #f1f5f9; }}
        
        .dir-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fill, minmax(200px, 1fr));
            gap: 0.75rem;
            margin-bottom: 2rem;
        }}
        .dir-item {{
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 0.75rem 1rem;
            display: flex;
            justify-content: space-between;
            align-items: center;
            cursor: pointer;
            transition: border-color 0.2s, background-color 0.2s;
        }}
        .dir-item:hover {{
            border-color: var(--accent);
            background: var(--card-bg-light);
        }}
        .dir-name {{ font-weight: 600; font-size: 0.9rem; color: var(--accent); }}
        .dir-size {{ font-weight: 700; font-size: 0.9rem; color: #fff; }}
        
        .table-controls {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 1rem;
            gap: 1rem;
        }}
        .search-box {{
            flex: 1;
            background: var(--card-bg);
            border: 1px solid var(--border);
            color: #fff;
            padding: 0.65rem 1.1rem;
            border-radius: 8px;
            font-size: 0.9rem;
            outline: none;
            transition: border-color 0.2s;
        }}
        .search-box:focus {{ border-color: var(--accent); box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.2); }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            overflow: hidden;
            font-size: 0.9rem;
            margin-bottom: 2.5rem;
        }}
        th, td {{ padding: 0.8rem 1.1rem; text-align: left; border-bottom: 1px solid var(--border); vertical-align: middle; }}
        th {{ background: #0f172a; color: var(--text-muted); font-weight: 600; cursor: pointer; user-select: none; }}
        th:hover {{ color: var(--accent); }}
        tr:hover {{ background: var(--table-hover); }}
        
        .badge {{
            display: inline-block;
            padding: 0.25rem 0.65rem;
            border-radius: 6px;
            font-size: 0.75rem;
            font-weight: 600;
        }}
        .badge-brew {{ background: #d9770633; color: #fbbf24; border: 1px solid #d9770666; }}
        .badge-cask {{ background: #05966933; color: #34d399; border: 1px solid #05966966; }}
        .badge-mas {{ background: #0284c733; color: #38bdf8; border: 1px solid #0284c766; }}
        .badge-npm {{ background: #dc262633; color: #f87171; border: 1px solid #dc262666; }}
        .badge-pnpm {{ background: #ea580c33; color: #fb923c; border: 1px solid #ea580c66; }}
        .badge-pipx {{ background: #2563eb33; color: #60a5fa; border: 1px solid #2563eb66; }}
        .badge-uv {{ background: #9333ea33; color: #c084fc; border: 1px solid #9333ea66; }}
        .badge-pinned {{ background: #e11d4833; color: #fb7185; border: 1px solid #e11d4866; font-size: 0.7rem; }}
        .badge-vm {{ background: #7c3aed33; color: #c084fc; border: 1px solid #7c3aed66; }}
        .badge-archive {{ background: #ea580c33; color: #fb923c; border: 1px solid #ea580c66; }}
        .badge-media {{ background: #0284c733; color: #38bdf8; border: 1px solid #0284c766; }}
        .badge-ai {{ background: #db277733; color: #f472b6; border: 1px solid #db277766; }}
        .badge-dev {{ background: #16a34a33; color: #4ade80; border: 1px solid #16a34a66; }}
        .badge-app {{ background: #2563eb33; color: #60a5fa; border: 1px solid #2563eb66; }}
        .badge-cache {{ background: #ca8a0433; color: #facc15; border: 1px solid #ca8a0466; }}
        .badge-system {{ background: #4f46e533; color: #a5b4fc; border: 1px solid #4f46e566; }}
        .badge-other {{ background: #47556933; color: #94a3b8; border: 1px solid #47556966; }}
        
        .filesize {{ font-weight: 700; color: #fff; }}
        .filetime {{ color: var(--text-muted); font-size: 0.82rem; }}
        
        .filepath {{
            color: var(--text-muted);
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.82rem;
            max-width: 520px;
            display: inline-flex;
            align-items: center;
            justify-content: space-between;
            gap: 0.5rem;
            cursor: pointer;
            padding: 0.25rem 0.5rem;
            border-radius: 6px;
            background: rgba(15, 23, 42, 0.4);
            border: 1px solid transparent;
            transition: all 0.15s ease;
        }}
        .filepath:hover {{
            color: var(--accent);
            background: rgba(56, 189, 248, 0.1);
            border-color: rgba(56, 189, 248, 0.3);
        }}
        .path-text {{
            overflow: hidden;
            text-overflow: ellipsis;
            white-space: nowrap;
            flex: 1;
        }}
        .path-copy-btn {{
            background: transparent;
            border: none;
            color: var(--text-muted);
            cursor: pointer;
            font-size: 0.85rem;
            padding: 0.15rem 0.3rem;
            border-radius: 4px;
            opacity: 0.6;
            transition: opacity 0.15s, color 0.15s, background 0.15s;
            display: inline-flex;
            align-items: center;
            justify-content: center;
        }}
        .filepath:hover .path-copy-btn {{
            opacity: 1;
            color: var(--accent);
        }}
        .path-copy-btn:hover {{
            background: rgba(56, 189, 248, 0.2);
            transform: scale(1.1);
        }}

        .code-copy-wrapper {{
            display: inline-flex;
            align-items: center;
            gap: 0.4rem;
            cursor: pointer;
            padding: 0.15rem 0.35rem;
            border-radius: 4px;
            transition: background 0.15s;
        }}
        .code-copy-wrapper:hover {{
            background: rgba(56, 189, 248, 0.1);
        }}
        .inline-copy-icon {{
            background: none;
            border: none;
            cursor: pointer;
            font-size: 0.75rem;
            opacity: 0.5;
            padding: 0;
        }}
        .code-copy-wrapper:hover .inline-copy-icon {{
            opacity: 1;
        }}
        
        .version-old {{ color: var(--text-muted); font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace; font-size: 0.85rem; }}
        .version-arrow {{ color: var(--accent); font-weight: 700; margin: 0 0.4rem; }}
        .version-new {{ color: var(--accent-green); font-weight: 700; font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace; font-size: 0.85rem; }}
        .action-code {{ font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, monospace; font-size: 0.8rem; background: rgba(15, 23, 42, 0.7); border: 1px solid var(--border); padding: 0.2rem 0.5rem; border-radius: 4px; color: var(--accent); }}
        .upgrade-summary-chips {{ display: flex; flex-wrap: wrap; gap: 0.5rem; margin-bottom: 1rem; }}
        .chip {{ background: var(--card-bg); border: 1px solid var(--border); padding: 0.3rem 0.75rem; border-radius: 9999px; font-size: 0.8rem; color: var(--text-muted); }}
        .chip strong {{ color: #fff; }}
        .chip-alert {{ border-color: #f8717166; background: #f871711a; color: #fca5a5; }}

        /* Purposeful Exclusions Callout Container */
        .callout-container {{
            background: rgba(30, 41, 59, 0.7);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 1.5rem;
            margin-top: 1rem;
            margin-bottom: 3rem;
        }}
        .callout-header {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 1.25rem;
            border-bottom: 1px solid var(--border);
            padding-bottom: 0.75rem;
        }}
        .callout-title {{
            font-size: 1.15rem;
            font-weight: 700;
            color: #f8fafc;
            display: flex;
            align-items: center;
            gap: 0.5rem;
        }}
        .callout-badge {{
            background: #0284c733;
            color: #38bdf8;
            font-size: 0.8rem;
            font-weight: 600;
            padding: 0.2rem 0.6rem;
            border-radius: 6px;
            border: 1px solid #0284c766;
        }}
        .callout-description {{
            color: var(--text-muted);
            font-size: 0.9rem;
            margin-bottom: 1.5rem;
            line-height: 1.6;
        }}
        .exclusion-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(360px, 1fr));
            gap: 1.25rem;
        }}
        .exclusion-card {{
            background: var(--card-bg-light);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem;
        }}
        .exclusion-card h4 {{
            font-size: 0.9rem;
            color: var(--accent);
            margin-bottom: 0.75rem;
            text-transform: uppercase;
            letter-spacing: 0.05em;
        }}
        .exclusion-list {{
            display: flex;
            flex-direction: column;
            gap: 0.6rem;
        }}
        .exclusion-row {{
            display: flex;
            flex-direction: column;
            gap: 0.15rem;
            padding-bottom: 0.5rem;
            border-bottom: 1px solid rgba(51, 65, 85, 0.6);
        }}
        .exclusion-row:last-child {{
            border-bottom: none;
            padding-bottom: 0;
        }}
        .exclusion-pattern {{
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.8rem;
            color: #facc15;
            background: rgba(15, 23, 42, 0.6);
            padding: 0.15rem 0.4rem;
            border-radius: 4px;
            display: inline-block;
            width: fit-content;
        }}
        .exclusion-reason {{
            font-size: 0.8rem;
            color: var(--text-muted);
            line-height: 1.4;
        }}
        .callout-footer {{
            margin-top: 1.25rem;
            padding-top: 1rem;
            border-top: 1px solid var(--border);
            font-size: 0.85rem;
            color: var(--text-muted);
        }}
        .callout-footer code {{
            background: rgba(15, 23, 42, 0.8);
            color: var(--accent-green);
            padding: 0.15rem 0.4rem;
            border-radius: 4px;
            font-size: 0.8rem;
        }}

        /* Modal Overlay & Dialog */
        .modal-overlay {{
            position: fixed;
            inset: 0;
            background: rgba(15, 23, 42, 0.8);
            backdrop-filter: blur(6px);
            -webkit-backdrop-filter: blur(6px);
            z-index: 9999;
            display: flex;
            align-items: center;
            justify-content: center;
            padding: 1.5rem;
            opacity: 0;
            pointer-events: none;
            transition: opacity 0.2s ease-in-out;
        }}
        .modal-overlay.active {{
            opacity: 1;
            pointer-events: auto;
        }}
        .modal-dialog {{
            background: var(--card-bg);
            border: 1px solid var(--border-highlight);
            border-radius: 14px;
            width: 100%;
            max-width: 680px;
            box-shadow: 0 25px 50px -12px rgba(0, 0, 0, 0.7);
            overflow: hidden;
            transform: scale(0.95) translateY(10px);
            transition: transform 0.2s ease-in-out;
        }}
        .modal-overlay.active .modal-dialog {{
            transform: scale(1) translateY(0);
        }}
        .modal-header {{
            display: flex;
            align-items: center;
            justify-content: space-between;
            padding: 1.25rem 1.5rem;
            border-bottom: 1px solid var(--border);
            background: rgba(15, 23, 42, 0.4);
        }}
        .modal-title {{
            font-size: 1.1rem;
            font-weight: 700;
            color: #fff;
            display: flex;
            align-items: center;
            gap: 0.5rem;
        }}
        .modal-close-btn {{
            background: transparent;
            border: none;
            color: var(--text-muted);
            font-size: 1.5rem;
            line-height: 1;
            cursor: pointer;
            padding: 0.2rem 0.5rem;
            border-radius: 6px;
            transition: color 0.15s, background 0.15s;
        }}
        .modal-close-btn:hover {{
            color: #fff;
            background: rgba(255, 255, 255, 0.1);
        }}
        .modal-body {{
            padding: 1.5rem;
            display: flex;
            flex-direction: column;
            gap: 1.25rem;
        }}
        .modal-meta-grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(130px, 1fr));
            gap: 0.75rem;
        }}
        .modal-meta-card {{
            background: var(--card-bg-light);
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 0.6rem 0.8rem;
        }}
        .modal-meta-label {{
            font-size: 0.75rem;
            color: var(--text-muted);
            text-transform: uppercase;
            letter-spacing: 0.05em;
            margin-bottom: 0.2rem;
        }}
        .modal-meta-val {{
            font-size: 0.9rem;
            font-weight: 600;
            color: #fff;
        }}
        .path-display-box {{
            background: #0b1120;
            border: 1px solid var(--border);
            border-radius: 8px;
            padding: 1rem;
            position: relative;
        }}
        .path-display-box label {{
            display: block;
            font-size: 0.75rem;
            color: var(--text-muted);
            text-transform: uppercase;
            letter-spacing: 0.05em;
            margin-bottom: 0.4rem;
        }}
        .path-display-content {{
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.85rem;
            color: var(--accent);
            word-break: break-all;
            white-space: pre-wrap;
            line-height: 1.5;
            user-select: all;
            max-height: 180px;
            overflow-y: auto;
        }}
        .modal-footer {{
            display: flex;
            justify-content: flex-end;
            align-items: center;
            gap: 0.75rem;
            padding: 1rem 1.5rem;
            border-top: 1px solid var(--border);
            background: rgba(15, 23, 42, 0.3);
        }}
        .btn {{
            padding: 0.6rem 1.2rem;
            border-radius: 8px;
            font-size: 0.88rem;
            font-weight: 600;
            cursor: pointer;
            display: inline-flex;
            align-items: center;
            gap: 0.5rem;
            transition: all 0.15s ease;
            border: 1px solid transparent;
        }}
        .btn-primary {{
            background: #0284c7;
            color: #fff;
            border-color: #0284c7;
        }}
        .btn-primary:hover {{
            background: #0369a1;
            border-color: #0369a1;
        }}
        .btn-primary.copied {{
            background: #16a34a !important;
            border-color: #16a34a !important;
        }}
        .btn-secondary {{
            background: transparent;
            color: var(--text-muted);
            border-color: var(--border);
        }}
        .btn-secondary:hover {{
            background: var(--card-bg-light);
            color: #fff;
        }}

        /* Floating Toast Notification */
        .toast-notification {{
            position: fixed;
            bottom: 2rem;
            right: 2rem;
            background: #1e293b;
            color: #fff;
            border: 1px solid var(--accent-green);
            box-shadow: 0 10px 15px -3px rgba(0, 0, 0, 0.5);
            padding: 0.8rem 1.25rem;
            border-radius: 8px;
            font-size: 0.88rem;
            display: flex;
            align-items: center;
            gap: 0.6rem;
            z-index: 10000;
            opacity: 0;
            transform: translateY(15px);
            transition: opacity 0.25s ease, transform 0.25s ease;
            pointer-events: none;
        }}
        .toast-notification.active {{
            opacity: 1;
            transform: translateY(0);
        }}
        
        footer {{
            margin-top: 3rem;
            text-align: center;
            color: var(--text-muted);
            font-size: 0.85rem;
            border-top: 1px solid var(--border);
            padding-top: 1.5rem;
        }}
    </style>
</head>
<body>
    <div class="container">
        <header>
            <div>
                <h1>🍎 MacBook Storage, Upgrades &amp; Maintenance Report</h1>
                <div class="timestamp">Generated on {timestamp_str} • Reports retained for {RETENTION_DAYS} days</div>
            </div>
        </header>

        <!-- Metric Summary Cards -->
        <div class="grid">
            <div class="card">
                <h3>Total SSD Capacity</h3>
                <div class="value">{disk_stats['total']}</div>
            </div>
            <div class="card">
                <h3>Used Space</h3>
                <div class="value" style="color: var(--accent-orange);">{disk_stats['used']} ({disk_stats['percent_used']}%)</div>
                <div class="progress-container">
                    <div class="progress-bar" style="width: {disk_stats['percent_used']}%;"></div>
                </div>
            </div>
            <div class="card">
                <h3>Free Available Space</h3>
                <div class="value" style="color: var(--accent-green);">{disk_stats['free']}</div>
            </div>
            <div class="card">
                <h3>Pending Upgrades</h3>
                <div class="value" style="color: {'var(--accent-red)' if total_upgrades > 0 else 'var(--accent-green)'};">{total_upgrades} updates</div>
                <div style="font-size: 0.78rem; color: var(--text-muted); margin-top: 0.35rem;">
                    {'Updates pending across package managers' if total_upgrades > 0 else 'All software up to date'}
                </div>
            </div>
            <div class="card">
                <h3>Large Folders Found</h3>
                <div class="value" style="color: var(--accent-purple);">{len(large_folders)} folders</div>
                <div style="font-size: 0.78rem; color: var(--text-muted); margin-top: 0.35rem;">Exceeding {folder_threshold_mb} MB</div>
            </div>
            <div class="card">
                <h3>Large Files Scanned</h3>
                <div class="value" style="color: var(--accent);">{len(large_files)} files</div>
                <div style="font-size: 0.78rem; color: var(--text-muted); margin-top: 0.35rem;">Exceeding {file_threshold_mb} MB</div>
            </div>
        </div>

        <!-- Available Software Upgrades Section -->
        <div class="section-header">
            <div class="section-title">🔄 Available Software Upgrades (What Needs Upgraded to What)</div>
        </div>
        {upgrade_chips}
        <div class="table-controls">
            <input type="text" id="filterUpgradesInput" class="search-box" placeholder="Filter upgrades by package name, manager, or version..." onkeyup="filterUpgradesTable()">
        </div>

        <table id="upgradesTable">
            <thead>
                <tr>
                    <th onclick="sortUpgradesTable(0)">Software / Package ⬍</th>
                    <th onclick="sortUpgradesTable(1)">Manager / Source ⬍</th>
                    <th onclick="sortUpgradesTable(2)">Current Version ⬍</th>
                    <th onclick="sortUpgradesTable(3)">Target Version ⬍</th>
                    <th onclick="sortUpgradesTable(4)">Upgrade Command / Action ⬍</th>
                </tr>
            </thead>
            <tbody>
                {upgrade_rows}
            </tbody>
        </table>

        <!-- Prominent Directories -->
        <div class="section-title">📂 Prominent Directories</div>
        <div class="dir-grid">
            {dir_cards}
        </div>

        <!-- Large Folders Section -->
        <div class="section-header">
            <div class="section-title">📁 Largest Folders on Disk (&gt;{folder_threshold_mb} MB)</div>
        </div>
        <div class="table-controls">
            <input type="text" id="filterFoldersInput" class="search-box" placeholder="Filter large folders by name, category, or path..." onkeyup="filterFoldersTable()">
        </div>

        <table id="foldersTable">
            <thead>
                <tr>
                    <th onclick="sortFoldersTable(0)">Folder Name ⬍</th>
                    <th onclick="sortFoldersTable(1)">Category ⬍</th>
                    <th onclick="sortFoldersTable(2)">Size ⬍</th>
                    <th onclick="sortFoldersTable(3)">Path ⬍</th>
                </tr>
            </thead>
            <tbody>
                {folder_rows}
            </tbody>
        </table>

        <!-- Large Files Section -->
        <div class="section-header">
            <div class="section-title">🔍 Largest Files on Disk (&gt;{file_threshold_mb} MB)</div>
        </div>
        <div class="table-controls">
            <input type="text" id="filterFilesInput" class="search-box" placeholder="Filter large files by filename, category, or path..." onkeyup="filterFilesTable()">
        </div>

        <table id="filesTable">
            <thead>
                <tr>
                    <th onclick="sortFilesTable(0)">Filename ⬍</th>
                    <th onclick="sortFilesTable(1)">Category ⬍</th>
                    <th onclick="sortFilesTable(2)">Size ⬍</th>
                    <th onclick="sortFilesTable(3)">Modified ⬍</th>
                    <th onclick="sortFilesTable(4)">Full Path ⬍</th>
                </tr>
            </thead>
            <tbody>
                {file_rows}
            </tbody>
        </table>

        <!-- Purposefully Filtered Exclusions Section -->
        <div class="callout-container">
            <div class="callout-header">
                <div class="callout-title">
                    <span>🛡️</span>
                    <span>Purposefully Filtered Locations (macOS System &amp; Application Exclusions)</span>
                </div>
                <span class="callout-badge">Safety &amp; Privacy Boundary</span>
            </div>
            <div class="callout-description">
                The folder scanner intentionally excludes predictable macOS system directories, installed application binaries, and privacy-protected locations to avoid noise, prevent permission hangs on macOS TCC subsystems, and focus your report on actionable user storage.
            </div>

            <div class="exclusion-grid">
                {exclusion_cards}
            </div>

            <div class="callout-footer">
                💡 <strong>Customization Tip:</strong> You can customize or add exclusion patterns anytime in <code>group_vars/all.yml</code> under <code>report_folder_filter_list</code> or adjust <code>large_folder_threshold_mb</code>.
            </div>
        </div>

        <!-- Interactive Full Path Modal -->
        <div id="pathModalOverlay" class="modal-overlay" onclick="handleOverlayClick(event)">
            <div id="pathModal" class="modal-dialog" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
                <div class="modal-header">
                    <div id="modalTitle" class="modal-title">
                        <span id="modalIcon">📁</span>
                        <span id="modalHeading">Full Path Details</span>
                    </div>
                    <button type="button" class="modal-close-btn" onclick="closeModal()" aria-label="Close modal">&times;</button>
                </div>
                <div class="modal-body">
                    <div class="modal-meta-grid">
                        <div class="modal-meta-card">
                            <div class="modal-meta-label">Item Name</div>
                            <div id="modalItemName" class="modal-meta-val">-</div>
                        </div>
                        <div class="modal-meta-card">
                            <div class="modal-meta-label">Size</div>
                            <div id="modalItemSize" class="modal-meta-val">-</div>
                        </div>
                        <div class="modal-meta-card">
                            <div class="modal-meta-label">Category</div>
                            <div id="modalItemCategory" class="modal-meta-val">-</div>
                        </div>
                        <div id="modalMetaModifiedBox" class="modal-meta-card" style="display: none;">
                            <div class="modal-meta-label">Modified</div>
                            <div id="modalItemModified" class="modal-meta-val">-</div>
                        </div>
                    </div>

                    <div class="path-display-box">
                        <label>Complete Untruncated Path</label>
                        <div id="modalPathContent" class="path-display-content"></div>
                    </div>
                </div>
                <div class="modal-footer">
                    <button type="button" class="btn btn-secondary" onclick="closeModal()">Close</button>
                    <button type="button" id="copyPathBtn" class="btn btn-primary" onclick="copyModalPath()">
                        <span>📋</span>
                        <span id="copyPathBtnText">Copy Full Path</span>
                    </button>
                </div>
            </div>
        </div>

        <!-- Copy Feedback Toast Notification -->
        <div id="toastNotification" class="toast-notification">
            <span>✅</span>
            <span id="toastMessage">Copied to clipboard!</span>
        </div>

        <footer>
            Generated by macOS Ansible Setup &amp; Maintenance Suite • Scheduled via macOS LaunchAgent
        </footer>
    </div>

    <script>
        let currentModalPath = "";
        let toastTimeout = null;

        function showToast(message) {{
            const toast = document.getElementById('toastNotification');
            const msgEl = document.getElementById('toastMessage');
            if (!toast || !msgEl) return;
            
            msgEl.textContent = message || "Copied to clipboard!";
            toast.classList.add('active');
            
            if (toastTimeout) clearTimeout(toastTimeout);
            toastTimeout = setTimeout(() => {{
                toast.classList.remove('active');
            }}, 2500);
        }}

        function copyText(text, successMessage) {{
            if (!text) return;
            if (navigator.clipboard && window.isSecureContext) {{
                navigator.clipboard.writeText(text).then(() => {{
                    showToast(successMessage || "Copied to clipboard!");
                }}).catch(() => {{
                    fallbackCopy(text, successMessage);
                }});
            }} else {{
                fallbackCopy(text, successMessage);
            }}
        }}

        function fallbackCopy(text, successMessage) {{
            const textArea = document.createElement("textarea");
            textArea.value = text;
            textArea.style.position = "fixed";
            textArea.style.left = "-999999px";
            textArea.style.top = "-999999px";
            document.body.appendChild(textArea);
            textArea.focus();
            textArea.select();
            try {{
                document.execCommand('copy');
                showToast(successMessage || "Copied to clipboard!");
            }} catch (err) {{
                console.error('Fallback copy failed', err);
            }}
            document.body.removeChild(textArea);
        }}

        function openPathModal(info) {{
            const overlay = document.getElementById('pathModalOverlay');
            if (!overlay) return;

            currentModalPath = info.path || "";
            document.getElementById('modalPathContent').textContent = currentModalPath;
            document.getElementById('modalItemName').textContent = info.name || "-";
            document.getElementById('modalItemSize').textContent = info.size || "-";
            document.getElementById('modalItemCategory').textContent = info.category || "-";

            const isFile = info.type === 'file';
            document.getElementById('modalIcon').textContent = isFile ? "📄" : "📁";
            document.getElementById('modalHeading').textContent = isFile ? "Full File Path" : "Full Folder Path";

            const modBox = document.getElementById('modalMetaModifiedBox');
            if (info.modified) {{
                document.getElementById('modalItemModified').textContent = info.modified;
                modBox.style.display = 'block';
            }} else {{
                modBox.style.display = 'none';
            }}

            const copyBtn = document.getElementById('copyPathBtn');
            const copyTextSpan = document.getElementById('copyPathBtnText');
            if (copyBtn && copyTextSpan) {{
                copyBtn.classList.remove('copied');
                copyTextSpan.textContent = "Copy Full Path";
            }}

            overlay.classList.add('active');
            document.body.style.overflow = 'hidden';
        }}

        function closeModal() {{
            const overlay = document.getElementById('pathModalOverlay');
            if (overlay) {{
                overlay.classList.remove('active');
            }}
            document.body.style.overflow = '';
        }}

        function handleOverlayClick(event) {{
            if (event.target === document.getElementById('pathModalOverlay')) {{
                closeModal();
            }}
        }}

        function handlePathClick(element) {{
            if (!element) return;
            openPathModal({{
                path: element.getAttribute('data-full-path') || element.textContent.trim(),
                name: element.getAttribute('data-name') || '',
                size: element.getAttribute('data-size') || '',
                category: element.getAttribute('data-category') || '',
                modified: element.getAttribute('data-modified') || '',
                type: element.getAttribute('data-type') || 'folder',
            }});
        }}

        function handleInlineCopy(event, path) {{
            event.stopPropagation();
            copyText(path, "Full path copied!");
        }}

        function copyModalPath() {{
            if (!currentModalPath) return;
            copyText(currentModalPath, "Full path copied!");
            
            const copyBtn = document.getElementById('copyPathBtn');
            const copyTextSpan = document.getElementById('copyPathBtnText');
            if (copyBtn && copyTextSpan) {{
                copyBtn.classList.add('copied');
                copyTextSpan.textContent = "Copied!";
                setTimeout(() => {{
                    copyBtn.classList.remove('copied');
                    copyTextSpan.textContent = "Copy Full Path";
                }}, 2000);
            }}
        }}

        function copySnippet(element, codeText) {{
            copyText(codeText, "Command copied!");
        }}

        document.addEventListener('keydown', function(e) {{
            if (e.key === 'Escape') {{
                closeModal();
            }}
        }});

        function filterUpgradesTable() {{
            const filter = document.getElementById('filterUpgradesInput').value.toLowerCase();
            const rows = document.querySelectorAll('#upgradesTable tbody tr');
            rows.forEach(row => {{
                const text = row.textContent.toLowerCase();
                row.style.display = text.includes(filter) ? '' : 'none';
            }});
        }}

        function sortUpgradesTable(colIndex) {{
            const table = document.getElementById('upgradesTable');
            const tbody = table.querySelector('tbody');
            const rows = Array.from(tbody.querySelectorAll('tr'));
            
            const currentOrder = table.getAttribute('data-order') === 'asc' ? 'desc' : 'asc';
            table.setAttribute('data-order', currentOrder);

            rows.sort((a, b) => {{
                let valA = a.children[colIndex] ? a.children[colIndex].textContent.trim().toLowerCase() : '';
                let valB = b.children[colIndex] ? b.children[colIndex].textContent.trim().toLowerCase() : '';
                if (valA < valB) return currentOrder === 'asc' ? -1 : 1;
                if (valA > valB) return currentOrder === 'asc' ? 1 : -1;
                return 0;
            }});

            rows.forEach(r => tbody.appendChild(r));
        }}

        function filterFoldersTable() {{
            const filter = document.getElementById('filterFoldersInput').value.toLowerCase();
            const rows = document.querySelectorAll('#foldersTable tbody tr');
            rows.forEach(row => {{
                const text = row.textContent.toLowerCase();
                row.style.display = text.includes(filter) ? '' : 'none';
            }});
        }}

        function filterFilesTable() {{
            const filter = document.getElementById('filterFilesInput').value.toLowerCase();
            const rows = document.querySelectorAll('#filesTable tbody tr');
            rows.forEach(row => {{
                const text = row.textContent.toLowerCase();
                row.style.display = text.includes(filter) ? '' : 'none';
            }});
        }}

        function sortFoldersTable(colIndex) {{
            const table = document.getElementById('foldersTable');
            const tbody = table.querySelector('tbody');
            const rows = Array.from(tbody.querySelectorAll('tr'));
            
            const isNumeric = colIndex === 2;
            const currentOrder = table.getAttribute('data-order') === 'asc' ? 'desc' : 'asc';
            table.setAttribute('data-order', currentOrder);

            rows.sort((a, b) => {{
                let valA, valB;
                if (isNumeric) {{
                    valA = parseInt(a.children[colIndex].getAttribute('data-bytes') || 0);
                    valB = parseInt(b.children[colIndex].getAttribute('data-bytes') || 0);
                }} else {{
                    valA = a.children[colIndex].textContent.trim().toLowerCase();
                    valB = b.children[colIndex].textContent.trim().toLowerCase();
                }}
                if (valA < valB) return currentOrder === 'asc' ? -1 : 1;
                if (valA > valB) return currentOrder === 'asc' ? 1 : -1;
                return 0;
            }});

            rows.forEach(r => tbody.appendChild(r));
        }}

        function sortFilesTable(colIndex) {{
            const table = document.getElementById('filesTable');
            const tbody = table.querySelector('tbody');
            const rows = Array.from(tbody.querySelectorAll('tr'));
            
            const isNumeric = colIndex === 2;
            const currentOrder = table.getAttribute('data-order') === 'asc' ? 'desc' : 'asc';
            table.setAttribute('data-order', currentOrder);

            rows.sort((a, b) => {{
                let valA, valB;
                if (isNumeric) {{
                    valA = parseInt(a.children[colIndex].getAttribute('data-bytes') || 0);
                    valB = parseInt(b.children[colIndex].getAttribute('data-bytes') || 0);
                }} else {{
                    valA = a.children[colIndex].textContent.trim().toLowerCase();
                    valB = b.children[colIndex].textContent.trim().toLowerCase();
                }}
                if (valA < valB) return currentOrder === 'asc' ? -1 : 1;
                if (valA > valB) return currentOrder === 'asc' ? 1 : -1;
                return 0;
            }});

            rows.forEach(r => tbody.appendChild(r));
        }}
    </script>
</body>
</html>
"""
    return html_content


def main():
    cfg = get_active_config()
    reports_dir = cfg["reports_dir"]
    retention_days = cfg["retention_days"]
    file_threshold_mb = cfg["large_file_threshold_mb"]
    folder_threshold_mb = cfg["large_folder_threshold_mb"]
    folder_filter_list = cfg["folder_filter_list"]
    include_upgrades = cfg.get("include_upgrades", True)
    upgrade_timeout = cfg.get("upgrade_timeout_seconds", 15)

    # Parse command line overrides if provided
    args = sys.argv[1:]
    for i, arg in enumerate(args):
        if arg == "--folder-threshold-mb" and i + 1 < len(args):
            folder_threshold_mb = int(args[i + 1])
        elif arg == "--file-threshold-mb" and i + 1 < len(args):
            file_threshold_mb = int(args[i + 1])
        elif arg == "--retention-days" and i + 1 < len(args):
            retention_days = int(args[i + 1])
        elif arg == "--output-dir" and i + 1 < len(args):
            reports_dir = os.path.expanduser(args[i + 1])
        elif arg == "--filter-list" and i + 1 < len(args):
            folder_filter_list = [p.strip() for p in args[i + 1].split(",") if p.strip()]
        elif arg == "--skip-upgrades":
            include_upgrades = False
        elif arg == "--include-upgrades":
            include_upgrades = True
        elif arg == "--upgrade-timeout" and i + 1 < len(args):
            upgrade_timeout = int(args[i + 1])

    os.makedirs(reports_dir, exist_ok=True)
    now = datetime.now()
    timestamp_str = now.strftime("%Y-%m-%d %H:%M:%S")
    filename = f"disk_report_{now.strftime('%Y-%m-%d_%H%M%S')}.html"
    report_path = os.path.join(reports_dir, filename)
    latest_path = os.path.join(reports_dir, "latest.html")

    print(f"Gathering disk statistics...")
    disk_stats = get_disk_stats()
    
    print(f"Scanning prominent directories...")
    top_dirs = scan_top_directories()
    
    print(f"Scanning files exceeding {file_threshold_mb} MB...")
    large_files = scan_large_files(threshold_mb=file_threshold_mb)

    print(f"Scanning large folders exceeding {folder_threshold_mb} MB (with macOS exclusions)...")
    large_folders = scan_large_folders(
        threshold_mb=folder_threshold_mb,
        filter_patterns=folder_filter_list,
        candidate_large_files=large_files,
    )

    upgrades = []
    if include_upgrades:
        print(f"Scanning pending software upgrades across package managers...")
        upgrades = scan_all_upgrades(timeout=upgrade_timeout)
        if upgrades:
            print(f"Found {len(upgrades)} pending software upgrade(s):")
            for u in upgrades:
                print(f"  - {u['name']} [{u['manager']}]: {u['installed_version']} -> {u['latest_version']}")
        else:
            print("All software packages and applications are up to date.")

    print(f"Rendering HTML report...")
    filtered_categories = get_filter_rules_for_display(folder_filter_list)
    html_content = generate_html(
        disk_stats,
        large_files,
        large_folders,
        top_dirs,
        filtered_categories,
        timestamp_str,
        folder_threshold_mb=folder_threshold_mb,
        file_threshold_mb=file_threshold_mb,
        upgrades=upgrades,
    )
    
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html_content)
        
    with open(latest_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"Report saved to: {report_path}")
    print(f"Latest report: {latest_path}")

    # Enforce retention
    purged = enforce_retention(reports_dir=reports_dir, days=retention_days)
    if purged:
        print(f"Rotated {len(purged)} older report(s) (> {retention_days} days): {', '.join(purged)}")


if __name__ == "__main__":
    main()
