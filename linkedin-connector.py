#!/usr/bin/env python3
"""
========================================================================================
LinkedIn Automation AI - Unified All-in-One Engine (v3 - Multi-Shard & Tier-Prioritized)
========================================================================================

Architecture & Core Design Principles:
--------------------------------------
1. ISOLATED BROWSER (Brave + CDP on Port 9222):
   - Runs in a dedicated, isolated profile (~/.linkedin-automation-brave-profile).
   - Never touches your personal Google Chrome or default browser sessions/cookies.
   - Strictly enforces a Single-Window / Single-Tab policy over Chrome DevTools Protocol
     to eliminate anti-bot suspicion caused by multiple open automation tabs.

2. 8-SHARD GEOGRAPHIC & CONNECTION-DEGREE EMPLOYEE SCANNER:
   - Bypasses LinkedIn's universal 1,000-profile (100-page) hard search ceiling.
   - Partitions company employee searches across 8 targeted geographic & degree buckets:
       * Canada (2nd Degree) & Canada (3rd+ Degree)
       * United States (2nd Degree) & United States (3rd+ Degree)
       * Europe, UK, Switzerland & Ukraine (2nd Degree) & (3rd+ Degree)
       * Mexico
       * Australia & New Zealand
   - Deduplicates profiles in O(1) memory via canonical URL hashing (zero duplicate entries).
   - Checkpoints state to /tmp/<slug>_employees_raw.json on every page for resume resilience.

3. TIER-SAFE SENIORITY & LOCATION RANKING ENGINE:
   - Primary Sort: Seniority Tier (Tier 1A Recruiters down to Tier 4 Employees).
   - Secondary Sort (Intra-Tier Location Sub-Priority):
       1. Canada (+10 points)
       2. United States (+5 points)
       3. Rest of the World (+0 points)
   - Mathematical Tier Invariance: Minimum tier gap is 60+ points; maximum location boost
     is 10 points. A higher-tier candidate (e.g. German Recruiter: 1600) will ALWAYS outrank
     a lower-tier candidate (e.g. Canadian Junior Dev: 460).

4. DOUBLE-VERIFIED AUTO-CONNECTOR:
   - Navigates directly to profile, discovers Connect button (or handles 'More' dropdown).
   - Bypasses the 2-step 'How do you know [Name]?' prompt by auto-selecting 'Other'.
   - Clicks 'Send without a note' to avoid awkward generic note templates.
   - Verifies invite arrival live on https://www.linkedin.com/mynetwork/invitation-manager/sent/.
   - Cadence: Random 3 to 15 minutes timeout with millisecond precision (180,000ms - 900,000ms / 180.000s - 900.000s).

File Formats:
-------------
~/.linkedscript/<company_name>_employees.txt
  Tab-Separated Values (TSV, 5 Columns): Full Name \t LinkedIn URL \t Headline \t Location \t Status
  Status values: CONNECTION NO SENT, CONNECTION SENT, ALREADY_CONTACT, SKIPPED_EMAIL, SKIPPED_NO_CONNECT
"""

import os
import sys
import time
import random
import json
import subprocess
import urllib.parse
import urllib.request
import asyncio
import re
import shutil
from datetime import datetime
from typing import Optional, Dict, Any, List, Tuple

try:
    import websockets
except ImportError:
    print("[ERROR] 'websockets' package not found.")
    print("Please run: pip3 install websockets")
    sys.exit(1)

# Paths & Settings
BRAVE_APP_PATH = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
PROFILE_DIR = os.path.expanduser("~/.linkedin-automation-brave-profile")
CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"

CACHE_DIR = os.path.expanduser("~/.linkedscript")
os.makedirs(CACHE_DIR, exist_ok=True)

STATE_FILE = os.path.join(CACHE_DIR, "connect_state.json")
LOG_FILE = os.path.join(CACHE_DIR, "automation.log")

# ANSI Colors
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"


def log(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{ts}] {msg}"
    print(formatted)
    sys.stdout.flush()
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(formatted + "\n")
    except Exception:
        pass


def get_company_slug(company_name: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_-]', '_', company_name.lower().strip())


def get_cache_filepath(company_name: str) -> str:
    slug = get_company_slug(company_name)
    return os.path.join(CACHE_DIR, f"{slug}_employees.txt")


def extract_vanity(url: str) -> str:
    """Extracts strictly the single vanity slug segment after /in/, stripping locale suffixes like /en."""
    clean = url.rstrip("/").split("?")[0].split("#")[0]
    if "/in/" in clean:
        slug = clean.split("/in/")[-1].split("/")[0].strip()
        return urllib.parse.unquote(slug)
    return urllib.parse.unquote(clean.split("/")[-1].strip())


def normalize_profile_url(url: str) -> str:
    """Normalizes any LinkedIn profile URL to https://www.linkedin.com/in/<vanity>."""
    vanity = extract_vanity(url)
    if vanity:
        return f"https://www.linkedin.com/in/{vanity}"
    return url.rstrip("/").split("?")[0]


# ==============================================================================
# GLOBAL STATE & TXT CACHE FILE MANAGEMENT (~/.linkedscript/<company>_employees.txt)
# Format (5-Column TSV): Full Name \t LinkedIn URL \t Headline \t Location \t Status
# ==============================================================================

def load_global_state() -> Dict[str, Any]:
    state: Dict[str, Any] = {"statuses": {}, "last_run": None}
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                for k, v in data.get("statuses", {}).items():
                    state["statuses"][normalize_profile_url(k).lower()] = v.strip().upper()
        except Exception:
            pass
    return state


def save_global_state(url: str, status: str):
    """Atomically persists candidate status to the global connect_state.json file."""
    state = load_global_state()
    norm = normalize_profile_url(url)
    state["statuses"][norm.lower()] = status.strip().upper()
    state["last_run"] = datetime.now().isoformat()
    try:
        tmp_state = STATE_FILE + ".tmp"
        with open(tmp_state, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
        os.replace(tmp_state, STATE_FILE)
    except Exception:
        pass


def load_known_statuses(company_name: str) -> Dict[str, str]:
    """
    Loads all known non-'CONNECTION NO SENT' statuses from both the existing company cache file
    and global state file so --rescan never wipes historical progress.
    Reads the company cache file directly without triggering redundant disk rewrites.
    """
    known: Dict[str, str] = {}
    global_state = load_global_state()
    for u_lower, st in global_state.get("statuses", {}).items():
        st_clean = st.strip().upper()
        if st_clean and st_clean != "CONNECTION NO SENT":
            known[u_lower] = st_clean

    cache_path = get_cache_filepath(company_name)
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "r", encoding="utf-8") as f:
                for line in f:
                    raw = line.strip()
                    if not raw or raw.startswith("#"):
                        continue
                    parts = raw.split("\t")
                    if len(parts) >= 5:
                        norm = normalize_profile_url(parts[1].strip()).lower()
                        st = parts[4].strip().upper()
                        if st and st != "CONNECTION NO SENT":
                            if STATUS_PRIORITY.get(st, 0) >= STATUS_PRIORITY.get(known.get(norm, ""), 0):
                                known[norm] = st
        except Exception:
            pass

    return known


def load_known_profiles(company_name: str) -> Dict[str, Dict[str, str]]:
    """
    Loads historical profile metadata (location, headline, status) from an existing company cache file
    so that --rescan preserves previously known locations or statuses if a card omits a subtitle.
    """
    profiles: Dict[str, Dict[str, str]] = {}
    cache_path = get_cache_filepath(company_name)
    if not os.path.exists(cache_path):
        return profiles

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            for line in f:
                raw = line.strip()
                if not raw or raw.startswith("#"):
                    continue
                parts = raw.split("\t")
                if len(parts) >= 5:
                    norm = normalize_profile_url(parts[1].strip()).lower()
                    profiles[norm] = {
                        "name": parts[0].strip(),
                        "headline": parts[2].strip(),
                        "location": parts[3].strip(),
                        "status": parts[4].strip().upper() or "CONNECTION NO SENT"
                    }
    except Exception:
        pass
    return profiles


# Status precedence when merging duplicate profile entries in a TXT cache file
STATUS_PRIORITY: Dict[str, int] = {
    "CONNECTION SENT": 5,
    "ALREADY_CONTACT": 4,
    "SKIPPED_EMAIL": 3,
    "SKIPPED_NO_CONNECT": 2,
    "ERROR": 1,
    "CONNECTION NO SENT": 0
}


def deduplicate_txt_cache_file(filepath: str) -> Tuple[int, int]:
    """
    Performs a full deduplication pass across a 5-column tab-separated employee cache file (.txt):
      Columns: Full Name \t LinkedIn URL \t Headline \t Location \t Status
    Deduplicates strictly by canonical normalized LinkedIn profile URL (`https://www.linkedin.com/in/<vanity>`)
    so distinct employees who happen to share the same name and generic headline are never falsely merged.
    Also synchronizes any higher-priority statuses from global `connect_state.json` and filters out
    anonymous 'LinkedIn Member' rows.
    Only rewrites the file on disk when duplicate rows, anonymous rows, or unsynced statuses are found.
    Returns: (unique_count, duplicates_removed_count)
    """
    if not os.path.exists(filepath):
        return 0, 0

    global_statuses = load_global_state().get("statuses", {})
    unique_entries: List[Dict[str, str]] = []
    url_to_idx: Dict[str, int] = {}
    duplicates_removed = 0
    needs_rewrite = False

    try:
        with open(filepath, "r", encoding="utf-8") as f:
            for line in f:
                raw = line.strip()
                if not raw or raw.startswith("#"):
                    continue
                parts = raw.split("\t")
                if len(parts) < 5:
                    needs_rewrite = True
                    continue

                name = parts[0].replace("\t", " ").strip()
                if not name or name.lower() == "linkedin member":
                    duplicates_removed += 1
                    needs_rewrite = True
                    continue

                raw_url = parts[1].strip()
                url = normalize_profile_url(raw_url)
                if url != raw_url:
                    needs_rewrite = True
                headline = parts[2].replace("\t", " ").strip()
                location = parts[3].replace("\t", " ").strip()
                status = parts[4].strip().upper() or "CONNECTION NO SENT"

                url_key = url.lower()
                global_st = global_statuses.get(url_key)
                if global_st and STATUS_PRIORITY.get(global_st, 0) > STATUS_PRIORITY.get(status, 0):
                    status = global_st
                    needs_rewrite = True

                # Auto-upgrade 1st degree badge in headline if still marked CONNECTION NO SENT
                if status == "CONNECTION NO SENT" and ("• 1st" in headline.lower() or "1st degree" in headline.lower()):
                    status = "ALREADY_CONTACT"
                    needs_rewrite = True

                existing_idx = url_to_idx.get(url_key)
                if existing_idx is not None:
                    duplicates_removed += 1
                    needs_rewrite = True
                    existing = unique_entries[existing_idx]
                    if STATUS_PRIORITY.get(status, 0) > STATUS_PRIORITY.get(existing["status"], 0):
                        existing["status"] = status
                    if len(location) > len(existing["location"]):
                        existing["location"] = location
                    if len(headline) > len(existing["headline"]):
                        existing["headline"] = headline
                else:
                    idx = len(unique_entries)
                    unique_entries.append({
                        "name": name,
                        "url": url,
                        "headline": headline,
                        "location": location,
                        "status": status
                    })
                    url_to_idx[url_key] = idx

        if needs_rewrite:
            tmp_filepath = filepath + ".dedup.tmp"
            with open(tmp_filepath, "w", encoding="utf-8") as f:
                f.write("# Full Name\tLinkedIn URL\tHeadline\tLocation\tStatus\n")
                for item in unique_entries:
                    f.write(f"{item['name']}\t{item['url']}\t{item['headline']}\t{item['location']}\t{item['status']}\n")
            os.replace(tmp_filepath, filepath)
    except Exception as e:
        log(f"[-] Warning: Could not deduplicate cache file {filepath}: {e}")

    return len(unique_entries), duplicates_removed


def load_cached_employees(company_name: str) -> List[Dict[str, Any]]:
    cache_path = get_cache_filepath(company_name)
    if not os.path.exists(cache_path):
        return []

    # Run deduplication and global status sync pass across the cache file before loading
    _, dups = deduplicate_txt_cache_file(cache_path)
    if dups > 0:
        log(f"[*] Deduplication pass removed {dups} duplicate/anonymous entry/entries from {cache_path}")

    candidates = []
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 5:
                    name = parts[0].strip()
                    url = normalize_profile_url(parts[1].strip())
                    headline = parts[2].strip()
                    location = parts[3].strip()
                    status = parts[4].strip().upper() or "CONNECTION NO SENT"
                    candidates.append({
                        "name": name,
                        "url": url,
                        "headline": headline,
                        "location": location,
                        "status": status,
                        "target_company": company_name
                    })
    except Exception as e:
        log(f"[-] Could not read cache file {cache_path}: {e}")
        return []

    return candidates


def save_employees_to_txt(filepath: str, candidates: List[Dict[str, Any]]):
    """Atomically writes candidates to a clean 5-column tab-separated text file and runs a final deduplication pass."""
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    tmp_filepath = filepath + ".tmp"
    with open(tmp_filepath, "w", encoding="utf-8") as f:
        f.write("# Full Name\tLinkedIn URL\tHeadline\tLocation\tStatus\n")
        for c in candidates:
            name = c.get("name", "Unknown").replace("\t", " ").replace("\n", " ").strip()
            url = normalize_profile_url(c.get("url", "").strip())
            headline = c.get("headline", "").replace("\t", " ").replace("\n", " ").strip()
            location = c.get("location", "").replace("\t", " ").replace("\n", " ").strip()
            status = c.get("status", "CONNECTION NO SENT").strip().upper()
            f.write(f"{name}\t{url}\t{headline}\t{location}\t{status}\n")
    os.replace(tmp_filepath, filepath)
    deduplicate_txt_cache_file(filepath)


def update_candidate_status_in_cache(company_name: str, candidate_url: str, new_status: str):
    """Updates candidate status (5th column) in ~/.linkedscript/<company>_employees.txt and global state."""
    clean_status = new_status.strip().upper() or "CONNECTION NO SENT"
    save_global_state(candidate_url, clean_status)
    cache_path = get_cache_filepath(company_name)
    if not os.path.exists(cache_path):
        return

    clean_target = normalize_profile_url(candidate_url).lower()
    updated_lines = []

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            for line in f:
                raw = line.strip()
                if not raw or raw.startswith("#"):
                    updated_lines.append(line if line.endswith("\n") else line + "\n")
                    continue

                parts = raw.split("\t")
                if len(parts) >= 5:
                    name = parts[0].strip()
                    url = normalize_profile_url(parts[1].strip())
                    headline = parts[2].strip()
                    location = parts[3].strip()

                    if url.lower() == clean_target:
                        updated_lines.append(f"{name}\t{url}\t{headline}\t{location}\t{clean_status}\n")
                    else:
                        updated_lines.append(line if line.endswith("\n") else line + "\n")
                else:
                    updated_lines.append(line if line.endswith("\n") else line + "\n")

        tmp_path = cache_path + ".tmp"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.writelines(updated_lines)
        os.replace(tmp_path, cache_path)

    except Exception as e:
        log(f"[-] Error updating status in cache file {cache_path}: {e}")


# ==============================================================================
# SECTION 1: BROWSER & CDP INFRASTRUCTURE (Single Window Safeguards & Timeouts)
# ==============================================================================
# Design Rationale:
# 1. Brave runs in an isolated user data directory (~/.linkedin-automation-brave-profile)
#    so automation cookies, logins, and settings never touch or corrupt personal Chrome tabs.
# 2. LinkedIn actively fingerprints headless browsers (like Selenium/Puppeteer in headless mode).
#    Running a real Brave window over Chrome DevTools Protocol (CDP port 9222) with real canvas,
#    audio, WebGL, and fonts provides authentic human browser fingerprints.
# 3. Multiple tabs or background tabs are a primary anti-bot giveaway for automated scrapers.
#    The `enforce_single_tab` safeguard ensures strictly 1 window and 1 tab exists at all times.
# ==============================================================================

