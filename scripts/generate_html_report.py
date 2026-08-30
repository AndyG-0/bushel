#!/usr/bin/env python3
"""
macOS Disk Usage & Large File HTML Report Generator
Fast Spotlight-powered large file scanner with responsive HTML generation and 5-day retention.
"""

import os
import sys
import shutil
import glob
import subprocess
from datetime import datetime, timedelta

HOME = os.path.expanduser("~")
REPORTS_DIR = os.path.join(HOME, ".mac-os-setup", "reports")
RETENTION_DAYS = 5
LARGE_FILE_THRESHOLD_MB = 100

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

def scan_large_files(threshold_mb=LARGE_FILE_THRESHOLD_MB, max_files=100):
    """Scan for large files using macOS Spotlight index (mdfind) for instant speed."""
    threshold_bytes = threshold_mb * 1024 * 1024
    large_files = []
    
    # Fast path: use mdfind
    try:
        cmd = [
            "mdfind",
            f"kMDItemFSSize >= {threshold_bytes} && kMDItemContentType != 'com.apple.application-bundle'"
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

def scan_top_directories():
    """Get size summary of prominent directories in user home using fast 1-depth scan."""
    dir_stats = []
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
    
    for d in top_candidates:
        if os.path.exists(d):
            try:
                # du -sk -d 0 runs in milliseconds for each folder
                res = subprocess.run(["du", "-sk", "-d", "0", d], capture_output=True, text=True, timeout=3)
                if res.returncode == 0 and res.stdout:
                    kb_size = int(res.stdout.split()[0])
                    bytes_size = kb_size * 1024
                    dir_stats.append({
                        "name": os.path.basename(d) if os.path.basename(d) else d,
                        "path": d,
                        "size": format_bytes(bytes_size),
                        "size_bytes": bytes_size,
                    })
            except Exception:
                pass
                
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

def generate_html(disk_stats, large_files, top_dirs, timestamp_str):
    """Render the standalone interactive HTML document."""
    table_rows = ""
    for f in large_files:
        table_rows += f"""
        <tr>
            <td class="filename"><strong>{f['name']}</strong></td>
            <td><span class="badge {f['badge']}">{f['category']}</span></td>
            <td class="filesize" data-bytes="{f['size_bytes']}">{f['size']}</td>
            <td class="filetime">{f['modified']}</td>
            <td class="filepath" title="{f['path']}">{f['path']}</td>
        </tr>
        """

    dir_cards = ""
    for d in top_dirs:
        dir_cards += f"""
        <div class="dir-item">
            <div class="dir-name">{d['name']}</div>
            <div class="dir-size">{d['size']}</div>
        </div>
        """

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>macOS Disk Usage & Large File Report - {timestamp_str}</title>
    <style>
        :root {{
            --bg-color: #0f172a;
            --card-bg: #1e293b;
            --text-main: #f8fafc;
            --text-muted: #94a3b8;
            --accent: #38bdf8;
            --accent-green: #4ade80;
            --accent-orange: #fb923c;
            --accent-red: #f87171;
            --border: #334155;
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
        .container {{ max-width: 1300px; margin: 0 auto; }}
        header {{
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 2rem;
            border-bottom: 1px solid var(--border);
            padding-bottom: 1rem;
        }}
        h1 {{ font-size: 1.75rem; font-weight: 700; color: #fff; }}
        .timestamp {{ color: var(--text-muted); font-size: 0.9rem; }}
        
        .grid {{
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
            gap: 1.25rem;
            margin-bottom: 2rem;
        }}
        .card {{
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 1.25rem;
        }}
        .card h3 {{ font-size: 0.85rem; color: var(--text-muted); text-transform: uppercase; letter-spacing: 0.05em; margin-bottom: 0.5rem; }}
        .card .value {{ font-size: 1.75rem; font-weight: 700; color: #fff; }}
        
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
        
        .section-title {{ font-size: 1.2rem; font-weight: 600; margin: 1.5rem 0 1rem 0; color: #f1f5f9; }}
        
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
            padding: 0.6rem 1rem;
            border-radius: 8px;
            font-size: 0.9rem;
            outline: none;
        }}
        .search-box:focus {{ border-color: var(--accent); }}
        
        table {{
            width: 100%;
            border-collapse: collapse;
            background: var(--card-bg);
            border: 1px solid var(--border);
            border-radius: 12px;
            overflow: hidden;
            font-size: 0.9rem;
        }}
        th, td {{ padding: 0.75rem 1rem; text-align: left; border-bottom: 1px solid var(--border); }}
        th {{ background: #0f172a; color: var(--text-muted); font-weight: 600; cursor: pointer; }}
        th:hover {{ color: var(--accent); }}
        tr:hover {{ background: var(--table-hover); }}
        
        .badge {{
            display: inline-block;
            padding: 0.2rem 0.6rem;
            border-radius: 6px;
            font-size: 0.75rem;
            font-weight: 600;
        }}
        .badge-vm {{ background: #7c3aed33; color: #c084fc; border: 1px solid #7c3aed66; }}
        .badge-archive {{ background: #ea580c33; color: #fb923c; border: 1px solid #ea580c66; }}
        .badge-media {{ background: #0284c733; color: #38bdf8; border: 1px solid #0284c766; }}
        .badge-ai {{ background: #db277733; color: #f472b6; border: 1px solid #db277766; }}
        .badge-dev {{ background: #16a34a33; color: #4ade80; border: 1px solid #16a34a66; }}
        .badge-cache {{ background: #ca8a0433; color: #facc15; border: 1px solid #ca8a0466; }}
        .badge-other {{ background: #47556933; color: #94a3b8; border: 1px solid #47556966; }}
        
        .filesize {{ font-weight: 700; color: #fff; }}
        .filepath {{ color: var(--text-muted); font-family: monospace; font-size: 0.8rem; max-width: 450px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
        .filetime {{ color: var(--text-muted); font-size: 0.8rem; }}
        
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
                <h1>🍎 MacBook Disk Usage &amp; Large File Report</h1>
                <div class="timestamp">Generated on {timestamp_str} • Reports retained for {RETENTION_DAYS} days</div>
            </div>
        </header>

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
                <h3>Large Files Scanned (&gt;{LARGE_FILE_THRESHOLD_MB}MB)</h3>
                <div class="value" style="color: var(--accent);">{len(large_files)} files</div>
            </div>
        </div>

        <div class="section-title">📂 Prominent Directories</div>
        <div class="dir-grid">
            {dir_cards}
        </div>

        <div class="section-title">🔍 Largest Files on Disk (&gt;{LARGE_FILE_THRESHOLD_MB} MB)</div>
        <div class="table-controls">
            <input type="text" id="filterInput" class="search-box" placeholder="Filter by filename, category, or path..." onkeyup="filterTable()">
        </div>

        <table id="filesTable">
            <thead>
                <tr>
                    <th onclick="sortTable(0)">Filename ⬍</th>
                    <th onclick="sortTable(1)">Category ⬍</th>
                    <th onclick="sortTable(2)">Size ⬍</th>
                    <th onclick="sortTable(3)">Modified ⬍</th>
                    <th onclick="sortTable(4)">Full Path ⬍</th>
                </tr>
            </thead>
            <tbody>
                {table_rows}
            </tbody>
        </table>

        <footer>
            Generated by macOS Ansible Setup &amp; Maintenance Suite • Scheduled via macOS LaunchAgent
        </footer>
    </div>

    <script>
        function filterTable() {{
            const filter = document.getElementById('filterInput').value.toLowerCase();
            const rows = document.querySelectorAll('#filesTable tbody tr');
            rows.forEach(row => {{
                const text = row.textContent.toLowerCase();
                row.style.display = text.includes(filter) ? '' : 'none';
            }});
        }}

        function sortTable(colIndex) {{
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
    return html

def main():
    os.makedirs(REPORTS_DIR, exist_ok=True)
    now = datetime.now()
    timestamp_str = now.strftime("%Y-%m-%d %H:%M:%S")
    filename = f"disk_report_{now.strftime('%Y-%m-%d_%H%M%S')}.html"
    report_path = os.path.join(REPORTS_DIR, filename)
    latest_path = os.path.join(REPORTS_DIR, "latest.html")

    print(f"Gathering disk statistics...")
    disk_stats = get_disk_stats()
    
    print(f"Scanning prominent directories...")
    top_dirs = scan_top_directories()
    
    print(f"Scanning files exceeding {LARGE_FILE_THRESHOLD_MB} MB...")
    large_files = scan_large_files()

    print(f"Rendering HTML report...")
    html_content = generate_html(disk_stats, large_files, top_dirs, timestamp_str)
    
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html_content)
        
    with open(latest_path, "w", encoding="utf-8") as f:
        f.write(html_content)

    print(f"Report saved to: {report_path}")
    print(f"Latest report: {latest_path}")

    # Enforce 5-day retention
    purged = enforce_retention()
    if purged:
        print(f"Rotated {len(purged)} older report(s) (> {RETENTION_DAYS} days): {', '.join(purged)}")

if __name__ == "__main__":
    main()
