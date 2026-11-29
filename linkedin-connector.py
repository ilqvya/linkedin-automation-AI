#!/usr/bin/env python3
"""
LinkedIn Automation AI - Unified All-in-One Engine (v2 - Hardened)
Combines:
  1. Isolated Debug Browser (Brave + CDP on Port 9222 + Single Window Safeguard + Timeout Resilience)
  2. Full Company Employee Scanner & Smart Seniority Ranker (Company ID Resolution + Cached in ~/.linkedscript/)
  3. Double-Verified Auto-Connector (1m + 1-2m ms jitter + Sent List Vanity/Name Verification)

File Format: ~/.linkedscript/<company_name>_employees.txt
  Columns (Tab-Separated): Full Name \t LinkedIn URL \t Title \t Status
  Status values: PENDING, CONNECTED, ALREADY_CONTACT, SKIPPED_EMAIL, SKIPPED_NO_CONNECT

Usage:
  python3 linkedin-connector.py <company_name> <number_of_connections> [--rescan]
  python3 linkedin-connector.py "Shopify" 5
  python3 linkedin-connector.py --company "Shopify" --count 10 --rescan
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
LEGACY_STATE_FILE = os.path.expanduser("~/linkedin_connect_state.json")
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
# Format: Name \t URL \t Headline \t Status
# ==============================================================================

def load_global_state() -> Dict[str, Any]:
    state: Dict[str, Any] = {"connected": [], "skipped": [], "statuses": {}, "last_run": None}
    for path in [LEGACY_STATE_FILE, STATE_FILE]:
        if os.path.exists(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    for u in data.get("connected", []):
                        norm = normalize_profile_url(u)
                        if norm not in state["connected"]:
                            state["connected"].append(norm)
                        state["statuses"][norm.lower()] = "CONNECTED"
                    for u in data.get("skipped", []):
                        norm = normalize_profile_url(u)
                        if norm not in state["skipped"]:
                            state["skipped"].append(norm)
                        state["statuses"].setdefault(norm.lower(), "SKIPPED_EMAIL")
                    for k, v in data.get("statuses", {}).items():
                        state["statuses"][normalize_profile_url(k).lower()] = v
            except Exception:
                pass
    return state


def save_global_state(url: str, status: str):
    state = load_global_state()
    norm = normalize_profile_url(url)
    state["statuses"][norm.lower()] = status
    if status in ["CONNECTED", "ALREADY_CONTACT"]:
        if norm not in state["connected"]:
            state["connected"].append(norm)
    elif status in ["SKIPPED_EMAIL", "SKIPPED_NO_CONNECT"]:
        if norm not in state["skipped"]:
            state["skipped"].append(norm)
    state["last_run"] = datetime.now().isoformat()
    try:
        with open(STATE_FILE, "w", encoding="utf-8") as f:
            json.dump(state, f, indent=2)
    except Exception:
        pass


def load_known_statuses(company_name: str) -> Dict[str, str]:
    """
    Loads all known non-PENDING statuses from both the existing company cache file
    and global state files so --rescan never wipes historical progress.
    """
    known: Dict[str, str] = {}
    global_state = load_global_state()
    for u_lower, st in global_state.get("statuses", {}).items():
        if st != "PENDING":
            known[u_lower] = st

    for c in load_cached_employees(company_name):
        norm = normalize_profile_url(c["url"]).lower()
        st = c.get("status", "PENDING").upper()
        if st != "PENDING":
            known[norm] = st

    return known


def load_cached_employees(company_name: str) -> List[Dict[str, Any]]:
    cache_path = get_cache_filepath(company_name)
    if not os.path.exists(cache_path):
        return []

    candidates = []
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split("\t")
                if len(parts) >= 3:
                    name = parts[0].strip()
                    url = normalize_profile_url(parts[1].strip())
                    headline = parts[2].strip()
                    status = parts[3].strip() if len(parts) >= 4 else "PENDING"
                    candidates.append({
                        "name": name,
                        "url": url,
                        "headline": headline,
                        "status": status,
                        "target_company": company_name
                    })
    except Exception as e:
        log(f"[-] Could not read cache file {cache_path}: {e}")
        return []

    return candidates


def save_employees_to_txt(filepath: str, candidates: List[Dict[str, Any]]):
    """Writes candidates to clean tab-separated text file."""
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("# Full Name\tLinkedIn URL\tHeadline\tStatus\n")
        for c in candidates:
            name = c.get("name", "Unknown").replace("\t", " ").replace("\n", " ").strip()
            url = normalize_profile_url(c.get("url", "").strip())
            headline = c.get("headline", "").replace("\t", " ").replace("\n", " ").strip()
            loc = c.get("location", "").replace("\t", " ").replace("\n", " ").strip()
            if loc and loc.lower() not in headline.lower():
                display_headline = f"{headline} | {loc}"
            else:
                display_headline = headline
            status = c.get("status", "PENDING").strip()
            f.write(f"{name}\t{url}\t{display_headline}\t{status}\n")


def update_candidate_status_in_cache(company_name: str, candidate_url: str, new_status: str):
    """Updates candidate status in ~/.linkedscript/<company>_employees.txt and global state."""
    save_global_state(candidate_url, new_status)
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
                if len(parts) >= 3:
                    name = parts[0].strip()
                    url = normalize_profile_url(parts[1].strip())
                    headline = parts[2].strip()

                    if url.lower() == clean_target:
                        updated_lines.append(f"{name}\t{url}\t{headline}\t{new_status}\n")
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

def check_brave_installed() -> bool:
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
    try:
        url = f"{CDP_BASE_URL}/json/version"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode())
            return "webSocketDebuggerUrl" in data or "Browser" in data
    except Exception:
        return False


def get_page_tabs() -> list:
    try:
        url = f"{CDP_BASE_URL}/json"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode())
            return [t for t in data if t.get("type") == "page"]
    except Exception:
        return []


def cleanup_profile_locks():
    """Removes stale Chromium SingletonLock/Socket/Cookie files left behind after SIGKILL."""
    for lock_name in ["SingletonLock", "SingletonSocket", "SingletonCookie"]:
        lock_path = os.path.join(PROFILE_DIR, lock_name)
        if os.path.lexists(lock_path):
            try:
                os.unlink(lock_path)
            except Exception:
                pass


def kill_existing_brave():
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
    try:
        url = f"{CDP_BASE_URL}/json/close/{tab_id}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2) as resp:
            return True
    except Exception:
        return False


def enforce_single_tab(preferred_url_contains: str = "linkedin.com", allow_restart: bool = True) -> Optional[Dict[str, Any]]:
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
    """CDP Client with automatic tab recovery and per-command asyncio timeouts."""
    def __init__(self, timeout: float = 15.0):
        self.ws = None
        self._msg_id = 0
        self.ws_url = None
        self.timeout = timeout

    async def ensure_connected(self):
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
        if self.ws:
            try:
                await asyncio.wait_for(self.ws.close(), timeout=3.0)
            except Exception:
                pass
            self.ws = None

    async def call(self, method: str, params: Optional[dict] = None) -> dict:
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
        res = await self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True
        })
        val = res.get("result", {})
        return val.get("value")

    async def navigate(self, url: str, wait_sec: float = 3.4):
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
    Sub-tier location helper (0 - 15 points):
    Prioritizes candidates geographically WITHOUT breaking tier boundaries.
    Because adjacent tiers are separated by at least 60 points, a maximum +15 boost
    acts purely as an intra-tier tie-breaker:
      - Vancouver / BC (Lower Mainland): +15 points
      - Canada (other provinces: Ontario/Toronto, Quebec/Montreal, etc.): +10 points
      - United States (US / Silicon Valley / Seattle / NYC, etc.): +5 points
      - Other / Global / Unknown: +0 points
    """
    combined = f"{location} {headline} {full_text}".lower()
    loc_only = location.lower()

    # 1. Vancouver / British Columbia (Lower Mainland, Victoria, etc.)
    vancouver_pat = (
        r"\b(?:vancouver|greater\s+vancouver|metro\s+vancouver|burnaby|richmond|surrey|"
        r"coquitlam|delta|langley|north\s+vancouver|west\s+vancouver|victoria|kelowna|whistler|british\s+columbia)\b"
    )
    if re.search(vancouver_pat, combined):
        return 15, "Vancouver / BC"
    if re.search(r"\b(?:bc|b\.c\.)\b", loc_only) or re.search(r"(?:,\s*|\|\s*|\bat\s+)(?:bc|b\.c\.)\b", combined):
        return 15, "Vancouver / BC"

    # 2. Rest of Canada
    canada_pat = (
        r"\b(?:canada|ontario|quebec|alberta|manitoba|saskatchewan|nova\s+scotia|new\s+brunswick|newfoundland|"
        r"toronto|greater\s+toronto|gta|montreal|ottawa|calgary|edmonton|waterloo|kitchener|mississauga|winnipeg|halifax|quebec\s+city)\b"
    )
    if re.search(canada_pat, combined):
        return 10, "Canada"
    if re.search(r"\b(?:on|qc|ab|mb|sk|ns|nb|nl)\b", loc_only) or re.search(r"(?:,\s*|\|\s*)(?:on|qc|ab|mb|sk|ns|nb|nl)\b", combined):
        return 10, "Canada"

    # 3. United States
    us_pat = (
        r"\b(?:united\s+states|usa|u\.s\.a?|u\.s\.|california|washington|new\s+york|texas|massachusetts|colorado|"
        r"illinois|georgia|florida|north\s+carolina|oregon|utah|virginia|pennsylvania|ohio|michigan|arizona|minnesota|"
        r"san\s+francisco|bay\s+area|silicon\s+valley|seattle|bellevue|redmond|los\s+angeles|san\s+diego|san\s+jose|"
        r"austin|nyc|chicago|boston|cambridge|denver|boulder|atlanta|miami|portland|salt\s+lake\s+city|dallas|houston|raleigh|durham)\b"
    )
    if re.search(us_pat, combined):
        return 5, "United States"
    if re.search(r"\b(?:ca|wa|ny|tx|ma|co|il|ga|fl|nc|or|ut|va|pa|oh|mi|az|mn|nj|ct|md)\b", loc_only) or re.search(r"(?:,\s*|\|\s*)(?:ca|wa|ny|tx|ma|co|il|ga|fl|nc|or|ut|va|pa|oh|mi|az|mn|nj|ct|md)\b", combined):
        return 5, "United States"

    # 4. Global regional labels (0 boost points, preserves strict tier boundary)
    if re.search(r"\b(?:mexico|mexico\s+city|guadalajara|monterrey)\b", combined):
        return 0, "Mexico"
    if re.search(r"\b(?:australia|new\s+zealand|sydney|melbourne|brisbane|auckland|wellington)\b", combined):
        return 0, "Australia & NZ"
    if re.search(r"\b(?:ukraine|kyiv|kiev|lviv|odesa|kharkiv|dnipro)\b", combined):
        return 0, "Ukraine"
    if re.search(r"\b(?:switzerland|zurich|geneva|basel|lausanne|bern)\b", combined):
        return 0, "Switzerland"
    if re.search(r"\b(?:united\s+kingdom|uk|great\s+britain|london|germany|berlin|france|paris|netherlands|amsterdam|ireland|dublin|europe)\b", combined):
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
    Smart seniority scoring engine:
    - Evaluates company employment strictly on Current role & Headline (rejects Past-only, Former/Ex-, or 'at OtherCompany' profiles).
    - Evaluates title seniority strictly on Headline + Current role line (never Past jobs or Mutual Connections).
    - Applies intra-tier location priority: Vancouver/BC (+15) > Canada (+10) > US (+5) > Other (+0).
      Because tier steps are at least 60 points, location never crosses tier boundaries (e.g. senior Germany recruiter beats Vancouver dev).
    """
    combined_all = f"{name} {headline} {full_text}".lower()
    hl_lower = headline.lower()
    co_lower = target_company.lower().strip()

    # 1. Hard negative exclusions
    if "openvpn" in combined_all or "open vpn" in combined_all:
        return False, 0, "Excluded (OpenVPN)"
    if has_any(hl_lower, [
        "voiceover", "voice talent", "student", "intern", "campus ambassador",
        "volunteer", "executive assistant", "administrative assistant"
    ]) or "ea to " in hl_lower:
        return False, 0, "Excluded (Non-relevant)"
    if is_former_affiliation(hl_lower, co_lower):
        return False, 0, "Excluded (Former/Ex in Headline)"

    # Split card lines into Current, Past, and other lines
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

    # 2. Verify active employment at target_company
    in_current_line = (co_lower in current_str) and not is_former_affiliation(current_str, co_lower)
    in_headline = (co_lower in hl_lower) and not is_former_affiliation(hl_lower, co_lower)
    in_past_line = co_lower in past_str

    # Reject external partner/agency headlines like "Shopify Plus Agency" or "Shopify Partner"
    if re.search(rf"\b{re.escape(co_lower)}\s+(?:plus\s+)?(?:agency|partner|consultant|expert|freelancer|merchant|store|developer\s+agency)\b", hl_lower):
        return False, 0, "Excluded (External Partner/Agency)"

    # If Headline explicitly says "at <OtherCompany>" or "@ <OtherCompany>" and does NOT mention target_company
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

    # If they only have a Past: line mentioning the company, and neither Current nor Headline has target_company
    if in_past_line and not in_current_line:
        if not in_headline or re.search(r"\b(?:at|@)\s*(?!" + re.escape(co_lower) + r"\b)[a-z0-9]", hl_lower):
            return False, 0, "Excluded (Past employee)"

    # Must either mention target_company in Current/Headline OR come from verified currentCompany facet (with no conflicting 'at OtherCompany')
    if not (in_current_line or in_headline or enforced_company_facet):
        return False, 0, "Excluded (Company not in Current role or Headline)"

    # 3. Build clean active_role_text for scoring (Headline + Current line ONLY, excluding Past & Mutual Connections)
    active_role_text = f"{hl_lower} {current_str}"

    base_score = 200
    tier_name = "Tier 4: Verified Employee"

    # ==========================================================================
    # TIER 1: TALENT & RECRUITING (Smart Seniority Breakdown)
    # ==========================================================================
    if has_any(active_role_text, [
        "chief people", "cpo", "vp people", "vp, people", "vp of people", "vp talent", "vp of talent",
        "vp hr", "vp of hr", "vp, hr", "vp human resources",
        "head of talent", "head of recruiting", "head of talent acquisition", "head of ta",
        "head of hr", "head of people", "head of recruitment",
        "director of talent", "director of recruiting", "director, talent", "director, recruiting",
        "director of talent acquisition", "director, head of hr", "director of hr", "director of people",
        "global head of talent"
    ]):
        base_score = 2000
        tier_name = "Tier 1A: Executive Talent Leader"

    elif has_any(active_role_text, [
        "recruiting manager", "recruitment manager", "talent acquisition manager", "ta manager",
        "manager, talent acquisition", "manager, recruiting", "recruiting leader", "recruitment leader",
        "talent leader", "talent acquisition leader", "lead recruiter", "principal recruiter",
        "staff recruiter", "talent acquisition lead", "lead technical recruiter",
        "principal technical recruiter", "recruiting lead", "lead talent partner"
    ]):
        base_score = 1750
        tier_name = "Tier 1B: Lead / Manager Recruiter"

    elif has_any(active_role_text, [
        "senior technical recruiter", "sr. technical recruiter", "sr technical recruiter",
        "senior recruiter", "sr. recruiter", "sr recruiter", "senior talent partner",
        "senior talent acquisition", "sr. talent acquisition", "sr talent acquisition",
        "senior engineering recruiter", "senior r&d recruiter"
    ]):
        base_score = 1600
        tier_name = "Tier 1C: Senior Technical Recruiter"

    elif has_any(active_role_text, [
        "technical recruiter", "engineering recruiter", "r&d recruiter", "recruiter",
        "recruitment", "recruiting", "talent acquisition partner",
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
        "vp of engineering", "vp, engineering", "vp engineering", "vice president of engineering",
        "head of engineering", "director of engineering", "director, engineering", "director of software engineering"
    ]):
        base_score = 780
        tier_name = "Tier 3A: Engineering Director / VP"

    elif has_any(active_role_text, [
        "senior engineering manager", "sr. engineering manager", "engineering manager",
        "software engineering manager", "dev manager", "development manager",
        "software development manager", "engineering lead", "tech lead manager"
    ]) or has_word(active_role_text, "em"):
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

    # Intra-tier location booster (Vancouver/BC: +15, Canada: +10, US: +5, Global: +0)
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

    facet_raw = await cdp.eval("""
    (() => {
        const main = document.querySelector('main') || document.body;
        const links = Array.from(main.querySelectorAll('a[href*="currentCompany="]'));
        // Prefer COMPANY_PAGE_CANNED_SEARCH or links without pastCompany filter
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
    """Extracts candidate profile card data from the current LinkedIn search page (ignoring mutual connection links, pronouns, and badges)."""
    js = """
    (() => {
        const results = [];
        const seen = new Set();
        const anchors = Array.from(document.querySelectorAll("a[href*='/in/']"));
        const noiseLineRe = /^(?:•?\\s*(?:1st|2nd|3rd\\+?)\\b|(?:she\\/her|he\\/him|they\\/them|she\\/they|he\\/they|ze\\/zir)\\b|(?:connect|message|follow|pending|verified profile)\\b)/i;

        for (const a of anchors) {
            const rawHref = a.href.split('?')[0];
            if (!rawHref.includes('/in/') || rawHref.endsWith('/in/') || rawHref.includes('unavailable')) continue;
            
            // Only the primary candidate link on a card has multi-line text (Name + Degree + Headline);
            // mutual connection links only have a single-line name.
            const anchorText = (a.innerText || '').trim();
            if (!anchorText.includes('\\n') || seen.has(rawHref)) continue;
            seen.add(rawHref);

            const container = a.closest('[role="listitem"], li') || a.parentElement;
            const fullText = container ? container.innerText.trim() : anchorText;
            const lines = anchorText.split('\\n').map(l => l.trim()).filter(Boolean);
            let name = lines[0] ? lines[0].replace(/\\s*•\\s*.*$/, '').replace(/\\s*\\((?:she|he|they)\\/.*\\)$/i, '').trim() : '';

            // Filter out degree badges, standalone pronoun lines, and button text to find true headline & location
            const contentLines = lines.slice(1).filter(l => !noiseLineRe.test(l));
            let headline = contentLines[0] || '';
            let location = contentLines[1] || '';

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


SCAN_SHARDS: List[Dict[str, Any]] = [
    {
        "name": "Canada (2nd Degree)",
        "geo": ["101174742"],
        "network": ["S"]
    },
    {
        "name": "Canada (3rd+ Degree)",
        "geo": ["101174742"],
        "network": ["O"]
    },
    {
        "name": "United States (2nd Degree)",
        "geo": ["103644278"],
        "network": ["S"]
    },
    {
        "name": "United States (3rd+ Degree)",
        "geo": ["103644278"],
        "network": ["O"]
    },
    {
        "name": "Europe, UK, Switzerland & Ukraine (2nd Degree)",
        "geo": ["100506914", "102257491", "106693272", "102264497"],
        "network": ["S"]
    },
    {
        "name": "Europe, UK, Switzerland & Ukraine (3rd+ Degree)",
        "geo": ["100506914", "102257491", "106693272", "102264497"],
        "network": ["O"]
    },
    {
        "name": "Mexico",
        "geo": ["103323778"],
        "network": None
    },
    {
        "name": "Australia & New Zealand",
        "geo": ["101452733", "105490917"],
        "network": None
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

    # Preserve historical CONNECTED / SKIPPED_EMAIL / ALREADY_CONTACT statuses across rescans
    known_statuses = load_known_statuses(company_name)
    if known_statuses:
        log(f"[*] Loaded {len(known_statuses)} historical profile status record(s) to preserve across scan.")

    log(f"\n=======================================================")
    log(f"Stage 2: MULTI-SHARD FULL SCAN of All Employees at [{company_name}]")
    log(f"Mode: 8 Geo & Connection-Degree Shards (Bypasses 1,000-profile ceiling)")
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
                    if u_key in known_statuses:
                        c["status"] = known_statuses[u_key]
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

    try:
        for shard_idx in range(start_shard_idx, len(SCAN_SHARDS)):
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

                # Check for LinkedIn Commercial Use Limit or Security Checkpoint
                if "commercial use limit" in body_text or "/checkpoint/" in curr_url:
                    log(f"{RED}[!] ALERT: LinkedIn search limit or checkpoint detected! Saving collected profiles immediately...{RESET}")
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

                    is_valid, score, tier_name = calculate_smart_score(
                        card.get("name", ""),
                        card.get("headline", ""),
                        card.get("full", ""),
                        company_name,
                        enforced_company_facet=has_facet,
                        location=card.get("location", "")
                    )

                    if not is_valid or score <= 0:
                        continue

                    full_meta = (card.get("full", "") + " " + card.get("headline", "")).lower()
                    if u_key in known_statuses:
                        initial_status = known_statuses[u_key]
                    elif "• 1st" in full_meta or "1st degree" in full_meta:
                        initial_status = "ALREADY_CONTACT"
                    else:
                        initial_status = "PENDING"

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

                # Flush raw checkpoint to /tmp/ on every page
                try:
                    with open(raw_tmp_path, "w", encoding="utf-8") as f:
                        json.dump({
                            "company": company_name,
                            "company_facet": company_facet,
                            "last_shard_idx": shard_idx,
                            "last_page": page,
                            "candidates": list(all_scanned_map.values())
                        }, f, indent=2)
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

            log(f"[{GREEN}✓{RESET}] Shard {shard_idx + 1}/{len(SCAN_SHARDS)} [{shard_name}] completed: +{shard_added} unique employees added.\n")

    except (KeyboardInterrupt, asyncio.CancelledError):
        interrupted = True
        log(f"\n{YELLOW}[!] Scan interrupted by user (Ctrl+C). Sorting and saving {len(all_scanned_map)} collected employees so far...{RESET}")

    # Locally sort all collected employees by title seniority score
    candidate_list = list(all_scanned_map.values())
    candidate_list.sort(key=lambda x: x["score"], reverse=True)

    if candidate_list:
        save_employees_to_txt(sorted_tmp_path, candidate_list)
        shutil.copyfile(sorted_tmp_path, final_cache_path)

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
        log(f"  {i}. [{c['tier']} | Score {c['score']} | {c['status']}] {c['name']} — {c['headline'][:65]}")

    if interrupted:
        sys.exit(0)

    return candidate_list


# ==============================================================================
# SECTION 3: DOUBLE-VERIFIED CONNECTOR (Status updated in ~/.linkedscript/)
# ==============================================================================

def clean_person_name(raw_name: str) -> Tuple[str, str]:
    """Cleans credentials, pronouns, and emojis from display name and returns (first, last)."""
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
    Navigates to Sent Invitations and verifies delivery by:
      1. Matching the unique profile vanity slug in <a href*="/in/..."> (100% exact), OR
      2. Matching both first and last name in the Sent Invitations list.
    Polls up to 4 times to allow React list hydration.
    """
    log(f"[*] Navigating to Sent Invitations to verify delivery for {name} (vanity: {vanity})...")
    await cdp.navigate("https://www.linkedin.com/mynetwork/invitation-manager/sent/", wait_sec=3.0)

    first_name, last_name = clean_person_name(name)
    vanity_lower = vanity.lower()
    snippet = ""

    for attempt in range(4):
        check = await cdp.eval("""
        (() => {
            const main = document.querySelector('main') || document.body;
            const text = main ? main.innerText : '';
            const hrefs = Array.from(document.querySelectorAll('a[href*="/in/"]')).map(a => a.href.toLowerCase());
            return { text, hrefs };
        })()
        """) or {}

        sent_text = check.get("text", "")
        sent_text_lower = sent_text.lower()
        hrefs = check.get("hrefs", [])
        snippet = sent_text.replace('\n', ' ')[:240]

        # 1. Exact vanity slug match in Sent Invitations profile links
        if vanity_lower and any(f"/in/{vanity_lower}" in h for h in hrefs):
            return True, snippet

        # 2. Both first and last name present (or single name if mononym)
        if first_name and last_name:
            if first_name in sent_text_lower and last_name in sent_text_lower:
                return True, snippet
        elif first_name and first_name in sent_text_lower:
            return True, snippet

        await asyncio.sleep(1.8)

    return False, snippet


async def check_email_or_limit_modal(cdp: ResilientCDPClient, name: str) -> Optional[str]:
    """Checks current page/modal for weekly invitation limit or email requirement."""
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


async def click_send_without_note_modal(cdp: ResilientCDPClient) -> str:
    """
    Polls up to 5.5s for the 'Add a note / Send without a note' dialog (or the
    2-step 'How do you know [Name]?' radio dialog) and clicks Send without a note.
    """
    for _ in range(5):
        res = await cdp.eval("""
        (() => {
            // 1. Check for 'Send without a note' / 'Send now'
            const btns = Array.from(document.querySelectorAll('button, a'));
            const sendNoNote = btns.find(b => {
                const t = (b.innerText || '').trim().toLowerCase();
                const aria = (b.getAttribute('aria-label') || '').trim().toLowerCase();
                return t === 'send without a note' || t === 'send now' || aria === 'send without a note' || aria === 'send now';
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
            }
            return 'not_found';
        })()
        """)
        if res in ["clicked_send_without_note", "clicked_send"]:
            return res
        if res == "answered_how_do_you_know":
            await asyncio.sleep(1.2)
            continue
        await asyncio.sleep(1.1)
    return "not_found"


async def send_invite_to_candidate(cdp: ResilientCDPClient, candidate: Dict[str, Any]) -> str:
    url = candidate["url"]
    name = candidate.get("name", "Unknown")
    company = candidate.get("target_company", "")

    clean_url = normalize_profile_url(url)
    vanity = extract_vanity(clean_url)
    invite_url = f"https://www.linkedin.com/preload/custom-invite/?vanityName={vanity}"

    log(f"Visiting invite URL: {BOLD}{name}{RESET} ({company}) -> {invite_url}")
    await cdp.navigate(invite_url, wait_sec=3.0)

    # 1. Check limit or email gate on custom-invite URL
    gate = await check_email_or_limit_modal(cdp, name)
    if gate:
        return gate

    # 2. Try clicking "Send without a note" on custom-invite page FIRST
    #    (Never check 'pending' on full document.body.innerText, which includes the Messaging overlay!)
    click_res = await click_send_without_note_modal(cdp)

    # 3. Fallback: Visit profile page and use strictly scoped Top-Card buttons (never sidebar!)
    if click_res == "not_found":
        log(f"[*] Direct modal not shown; checking profile top-card for {name} ({clean_url})...")
        await cdp.navigate(clean_url, wait_sec=3.5)

        profile_action = await cdp.eval("""
        (() => {
            const topCard = document.querySelector('main section:first-of-type') || document.querySelector('main');
            if (!topCard) return 'no_top_card';

            const topText = topCard.innerText || '';
            if (/•\\s*1st\\b/i.test(topText) || topText.toLowerCase().includes('1st degree connection')) {
                return 'already_1st';
            }

            const els = Array.from(topCard.querySelectorAll('button, a')).filter(el => el.offsetParent !== null);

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
                    .filter(el => el.offsetParent !== null);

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
            await asyncio.sleep(2.0)
            gate = await check_email_or_limit_modal(cdp, name)
            if gate:
                return gate
            click_res = await click_send_without_note_modal(cdp)
        elif profile_action in ["no_connect_option", "no_top_card"]:
            log(f"[*] {YELLOW}SKIPPED:{RESET} {name} has a Follow-only / restricted profile (no Connect option available).")
            return "no_connect_option"

    # Re-check email or weekly limit after clicking connect
    gate = await check_email_or_limit_modal(cdp, name)
    if gate:
        return gate

    if click_res not in ["clicked_send_without_note", "clicked_send"]:
        log(f"[*] {YELLOW}SKIPPED:{RESET} No Send modal appeared for {name} ({click_res}). Profile may restrict connections.")
        return "no_connect_option"

    await asyncio.sleep(2.5)

    # Final check if clicking Send triggered weekly limit or email gate
    gate = await check_email_or_limit_modal(cdp, name)
    if gate:
        return gate

    is_verified, snippet = await verify_in_sent_list(cdp, name, vanity)
    if is_verified:
        log(f"[+] {GREEN}DOUBLE-VERIFIED:{RESET} {name} ({vanity}) confirmed in LinkedIn Sent Invitations list!")
        return "connected"
    else:
        log(f"[-] {RED}VERIFICATION FAILED:{RESET} {name} ({vanity}) was not detected in Sent Invitations.")
        log(f"    Sent Dashboard preview: {snippet}")
        return "verification_failed"


async def connect_top_candidates_from_cache(cdp: ResilientCDPClient, company_name: str, count: int):
    """
    Reads ~/.linkedscript/<company>_employees.txt and sends invites to top PENDING candidates.
    Updates the 4th column in the txt file live: CONNECTED, ALREADY_CONTACT, SKIPPED_EMAIL, SKIPPED_NO_CONNECT.
    """
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)

    if not candidates:
        log(f"{RED}[ERROR] No candidates found in cache file: {cache_path}{RESET}")
        sys.exit(1)

    # Sync any known global connected/skipped URLs into the cache before starting
    known_statuses = load_known_statuses(company_name)

    log(f"\n=======================================================")
    log(f"Stage 3: Connecting to Top {count} Candidates from Cache")
    log(f"Cache File: {cache_path}")
    log(f"Goal: Send exactly {count} NEW invitations (updates 4th column in cache)")
    log(f"Cadence: 1 minute + 1-2m randomized timeout (ms precision)")
    log(f"=======================================================")

    sent_count = 0
    candidate_idx = 0

    while sent_count < count and candidate_idx < len(candidates):
        c = candidates[candidate_idx]
        candidate_idx += 1

        u = normalize_profile_url(c["url"])
        u_key = u.lower()
        name = c.get("name", "Unknown")
        status = c.get("status", "PENDING").upper()

        if status == "PENDING" and u_key in known_statuses:
            status = known_statuses[u_key]
            update_candidate_status_in_cache(company_name, u, status)

        # Skip non-pending without advancing counter
        if status != "PENDING":
            log(f"[*] Skipping {name}: status is '{status}' in cache. (Progress: {sent_count}/{count})")
            continue

        # Check search badge for 1st degree
        headline_meta = c.get("headline", "").lower()
        if "• 1st" in headline_meta or "1st degree" in headline_meta:
            log(f"[*] Skipping {name}: 1st-degree connection already in your contacts. (Progress: {sent_count}/{count})")
            update_candidate_status_in_cache(company_name, u, "ALREADY_CONTACT")
            continue

        log(f"\n-------------------------------------------------------")
        log(f"Candidate #{candidate_idx} (Target {sent_count + 1}/{count}): {BOLD}{name}{RESET} @ {company_name}")
        log(f"Headline: {c.get('headline', '')[:75]}")
        log(f"-------------------------------------------------------")

        try:
            result = await send_invite_to_candidate(cdp, c)
        except Exception as e:
            log(f"[-] Error processing {name}: {e}")
            result = "exception"

        if result == "weekly_limit":
            log(f"{RED}[ABORT]{RESET} Halting immediately due to LinkedIn weekly invitation limit.")
            break

        if result == "verification_failed":
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Connection invite for {name} was clicked but could not be verified in Sent Invitations.")
            log(f"Aborting connection sequence as requested by safety safeguard.")
            sys.exit(1)

        if result == "exception":
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Unhandled exception while processing {name}. Aborting.")
            sys.exit(1)

        if result == "requires_email":
            log(f"[*] {name} requires private email. Marking 'SKIPPED_EMAIL' in cache without advancing counter (Progress: {sent_count}/{count}).")
            update_candidate_status_in_cache(company_name, u, "SKIPPED_EMAIL")
            await asyncio.sleep(2.0)
            continue

        if result == "no_connect_option":
            log(f"[*] {name} has no connect option (Follow-only). Marking 'SKIPPED_NO_CONNECT' in cache without advancing counter (Progress: {sent_count}/{count}).")
            update_candidate_status_in_cache(company_name, u, "SKIPPED_NO_CONNECT")
            await asyncio.sleep(2.0)
            continue

        if result == "already_connected":
            log(f"[*] {name} is already in contacts/pending. Marking 'ALREADY_CONTACT' in cache without advancing counter (Progress: {sent_count}/{count}).")
            update_candidate_status_in_cache(company_name, u, "ALREADY_CONTACT")
            await asyncio.sleep(2.0)
            continue

        if result == "connected":
            update_candidate_status_in_cache(company_name, u, "CONNECTED")
            sent_count += 1
            log(f"[+] {GREEN}SUCCESS:{RESET} Marked '{name}' as CONNECTED in {cache_path}")
            log(f"[+] Total sent in this session: {sent_count}/{count}")

            if sent_count >= count:
                log(f"\n[DONE] Successfully achieved target goal of {count} sent connections!")
                break

            # 1 minute + 1 to 2 minute random timeout with millisecond precision
            random_jitter = random.uniform(60.0, 120.0)
            total_wait = round(60.0 + random_jitter, 3)

            mins = int(total_wait // 60)
            secs = total_wait % 60
            log(f"[*] {YELLOW}Anti-Bot Cadence:{RESET} Sleeping for {BOLD}{total_wait:.3f}s{RESET} (~{mins}m {secs:.1f}s)...")

            start_time = time.time()
            while True:
                remaining = total_wait - (time.time() - start_time)
                if remaining <= 0:
                    break
                log(f"    ... {remaining:.1f}s remaining before next invite")
                await asyncio.sleep(min(30.0, remaining))

    if sent_count < count:
        log(f"\n{YELLOW}[NOTICE]{RESET} Processed all candidates in cache. Total sent: {sent_count}/{count}.")


# ==============================================================================
# SECTION 4: UNIFIED ORCHESTRATOR
# ==============================================================================

def resort_cache_file(company_name: str):
    """Re-scores and re-sorts an existing cache file locally using the tier-safe location booster without needing browser/CDP."""
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)
    if not candidates:
        print(f"[{RED}ERROR{RESET}] No cache file found to re-sort: {cache_path}")
        sys.exit(1)

    print(f"[*] Re-sorting {len(candidates)} cached employees for [{company_name}] using tier-safe location booster...")
    for c in candidates:
        hl_parts = [p.strip() for p in c.get("headline", "").split("|")]
        raw_hl = hl_parts[0] if hl_parts else c.get("headline", "")
        raw_loc = hl_parts[1] if len(hl_parts) > 1 else ""
        full_text = c.get("headline", "")
        is_valid, score, tier_name = calculate_smart_score(
            c.get("name", ""),
            raw_hl,
            full_text,
            company_name,
            enforced_company_facet=True,
            location=raw_loc
        )
        c["score"] = score
        c["tier"] = tier_name

    candidates.sort(key=lambda x: x["score"], reverse=True)
    save_employees_to_txt(cache_path, candidates)
    print(f"[{GREEN}OK{RESET}] Re-sorted file saved to {cache_path}\n")
    print("Top 15 candidates after location-prioritized re-sort:")
    for i, c in enumerate(candidates[:15], 1):
        print(f"  {i}. [{c.get('tier', 'Unknown')} | Score {c.get('score', 0)} | {c.get('status', 'PENDING')}] {c.get('name')} — {c.get('headline', '')[:65]}")


def parse_args():
    company = None
    count = 10
    force_rescan = False
    do_resort = False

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
        elif arg in ["--rescan", "-r", "--fresh"]:
            force_rescan = True
            i += 1
        elif arg in ["--resort", "--sort"]:
            do_resort = True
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

    if not company:
        print(f"\n{BOLD}{RED}[ERROR] Missing company name argument.{RESET}")
        print(f"\n{BOLD}Usage:{RESET}")
        print("  python3 linkedin-connector.py <company_name> <number_of_connections> [--rescan] [--resort]")
        print("  python3 linkedin-connector.py --company <company_name> --count <number_of_connections>")
        print(f"\n{BOLD}Examples:{RESET}")
        print('  python3 linkedin-connector.py "Shopify" 5')
        print('  python3 linkedin-connector.py "Shopify" --resort')
        print('  python3 linkedin-connector.py "Mozilla" 10 --rescan\n')
        sys.exit(1)

    return company, count, force_rescan, do_resort


async def main_unified():
    company_name, connection_count, force_rescan, do_resort = parse_args()
    cache_path = get_cache_filepath(company_name)

    if do_resort:
        resort_cache_file(company_name)
        return

    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}       LinkedIn Automation AI - Unified Engine         {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}")
    print(f"• Target Company: {BOLD}{company_name}{RESET}")
    print(f"• Connections to send: {BOLD}{connection_count}{RESET}")
    print(f"• Persistent Cache File: {CYAN}{cache_path}{RESET}")
    print(f"• Cadence: 1 minute + 1-2m randomized timeout (ms precision)")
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

        # Step 2: Check if cached employees list exists or if full scan is required
        has_cache = os.path.exists(cache_path) and len(load_cached_employees(company_name)) > 0

        if has_cache and not force_rescan:
            existing = load_cached_employees(company_name)
            pending_count = sum(1 for c in existing if c.get("status") == "PENDING")
            connected_count = sum(1 for c in existing if c.get("status") == "CONNECTED")
            log(f"[{GREEN}CACHE HIT{RESET}] Found existing employee file: {cache_path}")
            log(f"[*] Total in cache: {len(existing)} | Pending: {pending_count} | Connected: {connected_count}")
            log(f"[*] Skipping scan. Proceeding directly to connection loop from cache.")
            log(f"    (To force a new full scan, pass the --rescan flag: python3 linkedin-connector.py '{company_name}' {connection_count} --rescan)\n")
        else:
            if force_rescan and has_cache:
                log(f"[*] Flag --rescan provided. Re-scanning all employees for {company_name} (preserving historical statuses)...")
            else:
                log(f"[*] No existing cache found for {company_name}. Starting FULL company scan...")

            await scan_all_employees_to_cache(cdp, company_name, force_rescan=force_rescan)

        # Step 3: Double-Verified Auto-Connector (reads & updates ~/.linkedscript/)
        await connect_top_candidates_from_cache(cdp, company_name, connection_count)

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