def check_brave_installed() -> bool:
    """Verifies that Brave Browser binary exists on macOS."""
    if os.path.exists(BRAVE_APP_PATH):
        print(f"[{GREEN}OK{RESET}] Brave Browser found at {BRAVE_APP_PATH}")
        return True
    
    print(f"\n{BOLD}{RED}[FAIL] Brave Browser is not installed on your system.{RESET}")
    print(f"Brave binary was not found at: {BRAVE_APP_PATH}\n")
    print(f"{BOLD}To install Brave Browser, run the following command in terminal:{RESET}")
    print(f"  {CYAN}brew install --cask brave-browser{RESET}\n")
    print("Or download and install it manually from: https://brave.com/download/\n")
    return False


def is_cdp_available() -> bool:
    """Checks if Brave's remote debugging HTTP endpoint (port 9222) is responsive."""
    try:
        url = f"{CDP_BASE_URL}/json/version"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode())
            return "webSocketDebuggerUrl" in data or "Browser" in data
    except Exception:
        return False


def get_page_tabs() -> list:
    """Retrieves all active 'page' (standard web document) tabs from Chrome DevTools Protocol."""
    try:
        url = f"{CDP_BASE_URL}/json"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode())
            return [t for t in data if t.get("type") == "page"]
    except Exception:
        return []


def cleanup_profile_locks():
    """
    Removes stale Chromium SingletonLock, SingletonSocket, and SingletonCookie symlinks.
    When a browser process is killed with SIGKILL (or crashes), these lock files remain on disk
    and prevent a new browser process from attaching to the same profile directory.
    """
    for lock_name in ["SingletonLock", "SingletonSocket", "SingletonCookie"]:
        lock_path = os.path.join(PROFILE_DIR, lock_name)
        if os.path.lexists(lock_path):
            try:
                os.unlink(lock_path)
            except Exception:
                pass


def kill_existing_brave():
    """
    Guarantees a clean, uncorrupted slate by terminating any existing automation Brave instances
    listening on port 9222 or referencing the dedicated ~/.linkedin-automation-brave-profile directory.
    Uses SIGTERM (graceful shutdown) first, followed by SIGKILL if the process fails to exit.
    """
    log("[*] Terminating existing Brave processes associated with automation...")
    try:
        out = subprocess.check_output(["lsof", "-t", "-i", f":{CDP_PORT}"], stderr=subprocess.DEVNULL).decode()
        for pid in out.split():
            if pid.strip():
                try:
                    os.kill(int(pid.strip()), 15)
                except Exception:
                    pass
    except Exception:
        pass

    try:
        subprocess.run(["pkill", "-f", PROFILE_DIR], stderr=subprocess.DEVNULL)
    except Exception:
        pass

    for _ in range(12):
        if not is_cdp_available():
            break
        time.sleep(0.4)

    if is_cdp_available():
        try:
            out = subprocess.check_output(["lsof", "-t", "-i", f":{CDP_PORT}"], stderr=subprocess.DEVNULL).decode()
            for pid in out.split():
                if pid.strip():
                    try:
                        os.kill(int(pid.strip()), 9)
                    except Exception:
                        pass
        except Exception:
            pass
        time.sleep(0.8)

    cleanup_profile_locks()


def close_tab(tab_id: str) -> bool:
    """Closes an extra browser tab via CDP HTTP endpoint."""
    try:
        url = f"{CDP_BASE_URL}/json/close/{tab_id}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2) as resp:
            return True
    except Exception:
        return False


def enforce_single_tab(preferred_url_contains: str = "linkedin.com", allow_restart: bool = True) -> Optional[Dict[str, Any]]:
    """
    CRITICAL ANTI-BOT SAFEGUARD:
    LinkedIn detects multi-tab bot activity (such as scraping in one tab while connecting in another).
    This function discovers all open page tabs, keeps strictly the single target LinkedIn tab,
    and forcibly closes all secondary tabs, popups, or external links opened by LinkedIn scripts.
    If rogue tabs persist after closing attempts, it restarts Brave to reset the window state.
    """
    page_tabs = get_page_tabs()
    if not page_tabs:
        return None

    if len(page_tabs) == 1:
        return page_tabs[0]

    log(f"[{YELLOW}!{RESET}] Safeguard: {len(page_tabs)} tabs detected during execution (expected 1). Pruning extra tabs...")

    primary_tab = None
    for t in page_tabs:
        if preferred_url_contains and preferred_url_contains in t.get("url", ""):
            primary_tab = t
            break
    if not primary_tab:
        primary_tab = page_tabs[0]

    for t in page_tabs:
        if t.get("id") != primary_tab.get("id"):
            close_tab(t.get("id"))

    for _ in range(6):
        time.sleep(0.4)
        remaining_tabs = get_page_tabs()
        if len(remaining_tabs) == 1:
            log(f"[{GREEN}✓{RESET}] Safeguard enforced: Extra tabs closed. Exactly 1 tab remaining.")
            return remaining_tabs[0]

    remaining_tabs = get_page_tabs()
    if not allow_restart or not remaining_tabs:
        return remaining_tabs[0] if remaining_tabs else None

    log(f"[{YELLOW}!{RESET}] Extra tabs persistent. Restarting Brave to guarantee single-window state...")
    kill_existing_brave()
    launch_brave()
    return enforce_single_tab(preferred_url_contains, allow_restart=False)


def launch_brave():
    """
    Spawns Brave with isolated profile and remote debugging enabled on port 9222.
    Navigates directly to LinkedIn feed, then waits for the WebSocket debugger endpoint to appear.
    """
    if is_cdp_available():
        log("[*] Clean Run Safeguard: Existing browser process detected on port 9222.")
        log("[*] Terminating existing session to guarantee a fresh, single-window run...")
        kill_existing_brave()
    else:
        kill_existing_brave()

    log(f"[*] Starting fresh Brave instance with isolated profile ({PROFILE_DIR})...")
    os.makedirs(PROFILE_DIR, exist_ok=True)
    cleanup_profile_locks()

    cmd = [
        "open", "-n", "-a", "/Applications/Brave Browser.app",
        "--args",
        f"--remote-debugging-port={CDP_PORT}",
        f"--user-data-dir={PROFILE_DIR}",
        "--no-first-run",
        "--no-default-browser-check",
        "https://www.linkedin.com/feed/"
    ]

    subprocess.Popen(
        cmd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        start_new_session=True
    )

    log(f"[*] Waiting for browser remote debugging on port {CDP_PORT}...")
    for _ in range(25):
        time.sleep(1)
        if is_cdp_available():
            page_tabs = get_page_tabs()
            if len(page_tabs) > 1:
                enforce_single_tab(allow_restart=False)
            log(f"[{GREEN}OK{RESET}] Fresh Brave session connected with strictly 1 window & tab!")
            return

    log(f"[{RED}ERROR{RESET}] Timed out waiting for browser on port {CDP_PORT}.")
    sys.exit(1)


def is_ws_alive(ws) -> bool:
    """Checks whether the underlying WebSocket connection is open and active."""
    if ws is None:
        return False
    try:
        if hasattr(ws, "state"):
            return getattr(ws.state, "name", "") == "OPEN"
        if hasattr(ws, "closed"):
            return not ws.closed
        return getattr(ws, "close_code", None) is None
    except Exception:
        return False


class ResilientCDPClient:
    """
    Asynchronous Chrome DevTools Protocol (CDP) WebSocket Client.
    Features:
      - Automatic WebSocket reconnection if the connection drops.
      - Enforces per-command asyncio timeouts to prevent script hanging on frozen pages.
      - Tab ID tracking: reconnects to the verified single tab automatically.
      - Native `eval()` executes JavaScript inside the page context and returns native Python types.
      - Native `navigate()` loads URLs and coordinates post-navigation single-tab enforcement.
    """
    def __init__(self, timeout: float = 15.0):
        self.ws = None
        self._msg_id = 0
        self.ws_url = None
        self.timeout = timeout

    async def ensure_connected(self):
        """Establishes or restores the WebSocket connection to the active single tab's debugger URL."""
        if is_ws_alive(self.ws):
            return

        for _ in range(10):
            tab = enforce_single_tab()
            if tab and tab.get("webSocketDebuggerUrl"):
                self.ws_url = tab["webSocketDebuggerUrl"]
                try:
                    self.ws = await asyncio.wait_for(
                        websockets.connect(self.ws_url, max_size=25 * 1024 * 1024),
                        timeout=8.0
                    )
                    return
                except Exception:
                    self.ws = None
            await asyncio.sleep(1)

        raise RuntimeError("Could not establish WebSocket connection to browser tab.")

    async def close(self):
        """Cleanly terminates the WebSocket connection."""
        if self.ws:
            try:
                await asyncio.wait_for(self.ws.close(), timeout=3.0)
            except Exception:
                pass
            self.ws = None

    async def call(self, method: str, params: Optional[dict] = None) -> dict:
        """
        Sends a JSON-RPC 2.0 command over CDP (e.g. Runtime.evaluate, Page.navigate).
        Retries up to 3 times on transient connection drops or timeouts.
        """
        for _ in range(3):
            try:
                await self.ensure_connected()
                self._msg_id += 1
                msg_id = self._msg_id
                payload = {"id": msg_id, "method": method, "params": params or {}}
                await asyncio.wait_for(self.ws.send(json.dumps(payload)), timeout=self.timeout)

                deadline = time.time() + self.timeout
                while True:
                    remaining = max(1.0, deadline - time.time())
                    raw = await asyncio.wait_for(self.ws.recv(), timeout=remaining)
                    data = json.loads(raw)
                    if data.get("id") == msg_id:
                        if "error" in data:
                            raise RuntimeError(f"CDP error: {data['error']}")
                        return data.get("result", {})
            except (websockets.exceptions.ConnectionClosed, asyncio.TimeoutError, RuntimeError):
                await self.close()
                await asyncio.sleep(1.0)
        
        raise RuntimeError(f"Failed to execute CDP call '{method}' after retries.")

    async def eval(self, expression: str):
        """Executes a JavaScript expression in the active page and unwraps the return value."""
        res = await self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True
        })
        val = res.get("result", {})
        return val.get("value")

    async def navigate(self, url: str, wait_sec: float = 3.4):
        """Navigates the tab to a URL, enforces single-tab policy before and after, and pauses for rendering."""
        tab_before = enforce_single_tab()
        if tab_before and self.ws_url and tab_before.get("webSocketDebuggerUrl") != self.ws_url:
            await self.close()
        await self.call("Page.navigate", {"url": url})
        await asyncio.sleep(wait_sec)
        tab_after = enforce_single_tab()
        if tab_after and self.ws_url and tab_after.get("webSocketDebuggerUrl") != self.ws_url:
            await self.close()


async def check_and_verify_login(cdp: ResilientCDPClient, run_checklist: bool = False) -> bool:
    log("[*] Checking LinkedIn authentication status...")
    try:
        current_url = await cdp.eval("window.location.href")
    except Exception:
        current_url = None

    if not current_url or "linkedin.com" not in current_url:
        await cdp.navigate("https://www.linkedin.com/feed/")

    login_check_script = """
        (() => {
            const url = window.location.href;
            const hasGlobalNav = !!document.querySelector('.global-nav') || !!document.querySelector('#global-nav');
            const hasFeed = url.includes('/feed');
            const isLoginPage = url.includes('/login') || url.includes('/checkpoint') || !!document.querySelector('form.login__form');
            
            return {
                url: url,
                isLoggedIn: hasGlobalNav || (hasFeed && !isLoginPage),
                isLoginPage: isLoginPage
            };
        })()
    """

    status = None
    for _ in range(3):
        try:
            status = await cdp.eval(login_check_script)
            if status and status.get("isLoggedIn"):
                break
        except Exception:
            pass
        await asyncio.sleep(1.2)

    if not status or not status.get("isLoggedIn"):
        print(f"\n{BOLD}{YELLOW}[!] LinkedIn is NOT currently logged in.{RESET}")
        print(f"Current page: {status.get('url') if status else 'login page'}\n")
        print(f"{BOLD}👉 ACTION REQUIRED:{RESET}")
        print("   1. Switch to the Brave browser window that just opened.")
        print("   2. Log in to your LinkedIn account.")
        print("   3. Once you are logged in, run this script again:")
        cmd_args = " ".join(sys.argv)
        print(f"      {CYAN}python3 {cmd_args}{RESET}\n")
        print(f"{GREEN}[INFO]{RESET} The Brave browser window will remain open so you can log in without interruption.\n")
        return False

    log(f"[{GREEN}OK{RESET}] LinkedIn session authenticated!")

    if run_checklist:
        print(f"\n{BOLD}Running Readiness Checklist for Module 2 & 3:{RESET}")
        print("  [1/3] Verifying Identity & Profile...")
        profile_info = await cdp.eval("""
            (() => {
                const nameEl = document.querySelector('.feed-identity-module__actor-meta a, .global-nav__me-profile-link');
                return { name: nameEl ? nameEl.innerText.trim() : 'Active Member' };
            })()
        """)
        member_name = profile_info.get("name", "Active Member") if profile_info else "Active Member"
        print(f"        [{GREEN}✓{RESET}] Identified account: {BOLD}{member_name}{RESET}")

        print("  [2/3] Checking Sent Invitations page access...")
        await cdp.navigate("https://www.linkedin.com/mynetwork/invitation-manager/sent/")
        can_access_sent = await cdp.eval("window.location.href.includes('/invitation-manager/sent')")
        if can_access_sent:
            print(f"        [{GREEN}✓{RESET}] Sent Invitations dashboard verified accessible.")

        print("  [3/3] Checking People Search page access...")
        await cdp.navigate("https://www.linkedin.com/search/results/people/?keywords=engineering")
        can_access_search = await cdp.eval("window.location.href.includes('/search/results/people')")
        if can_access_search:
            print(f"        [{GREEN}✓{RESET}] People Search results page verified accessible.")

        await cdp.navigate("https://www.linkedin.com/feed/")

    return True


# ==============================================================================
# SECTION 2: SMART SENIORITY RANKER & FULL EMPLOYEE SCANNER
# ==============================================================================

def has_word(text: str, word: str) -> bool:
    """Checks exact word or phrase with word boundaries."""
    return bool(re.search(r'\b' + re.escape(word) + r'\b', text, re.IGNORECASE))


def has_any(text: str, words: List[str]) -> bool:
    for w in words:
        if has_word(text, w):
            return True
    return False


def is_former_affiliation(text: str, company_lower: str) -> bool:
    """Detects 'Ex-Shopify', 'Ex- Shopify', 'Former Shopify', 'Prev. Shopify', 'Previously at Shopify', 'Alum'."""
    escaped = re.escape(company_lower)
    patterns = [
        rf"\bex\s*[-–—]?\s*{escaped}\b",
        rf"\bformer\s+(?:[\w\s,&]+\s+at\s+)?{escaped}\b",
        rf"\bprev(?:\.|iously)?\s*(?:at|@|:)?\s*[^\n;|]*\b{escaped}\b",
        rf"\balum(?:ni|nus|na)?\s*(?:of|:|-)?\s*{escaped}\b",
    ]
    for pat in patterns:
        if re.search(pat, text, re.IGNORECASE):
            return True
    return False


