"""EVA security check (read-only).

Looks at your project folder and reports problems. It NEVER changes, moves or
deletes anything, and it NEVER prints a full API key (only the first 4 chars).

Covers: #7 (key leaks), #8 (OneDrive / log size), #12 (character page scan).
Run:  python tools/security_check.py --project "C:\\path\\to\\EVA"
Only the Python standard library is used. Nothing to install.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path

SKIP_DIRS = {".git", "venv", ".venv", "env", "node_modules", "__pycache__",
             ".pytest_cache", ".mypy_cache", "site-packages", "build", "dist"}
TEXT_EXT = {".py", ".env", ".txt", ".log", ".json", ".md", ".html", ".js",
            ".cfg", ".ini", ".toml", ".yaml", ".yml", ".bat", ".ps1", ""}
KEY_RE = re.compile(r"AIza[0-9A-Za-z_\-]{35}")      # Gemini / Google API key shape
MAX_SCAN_BYTES = 5 * 1024 * 1024                    # skip files bigger than 5 MB
LOG_WARN_BYTES = 5 * 1024 * 1024                    # warn if a log is over 5 MB
RISKY_JS = [
    (re.compile(r"\beval\s*\("), "eval("),
    (re.compile(r"new\s+Function\s*\("), "new Function("),
    (re.compile(r"document\.write\s*\("), "document.write("),
    (re.compile(r"\bfetch\s*\("), "fetch("),
    (re.compile(r"XMLHttpRequest"), "XMLHttpRequest"),
    (re.compile(r"\bWebSocket\s*\("), "WebSocket("),
    (re.compile(r"\bimport\s*\("), "dynamic import("),
    (re.compile(r"\.innerHTML\s*="), ".innerHTML ="),
]
URL_RE = re.compile(r"https?://[^\s\"'<>)]+")
SAFE_URL_PREFIXES = ("http://www.w3.org/",)         # XML namespaces, harmless

RESULTS: list[tuple[str, str, str]] = []            # (status, test, message)


def add(status: str, test: str, msg: str) -> None:
    RESULTS.append((status, test, msg))


def mask(key: str) -> str:
    return key[:4] + "*" * 8


def walk(root: Path):
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for name in filenames:
            yield Path(dirpath) / name


def run_git(project: Path, *args: str) -> tuple[int, str]:
    try:
        p = subprocess.run(["git", *args], cwd=project, capture_output=True,
                           text=True, timeout=60)
        return p.returncode, p.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return -1, ""


# ---------------------------------------------------------------- #8
def check_location(project: Path) -> None:
    t = "#8 OneDrive"
    parts = [p.lower() for p in project.resolve().parts]
    in_onedrive = any("onedrive" in p for p in parts)
    for var in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.environ.get(var)
        if base and str(project.resolve()).lower().startswith(base.lower()):
            in_onedrive = True
    if in_onedrive:
        add("FAIL", t, "Project folder is inside OneDrive. .env, logs and memory "
            "sync to the cloud. Move the project (or at least .env, logs/, data/) "
            "to a folder outside OneDrive, e.g. C:\\EVA_Data.")
    else:
        add("PASS", t, "Project folder is not inside OneDrive.")


def check_private_files(project: Path) -> None:
    t = "#8 Log size"
    logs = [p for p in walk(project) if p.suffix.lower() == ".log"]
    if not logs:
        add("PASS", t, "No .log files found.")
    for log in logs:
        size = log.stat().st_size
        rel = log.relative_to(project)
        if size > LOG_WARN_BYTES:
            add("WARN", t, f"{rel} is {size // (1024*1024)} MB and has no size limit "
                "(it holds every sentence you speak). Add log rotation.")
        else:
            add("PASS", t, f"{rel} is {size // 1024} KB.")
    t2 = "#8 Private data"
    found = [str(p.relative_to(project)) for p in walk(project)
             if p.name == ".env" or p.name.startswith("eva_memory")
             or p.name.startswith("eva_habits")]
    if found:
        add("INFO", t2, "Private files here: " + ", ".join(found))


# ---------------------------------------------------------------- #7
def check_keys(project: Path) -> None:
    t = "#7 Key in files"
    hits = []
    for f in walk(project):
        if f.suffix.lower() not in TEXT_EXT:
            continue
        try:
            if f.stat().st_size > MAX_SCAN_BYTES:
                continue
            text = f.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        for n, line in enumerate(text.splitlines(), 1):
            for m in KEY_RE.finditer(line):
                hits.append((f.relative_to(project), n, mask(m.group())))
    # a key inside .env is expected; anywhere else is a leak
    leaks = [h for h in hits if h[0].name != ".env"]
    if leaks:
        for rel, n, mk in leaks:
            add("FAIL", t, f"Key-shaped text ({mk}) in {rel} line {n}. "
                "Remove it and replace the key.")
    else:
        add("PASS", t, "No key found outside .env (logs, code, memory are clean).")


def check_git(project: Path) -> None:
    t = "#7 Git history"
    if not (project / ".git").exists():
        add("INFO", t, "No .git folder here. If the repo is in a parent folder, "
            "run this tool with --project pointing at the repo root.")
        return
    code, out = run_git(project, "ls-files")
    if code == -1:
        add("WARN", t, "git is not installed or not on PATH, git checks skipped.")
        return
    tracked = [l for l in out.splitlines() if Path(l).name == ".env"]
    if tracked:
        add("FAIL", t, f".env is tracked by git: {tracked}. Untrack it and replace the key.")
    else:
        add("PASS", t, ".env is not tracked by git.")
    gi = project / ".gitignore"
    if gi.exists() and ".env" in gi.read_text(encoding="utf-8", errors="ignore"):
        add("PASS", t, ".gitignore lists .env.")
    else:
        add("WARN", t, ".gitignore does not list .env. Add a line: .env")
    code, out = run_git(project, "log", "--all", "-S", "AIza", "--oneline")
    if out:
        add("FAIL", t, "A commit in your history contains text starting with "
            "'AIza' (a key shape). Replace the key at Google AI Studio, then "
            "clean the history. Commits: " + out.replace("\n", " | ")[:300])
    else:
        add("PASS", t, "No commit in the history contains a key shape.")


# ---------------------------------------------------------------- #12
def check_web_ui(project: Path) -> None:
    t = "#12 Character page"
    files = [f for f in walk(project) if f.suffix.lower() in {".html", ".htm", ".js"}]
    if not files:
        add("INFO", t, "No .html/.js files found.")
    for f in files:
        rel = f.relative_to(project)
        if "three" in f.name.lower() and f.name.lower().endswith(".js"):
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            add("INFO", t, f"{rel} SHA-256 = {digest}. Download three.min.js from the "
                "official three.js release of the SAME version and compare the hash.")
            continue                                  # do not scan the library body
        if f.stat().st_size > MAX_SCAN_BYTES:
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        urls = {u for u in URL_RE.findall(text) if not u.startswith(SAFE_URL_PREFIXES)}
        if urls:
            add("WARN", t, f"{rel} contains web addresses: {sorted(urls)[:5]}")
        for rx, label in RISKY_JS:
            if rx.search(text):
                add("WARN", t, f"{rel} uses {label}. Check it only gets safe values.")
    py_flags = []
    for f in walk(project):
        if f.suffix.lower() != ".py" or f.name == Path(__file__).name:
            continue
        text = f.read_text(encoding="utf-8", errors="ignore")
        for flag in ("--no-sandbox", "LocalContentCanAccessFileUrls",
                     "LocalContentCanAccessRemoteUrls", "QTWEBENGINE_CHROMIUM_FLAGS"):
            if flag in text:
                py_flags.append(f"{f.relative_to(project)}: {flag}")
    if py_flags:
        add("WARN", t, "Web view settings to review: " + "; ".join(py_flags))
    else:
        add("PASS", t, "No risky web view flags found in .py files.")


# ---------------------------------------------------------------- report
def report() -> int:
    order = {"FAIL": 0, "WARN": 1, "INFO": 2, "PASS": 3}
    print("\nEVA SECURITY CHECK (read-only)\n" + "=" * 60)
    for status, test, msg in sorted(RESULTS, key=lambda r: order[r[0]]):
        print(f"[{status:4}] {test}: {msg}")
    fails = sum(1 for r in RESULTS if r[0] == "FAIL")
    warns = sum(1 for r in RESULTS if r[0] == "WARN")
    print("=" * 60 + f"\n{fails} FAIL, {warns} WARN\n")
    return 1 if fails else 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--project", default=".", help="path to the EVA project folder")
    project = Path(ap.parse_args().project).resolve()
    if not project.is_dir():
        print(f"Folder not found: {project}")
        return 2
    check_location(project)
    check_private_files(project)
    check_keys(project)
    check_git(project)
    check_web_ui(project)
    return report()


if __name__ == "__main__":
    sys.exit(main())