def get_location_boost(location: str = "", headline: str = "", full_text: str = "") -> Tuple[int, str]:
    """
    Sub-tier country location helper (0 - 10 points):
    Prioritizes candidates geographically by country WITHOUT breaking tier boundaries.
    Because adjacent tiers are separated by at least 60 points, a maximum +10 boost
    acts purely as an intra-tier tie-breaker:
      1. Canada (nationwide: BC, Ontario, Quebec, Alberta, etc.): +10 points
      2. United States (nationwide): +5 points
      3. Rest of the World: +0 points

    Anti-False-Positive Safeguards:
      - Evaluates strictly on `location` + `headline` (ignores `full_text` mutual connection names
        and 'Past:' job lines).
      - Requires 2-letter province/state codes (BC, ON, CA, WA, OR, etc.) to follow a comma or pipe
        delimiter (e.g. 'Vancouver, BC' or 'Seattle, WA') so English words like 'on'/'or' or
        country abbreviations like 'NL' (Netherlands) never false-match.
    """
    loc_only = location.lower().strip()
    hl_only = headline.lower().strip()
    geo_text = f"{loc_only} | {hl_only}"

    # Patterns for Rest-of-World regions (checked on location first so cities like 'Cambridge, UK'
    # or headlines like '| Co-author' in European profiles never false-match US/Canada!)
    mexico_pat = r"\b(?:mexico|méxico|mexico\s+city|cdmx|guadalajara|monterrey)\b"
    anz_pat = r"\b(?:australia|new\s+zealand|sydney|melbourne|brisbane|perth|adelaide|canberra|auckland|wellington|christchurch)\b"
    ukraine_pat = r"\b(?:ukraine|kyiv|kiev|lviv|odesa|odessa|kharkiv|dnipro|vinnytsia|ivano-frankivsk)\b"
    switzerland_pat = r"\b(?:switzerland|zurich|zürich|geneva|genève|basel|lausanne|bern|berne|zug|lucerne)\b"
    eu_uk_pat = (
        r"\b(?:united\s+kingdom|uk|great\s+britain|england|scotland|wales|northern\s+ireland|london|manchester|edinburgh|bristol|belfast|glasgow|oxford|"
        r"austria|vienna|wien|belgium|brussels|antwerp|ghent|bulgaria|sofia|croatia|zagreb|cyprus|nicosia|limassol|"
        r"czechia|czech\s+republic|prague|praha|brno|denmark|copenhagen|aarhus|estonia|tallinn|tartu|finland|helsinki|espoo|"
        r"france|paris|lyon|toulouse|marseille|nice|nantes|bordeaux|lille|germany|deutschland|berlin|munich|münchen|hamburg|frankfurt|cologne|köln|stuttgart|düsseldorf|"
        r"greece|athens|thessaloniki|hungary|budapest|ireland|dublin|cork|galway|italy|italia|rome|roma|milan|milano|turin|torino|bologna|florence|"
        r"latvia|riga|lithuania|vilnius|kaunas|luxembourg|malta|netherlands|nederland|amsterdam|rotterdam|utrecht|eindhoven|the\s+hague|"
        r"poland|polska|warsaw|warszawa|krakow|kraków|cracow|wroclaw|wrocław|poznan|poznań|gdansk|gdańsk|katowice|lodz|łódź|"
        r"portugal|lisbon|lisboa|porto|braga|romania|bucharest|bucurești|cluj|timisoara|iasi|slovakia|bratislava|kosice|slovenia|ljubljana|"
        r"spain|españa|madrid|barcelona|catalonia|cataluña|valencia|seville|sevilla|malaga|málaga|bilbao|zaragoza|alicante|"
        r"sweden|stockholm|gothenburg|göteborg|malmö|malmo|uppsala|europe|european\s+union)\b"
    )

    # If the profile's dedicated Location field explicitly identifies a non-North-American region, return it immediately
    if re.search(mexico_pat, loc_only):
        return 0, "Mexico"
    if re.search(anz_pat, loc_only):
        return 0, "Australia & NZ"
    if re.search(ukraine_pat, loc_only):
        return 0, "Ukraine"
    if re.search(switzerland_pat, loc_only):
        return 0, "Switzerland"
    if re.search(eu_uk_pat, loc_only):
        return 0, "UK / Europe"

    # 1. Canada (nationwide: +10 points)
    canada_pat = (
        r"\b(?:canada|british\s+columbia|ontario|quebec|québec|alberta|manitoba|saskatchewan|nova\s+scotia|new\s+brunswick|newfoundland|pei|yukon|"
        r"vancouver|greater\s+vancouver|metro\s+vancouver|burnaby|richmond|surrey|coquitlam|delta|langley|north\s+vancouver|west\s+vancouver|victoria|kelowna|whistler|sicamous|nanaimo|kamloops|"
        r"toronto|greater\s+toronto|gta|montreal|montréal|ottawa|calgary|edmonton|waterloo|kitchener|mississauga|brampton|markham|vaughan|oakville|burlington|hamilton|london,\s*on|windsor|kingston|peterborough|courtice|richmond\s+hill|winnipeg|halifax|quebec\s+city|saskatoon|regina)\b"
    )
    if re.search(canada_pat, geo_text):
        return 10, "Canada"
    if re.search(r",\s*(?:bc|b\.c\.|on|qc|ab|mb|sk|ns|nb)\b(?!-)", loc_only) or loc_only in ("bc", "b.c."):
        return 10, "Canada"

    # 2. United States (nationwide: +5 points)
    us_pat = (
        r"\b(?:united\s+states|usa|u\.s\.a?|u\.s\.|california|washington|new\s+york|texas|massachusetts|colorado|"
        r"illinois|georgia|florida|north\s+carolina|south\s+carolina|oregon|utah|virginia|pennsylvania|ohio|michigan|arizona|minnesota|"
        r"new\s+jersey|connecticut|maryland|tennessee|indiana|wisconsin|missouri|nevada|idaho|new\s+mexico|kansas|vermont|hawaii|kentucky|iowa|alabama|louisiana|oklahoma|nebraska|maine|new\s+hampshire|rhode\s+island|delaware|montana|alaska|wyoming|north\s+dakota|south\s+dakota|west\s+virginia|arkansas|mississippi|"
        r"san\s+francisco|bay\s+area|silicon\s+valley|seattle|bellevue|redmond|kirkland|los\s+angeles|san\s+diego|san\s+jose|palo\s+alto|mountain\s+view|sunnyvale|cupertino|menlo\s+park|redwood\s+city|irvine|santa\s+monica|"
        r"austin|nyc|brooklyn|manhattan|chicago|boston|denver|boulder|atlanta|miami|fort\s+lauderdale|portland|salt\s+lake\s+city|dallas|houston|raleigh|durham|chapel\s+hill|philadelphia|pittsburgh|washington\s+dc|baltimore|detroit|minneapolis|phoenix|las\s+vegas|kansas\s+city|honolulu|indianapolis|charlotte|nashville)\b"
    )
    if re.search(us_pat, geo_text):
        return 5, "United States"
    if re.search(r",\s*(?:ca|wa|ny|tx|ma|co|il|ga|fl|nc|sc|or|ut|va|pa|oh|mi|az|mn|nj|ct|md|tn|in|wi|mo|nv|id|nm|ks|vt|hi|ky|ia|al|la|ok|ne|me|nh|ri|de|mt|ak|wy|nd|sd|wv|ar|ms|dc)\b(?!-)", loc_only):
        return 5, "United States"

    # 3. Rest of the World fallback check on combined text (0 boost points, preserves strict tier boundary)
    if re.search(mexico_pat, geo_text):
        return 0, "Mexico"
    if re.search(anz_pat, geo_text):
        return 0, "Australia & NZ"
    if re.search(ukraine_pat, geo_text):
        return 0, "Ukraine"
    if re.search(switzerland_pat, geo_text):
        return 0, "Switzerland"
    if re.search(eu_uk_pat, geo_text):
        return 0, "UK / Europe"

    return 0, ""


def calculate_smart_score(
    name: str,
    headline: str,
    full_text: str,
    target_company: str,
    enforced_company_facet: bool = False,
    location: str = ""
) -> Tuple[bool, int, str]:
    """
    Smart seniority scoring and company affiliation verification engine.
    
    Design & Logic:
    ---------------
    1. STAGE 1 - HARD EXCLUSIONS:
       - Strips noise profiles like student, intern, volunteer, voiceover, and OpenVPN spam.
       - Discards candidates with former affiliation in headline (e.g. 'Ex-Shopify', 'Alum of Shopify').
    
    2. STAGE 2 - ACTIVE EMPLOYMENT VERIFICATION:
       - Splits candidate card text into distinct 'Current:' and 'Past:' job lines.
       - Rejects profiles who only worked at the company in the past ('Past: ... at Shopify')
         and now work elsewhere.
       - Rejects external agencies, partners, and consultants (e.g. 'Shopify Plus Partner', 'Agency').
       - Detects if headline states 'at <OtherCompany>' (e.g. 'Recruiter at AMD' when scanning Shopify).
       - Requires active company mention in Current role/Headline UNLESS search was conducted with an
         enforced official currentCompany facet without conflicting 'at OtherCompany' headlines.
    
    3. STAGE 3 - SENIORITY MAPPING & TIER-SAFE LOCATION PRIORITY:
       - Maps the candidate to their exact Seniority Tier (Tier 1A through Tier 4).
       - Applies the intra-tier country sub-priority (Canada +10 > US +5 > Rest of World +0).
       - Returns: (is_valid, final_score, display_tier_label)
    """
    combined_all = f"{name} {headline} {full_text}".lower()
    hl_lower = headline.lower()
    co_lower = target_company.lower().strip()

    # --- 1. Hard negative exclusions ---
    # Reject anonymous / hidden LinkedIn profiles ("LinkedIn Member")
    if not name or name.strip().lower() == "linkedin member":
        return False, 0, "Excluded (Anonymous LinkedIn Member)"

    # Discard OpenVPN profiles (often automated VPN setup tutorials or spam)
    if "openvpn" in combined_all or "open vpn" in combined_all:
        return False, 0, "Excluded (OpenVPN)"
    
    # Exclude students, interns, campus ambassadors, and executive/administrative assistants
    # Safeguard: Do NOT exclude University/Campus/Intern Recruiters or Talent/Program Managers!
    is_recruiter_or_leader = has_any(hl_lower, [
        "recruiter", "recruiting", "recruitment", "talent", "sourcer", "hr",
        "people", "manager", "director", "head", "lead", "partner", "coordinator"
    ])
    if has_any(hl_lower, [
        "voiceover", "voice talent", "campus ambassador",
        "volunteer", "executive assistant", "administrative assistant"
    ]) or "ea to " in hl_lower:
        return False, 0, "Excluded (Non-relevant)"
    if has_any(hl_lower, ["student", "intern", "internship"]) and not is_recruiter_or_leader:
        return False, 0, "Excluded (Student/Intern)"
    
    # Exclude headlines advertising former affiliation (e.g. "Ex-Shopify", "Alum of Shopify")
    if is_former_affiliation(hl_lower, co_lower):
        return False, 0, "Excluded (Former/Ex in Headline)"

    # Split card lines into Current, Past, and other content lines to analyze job trajectory
    lines = [l.strip() for l in full_text.split('\n') if l.strip()]
    current_lines: List[str] = []
    past_lines: List[str] = []

    for line in lines:
        ll = line.lower()
        if ll.startswith("current:"):
            current_lines.append(ll)
        elif ll.startswith("past:"):
            past_lines.append(ll)

    current_str = " ".join(current_lines)
    past_str = " ".join(past_lines)

    # --- 2. Verify active employment at target_company ---
    in_current_line = (co_lower in current_str) and not is_former_affiliation(current_str, co_lower)
    in_headline = (co_lower in hl_lower) and not is_former_affiliation(hl_lower, co_lower)
    in_past_line = co_lower in past_str

    # Reject external partner/agency headlines like "Shopify Plus Agency" or "Shopify Partner"
    if re.search(rf"\b{re.escape(co_lower)}\s+(?:plus\s+)?(?:agency|partner|consultant|expert|freelancer|merchant|store|developer\s+agency)\b", hl_lower):
        return False, 0, "Excluded (External Partner/Agency)"

    # If Headline explicitly states "at <OtherCompany>" or "@ <OtherCompany>" and does NOT mention target_company,
    # reject them to avoid capturing former employees whose profiles appear in search results.
    non_company_at_prefixes = (
        "scale", "large", "heart", "speed", "work", "home", "all", "least", "most",
        "first", "last", "once", "glance", "a ", "an ", "the ", "our ", "my ", "your ",
        "high ", "low ", "full ", "peak ", "top ", "risk", "ease", "hand", "length",
        "night", "noon", "present", "times", "university", "college", "school", "best"
    )
    raw_at_matches = re.findall(r"(?:\bat\s+|(?<!\w)@\s*)([a-z0-9][^\n|•,;()]*)", hl_lower)
    company_at_matches = [
        m.strip() for m in raw_at_matches
        if m.strip() and "@" not in m and not m.strip().startswith(non_company_at_prefixes) and co_lower not in m.lower()
    ]
    if company_at_matches and not in_headline and not in_current_line:
        return False, 0, f"Excluded (Headline states another company: {company_at_matches[0][:30]})"

    # If a Current: line exists and explicitly specifies a DIFFERENT company (and not target_company)
    if current_lines and not in_current_line:
        if " at " in current_str or " @" in current_str:
            return False, 0, "Excluded (Currently at another company)"

    # If they only have a Past: line mentioning target_company, and neither Current nor Headline has target_company
    if in_past_line and not in_current_line:
        if not in_headline or re.search(r"\b(?:at|@)\s*(?!" + re.escape(co_lower) + r"\b)[a-z0-9]", hl_lower):
            return False, 0, "Excluded (Past employee)"

    # Candidate must either explicitly mention target_company in Current role / Headline OR come from
    # a verified currentCompany facet without conflicting 'at OtherCompany' signals.
    if not (in_current_line or in_headline or enforced_company_facet):
        return False, 0, "Excluded (Company not in Current role or Headline)"

    # --- 3. Build clean active_role_text for title scoring ---
    # Strictly evaluates Headline + Current line ONLY (never Past jobs or Mutual Connections)
    # Strip "ex-founder", "former founder", "ex-ceo", "ex-cto" phrases so past startup titles
    # in a headline don't falsely promote someone to current C-Level at target_company.
    active_role_text = re.sub(
        r"\b(?:ex|former|prev(?:ious|iously)?)\s*[-–—]?\s*(?:co-?founder|founder|ceo|cto|coo|cpo|vp|director)\b",
        " ",
        f"{hl_lower} {current_str}"
    )
    active_role_text = re.sub(
        r"\b(?:office|staff|assistant|advisor)\s+(?:of|to)\s+(?:the\s+)?(?:ceo|cto|coo|cfo|founder)\b",
        " ",
        active_role_text
    )

    base_score = 200
    tier_name = "Tier 4: Verified Employee"

    # ==========================================================================
    # TIER 1: TALENT & RECRUITING (Smart Seniority Breakdown)
    # ==========================================================================
    if has_any(active_role_text, [
        "chief people", "chief human resources", "chro", "vp people", "vp, people", "vp of people",
        "vp talent", "vp of talent", "vp hr", "vp of hr", "vp, hr", "vp human resources",
        "head of talent", "head of recruiting", "head of talent acquisition", "head of ta",
        "head of hr", "head of people", "head of recruitment", "head of executive search",
        "director of talent", "director of recruiting", "director, talent", "director, recruiting",
        "director of talent acquisition", "director, head of hr", "director of hr", "director of people",
        "director of executive search", "global head of talent"
    ]):
        base_score = 2000
        tier_name = "Tier 1A: Executive Talent Leader"

    elif has_any(active_role_text, [
        "recruiting manager", "recruitment manager", "talent acquisition manager", "ta manager",
        "manager, talent acquisition", "manager, recruiting", "recruiting leader", "recruitment leader",
        "talent leader", "talent acquisition leader", "lead recruiter", "principal recruiter",
        "staff recruiter", "talent acquisition lead", "lead technical recruiter",
        "principal technical recruiter", "recruiting lead", "lead talent partner",
        "executive search lead", "lead executive recruiter"
    ]):
        base_score = 1750
        tier_name = "Tier 1B: Lead / Manager Recruiter"

    elif has_any(active_role_text, [
        "senior technical recruiter", "sr. technical recruiter", "sr technical recruiter",
        "senior recruiter", "sr. recruiter", "sr recruiter", "senior talent partner",
        "senior talent acquisition", "sr. talent acquisition", "sr talent acquisition",
        "senior engineering recruiter", "senior r&d recruiter", "senior executive recruiter",
        "executive recruiter", "executive search partner"
    ]):
        base_score = 1600
        tier_name = "Tier 1C: Senior Technical Recruiter"

    elif has_any(active_role_text, [
        "technical recruiter", "engineering recruiter", "r&d recruiter", "recruiter",
        "recruitment", "recruiting", "talent acquisition partner", "executive search",
        "talent acquisition specialist", "talent acquisition", "talent partner", "recruiting partner"
    ]):
        base_score = 1400
        tier_name = "Tier 1D: Technical Recruiter"

    elif has_any(active_role_text, [
        "lead sourcer", "senior sourcer", "technical sourcer", "talent sourcer", "sourcer",
        "people operations", "people partner", "hr business partner", "hrbp", "human resources",
        "hr manager", "people experience", "talent operations"
    ]) or has_word(active_role_text, "hr") or (has_word(active_role_text, "talent") and f"@{co_lower}" in active_role_text.replace(" ", "")):
        base_score = 1250
        tier_name = "Tier 1E: Sourcer / People Partner"

    # ==========================================================================
    # TIER 2: EXECUTIVE LEADERSHIP & PRODUCT MANAGEMENT
    # ==========================================================================
    elif has_any(active_role_text, [
        "chief executive", "ceo", "chief technology", "cto", "chief operating", "coo",
        "chief product officer", "co-founder", "cofounder", "founder"
    ]):
        base_score = 1150
        tier_name = "Tier 2A: Founder / CEO / CTO"

    elif has_any(active_role_text, [
        "svp of product", "svp, product", "svp product", "evp of product",
        "vp of product", "vp, product", "vp product", "vice president of product", "head of product",
        "director of product", "director, product", "director of product management"
    ]):
        base_score = 1050
        tier_name = "Tier 2B: Product Executive"

    elif has_any(active_role_text, [
        "principal product manager", "lead product manager", "group product manager",
        "staff product manager", "senior product manager", "sr. product manager",
        "sr product manager", "lead technical product manager", "senior technical product manager"
    ]):
        base_score = 950
        tier_name = "Tier 2C: Senior / Lead Product Manager"

    elif has_any(active_role_text, [
        "product manager", "technical product manager", "product lead", "associate product manager"
    ]) or has_word(active_role_text, "pm"):
        base_score = 850
        tier_name = "Tier 2D: Product Manager"

    # ==========================================================================
    # TIER 3: ENGINEERING MANAGEMENT, ARCHITECTS & SENIOR TECH
    # ==========================================================================
    elif has_any(active_role_text, [
        "svp of engineering", "svp, engineering", "svp engineering",
        "evp of engineering", "evp, engineering", "vp of engineering", "vp, engineering",
        "vp engineering", "vice president of engineering", "head of engineering",
        "director of engineering", "director, engineering", "director of software engineering"
    ]):
        base_score = 780
        tier_name = "Tier 3A: Engineering Director / VP"

    elif has_any(active_role_text, [
        "senior engineering manager", "sr. engineering manager", "engineering manager",
        "eng manager", "engineering mgr", "software engineering manager", "dev manager",
        "development manager", "software development manager", "sdm", "engineering lead",
        "tech lead manager", "tlm"
    ]):
        base_score = 720
        tier_name = "Tier 3B: Engineering Manager"

    elif has_any(active_role_text, [
        "chief architect", "principal architect", "software architect", "solutions architect",
        "enterprise architect", "systems architect", "architect", "distinguished engineer",
        "fellow", "staff engineer", "staff software engineer", "staff developer",
        "principal engineer", "principal software engineer", "principal developer"
    ]):
        base_score = 650
        tier_name = "Tier 3C: Architect / Staff Engineer"

    elif has_any(active_role_text, [
        "senior software engineer", "sr. software engineer", "sr software engineer",
        "senior developer", "sr. developer", "sr developer", "senior engineer",
        "sr. engineer", "sr engineer", "lead developer", "lead engineer", "lead software engineer"
    ]):
        base_score = 580
        tier_name = "Tier 3D: Senior Software Engineer"

    elif has_any(active_role_text, [
        "software engineer", "software developer", "developer", "backend engineer",
        "frontend engineer", "full stack", "fullstack", "systems engineer", "ml engineer",
        "machine learning engineer", "data engineer", "security engineer", "devops engineer"
    ]):
        base_score = 450
        tier_name = "Tier 3E: Software Engineer"

    else:
        base_score = 200
        tier_name = "Tier 4: Verified Employee"

    # Intra-tier country sub-priority (Canada: +10, United States: +5, Rest of World: +0)
    loc_boost, loc_label = get_location_boost(location, headline, full_text)
    total_score = base_score + loc_boost
    display_tier = f"{tier_name} ({loc_label})" if loc_label else tier_name

    return True, total_score, display_tier


async def resolve_company_facet(cdp: ResilientCDPClient, company_name: str) -> Optional[str]:
    """
    Resolves the official `currentCompany` JSON array string (e.g. '["784652","10462386"]')
    by navigating to the target company's official LinkedIn page and reading the "X employees" search link.
    Never scans raw page HTML for `urn:li:fsd_company` (which contains the logged-in user's own company!).
    """
    log(f"[*] Resolving official LinkedIn Company Page for [{BOLD}{company_name}{RESET}]...")
    enc_co = urllib.parse.quote(company_name)
    search_url = f"https://www.linkedin.com/search/results/companies/?keywords={enc_co}&origin=GLOBAL_SEARCH_HEADER"
    await cdp.navigate(search_url, wait_sec=3.8)

    company_url = await cdp.eval(f"""
    (() => {{
        const target = {json.dumps(company_name.lower().strip())};
        const main = document.querySelector('main') || document.body;
        const links = Array.from(main.querySelectorAll('a[href*="/company/"]'))
            .filter(a => !a.href.includes('/company/unavailable'));

        // 1. Prefer exact title match on the first line of the company link text
        for (const a of links) {{
            const firstLine = ((a.innerText || '').split('\\n')[0] || '').trim().toLowerCase();
            if (firstLine === target) {{
                return a.href.split('?')[0];
            }}
        }}
        // 2. Prefix/word match (e.g. "Mozilla" -> "Mozilla Corporation" or "Block" -> "Block, Inc.")
        for (const a of links) {{
            const firstLine = ((a.innerText || '').split('\\n')[0] || '').trim().toLowerCase();
            if (firstLine.startsWith(target + ' ') || firstLine.startsWith(target + ',') || target.startsWith(firstLine + ' ')) {{
                return a.href.split('?')[0];
            }}
        }}
        // 3. Fallback to first company link inside main search results
        for (const a of links) {{
            const text = (a.innerText || '').trim();
            if (text.length > 0) return a.href.split('?')[0];
        }}
        return null;
    }})()
    """)

    if not company_url:
        log(f"[{YELLOW}!{RESET}] Could not find company page for {company_name}; using keyword search.")
        return None

    log(f"[*] Visiting official company page: {company_url}")
    await cdp.navigate(company_url, wait_sec=3.8)

    # Scrape the official 'X employees' search link inside <main>.
    # Why this approach:
    # 1. On LinkedIn company pages, the 'See all X employees' button contains the true
    #    currentCompany facet query parameter: e.g. currentCompany=["784652","10462386"].
    # 2. Scanning document.documentElement.innerHTML for `urn:li:fsd_company` is strictly avoided
    #    because the logged-in user's own profile metadata in <head> contains their current employer URN.
    facet_raw = await cdp.eval("""
    (() => {
        const main = document.querySelector('main') || document.body;
        const links = Array.from(main.querySelectorAll('a[href*="currentCompany="]'));
        // Prioritize official COMPANY_PAGE_CANNED_SEARCH links without pastCompany filters
        const sortedLinks = links.sort((a, b) => {
            const aClean = a.href.includes('COMPANY_PAGE_CANNED_SEARCH') && !a.href.includes('pastCompany=') ? 0 : 1;
            const bClean = b.href.includes('COMPANY_PAGE_CANNED_SEARCH') && !b.href.includes('pastCompany=') ? 0 : 1;
            return aClean - bClean;
        });
        for (const a of sortedLinks) {
            try {
                if (a.href.includes('pastCompany=')) continue;
                const u = new URL(a.href);
                const cc = u.searchParams.get('currentCompany');
                if (cc && cc.startsWith('[')) return cc;
            } catch (e) {}
        }
        return null;
    })()
    """)

    if facet_raw:
        log(f"[{GREEN}OK{RESET}] Resolved {company_name} currentCompany facet: {BOLD}{facet_raw}{RESET}")
        return facet_raw

    log(f"[{YELLOW}!{RESET}] Could not extract currentCompany link from {company_url}; using strict keyword search.")
    return None


async def parse_cards_on_page(cdp: ResilientCDPClient) -> List[Dict[str, str]]:
    """
    Extracts candidate profile card data from the current LinkedIn search page.
    
    Dual-DOM Parsing Heuristics (Supports both SDUI & Classic entity-result DOM):
    -----------------------------------------------------------------------------
    1. Discovers candidate anchor tags (`a[href*='/in/']`) inside `<main>`.
    2. Candidate card vs Mutual Connections:
       - Mutual connection sub-links (inside `.entity-result__simple-insight` or secondary links
         within an already-parsed card container) are strictly skipped.
    3. Headline & Location Extraction:
       - First checks explicit semantic selectors (`.entity-result__primary-subtitle` and
         `.entity-result__secondary-subtitle`).
       - Falls back to line-by-line extraction from the anchor or card container text,
         filtering out degree badges ('• 2nd'), pronouns ('she/her'), and button labels.
    """
    js = """
    (() => {
        const results = [];
        const seenUrls = new Set();
        const seenContainers = new Set();
        const main = document.querySelector('main') || document.body;
        const anchors = Array.from(main.querySelectorAll("a[href*='/in/']"));
        const noiseLineRe = /^(?:•?\\s*(?:1st|2nd|3rd\\+?)\\b|(?:she\\/her|he\\/him|they\\/them|she\\/they|he\\/they|ze\\/zir)\\b|(?:connect|message|follow|pending|verified profile|view\\s+.*profile)\\b)/i;
        const summaryLineRe = /^(?:current:|past:|education:|skills:|•|\\d+\\s+mutual\\s+connection)/i;

        for (const a of anchors) {
            const rawHref = a.href.split('?')[0];
            if (!rawHref.includes('/in/') || rawHref.endsWith('/in/') || rawHref.includes('unavailable')) continue;
            if (seenUrls.has(rawHref)) continue;

            // Ignore mutual connection links inside insight footers
            if (a.closest('.entity-result__simple-insight, .reusable-search-simple-insight')) continue;

            const container = a.closest('[role="listitem"], [data-view-name="search-entity-result-universal-template"], li.reusable-search__result-container, .entity-result__item, li') || a.parentElement;
            if (container && seenContainers.has(container)) continue;

            const anchorText = (a.innerText || '').trim();
            if (!anchorText) continue;

            // If anchor is single-line, verify it's not a mutual connection sentence ("John Doe and 3 other mutual connections")
            if (!anchorText.includes('\\n') && /mutual\\s+connection|other\\s+connection/i.test(anchorText)) continue;

            seenUrls.add(rawHref);
            if (container) seenContainers.add(container);

            const fullText = container ? container.innerText.trim() : anchorText;
            const anchorLines = anchorText.split('\\n').map(l => l.trim()).filter(Boolean);
            let name = anchorLines[0]
                ? anchorLines[0]
                    .replace(/^View\\s+/i, '')
                    .replace(/['’]s\\s+profile$/i, '')
                    .replace(/\\s*•\\s*.*$/, '')
                    .replace(/\\s*\\((?:she|he|they)\\/.*\\)$/i, '')
                    .trim()
                : '';

            // 1. Try explicit semantic DOM selectors first (Classic LinkedIn search DOM)
            const primarySub = container ? container.querySelector('.entity-result__primary-subtitle') : null;
            const secondarySub = container ? container.querySelector('.entity-result__secondary-subtitle') : null;

            let headline = primarySub ? (primarySub.innerText || '').trim() : '';
            let location = secondarySub ? (secondarySub.innerText || '').trim() : '';

            // 2. Fallback to multi-line anchor or container lines (New LinkedIn SDUI DOM)
            if (!headline || !location) {
                const sourceLines = anchorLines.length >= 3
                    ? anchorLines.slice(1)
                    : (container ? container.innerText.split('\\n').map(l => l.trim()).filter(Boolean) : []);

                const contentLines = sourceLines.filter(l => {
                    if (!l || noiseLineRe.test(l) || summaryLineRe.test(l)) return false;
                    if (name && l.toLowerCase().startsWith(name.toLowerCase())) return false;
                    return true;
                });

                if (!headline) headline = contentLines[0] || '';
                if (!location) location = contentLines[1] || '';
            }

            if (!name || name.toLowerCase() === 'linkedin member') continue;

            results.push({
                url: rawHref,
                name: name,
                headline: headline,
                location: location,
                full: fullText
            });
        }
        return results;
    })()
    """
    return await cdp.eval(js) or []


# ==============================================================================
# MULTI-SHARD DEFINITIONS (Bypassing LinkedIn's 1,000-Profile Search Ceiling)
# ==============================================================================
# LinkedIn caps standard search queries at 100 pages * 10 results = 1,000 profiles.
# Slicing the company pool across 8 targeted regional & connection-degree shards expands
# the potential extractable pool up to 8,000 employees while focusing on Canada/US/Europe/Mexico/ANZ.
# ==============================================================================
# All 27 EU Member States + United Kingdom + Switzerland + Ukraine (Official LinkedIn Country geoUrns)
# LinkedIn People Search requires explicit country-level geoUrn IDs (continent codes do not expand).
EU_UK_CH_UA_GEO_URNS: List[str] = [
    "101165590",  # United Kingdom
    "106693272",  # Switzerland
    "102264497",  # Ukraine
    "103883259",  # Austria
    "100565514",  # Belgium
    "105333783",  # Bulgaria
    "104688944",  # Croatia
    "106774002",  # Cyprus
    "104508036",  # Czechia
    "104514075",  # Denmark
    "102974008",  # Estonia
    "100456013",  # Finland
    "105015875",  # France
    "101282230",  # Germany
    "104677530",  # Greece
    "100288700",  # Hungary
    "104738515",  # Ireland
    "103350119",  # Italy
    "104341318",  # Latvia
    "101464403",  # Lithuania
    "104042105",  # Luxembourg
    "100961908",  # Malta
    "102890719",  # Netherlands
    "105072130",  # Poland
    "100364837",  # Portugal
    "106670623",  # Romania
    "103119917",  # Slovakia
    "106137034",  # Slovenia
    "105646813",  # Spain
    "105117694",  # Sweden
]

SCAN_SHARDS: List[Dict[str, Any]] = [
    {
        "name": "Canada (2nd Degree)",
        "geo": ["101174742"],  # Canada
        "network": ["S"],       # 2nd degree (mutual connections = highest acceptance)
        "country_tag": "Canada"
    },
    {
        "name": "Canada (3rd+ Degree)",
        "geo": ["101174742"],  # Canada
        "network": ["O"],       # 3rd+ degree (out of immediate network)
        "country_tag": "Canada"
    },
    {
        "name": "United States (2nd Degree)",
        "geo": ["103644278"],  # United States
        "network": ["S"],
        "country_tag": "United States"
    },
    {
        "name": "United States (3rd+ Degree)",
        "geo": ["103644278"],  # United States
        "network": ["O"],
        "country_tag": "United States"
    },
    {
        "name": "EU (All 27), UK, Switzerland & Ukraine (2nd Degree)",
        "geo": EU_UK_CH_UA_GEO_URNS,
        "network": ["S"],
        "country_tag": "UK / Europe"
    },
    {
        "name": "EU (All 27), UK, Switzerland & Ukraine (3rd+ Degree)",
        "geo": EU_UK_CH_UA_GEO_URNS,
        "network": ["O"],
        "country_tag": "UK / Europe"
    },
    {
        "name": "Mexico",
        "geo": ["103323778"],  # Mexico country code
        "network": None,        # Single search captures all (smaller regional pool)
        "country_tag": "Mexico"
    },
    {
        "name": "Australia & New Zealand",
        "geo": ["101452733", "105490917"],  # 101452733 = Australia, 105490917 = New Zealand
        "network": None,        # Single search captures all
        "country_tag": "Australia & NZ"
    }
]


def build_shard_url(company_facet: Optional[str], company_name: str, shard: Dict[str, Any], page: int = 1) -> str:
    """Builds a compact faceted LinkedIn search URL for a given shard and page number."""
    params = {}
    if company_facet:
        params["currentCompany"] = company_facet
    else:
        params["keywords"] = company_name

    if shard.get("geo"):
        params["geoUrn"] = json.dumps(shard["geo"], separators=(',', ':'))
    if shard.get("network"):
        params["network"] = json.dumps(shard["network"], separators=(',', ':'))

    params["origin"] = "FACETED_SEARCH" if company_facet else "GLOBAL_SEARCH_HEADER"
    if page > 1:
        params["page"] = str(page)

    return f"https://www.linkedin.com/search/results/people/?{urllib.parse.urlencode(params)}"


async def scan_all_employees_to_cache(
    cdp: ResilientCDPClient,
    company_name: str,
    force_rescan: bool = False
) -> List[Dict[str, Any]]:
    """
    Scans ALL employees for the given company across 8 targeted geographic and connection-degree shards:
      1. Canada (2nd Degree)
      2. Canada (3rd+ Degree)
      3. United States (2nd Degree)
      4. United States (3rd+ Degree)
      5. Europe, UK, Switzerland & Ukraine (2nd Degree)
      6. Europe, UK, Switzerland & Ukraine (3rd+ Degree)
      7. Mexico
      8. Australia & New Zealand
    Bypasses LinkedIn's 1,000-profile search ceiling (potential pool of up to 8,000 profiles),
    deduplicates profiles in O(1) memory, supports shard & page-level checkpoint resume from /tmp/,
    and sorts locally by seniority + tier-safe location booster before saving to ~/.linkedscript/<company>_employees.txt.
    """
    slug = get_company_slug(company_name)
    raw_tmp_path = f"/tmp/{slug}_employees_raw.json"
    sorted_tmp_path = f"/tmp/{slug}_employees_sorted.txt"
    final_cache_path = get_cache_filepath(company_name)

    # Preserve historical CONNECTION SENT / SKIPPED_EMAIL / ALREADY_CONTACT statuses and profile metadata across rescans
    known_statuses = load_known_statuses(company_name)
    known_profiles = load_known_profiles(company_name)
    if known_statuses:
        log(f"[*] Loaded {len(known_statuses)} historical profile status record(s) to preserve across scan.")

    # When forcing a fresh rescan, immediately clear stale /tmp/ checkpoints
    if force_rescan:
        for stale_tmp in (raw_tmp_path, sorted_tmp_path):
            if os.path.exists(stale_tmp):
                try:
                    os.remove(stale_tmp)
                except Exception:
                    pass

    log(f"\n=======================================================")
    log(f"Stage 2: MULTI-SHARD FULL SCAN of All Employees at [{company_name}]")
    log(f"Mode: {len(SCAN_SHARDS)} Geo & Connection-Degree Shards (Bypasses 1,000-profile ceiling)")
    log(f"Temporary workspace: {raw_tmp_path}")
    log(f"Final persistent destination: {final_cache_path}")
    log(f"=======================================================\n")

    all_scanned_map: Dict[str, Dict[str, Any]] = {}
    start_shard_idx = 0
    start_page = 1
    company_facet = None

    # Resume from /tmp/ checkpoint if available and not forced to start from scratch
    if not force_rescan and os.path.exists(raw_tmp_path):
        try:
            with open(raw_tmp_path, "r", encoding="utf-8") as f:
                ckpt = json.load(f)
            if isinstance(ckpt, dict) and ckpt.get("company", "").lower() == company_name.lower().strip():
                for c in ckpt.get("candidates", []):
                    u_key = normalize_profile_url(c["url"]).lower()
                    c["location"] = c.get("location", "") or known_profiles.get(u_key, {}).get("location", "")
                    if u_key in known_statuses:
                        c["status"] = known_statuses[u_key]
                    else:
                        c["status"] = c.get("status", "CONNECTION NO SENT").strip().upper() or "CONNECTION NO SENT"
                    all_scanned_map[u_key] = c
                start_shard_idx = int(ckpt.get("last_shard_idx", 0))
                start_page = int(ckpt.get("last_page", 0)) + 1
                company_facet = ckpt.get("company_facet")
                if start_page > 100:
                    start_shard_idx += 1
                    start_page = 1
                if all_scanned_map and start_shard_idx < len(SCAN_SHARDS):
                    shard_name = SCAN_SHARDS[start_shard_idx]["name"]
                    log(f"[{GREEN}RESUME{RESET}] Resuming interrupted scan from Shard {start_shard_idx + 1}/{len(SCAN_SHARDS)} [{shard_name}] Page {start_page} ({len(all_scanned_map)} employees in /tmp/)...")
        except Exception:
            all_scanned_map = {}
            start_shard_idx = 0
            start_page = 1

    if not company_facet:
        company_facet = await resolve_company_facet(cdp, company_name)
    has_facet = bool(company_facet)

    interrupted = False
    halt_all_shards = False

    try:
        for shard_idx in range(start_shard_idx, len(SCAN_SHARDS)):
            if halt_all_shards:
                break

            shard = SCAN_SHARDS[shard_idx]
            shard_name = shard["name"]
            current_start_page = start_page if shard_idx == start_shard_idx else 1
            consecutive_empty_pages = 0
            shard_added = 0

            log(f"\n[*] ---------------------------------------------------")
            log(f"[*] Starting Shard {shard_idx + 1}/{len(SCAN_SHARDS)}: [{BOLD}{shard_name}{RESET}]")
            log(f"[*] ---------------------------------------------------")

            for page in range(current_start_page, 101):
                page_url = build_shard_url(company_facet, company_name, shard, page)
                await cdp.navigate(page_url, wait_sec=random.uniform(3.2, 4.6))

                # Smooth human scroll to bottom so all 10 cards and the Next pagination button render
                scroll_steps = random.randint(3, 4)
                for _ in range(scroll_steps):
                    scroll_px = random.randint(500, 750)
                    await cdp.eval(f"window.scrollBy(0, {scroll_px});")
                    await asyncio.sleep(random.uniform(0.25, 0.45))

                page_state = await cdp.eval("""
                (() => {
                    const body = document.body ? document.body.innerText.toLowerCase() : '';
                    const url = window.location.href.toLowerCase();
                    const nextBtn = Array.from(document.querySelectorAll('button')).find(
                        b => (b.innerText || '').trim() === 'Next' || (b.getAttribute('aria-label') || '') === 'Next'
                    );
                    return {
                        body,
                        url,
                        hasNext: !!(nextBtn && !nextBtn.disabled)
                    };
                })()
                """) or {}

                body_text = page_state.get("body", "")
                curr_url = page_state.get("url", "")
                has_next = page_state.get("hasNext", False)

                # CRITICAL SAFEGUARD: If LinkedIn triggers a Commercial Use Limit or Security Checkpoint,
                # halt ALL remaining shards immediately (not just the current shard) to protect the account.
                if "commercial use limit" in body_text or "/checkpoint/" in curr_url:
                    log(f"{RED}[!] ALERT: LinkedIn search limit or security checkpoint detected! Halting all shards and saving collected profiles...{RESET}")
                    halt_all_shards = True
                    interrupted = True
                    break

                if "no results found" in body_text or "try removing filters" in body_text:
                    log(f"    Page {page}: No further results in this shard.")
                    break

                cards = await parse_cards_on_page(cdp)
                new_on_page = 0

                for card in cards:
                    norm_u = normalize_profile_url(card["url"])
                    u_key = norm_u.lower()
                    if u_key in all_scanned_map:
                        continue

                    # Ensure the candidate's location string explicitly includes the shard's geographic tag
                    # (e.g. "Canada" or "United States") so even smaller cities/suburbs or cards with blank
                    # location subtitles are 100% guaranteed to retain their geographic code in the TXT cache!
                    prev_prof = known_profiles.get(u_key, {})
                    raw_card_loc = card.get("location", "").strip() or prev_prof.get("location", "")
                    if not card.get("headline", "").strip() and prev_prof.get("headline"):
                        card["headline"] = prev_prof["headline"]
                    shard_country_tag = shard.get("country_tag", "").strip()
                    if shard_country_tag:
                        _, detected_lbl = get_location_boost(raw_card_loc, card.get("headline", ""))
                        if not detected_lbl:
                            raw_card_loc = f"{raw_card_loc}, {shard_country_tag}" if raw_card_loc else shard_country_tag
                    card["location"] = raw_card_loc

                    is_valid, score, tier_name = calculate_smart_score(
                        card.get("name", ""),
                        card.get("headline", ""),
                        card.get("full", ""),
                        company_name,
                        enforced_company_facet=has_facet,
                        location=raw_card_loc
                    )

                    if not is_valid or score <= 0:
                        continue

                    full_meta = (card.get("full", "") + " " + card.get("headline", "")).lower()
                    if u_key in known_statuses:
                        initial_status = known_statuses[u_key]
                    elif "• 1st" in full_meta or "1st degree" in full_meta:
                        initial_status = "ALREADY_CONTACT"
                    else:
                        initial_status = "CONNECTION NO SENT"

                    card["url"] = norm_u
                    card["target_company"] = company_name
                    card["score"] = score
                    card["tier"] = tier_name
                    card["status"] = initial_status
                    card["location"] = card.get("location", "")

                    all_scanned_map[u_key] = card
                    new_on_page += 1
                    shard_added += 1

                log(f"    Page {page}/100: +{new_on_page} employees dumped (Shard total: {shard_added} | Total pool: {len(all_scanned_map)})")

                # Atomically flush raw checkpoint to /tmp/ on every page
                try:
                    tmp_ckpt = raw_tmp_path + ".tmp"
                    with open(tmp_ckpt, "w", encoding="utf-8") as f:
                        json.dump({
                            "company": company_name,
                            "company_facet": company_facet,
                            "last_shard_idx": shard_idx,
                            "last_page": page,
                            "candidates": list(all_scanned_map.values())
                        }, f, indent=2)
                    os.replace(tmp_ckpt, raw_tmp_path)
                except Exception:
                    pass

                if not cards or new_on_page == 0:
                    consecutive_empty_pages += 1
                    if consecutive_empty_pages >= 2:
                        log(f"    [>] No more new profiles after page {page}. Ending shard [{shard_name}].")
                        break
                else:
                    consecutive_empty_pages = 0

                if not has_next:
                    log(f"    [>] Reached last page of shard [{shard_name}] (page {page}).")
                    break

                # Anti-bot breather every 15 search pages
                if page % 15 == 0:
                    breather = round(random.uniform(10.0, 15.0), 1)
                    log(f"    [*] Anti-bot search breather: pausing {breather}s after {page} pages...")
                    await asyncio.sleep(breather)
                else:
                    await asyncio.sleep(random.uniform(1.0, 2.0))

            if not halt_all_shards:
                log(f"[{GREEN}✓{RESET}] Shard {shard_idx + 1}/{len(SCAN_SHARDS)} [{shard_name}] completed: +{shard_added} unique employees added.\n")

    except (KeyboardInterrupt, asyncio.CancelledError):
        interrupted = True
        log(f"\n{YELLOW}[!] Scan interrupted by user (Ctrl+C). Sorting and saving {len(all_scanned_map)} collected employees so far...{RESET}")

    # Locally sort all collected employees by title seniority score (with deterministic tie-breaking)
    candidate_list = list(all_scanned_map.values())
    candidate_list.sort(
        key=lambda x: (
            -x.get("score", 0),
            STATUS_PRIORITY.get(x.get("status", "CONNECTION NO SENT"), 0),
            x.get("name", "").lower()
        )
    )

    if candidate_list:
        save_employees_to_txt(sorted_tmp_path, candidate_list)
        shutil.copyfile(sorted_tmp_path, final_cache_path)
        unique_cnt, dups_removed = deduplicate_txt_cache_file(final_cache_path)
        log(f"[{GREEN}✓{RESET}] Final TXT cache deduplication pass complete: {unique_cnt} unique profiles verified ({dups_removed} duplicate(s) removed).")

    if not interrupted and os.path.exists(raw_tmp_path):
        try:
            os.remove(raw_tmp_path)
        except Exception:
            pass

    log(f"\n{BOLD}{GREEN}======================================================{RESET}")
    log(f"{BOLD}{GREEN}  ✓ {'PARTIAL' if interrupted else 'FULL'} SCAN & LOCAL SORT COMPLETE!                  {RESET}")
    log(f"{BOLD}{GREEN}  Total unique verified employees: {len(candidate_list)}              {RESET}")
    log(f"{BOLD}{GREEN}  Cached file saved: {final_cache_path} {RESET}")
    log(f"{BOLD}{GREEN}======================================================{RESET}\n")

    log("Top 15 prioritized candidates in the cache file:")
    for i, c in enumerate(candidate_list[:15], 1):
        loc_disp = f" [{c.get('location')}]" if c.get("location") else ""
        log(f"  {i}. [{c['tier']} | Score {c['score']} | {c['status']}] {c['name']}{loc_disp} — {c['headline'][:65]}")

    if interrupted:
        sys.exit(0)

    return candidate_list


# ==============================================================================
# SECTION 3: DOUBLE-VERIFIED CONNECTOR (Status updated in ~/.linkedscript/)
# ==============================================================================
# Design Rationale:
# 1. False Positive Prevention:
#    When sending connection invites, LinkedIn often displays a "Sent" toast or modal,
#    yet silently rejects the invite on the server (e.g. rate limit, recipient requires email).
#    The script double-verifies every invitation by loading the live Sent Invitations dashboard
#    (https://www.linkedin.com/mynetwork/invitation-manager/sent/) and checking for the recipient's
#    unique profile vanity URL or full name before marking them as CONNECTION SENT.
# 2. Strict Top-Card Scoping:
#    LinkedIn profiles render a 'People also viewed' / 'Similar profiles' right sidebar containing
#    unrelated third-party profile cards with 'Connect' buttons. All button discovery is strictly
#    scoped to `main section:first-of-type` to avoid clicking strangers.
# 3. Two-Step Modal Handling:
#    LinkedIn frequently prompts users with 'How do you know [Name]?' (with options: Colleague,
#    Classmate, Other). The engine automatically clicks 'Other' and proceeds to 'Connect'.
# 4. Anti-Bot Human Cadence:
#    Enforces a mandatory 3 to 15 minutes randomized timeout in milliseconds (180,000ms - 900,000ms /
#    180.000s - 900.000s total wait per connection), simulating natural human interaction.
# ==============================================================================

def clean_person_name(raw_name: str) -> Tuple[str, str]:
    """
    Cleans credentials (e.g. Ph.D., PMP, MBA, CPA), pronouns, and emojis from display name.
    Returns (first_name, last_name) for reliable text matching in Sent Invitations dashboard.
    """
    cleaned = re.sub(r"\([^)]*\)", "", raw_name)
    cleaned = cleaned.split(",")[0].split("|")[0].strip()
    cleaned = re.sub(r"[^\w\s\-']", " ", cleaned).strip()
    parts = [p.lower() for p in cleaned.split() if len(p) > 1]
    if not parts:
        return raw_name.lower().strip(), ""
    first = parts[0]
    last = parts[-1] if len(parts) > 1 else ""
    return first, last


async def verify_in_sent_list(cdp: ResilientCDPClient, name: str, vanity: str) -> Tuple[bool, str]:
    """
    Navigates to LinkedIn's Sent Invitations dashboard and confirms delivery.
    Verification Strategy:
      1. Primary Check: Matches the recipient's unique vanity slug in `<a href*="/in/{vanity}">` (100% exact).
      2. Secondary Fallback: Matches both cleaned first and last name with word boundaries (`\\b`)
         within the SAME individual invitation card/anchor (preventing cross-card false positives).
    Polls up to 4 times with short sleeps to allow React DOM hydration.
    """
    log(f"[*] Navigating to Sent Invitations to verify delivery for {name} (vanity: {vanity})...")
    await cdp.navigate("https://www.linkedin.com/mynetwork/invitation-manager/sent/", wait_sec=3.0)

    first_name, last_name = clean_person_name(name)
    vanity_lower = vanity.lower()
    snippet = ""

    first_re = re.compile(r"\b" + re.escape(first_name) + r"\b", re.IGNORECASE) if first_name else None
    last_re = re.compile(r"\b" + re.escape(last_name) + r"\b", re.IGNORECASE) if last_name else None

    for attempt in range(4):
        check = await cdp.eval("""
        (() => {
            const main = document.querySelector('main') || document.body;
            const text = main ? main.innerText : '';
            const anchors = Array.from(main.querySelectorAll('a[href*="/in/"]'));
            const hrefs = anchors.map(a => a.href.toLowerCase());
            const cards = Array.from(main.querySelectorAll('[role="listitem"], li, .invitation-card')).map(c => c.innerText || '');
            const anchorTexts = anchors.map(a => a.innerText || '');
            return { text, hrefs, cards: cards.concat(anchorTexts) };
        })()
        """) or {}

        sent_text = check.get("text", "")
        hrefs = check.get("hrefs", [])
        card_texts = check.get("cards", [])
        snippet = sent_text.replace('\n', ' ')[:240]

        # 1. Exact vanity slug match in Sent Invitations profile links
        if vanity_lower and any(
            f"/in/{vanity_lower}" == h.split("?")[0].rstrip("/")[-len(f"/in/{vanity_lower}"):]
            or f"/in/{vanity_lower}/" in h
            for h in hrefs
        ):
            return True, snippet

        # 2. Both first and last name present with word boundaries inside the SAME card/anchor
        for ct in card_texts:
            if first_re and last_re:
                if first_re.search(ct) and last_re.search(ct):
                    return True, snippet
            elif first_re and len(first_name) >= 3:
                if first_re.search(ct):
                    return True, snippet

        await asyncio.sleep(1.8)

    return False, snippet


async def check_email_or_limit_modal(cdp: ResilientCDPClient, name: str) -> Optional[str]:
    """
    Inspects active modal/page for:
      - LinkedIn Weekly Invitation Limit reached ('weekly_limit').
      - Recipient privacy requiring private email input ('requires_email').
    Closes the dismissal dialog cleanly if email is required so the browser remains unobstructed.
    """
    state = await cdp.eval("""
    (() => {
        const body = document.body ? document.body.innerText.toLowerCase() : '';
        if (body.includes('weekly invitation limit') || body.includes('reached the weekly limit')) {
            return 'weekly_limit';
        }
        const emailInput = document.querySelector('input[type="email"], input#email, input[name="email"]');
        if (!!emailInput || body.includes('please enter their email') || body.includes('verify this member knows you') || body.includes('enter an email')) {
            const closeBtn = document.querySelector('button[aria-label="Dismiss"], button[aria-label="Close"], .artdeco-modal__dismiss');
            if (closeBtn) closeBtn.click();
            return 'requires_email';
        }
        return null;
    })()
    """)
    if state == "weekly_limit":
        log(f"{RED}[!] ALERT: LinkedIn Weekly Invitation Limit reached! Halting immediately.{RESET}")
        return "weekly_limit"
    if state == "requires_email":
        log(f"[*] {YELLOW}SKIPPED:{RESET} {name} requires entering an email address.")
        return "requires_email"
    return None


async def click_send_without_note_modal(cdp: ResilientCDPClient, fast_fail_if_no_modal: bool = False) -> str:
    """
    Polls for the LinkedIn invitation modal and handles:
      1. Immediate detection of email requirement or weekly invitation limit inside the modal.
      2. Direct 'Send without a note' / 'Send now' button.
      3. Two-step 'How do you know [Name]?' prompt: selects 'Other', clicks Continue, then clicks Send.
      4. Fast-fail on `/preload/custom-invite/` if no dialog rendered so profile fallback runs immediately.
    """
    max_polls = 2 if fast_fail_if_no_modal else 5
    for poll_idx in range(max_polls):
        res = await cdp.eval("""
        (() => {
            const body = document.body ? document.body.innerText.toLowerCase() : '';
            if (body.includes('weekly invitation limit') || body.includes('reached the weekly limit')) {
                return 'weekly_limit';
            }
            const emailInput = document.querySelector('input[type="email"], input#email, input[name="email"]');
            if (!!emailInput || body.includes('please enter their email') || body.includes('verify this member knows you') || body.includes('enter an email')) {
                const closeBtn = document.querySelector('button[aria-label="Dismiss"], button[aria-label="Close"], .artdeco-modal__dismiss');
                if (closeBtn) closeBtn.click();
                return 'requires_email';
            }

            // 1. Check for 'Send without a note' / 'Send now'
            const btns = Array.from(document.querySelectorAll('button, a'));
            const sendNoNote = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const aria = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                return (t === 'send without a note' || t === 'send now' || aria === 'send without a note' || aria === 'send now') && !b.disabled;
            });
            if (sendNoNote) {
                sendNoNote.click();
                return 'clicked_send_without_note';
            }

            // 2. Check for 'How do you know ...?' radio prompt inside a modal
            const dialog = document.querySelector('[role="dialog"], .artdeco-modal');
            if (dialog) {
                const radios = Array.from(dialog.querySelectorAll('input[type="radio"], label'));
                const otherLabel = radios.find(el => {
                    const t = (el.innerText || el.getAttribute('value') || '').trim().toLowerCase();
                    return t === 'other' || t === 'colleague' || t.includes('done business');
                });
                if (otherLabel) {
                    otherLabel.click();
                    const connectStepBtn = Array.from(dialog.querySelectorAll('button')).find(b => {
                        const t = (b.innerText || '').trim().toLowerCase();
                        return (t === 'connect' || t === 'continue' || t === 'next') && !b.disabled;
                    });
                    if (connectStepBtn) {
                        connectStepBtn.click();
                        return 'answered_how_do_you_know';
                    }
                }

                const dialogSend = Array.from(dialog.querySelectorAll('button')).find(b => {
                    const t = (b.innerText || '').trim().toLowerCase();
                    return t === 'send' && !b.disabled;
                });
                if (dialogSend) {
                    dialogSend.click();
                    return 'clicked_send';
                }
                return 'dialog_present_waiting';
            }
            return 'no_dialog';
        })()
        """)
        if res in ["clicked_send_without_note", "clicked_send", "requires_email", "weekly_limit"]:
            return res
        if res == "answered_how_do_you_know":
            await asyncio.sleep(1.2)
            continue
        if fast_fail_if_no_modal and res == "no_dialog" and poll_idx >= 1:
            return "not_found"
        await asyncio.sleep(1.0)
    return "not_found"


async def try_profile_topcard_connect(cdp: ResilientCDPClient, clean_url: str, name: str) -> str:
    """
    Visits the candidate's actual profile page (`https://www.linkedin.com/in/<vanity>`)
    and attempts to initiate a connection via strictly scoped Top-Card buttons or the
    Top-Card '... More -> Connect' dropdown menu.
    Returns one of:
      - 'clicked_send_without_note' / 'clicked_send'
      - 'already_connected'
      - 'requires_email'
      - 'weekly_limit'
      - 'no_connect_option'
    """
    log(f"[*] Checking profile top-card / More menu for {name} ({clean_url})...")
    await cdp.navigate(clean_url, wait_sec=3.5)

    profile_action = await cdp.eval("""
    (() => {
        const topCard = document.querySelector('main section:first-of-type') || document.querySelector('main');
        if (!topCard) return 'no_top_card';

        const topText = topCard.innerText || '';
        if (/•\\s*1st\\b/i.test(topText) || topText.toLowerCase().includes('1st degree connection')) {
            return 'already_1st';
        }

        const els = Array.from(topCard.querySelectorAll('button, a, div[role="button"]')).filter(el => {
            const rect = el.getBoundingClientRect();
            return rect.width > 0 && rect.height > 0;
        });

        // Check if Pending / Withdraw is already visible on top card
        const isPending = els.some(el => {
            const t = (el.innerText || '').trim().toLowerCase();
            const aria = (el.getAttribute('aria-label') || '').toLowerCase();
            return t === 'pending' || t === 'withdraw' || aria.includes('pending') || aria.includes('withdraw');
        });
        if (isPending) return 'already_pending';

        // Look for direct Connect button/link on top card
        const connectEl = els.find(el => {
            const t = (el.innerText || '').trim().toLowerCase();
            const aria = (el.getAttribute('aria-label') || '').toLowerCase();
            const href = el.href || '';
            return t === 'connect' || (aria.includes('invite') && aria.includes('to connect')) || href.includes('/preload/custom-invite/');
        });
        if (connectEl) {
            connectEl.click();
            return 'clicked_top_connect';
        }

        // Otherwise click "More" button on top card
        const moreBtn = els.find(el => {
            const aria = (el.getAttribute('aria-label') || '').trim().toLowerCase();
            const t = (el.innerText || '').trim().toLowerCase();
            return aria === 'more' || aria.includes('more actions') || t === 'more';
        });
        if (moreBtn) {
            moreBtn.click();
            return 'opened_more_menu';
        }

        return 'no_connect_option';
    })()
    """)

    if profile_action in ["already_1st", "already_pending"]:
        log(f"[*] Top-card confirms {name} is already connected or pending ({profile_action}).")
        return "already_connected"

    if profile_action == "opened_more_menu":
        await asyncio.sleep(1.2)
        menu_action = await cdp.eval("""
        (() => {
            const items = Array.from(document.querySelectorAll('[role="menuitem"], .artdeco-dropdown__item, a, button, div[role="button"]'))
                .filter(el => {
                    const rect = el.getBoundingClientRect();
                    return rect.width > 0 && rect.height > 0;
                });

            // Check for Remove connection (1st degree) or Pending/Withdraw
            for (const item of items) {
                const t = (item.innerText || '').trim().toLowerCase();
                const aria = (item.getAttribute('aria-label') || '').toLowerCase();
                if (t === 'remove connection' || aria.includes('remove connection')) return 'already_1st';
                if (t === 'pending' || t === 'withdraw' || aria.includes('withdraw')) return 'already_pending';
            }

            // Look for Connect item in dropdown
            const connectItem = items.find(item => {
                const t = (item.innerText || '').trim().toLowerCase();
                const aria = (item.getAttribute('aria-label') || '').toLowerCase();
                const href = item.href || '';
                return t === 'connect' || (aria.includes('invite') && aria.includes('to connect')) || href.includes('/preload/custom-invite/');
            });

            if (connectItem) {
                connectItem.click();
                return 'clicked_menu_connect';
            }
            return 'no_connect_in_menu';
        })()
        """)

        if menu_action in ["already_1st", "already_pending"]:
            log(f"[*] More menu confirms {name} is already connected or pending ({menu_action}).")
            return "already_connected"

        if menu_action == "clicked_menu_connect":
            profile_action = "clicked_top_connect"
        else:
            profile_action = "no_connect_option"

    if profile_action == "clicked_top_connect":
        await asyncio.sleep(1.8)
        gate = await check_email_or_limit_modal(cdp, name)
        if gate:
            return gate
        click_res = await click_send_without_note_modal(cdp, fast_fail_if_no_modal=False)
        if click_res in ["requires_email", "weekly_limit"]:
            if click_res == "requires_email":
                log(f"[*] {YELLOW}SKIPPED:{RESET} {name} requires entering an email address.")
            return click_res
        return click_res

    log(f"[*] {YELLOW}SKIPPED:{RESET} {name} has a Follow-only / restricted profile (no Connect option available).")
    return "no_connect_option"


async def send_invite_to_candidate(cdp: ResilientCDPClient, candidate: Dict[str, Any]) -> str:
    """
    Executes the multi-tier connection sequence for a candidate:
      1. Preload custom-invite URL: fastest, direct modal path (with fast-fail if no modal renders).
      2. If preload modal clicked Send, verifies delivery on the live Sent Invitations dashboard.
      3. If preload modal was not shown OR preload invite was silently rejected by LinkedIn's backend
         (not found in Sent Invitations), automatically falls back to visiting the candidate's actual
         profile page (`https://www.linkedin.com/in/<vanity>`) and trying Top-Card / 'More -> Connect'.
      4. If the profile page shows Follow-only / restricted or still cannot be connected to,
         returns 'no_connect_option' (marked SKIPPED_NO_CONNECT) instead of crashing the run.
    """
    url = candidate["url"]
    name = candidate.get("name", "Unknown")
    company = candidate.get("target_company", "")

    clean_url = normalize_profile_url(url)
    vanity = extract_vanity(clean_url)
    invite_url = f"https://www.linkedin.com/preload/custom-invite/?vanityName={vanity}"

    log(f"Visiting invite URL: {BOLD}{name}{RESET} ({company}) -> {invite_url}")
    await cdp.navigate(invite_url, wait_sec=2.5)

    # 1. Check limit or email gate on custom-invite URL
    gate = await check_email_or_limit_modal(cdp, name)
    if gate:
        return gate

    # 2. Try clicking "Send without a note" on custom-invite page FIRST (fast-fails if no modal rendered)
    click_res = await click_send_without_note_modal(cdp, fast_fail_if_no_modal=True)
    if click_res in ["requires_email", "weekly_limit"]:
        if click_res == "requires_email":
            log(f"[*] {YELLOW}SKIPPED:{RESET} {name} requires entering an email address.")
        return click_res

    # If preload modal clicked Send, verify whether LinkedIn actually accepted it
    if click_res in ["clicked_send_without_note", "clicked_send"]:
        await asyncio.sleep(2.5)
        gate = await check_email_or_limit_modal(cdp, name)
        if gate:
            return gate

        is_verified, _ = await verify_in_sent_list(cdp, name, vanity)
        if is_verified:
            log(f"[+] {GREEN}DOUBLE-VERIFIED:{RESET} {name} ({vanity}) confirmed in LinkedIn Sent Invitations list!")
            return "connected"

        log(f"[*] {YELLOW} Direct /preload/custom-invite/ was not accepted by LinkedIn for {name}; falling back to profile Top-Card / More menu...{RESET}")

    # 3. Fallback: Visit actual profile page and use strictly scoped Top-Card / More -> Connect
    profile_res = await try_profile_topcard_connect(cdp, clean_url, name)
    if profile_res in ["already_connected", "requires_email", "weekly_limit", "no_connect_option"]:
        return profile_res

    if profile_res not in ["clicked_send_without_note", "clicked_send"]:
        log(f"[*] {YELLOW}SKIPPED:{RESET} No Send modal appeared on profile page for {name} ({profile_res}). Marking Follow-only / restricted.")
        return "no_connect_option"

    await asyncio.sleep(2.5)

    # Final check if clicking Send on profile page triggered weekly limit or email gate
    gate = await check_email_or_limit_modal(cdp, name)
    if gate:
        return gate

    is_verified, snippet = await verify_in_sent_list(cdp, name, vanity)
    if is_verified:
        log(f"[+] {GREEN}DOUBLE-VERIFIED:{RESET} {name} ({vanity}) confirmed in LinkedIn Sent Invitations list (via profile Top-Card)!")
        return "connected"
    else:
        log(f"[-] {YELLOW}SKIPPED:{RESET} {name} ({vanity}) rejected connection invite even via profile Top-Card. Marking SKIPPED_NO_CONNECT and continuing.")
        log(f"    Sent Dashboard preview: {snippet}")
        return "no_connect_option"


# Minimum score for --important mode (inclusive: Tier 1A [2000] down to Tier 3B Engineering Managers [720])
IMPORTANT_MIN_SCORE = 720


def score_cached_candidate(c: Dict[str, Any], company_name: str) -> Tuple[bool, int, str]:
    """Evaluates a cached candidate dictionary using its dedicated headline and location columns."""
    full_hl = c.get("headline", "")
    raw_loc = c.get("location", "")
    return calculate_smart_score(
        c.get("name", ""),
        full_hl,
        full_hl,
        company_name,
        enforced_company_facet=True,
        location=raw_loc
    )


async def connect_top_candidates_from_cache(
    cdp: ResilientCDPClient,
    company_name: str,
    count: Optional[int] = None,
    important_only: bool = False,
    connect_all: bool = False
):
    """
    Reads ~/.linkedscript/<company>_employees.txt and sends invites to CONNECTION NO SENT candidates in order.
    Modes:
      - `important_only=True` (`--important` or default when only company name is specified):
        Connects to ALL CONNECTION NO SENT candidates with Score >= 720 (Tier 1A down to Tier 3B inclusive),
        while skipping all candidates scored below 720.
      - `connect_all=True` (`--all`):
        Connects to ALL CONNECTION NO SENT candidates in the cache file (all scores, no 720 cutoff).
      - `count=<N>` (explicit number of connections specified):
        Connects to up to N CONNECTION NO SENT candidates from the cache (if N exceeds the remaining
        CONNECTION NO SENT candidates, connects to all available and stops cleanly).
    Updates the 5th column in the txt file live:
      - CONNECTION SENT: Invitation confirmed in Sent list.
      - ALREADY_CONTACT: Already 1st-degree or pending.
      - SKIPPED_EMAIL: Requires private email.
      - SKIPPED_NO_CONNECT: Follow-only profile.
    Cadence: Random 3 to 15 minutes timeout in milliseconds (180,000ms - 900,000ms) per invite.
    """
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)

    if not candidates:
        log(f"{RED}[ERROR] No candidates found in cache file: {cache_path}{RESET}")
        sys.exit(1)

    # Sync any known global connected/skipped URLs into the cache before starting
    known_statuses = load_known_statuses(company_name)

    # Annotate each candidate with their live calculated score & tier, and pre-sync any known/1st-degree statuses
    for c in candidates:
        _, score, tier_name = score_cached_candidate(c, company_name)
        c["score"] = score
        c["tier"] = tier_name
        u_norm = normalize_profile_url(c["url"])
        u_key = u_norm.lower()
        st = c.get("status", "CONNECTION NO SENT").strip().upper()
        hl_lower = c.get("headline", "").lower()
        if st == "CONNECTION NO SENT":
            if u_key in known_statuses:
                c["status"] = known_statuses[u_key]
                update_candidate_status_in_cache(company_name, u_norm, c["status"])
            elif "• 1st" in hl_lower or "1st degree" in hl_lower:
                c["status"] = "ALREADY_CONTACT"
                update_candidate_status_in_cache(company_name, u_norm, "ALREADY_CONTACT")

    requested_count = count
    if important_only and not connect_all:
        eligible_candidates = [c for c in candidates if c.get("score", 0) >= IMPORTANT_MIN_SCORE]
        low_score_skipped = len(candidates) - len(eligible_candidates)
        pending_eligible = sum(
            1 for c in eligible_candidates
            if c.get("status", "CONNECTION NO SENT").strip().upper() == "CONNECTION NO SENT"
        )
        target_count = pending_eligible if count is None else min(count, pending_eligible)
        mode_desc = f"--important mode (Score >= {IMPORTANT_MIN_SCORE} inclusive, skipping {low_score_skipped} lower-scored profiles)"
    elif connect_all:
        eligible_candidates = candidates
        low_score_skipped = 0
        pending_eligible = sum(
            1 for c in eligible_candidates
            if c.get("status", "CONNECTION NO SENT").strip().upper() == "CONNECTION NO SENT"
        )
        target_count = pending_eligible if count is None else min(count, pending_eligible)
        mode_desc = f"--all mode (Connect ALL {target_count} remaining CONNECTION NO SENT profiles across all tiers)"
    else:
        eligible_candidates = candidates
        low_score_skipped = 0
        pending_eligible = sum(
            1 for c in eligible_candidates
            if c.get("status", "CONNECTION NO SENT").strip().upper() == "CONNECTION NO SENT"
        )
        raw_req = count if count is not None else 10
        target_count = min(raw_req, pending_eligible)
        if raw_req > pending_eligible:
            mode_desc = f"Fixed count mode (Requested {raw_req}, capped to {target_count} remaining CONNECTION NO SENT in cache)"
        else:
            mode_desc = f"Fixed count mode (Top {target_count} NEW connections)"

    log(f"\n=======================================================")
    log(f"Stage 3: Connecting to Candidates from Cache")
    log(f"Cache File: {cache_path}")
    log(f"Selection Mode: {mode_desc}")
    if important_only and not connect_all:
        log(f"Eligible Pool (Score >= {IMPORTANT_MIN_SCORE}): {len(eligible_candidates)} total | {target_count} CONNECTION NO SENT to connect | {low_score_skipped} skipped (< {IMPORTANT_MIN_SCORE})")
    elif connect_all:
        log(f"Eligible Pool (All Tiers): {len(eligible_candidates)} total | {target_count} CONNECTION NO SENT to connect")
    else:
        log(f"Goal: Send {target_count} NEW invitations (updates 5th column in cache)")
    log(f"Cadence: Random 3-15m timeout in milliseconds (180,000ms - 900,000ms)")
    log(f"=======================================================")

    if target_count == 0:
        if important_only and not connect_all:
            log(f"[{GREEN}DONE{RESET}] All important candidates (Score >= {IMPORTANT_MIN_SCORE}) have already been processed! (0 CONNECTION NO SENT remaining)")
        else:
            log(f"[{GREEN}DONE{RESET}] All candidates in cache have already been processed! (0 CONNECTION NO SENT remaining)")
        return

    sent_count = 0
    skipped_in_session = 0
    candidate_idx = 0
    halted_by_limit = False
    dynamic_pool_mode = (important_only or connect_all) and requested_count is None

    while sent_count < target_count and candidate_idx < len(eligible_candidates):
        c = eligible_candidates[candidate_idx]
        candidate_idx += 1

        u = normalize_profile_url(c["url"])
        name = c.get("name", "Unknown")
        status = c.get("status", "CONNECTION NO SENT").strip().upper()
        score = c.get("score", 0)
        tier = c.get("tier", "Unknown")

        if important_only and not connect_all and score < IMPORTANT_MIN_SCORE:
            continue

        # Skip non-pending without advancing counter
        if status != "CONNECTION NO SENT":
            log(f"[*] Skipping {name} [{tier} | Score {score}]: status is '{status}' in cache. (Progress: {sent_count}/{target_count})")
            continue

        log(f"\n-------------------------------------------------------")
        log(f"Candidate #{candidate_idx} (Target {sent_count + 1}/{target_count}): {BOLD}{name}{RESET} @ {company_name}")
        log(f"Tier & Score: {CYAN}{tier} (Score: {score}){RESET}")
        if c.get("location"):
            log(f"Location: {c.get('location')}")
        log(f"Headline: {c.get('headline', '')[:75]}")
        log(f"-------------------------------------------------------")

        try:
            result = await send_invite_to_candidate(cdp, c)
        except Exception as e:
            log(f"[-] Error processing {name}: {e}")
            result = "exception"

        if result == "weekly_limit":
            halted_by_limit = True
            log(f"{RED}[ABORT]{RESET} Halting immediately due to LinkedIn weekly invitation limit.")
            break

        if result == "exception":
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Unhandled exception while processing {name}. Aborting.")
            sys.exit(1)

        if result == "requires_email":
            skipped_in_session += 1
            if dynamic_pool_mode:
                target_count = max(sent_count, target_count - 1)
            log(f"[*] {name} requires private email. Marking 'SKIPPED_EMAIL' in cache without advancing counter (Progress: {sent_count}/{target_count}).")
            update_candidate_status_in_cache(company_name, u, "SKIPPED_EMAIL")
            await asyncio.sleep(2.0)
            continue

        if result in ["no_connect_option", "verification_failed"]:
            skipped_in_session += 1
            if dynamic_pool_mode:
                target_count = max(sent_count, target_count - 1)
            log(f"[*] {name} could not be connected to (Follow-only or rejected invite). Marking 'SKIPPED_NO_CONNECT' in cache without advancing counter (Progress: {sent_count}/{target_count}).")
            update_candidate_status_in_cache(company_name, u, "SKIPPED_NO_CONNECT")
            await asyncio.sleep(2.0)
            continue

        if result == "already_connected":
            skipped_in_session += 1
            if dynamic_pool_mode:
                target_count = max(sent_count, target_count - 1)
            log(f"[*] {name} is already in contacts/pending. Marking 'ALREADY_CONTACT' in cache without advancing counter (Progress: {sent_count}/{target_count}).")
            update_candidate_status_in_cache(company_name, u, "ALREADY_CONTACT")
            await asyncio.sleep(2.0)
            continue

        if result == "connected":
            update_candidate_status_in_cache(company_name, u, "CONNECTION SENT")
            sent_count += 1
            log(f"[+] {GREEN}SUCCESS:{RESET} Marked '{name}' as CONNECTION SENT in {cache_path}")
            log(f"[+] Total sent in this session: {sent_count}/{target_count}")

            if sent_count >= target_count:
                log(f"\n[DONE] Successfully achieved target goal of {sent_count} sent connections!")
                break

            # Random 3 to 15 minute timeout in milliseconds (180,000ms to 900,000ms)
            wait_ms = random.randint(180_000, 900_000)
            total_wait = wait_ms / 1000.0

            mins = int(total_wait // 60)
            secs = total_wait % 60
            log(f"[*] {YELLOW}Anti-Bot Cadence:{RESET} Sleeping for {BOLD}{wait_ms}ms{RESET} ({total_wait:.3f}s / ~{mins}m {secs:.1f}s)...")

            start_time = time.time()
            while True:
                remaining = total_wait - (time.time() - start_time)
                if remaining <= 0:
                    break
                log(f"    ... {remaining:.1f}s remaining before next invite")
                await asyncio.sleep(min(30.0, remaining))

    if halted_by_limit:
        log(f"\n{YELLOW}[HALTED]{RESET} Stopped due to LinkedIn weekly invitation limit. Total sent before limit: {sent_count} (Skipped during session: {skipped_in_session}).")
    elif sent_count < target_count:
        log(f"\n[{GREEN}DONE{RESET}] Processed all available candidates in cache. Total sent: {sent_count} (Skipped during session: {skipped_in_session}).")
    elif dynamic_pool_mode and skipped_in_session > 0:
        pool_label = f"important candidates (Score >= {IMPORTANT_MIN_SCORE})" if (important_only and not connect_all) else "candidates (--all)"
        log(f"\n[{GREEN}DONE{RESET}] Processed all {pool_label}: {sent_count} CONNECTION SENT, {skipped_in_session} skipped.")


async def withdraw_old_sent_invitations(cdp: ResilientCDPClient) -> int:
    """
    Navigates to https://www.linkedin.com/mynetwork/invitation-manager/sent/,
    scrolls through the entire Sent Invitations list to load all pending invites,
    and automatically withdraws (unsends) all invitations that have been ignored
    for 2 weeks or longer (e.g. 'Sent 2 weeks ago', 'Sent 3 weeks ago', 'Sent 1 month ago', 'Sent X months/years ago').
    Returns the total number of withdrawn invitations.
    """
    log(f"\n=======================================================")
    log(f"Sent Invitations Cleanup: Withdrawing Invites >= 2 Weeks Old")
    log(f"Dashboard: https://www.linkedin.com/mynetwork/invitation-manager/sent/")
    log(f"=======================================================\n")

    await cdp.navigate("https://www.linkedin.com/mynetwork/invitation-manager/sent/", wait_sec=4.0)

    # 1. Scroll down progressively until all sent invitations are loaded into the DOM
    prev_count = 0
    stable_rounds = 0
    for scroll_round in range(1, 45):
        curr_count = await cdp.eval("""
        (() => {
            window.scrollTo(0, document.body.scrollHeight);
            document.querySelectorAll('*').forEach(el => {
                if (el.scrollHeight > el.clientHeight + 50) {
                    el.scrollTop = el.scrollHeight;
                }
            });
            const loadMore = Array.from(document.querySelectorAll('button, a, div[role="button"]')).find(
                el => /load more|show more/i.test((el.innerText || '').trim())
            );
            if (loadMore) loadMore.click();

            const main = document.querySelector('main') || document.body;
            const withdrawBtns = Array.from(main.querySelectorAll('a, button, div[role="button"]')).filter(
                el => (el.innerText || '').trim().toLowerCase() === 'withdraw'
            );
            return withdrawBtns.length;
        })()
        """) or 0

        if curr_count == prev_count:
            stable_rounds += 1
            if stable_rounds >= 3:
                break
        else:
            stable_rounds = 0
            prev_count = curr_count

        await asyncio.sleep(1.1)

    # 2. Inspect all loaded cards and collect those aged >= 2 weeks (2+ weeks, 1+ months, 1+ years)
    old_invites = await cdp.eval("""
    (() => {
        const main = document.querySelector('main') || document.body;
        const withdrawBtns = Array.from(main.querySelectorAll('a, button, div[role="button"]')).filter(
            el => (el.innerText || '').trim().toLowerCase() === 'withdraw'
        );
        const oldAgeRe = /\\bSent\\s+(?:\\d+\\s+months?|\\d+\\s+years?|[2-9]\\d*\\s+weeks?|\\d{2,}\\s+weeks?)\\s+ago\\b/i;
        const matches = [];
        const seenHrefs = new Set();

        for (const btn of withdrawBtns) {
            let p = btn;
            for (let i = 0; i < 6; i++) {
                if (p.parentElement && p.parentElement.querySelector('a[href*="/in/"]')) {
                    p = p.parentElement;
                    break;
                }
                if (p.parentElement) p = p.parentElement;
            }
            const a = p.querySelector('a[href*="/in/"]');
            const href = a ? a.href.split('?')[0] : '';
            if (!href || seenHrefs.has(href)) continue;

            const rawLines = (p.innerText || '').split('\\n').map(l => l.trim()).filter(Boolean);
            const fullText = rawLines.join(' ');
            const ageMatch = fullText.match(/\\b(Sent\\s+[^W]+?\\s+ago)\\b/i);
            const ageStr = ageMatch ? ageMatch[1].trim() : '';

            if (oldAgeRe.test(fullText)) {
                seenHrefs.add(href);
                const name = rawLines[0] || 'Unknown';
                const headline = rawLines.length > 2 ? rawLines[1] : '';
                matches.push({
                    name,
                    headline,
                    href,
                    age: ageStr
                });
            }
        }
        return {
            totalLoaded: withdrawBtns.length,
            matches: matches.reverse()  // Oldest first
        };
    })()
    """) or {"totalLoaded": 0, "matches": []}

    total_loaded = old_invites.get("totalLoaded", 0)
    targets = old_invites.get("matches", [])

    log(f"[*] Loaded {total_loaded} total pending sent invitation(s).")
    if not targets:
        log(f"[{GREEN}DONE{RESET}] No pending invitations are 2 weeks or older! (0 to withdraw)")
        return 0

    log(f"[*] Found {BOLD}{len(targets)}{RESET} invitation(s) ignored for 2 weeks or longer:\n")
    for idx, t in enumerate(targets, 1):
        log(f"  {idx}. {BOLD}{t['name']}{RESET} ({YELLOW}{t['age']}{RESET}) — {t['headline'][:60]} [{t['href']}]")

    log(f"\n[*] Starting withdrawal sequence for {len(targets)} old invitation(s)...\n")
    withdrawn_count = 0

    for idx, t in enumerate(targets, 1):
        target_href = t["href"]
        target_name = t["name"]
        target_age = t["age"]

        # Click the Withdraw button on the matching card
        clicked_card = await cdp.eval(f"""
        (() => {{
            const targetHref = {json.dumps(target_href)};
            const main = document.querySelector('main') || document.body;
            const withdrawBtns = Array.from(main.querySelectorAll('a, button, div[role="button"]')).filter(
                el => (el.innerText || '').trim().toLowerCase() === 'withdraw'
            );
            for (const btn of withdrawBtns) {{
                let p = btn;
                for (let i = 0; i < 6; i++) {{
                    if (p.parentElement && p.parentElement.querySelector('a[href*="/in/"]')) {{
                        p = p.parentElement;
                        break;
                    }}
                    if (p.parentElement) p = p.parentElement;
                }}
                const a = p.querySelector('a[href*="/in/"]');
                const href = a ? a.href.split('?')[0] : '';
                if (href === targetHref) {{
                    btn.scrollIntoView({{block: 'center'}});
                    btn.click();
                    return true;
                }}
            }}
            return false;
        }})()
        """)

        if not clicked_card:
            log(f"[-] Could not locate Withdraw button for {target_name} ({target_href}); skipping.")
            continue

        await asyncio.sleep(1.2)

        # Click the confirmation 'Withdraw' button inside the modal dialog
        confirmed = await cdp.eval("""
        (() => {
            const dialogs = Array.from(document.querySelectorAll('[role="dialog"], .artdeco-modal, dialog'));
            for (const d of dialogs) {
                const txt = (d.innerText || '').toLowerCase();
                if (!txt.includes('withdraw')) continue;
                const confirmBtn = Array.from(d.querySelectorAll('button, a, div[role="button"]')).find(b => {
                    const t = (b.innerText || '').trim().toLowerCase();
                    const aria = (b.getAttribute('aria-label') || '').toLowerCase();
                    return t === 'withdraw' || aria.startsWith('withdraw invitation');
                });
                if (confirmBtn) {
                    confirmBtn.click();
                    return true;
                }
            }
            return false;
        })()
        """)

        if confirmed:
            withdrawn_count += 1
            log(f"[+] {GREEN}WITHDRAWN ({withdrawn_count}/{len(targets)}):{RESET} {BOLD}{target_name}{RESET} ({target_age}) — {target_href}")
        else:
            log(f"[-] {YELLOW}WARNING:{RESET} Confirmation modal did not appear for {target_name}.")

        await asyncio.sleep(random.uniform(2.0, 3.6))

    log(f"\n{BOLD}{GREEN}======================================================{RESET}")
    log(f"{BOLD}{GREEN}  ✓ WITHDRAW OLD INVITATIONS COMPLETE!                {RESET}")
    log(f"{BOLD}{GREEN}  Total withdrawn (>= 2 weeks old): {withdrawn_count}/{len(targets)} {RESET}")
    log(f"{BOLD}{GREEN}======================================================{RESET}\n")
    return withdrawn_count


# ==============================================================================
# SECTION 4: UNIFIED ORCHESTRATOR & CLI DISPATCHER
# ==============================================================================
# Coordinates the end-to-end execution flow:
#   1. Resolves CLI flags and positional arguments.
#   2. Handles standalone `--resort` and `--status` modes locally without browser instantiation.
#   3. Initializes Brave in clean, isolated single-window mode.
#   4. Verifies active LinkedIn authentication.
#   5. Evaluates cache status: skips scan on cache hit unless `--rescan` is requested.
#   6. Runs 8-shard multi-region scan if cache is missing or rescan requested.
#   7. Executes double-verified connection loop (unless `--scan-only` is passed).
# ==============================================================================

def resort_cache_file(company_name: str):
    """
    STANDALONE OFFLINE RE-SORT TOOL:
    Reads an existing ~/.linkedscript/<company>_employees.txt cache file,
    re-scores every candidate with the latest seniority regexes and tier-safe location booster,
    purges any false-positive / invalid entries (unless already CONNECTION SENT),
    re-sorts the list in memory (Tier 1A -> Tier 4, with Canada > US > Global within tier),
    and atomically overwrites the file in place.
    Requires ZERO network calls and does NOT launch Brave. Runs in ~50ms.
    """
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)
    if not candidates:
        print(f"[{RED}ERROR{RESET}] No cache file found to re-sort: {cache_path}")
        sys.exit(1)

    print(f"[*] Re-sorting {len(candidates)} cached employees for [{company_name}] using tier-safe location booster...")
    valid_candidates = []
    removed_count = 0

    for c in candidates:
        full_hl = c.get("headline", "")
        raw_loc = c.get("location", "")
        is_valid, score, tier_name = calculate_smart_score(
            c.get("name", ""),
            full_hl,
            full_hl,
            company_name,
            enforced_company_facet=True,
            location=raw_loc
        )
        if not is_valid or score <= 0:
            if c.get("status", "CONNECTION NO SENT").strip().upper() == "CONNECTION SENT":
                score = 100
                tier_name = "Tier 4: Verified Employee (Historical)"
            else:
                removed_count += 1
                continue

        c["score"] = score
        c["tier"] = tier_name
        c["status"] = c.get("status", "CONNECTION NO SENT").strip().upper()
        valid_candidates.append(c)

    valid_candidates.sort(
        key=lambda x: (
            -x.get("score", 0),
            STATUS_PRIORITY.get(x.get("status", "CONNECTION NO SENT"), 0),
            x.get("name", "").lower()
        )
    )
    save_employees_to_txt(cache_path, valid_candidates)
    if removed_count > 0:
        print(f"[*] Filtered out {removed_count} non-matching/excluded profile(s) during re-sort.")
    print(f"[{GREEN}OK{RESET}] Re-sorted {len(valid_candidates)} employees and saved to {cache_path}\n")
    print("Top 15 candidates after location-prioritized re-sort:")
    for i, c in enumerate(valid_candidates[:15], 1):
        loc_disp = f" [{c.get('location')}]" if c.get("location") else ""
        print(f"  {i}. [{c.get('tier', 'Unknown')} | Score {c.get('score', 0)} | {c.get('status', 'CONNECTION NO SENT')}] {c.get('name')}{loc_disp} — {c.get('headline', '')[:60]}")


def show_cache_status(company_name: str):
    """
    STANDALONE OFFLINE CACHE ANALYTICS TOOL (`--status` / `--stats`):
    Displays a breakdown of the cached candidate pool by Status, Seniority Tier, and Geography
    without launching Brave or making any network calls.
    """
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)
    if not candidates:
        print(f"[{RED}ERROR{RESET}] No cache file found for [{company_name}]: {cache_path}")
        sys.exit(1)

    status_counts: Dict[str, int] = {}
    tier_counts: Dict[str, int] = {}
    geo_counts: Dict[str, int] = {}
    important_total = 0
    important_no_sent = 0
    important_sent = 0

    for c in candidates:
        st = c.get("status", "CONNECTION NO SENT").strip().upper()
        status_counts[st] = status_counts.get(st, 0) + 1

        full_hl = c.get("headline", "")
        raw_loc = c.get("location", "")
        _, score, tier_name = calculate_smart_score(
            c.get("name", ""), full_hl, full_hl, company_name, enforced_company_facet=True, location=raw_loc
        )
        if score >= IMPORTANT_MIN_SCORE:
            important_total += 1
            if st == "CONNECTION NO SENT":
                important_no_sent += 1
            elif st == "CONNECTION SENT":
                important_sent += 1

        base_tier = tier_name.split(" (")[0]
        tier_counts[base_tier] = tier_counts.get(base_tier, 0) + 1

        _, loc_label = get_location_boost(raw_loc, full_hl, full_hl)
        geo_key = loc_label if loc_label else "Other / Unspecified"
        geo_counts[geo_key] = geo_counts.get(geo_key, 0) + 1

    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}  Cache Status & Analytics: {company_name} ({len(candidates)} total){RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}")
    print(f"File: {CYAN}{cache_path}{RESET}")
    print(f"Important Pool (--important, Score >= {IMPORTANT_MIN_SCORE}): {BOLD}{important_total}{RESET} total ({GREEN}{important_no_sent} CONNECTION NO SENT{RESET}, {CYAN}{important_sent} CONNECTION SENT{RESET})\n")

    print(f"{BOLD}1. Connection Status Breakdown:{RESET}")
    for st, cnt in sorted(status_counts.items(), key=lambda x: x[1], reverse=True):
        print(f"   • {st:20s}: {BOLD}{cnt}{RESET}")

    print(f"\n{BOLD}2. Geographic Priority Breakdown:{RESET}")
    for geo, cnt in sorted(geo_counts.items(), key=lambda x: x[1], reverse=True):
        print(f"   • {geo:20s}: {BOLD}{cnt}{RESET}")

    print(f"\n{BOLD}3. Seniority Tier Breakdown:{RESET}")
    for tr, cnt in sorted(tier_counts.items()):
        print(f"   • {tr:38s}: {BOLD}{cnt}{RESET}")
    print()


def parse_args():
    """
    Flexible CLI parser supporting both positional and flagged syntax:
      - Default (--important): python3 linkedin-connector.py "Shopify"
      - Explicit --important:  python3 linkedin-connector.py "Shopify" --important
      - Connect ALL (--all):   python3 linkedin-connector.py "Shopify" --all
      - Explicit count:        python3 linkedin-connector.py "Shopify" 5
      - Flagged count:         python3 linkedin-connector.py --company "Shopify" --count 5
      - Withdraw old invites:  python3 linkedin-connector.py --withdraw-old   (or --unsend / --withdraw)
      - Modifiers:             --important (connects all candidates with Score >= 720 inclusive),
                               --all (connects all CONNECTION NO SENT candidates across all tiers),
                               --withdraw-old / --unsend (withdraws pending sent invites >= 2 weeks old),
                               --rescan (forces fresh 8-shard scrape), --resort (fast local re-sort),
                               --scan-only (scans and builds cache without connecting),
                               --status / --stats (prints offline cache breakdown)
    """
    company = None
    count: Optional[int] = None
    important_only = False
    connect_all = False
    withdraw_old = False
    force_rescan = False
    do_resort = False
    scan_only = False
    show_status = False

    args = sys.argv[1:]
    i = 0
    positional = []

    while i < len(args):
        arg = args[i]
        if arg in ["--company", "-c"] and i + 1 < len(args):
            company = args[i + 1]
            i += 2
        elif arg in ["--count", "-n"] and i + 1 < len(args):
            count = int(args[i + 1])
            i += 2
        elif arg in ["--important", "-i"]:
            important_only = True
            i += 1
        elif arg in ["--all", "-a"]:
            connect_all = True
            i += 1
        elif arg in ["--withdraw-old", "--unsend", "--withdraw", "-w"]:
            withdraw_old = True
            i += 1
        elif arg in ["--rescan", "-r", "--fresh"]:
            force_rescan = True
            i += 1
        elif arg in ["--resort", "--sort"]:
            do_resort = True
            i += 1
        elif arg in ["--scan-only", "--scan"]:
            scan_only = True
            i += 1
        elif arg in ["--status", "--stats", "--info"]:
            show_status = True
            i += 1
        else:
            positional.append(arg)
            i += 1

    if not company and len(positional) >= 1:
        company = positional[0]
    if len(positional) >= 2:
        try:
            count = int(positional[1])
        except ValueError:
            pass

    # Default to --important mode (Score >= 720 inclusive) when only company name is specified
    # without an explicit number of connections or --all.
    if count is None and not important_only and not connect_all:
        important_only = True

    if not company and not withdraw_old:
        print(f"\n{BOLD}{RED}[ERROR] Missing company name argument.{RESET}")
        print(f"\n{BOLD}Usage:{RESET}")
        print("  python3 linkedin-connector.py <company_name> [--important | --all | <number_of_connections>] [--rescan] [--scan-only] [--resort] [--status]")
        print("  python3 linkedin-connector.py --withdraw-old")
        print(f"\n{BOLD}Examples:{RESET}")
        print('  python3 linkedin-connector.py "Shopify"               # Default: --important (connects all with Score >= 720)')
        print('  python3 linkedin-connector.py "Shopify" --important   # Explicit: connects all with Score >= 720')
        print('  python3 linkedin-connector.py "Shopify" --all         # Connects to ALL remaining candidates (no score cutoff)')
        print('  python3 linkedin-connector.py "Shopify" 5             # Connects to top 5 candidates')
        print('  python3 linkedin-connector.py --withdraw-old          # Withdraws all sent invitations >= 2 weeks old')
        print('  python3 linkedin-connector.py "Shopify" --resort')
        print('  python3 linkedin-connector.py "Shopify" --status')
        print('  python3 linkedin-connector.py "Mozilla" --scan-only --rescan\n')
        sys.exit(1)

    return company, count, important_only, connect_all, withdraw_old, force_rescan, do_resort, scan_only, show_status


async def main_unified():
    """Main asynchronous execution flow coordinating browser setup, scan, and connection."""
    company_name, connection_count, important_only, connect_all, withdraw_old, force_rescan, do_resort, scan_only, show_status = parse_args()
    cache_path = get_cache_filepath(company_name) if company_name else ""

    # Standalone offline modes: exit immediately without launching Brave
    if do_resort and company_name:
        resort_cache_file(company_name)
        return
    if show_status and company_name:
        show_cache_status(company_name)
        return

    if withdraw_old and not company_name:
        mode_str = "Withdraw Sent Invitations >= 2 Weeks Old (--withdraw-old)"
    elif scan_only:
        mode_str = "Scan Only (Build Cache)"
    elif connect_all:
        mode_str = "--all (Connect ALL remaining CONNECTION NO SENT candidates across all tiers)"
    elif important_only:
        mode_str = f"--important (Connect ALL with Score >= {IMPORTANT_MIN_SCORE} inclusive, skip < {IMPORTANT_MIN_SCORE})"
    else:
        mode_str = f"Fixed Count ({connection_count} invites)"

    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}       LinkedIn Automation AI - Unified Engine         {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}")
    if company_name:
        print(f"• Target Company: {BOLD}{company_name}{RESET}")
    print(f"• Mode: {BOLD}{mode_str}{RESET}")
    if cache_path:
        print(f"• Persistent Cache File: {CYAN}{cache_path}{RESET}")
    print(f"• Cadence: Random 3-15m timeout in milliseconds (180,000ms - 900,000ms)")
    print(f"• Strict Safeguard: Single Window / Single Tab")
    print(f"• Verification: Sent Invitations dashboard check\n")

    # Step 1: Browser Launch & Clean Run Safeguard
    if not check_brave_installed():
        sys.exit(1)

    launch_brave()

    cdp = ResilientCDPClient()
    try:
        await cdp.ensure_connected()
        is_authenticated = await check_and_verify_login(cdp)
        if not is_authenticated:
            sys.exit(0)

        if withdraw_old:
            await withdraw_old_sent_invitations(cdp)
            if not company_name:
                return

        # Step 2: Check if cached employees list exists or if full scan is required
        has_cache = os.path.exists(cache_path) and len(load_cached_employees(company_name)) > 0

        if has_cache and not force_rescan and not scan_only:
            existing = load_cached_employees(company_name)
            no_sent_count = sum(1 for c in existing if c.get("status") == "CONNECTION NO SENT")
            sent_count = sum(1 for c in existing if c.get("status") == "CONNECTION SENT")
            log(f"[{GREEN}CACHE HIT{RESET}] Found existing employee file: {cache_path}")
            log(f"[*] Total in cache: {len(existing)} | CONNECTION NO SENT: {no_sent_count} | CONNECTION SENT: {sent_count}")
            log(f"[*] Skipping scan. Proceeding directly to connection loop from cache.")
            rescan_hint_arg = "--all" if connect_all else ("--important" if important_only else str(connection_count))
            log(f"    (To force a new full scan, pass the --rescan flag: python3 linkedin-connector.py '{company_name}' {rescan_hint_arg} --rescan)\n")
        else:
            if (force_rescan or scan_only) and has_cache:
                log(f"[*] Re-scanning all employees for {company_name} (preserving historical statuses)...")
            else:
                log(f"[*] No existing cache found for {company_name}. Starting FULL company scan...")

            # Executes 8-shard geographic & degree search pipeline
            await scan_all_employees_to_cache(cdp, company_name, force_rescan=force_rescan)

        if scan_only:
            log(f"[{GREEN}DONE{RESET}] --scan-only completed. Cache saved to: {cache_path}")
            return

        # Step 3: Double-Verified Auto-Connector (reads & updates ~/.linkedscript/)
        await connect_top_candidates_from_cache(
            cdp,
            company_name,
            count=connection_count,
            important_only=important_only,
            connect_all=connect_all
        )

    finally:
        await cdp.close()


def main():
    try:
        asyncio.run(main_unified())
    except KeyboardInterrupt:
        print(f"\n{YELLOW}[!] Stopped by user (Ctrl+C). Exiting cleanly.{RESET}\n")
        sys.exit(0)


if __name__ == "__main__":
    main()
