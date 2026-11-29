#!/usr/bin/env python3
"""
LinkedIn Automation AI - Unified All-in-One Engine
Combines:
  1. Isolated Debug Browser (Brave + CDP on Port 9222 + Single Window Safeguard)
  2. Full Company Employee Scanner & Smart Seniority Ranker (Cached in ~/.linkedscript/)
  3. Double-Verified Auto-Connector (1m + 1-2m ms jitter + Sent List Verification)

File Format: ~/.linkedscript/<company_name>_employees.txt
  Columns (Tab-Separated): Full Name \t LinkedIn URL \t Title \t Status
  Status values: PENDING, CONNECTED, ALREADY_CONTACT, SKIPPED_EMAIL

Usage:
  python3 run.py <company_name> <number_of_connections>
  python3 run.py "Shopify" 5
  python3 run.py --company "Shopify" --count 10 [--rescan]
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

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
os.makedirs(DATA_DIR, exist_ok=True)
STATE_FILE = os.path.join(DATA_DIR, "connect_state.json")
LOG_FILE = os.path.join(DATA_DIR, "automation.log")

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
        with open(LOG_FILE, "a") as f:
            f.write(formatted + "\n")
    except Exception:
        pass


def get_company_slug(company_name: str) -> str:
    return re.sub(r'[^a-zA-Z0-9_-]', '_', company_name.lower().strip())


def get_cache_filepath(company_name: str) -> str:
    slug = get_company_slug(company_name)
    return os.path.join(CACHE_DIR, f"{slug}_employees.txt")


# ==============================================================================
# TXT CACHE FILE MANAGEMENT (~/.linkedscript/<company>_employees.txt)
# Format: Name \t URL \t Headline \t Status
# ==============================================================================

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
                    url = parts[1].strip()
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
            url = c.get("url", "").strip()
            headline = c.get("headline", "").replace("\t", " ").replace("\n", " ").strip()
            status = c.get("status", "PENDING").strip()
            f.write(f"{name}\t{url}\t{headline}\t{status}\n")


def update_candidate_status_in_cache(company_name: str, candidate_url: str, new_status: str):
    """Updates candidate status in the persistent txt cache file in ~/.linkedscript/."""
    cache_path = get_cache_filepath(company_name)
    if not os.path.exists(cache_path):
        return

    clean_target = candidate_url.rstrip("/").split("?")[0]
    updated_lines = []

    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            for line in f:
                raw = line.strip()
                if not raw or raw.startswith("#"):
                    updated_lines.append(line)
                    continue

                parts = raw.split("\t")
                if len(parts) >= 3:
                    name = parts[0].strip()
                    url = parts[1].strip()
                    headline = parts[2].strip()
                    clean_u = url.rstrip("/").split("?")[0]

                    if clean_u == clean_target:
                        updated_lines.append(f"{name}\t{url}\t{headline}\t{new_status}\n")
                    else:
                        updated_lines.append(line if line.endswith("\n") else line + "\n")
                else:
                    updated_lines.append(line if line.endswith("\n") else line + "\n")

        with open(cache_path, "w", encoding="utf-8") as f:
            f.writelines(updated_lines)

    except Exception as e:
        log(f"[-] Error updating status in cache file {cache_path}: {e}")


# ==============================================================================
# SECTION 1: BROWSER & CDP INFRASTRUCTURE (Single Window Safeguards)
# ==============================================================================

def check_brave_installed() -> bool:
    if os.path.exists(BRAVE_APP_PATH):
        print(f"[{GREEN}OK{RESET}] Brave Browser found at {BRAVE_APP_PATH}")
        return True
    
    print(f"\n{BOLD}{RED}[FAIL] Brave Browser is not installed on your system.{RESET}")
    print(f"Brave binary was not found at: {BRAVE_APP_PATH}\n")
    print(f"{BOLD}To install Brave Browser, run the following command in terminal:{RESET}")
    print(f"  {CYAN}brew install --cask brave-browser{RESET}\n")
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


def close_tab(tab_id: str) -> bool:
    try:
        url = f"{CDP_BASE_URL}/json/close/{tab_id}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2) as resp:
            return True
    except Exception:
        return False


def enforce_single_tab(preferred_url_contains: str = "linkedin.com") -> Optional[Dict[str, Any]]:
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

    time.sleep(0.6)
    remaining_tabs = get_page_tabs()
    if len(remaining_tabs) == 1:
        log(f"[{GREEN}✓{RESET}] Safeguard enforced: Extra tabs closed. Exactly 1 tab remaining.")
        return remaining_tabs[0]

    log(f"[{YELLOW}!{RESET}] Extra tabs persistent. Restarting Brave to guarantee single-window state...")
    kill_existing_brave()
    launch_brave()
    return enforce_single_tab()


def launch_brave():
    if is_cdp_available():
        log("[*] Clean Run Safeguard: Existing browser process detected on port 9222.")
        log("[*] Terminating existing session to guarantee a fresh, single-window run...")
        kill_existing_brave()
    else:
        kill_existing_brave()

    log(f"[*] Starting fresh Brave instance with isolated profile ({PROFILE_DIR})...")
    os.makedirs(PROFILE_DIR, exist_ok=True)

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
                enforce_single_tab()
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
    def __init__(self):
        self.ws = None
        self._msg_id = 0
        self.ws_url = None

    async def ensure_connected(self):
        if is_ws_alive(self.ws):
            return

        for attempt in range(10):
            tab = enforce_single_tab()
            if tab and tab.get("webSocketDebuggerUrl"):
                self.ws_url = tab["webSocketDebuggerUrl"]
                try:
                    self.ws = await websockets.connect(self.ws_url, max_size=25 * 1024 * 1024)
                    return
                except Exception:
                    pass
            await asyncio.sleep(1)

        raise RuntimeError("Could not establish WebSocket connection to browser tab.")

    async def close(self):
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass
            self.ws = None

    async def call(self, method: str, params: Optional[dict] = None) -> dict:
        for attempt in range(3):
            try:
                await self.ensure_connected()
                self._msg_id += 1
                msg_id = self._msg_id
                payload = {"id": msg_id, "method": method, "params": params or {}}
                await self.ws.send(json.dumps(payload))

                while True:
                    raw = await self.ws.recv()
                    data = json.loads(raw)
                    if data.get("id") == msg_id:
                        if "error" in data:
                            raise RuntimeError(f"CDP error: {data['error']}")
                        return data.get("result", {})
            except (websockets.exceptions.ConnectionClosed, RuntimeError):
                self.ws = None
                await asyncio.sleep(1)
        
        raise RuntimeError(f"Failed to execute CDP call '{method}' after retries.")

    async def eval(self, expression: str):
        res = await self.call("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True,
            "awaitPromise": True
        })
        val = res.get("result", {})
        return val.get("value")

    async def navigate(self, url: str):
        enforce_single_tab()
        await self.call("Page.navigate", {"url": url})
        await asyncio.sleep(3.2)
        enforce_single_tab()


async def check_and_verify_login(cdp: ResilientCDPClient) -> bool:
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
        print(f"      {CYAN}python3 run.py {' '.join(sys.argv[1:])}{RESET}\n")
        print(f"{GREEN}[INFO]{RESET} The Brave browser window will remain open so you can log in without interruption.\n")
        return False

    log(f"[{GREEN}OK{RESET}] LinkedIn session authenticated!")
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


def calculate_smart_score(name: str, headline: str, full_text: str, target_company: str) -> Tuple[bool, int, str]:
    """
    Smart seniority scoring engine:
    1. Talent Acquisition & Recruiting (Head/VP > Lead/Staff > Senior > Tech/Recruiter > Sourcer/HR)
    2. Executive Leadership & Product (Founder/CEO/CTO > VP Product > Director > Lead PM > PM)
    3. Engineering Management, Architects & Senior Tech (VP Eng > EM > Architect > Staff Dev > Senior Dev)
    4. Other employees
    """
    combined = f"{name} {headline} {full_text}".lower()
    co_lower = target_company.lower()

    # Hard negatives
    if "openvpn" in combined or "open vpn" in combined:
        return False, 0, "Excluded (OpenVPN)"
    if any(k in combined for k in ["voiceover", "voice talent", "student", "intern", "campus ambassador", "volunteer"]):
        return False, 0, "Excluded (Non-relevant)"
    if any(k in combined for k in [f"ex-{co_lower}", f"former {co_lower}", f"alum: {co_lower}", f"alumni: {co_lower}"]):
        return False, 0, "Excluded (Alumni/Former)"

    # Verify company connection
    is_at_company = False
    lines = [l.strip().lower() for l in full_text.split('\n') if l.strip()]
    for line in lines:
        if line.startswith("current:") and co_lower in line:
            is_at_company = True
            break
    if co_lower in headline.lower():
        is_at_company = True

    if not is_at_company and co_lower not in combined:
        return False, 0, "Excluded (Not currently at company)"

    # ==========================================================================
    # TIER 1: TALENT & RECRUITING (Smart Seniority Breakdown)
    # ==========================================================================
    # 1A. Executive Talent Leaders (Score: 2000 - 1800)
    if has_any(combined, ["chief people", "cpo", "vp people", "vp, people", "vp talent", "head of talent", "head of recruiting", "head of talent acquisition", "director of talent", "director of recruiting", "director, talent acquisition", "director of talent acquisition", "global head of talent"]):
        return True, 2000, "Executive Talent Leader"

    # 1B. Lead & Staff Recruiters (Score: 1790 - 1650)
    if has_any(combined, ["lead recruiter", "principal recruiter", "staff recruiter", "talent acquisition lead", "lead technical recruiter", "principal technical recruiter", "recruiting lead"]):
        return True, 1750, "Lead / Principal Recruiter"

    # 1C. Senior Technical & Senior Recruiters (Score: 1640 - 1500)
    if has_any(combined, ["senior technical recruiter", "sr. technical recruiter", "sr technical recruiter", "senior recruiter", "sr. recruiter", "sr recruiter", "senior talent partner", "senior talent acquisition", "sr talent acquisition"]):
        return True, 1600, "Senior Technical Recruiter"

    # 1D. Technical Recruiters & Recruiters (Score: 1490 - 1350)
    if has_any(combined, ["technical recruiter", "recruiter", "talent acquisition partner", "talent acquisition specialist", "talent acquisition"]):
        return True, 1400, "Technical Recruiter"

    # 1E. Sourcers & People Operations (Score: 1340 - 1200)
    if has_any(combined, ["lead sourcer", "senior sourcer", "talent sourcer", "sourcer", "people operations", "people partner", "hr business partner", "hrbp", "people experience"]) or has_word(combined, "hr"):
        return True, 1250, "Sourcer / People Partner"

    # ==========================================================================
    # TIER 2: EXECUTIVE LEADERSHIP & PRODUCT MANAGEMENT
    # ==========================================================================
    # 2A. C-Level & Founders (Score: 1190 - 1100)
    if has_any(combined, ["chief executive", "ceo", "chief technology", "cto", "co-founder", "founder", "chief product officer"]):
        return True, 1150, "Founder / CEO / CTO"

    # 2B. Product Executives (Score: 1090 - 1000)
    if has_any(combined, ["vp of product", "vp product", "head of product", "director of product", "director, product", "director of product management"]):
        return True, 1050, "Product Executive"

    # 2C. Senior & Lead Product Managers (Score: 990 - 900)
    if has_any(combined, ["principal product manager", "lead product manager", "group product manager", "staff product manager", "senior product manager", "sr. product manager", "sr product manager", "lead technical product manager", "senior technical product manager"]):
        return True, 950, "Senior / Lead Product Manager"

    # 2D. Product Managers (Score: 890 - 800)
    if has_any(combined, ["product manager", "technical product manager", "associate product manager"]) or has_word(combined, "pm"):
        return True, 850, "Product Manager"

    # ==========================================================================
    # TIER 3: ENGINEERING MANAGEMENT, ARCHITECTS & SENIOR TECH
    # ==========================================================================
    # 3A. Engineering Directors & VPs (Score: 790 - 730)
    if has_any(combined, ["vp of engineering", "vp, engineering", "vp engineering", "head of engineering", "director of engineering", "director, engineering"]):
        return True, 780, "Engineering Director / VP"

    # 3B. Engineering Managers (Score: 720 - 660)
    if has_any(combined, ["senior engineering manager", "engineering manager", "software engineering manager", "dev manager", "development manager", "engineering lead", "tech lead manager"]) or has_word(combined, "em"):
        return True, 720, "Engineering Manager"

    # 3C. Architects & Staff/Principal Engineers (Score: 650 - 600)
    if has_any(combined, ["chief architect", "principal architect", "software architect", "solutions architect", "enterprise architect", "architect", "distinguished engineer", "fellow", "staff engineer", "staff software engineer", "principal engineer", "principal software engineer"]):
        return True, 650, "Architect / Staff Engineer"

    # 3D. Senior Software Engineers (Score: 590 - 500)
    if has_any(combined, ["senior software engineer", "sr. software engineer", "senior developer", "sr. developer", "senior engineer", "sr engineer", "lead developer", "lead engineer"]):
        return True, 580, "Senior Engineer"

    # 3E. Software Engineers (Score: 490 - 400)
    if has_any(combined, ["software engineer", "developer", "backend engineer", "frontend engineer", "full stack"]):
        return True, 450, "Software Engineer"

    # Tier 4: Other verified company employees
    return True, 200, "Employee"


async def parse_cards_on_page(cdp: ResilientCDPClient) -> List[Dict[str, str]]:
    """Extracts candidate profile card data from the current LinkedIn search page."""
    js = """
    (() => {
        const results = [];
        const seen = new Set();
        const anchors = Array.from(document.querySelectorAll("a[href*='/in/']"));
        for (const a of anchors) {
            const rawHref = a.href.split('?')[0];
            if (!rawHref.includes('/in/') || rawHref.endsWith('/in/') || rawHref.includes('unavailable')) continue;
            
            const container = a.closest('li') || a.parentElement;
            const text = container ? container.innerText.trim() : a.innerText.trim();
            if (text.includes('\\n') && !seen.has(rawHref)) {
                seen.add(rawHref);
                const lines = text.split('\\n').map(l => l.trim()).filter(Boolean);
                let name = lines[0] ? lines[0].replace(/\\s*•\\s*.*$/, '').trim() : '';
                let headline = lines[1] || '';
                let location = lines[2] || '';
                if (headline.includes('1st') || headline.includes('2nd') || headline.includes('3rd')) {
                    headline = lines[2] || '';
                    location = lines[3] || '';
                }
                results.push({
                    url: rawHref,
                    name: name,
                    headline: headline,
                    location: location,
                    full: text
                });
            }
        }
        return results;
    })()
    """
    return await cdp.eval(js) or []


async def scan_all_employees_to_cache(cdp: ResilientCDPClient, company_name: str) -> List[Dict[str, Any]]:
    """
    Scans all employees for the given company across comprehensive queries and pages.
    Dumps raw results into /tmp/, sorts them smartly, and atomically stores into ~/.linkedscript/.
    """
    slug = get_company_slug(company_name)
    raw_tmp_path = f"/tmp/{slug}_employees_raw.json"
    sorted_tmp_path = f"/tmp/{slug}_employees_sorted.txt"
    final_cache_path = get_cache_filepath(company_name)

    log(f"\n=======================================================")
    log(f"Stage 2: FULL SCAN of Employees at [{company_name}]")
    log(f"Paging through all categories until exhausted...")
    log(f"Temporary workspace: {raw_tmp_path}")
    log(f"Final persistent destination: {final_cache_path}")
    log(f"=======================================================\n")

    queries = [
        # Tier 1: Recruiters & HR (Highest Priority)
        ("Tier 1: Recruiters", f'{company_name} recruiter'),
        ("Tier 1: Talent Acquisition", f'{company_name} "talent acquisition"'),
        ("Tier 1: Technical Recruiters", f'{company_name} "technical recruiter"'),
        ("Tier 1: Head of Talent", f'{company_name} "head of talent"'),
        ("Tier 1: Sourcers & People Ops", f'{company_name} "talent sourcer" OR "people partner"'),
        
        # Tier 2: Product & Executives
        ("Tier 2: Product Managers", f'{company_name} "product manager"'),
        ("Tier 2: Product Directors", f'{company_name} "director of product"'),
        ("Tier 2: Executives", f'{company_name} CEO OR CTO OR founder'),

        # Tier 3: Engineering Leadership & Senior Tech
        ("Tier 3: Engineering Managers", f'{company_name} "engineering manager"'),
        ("Tier 3: Engineering Directors", f'{company_name} "director of engineering"'),
        ("Tier 3: Architects", f'{company_name} architect'),
        ("Tier 3: Senior Developers", f'{company_name} "senior software engineer"'),
        
        # Tier 4: General Employees (Catch-all)
        ("Tier 4: General Employees", f'{company_name}')
    ]

    all_scanned_map = {}
    total_new_found = 0

    for cat_label, q in queries:
        log(f"[*] Scanning Category: [{BOLD}{cat_label}{RESET}] Query: {q}")
        consecutive_empty_pages = 0

        # Scan continuously through available pages (up to 20 pages per query)
        for page in range(1, 21):
            enc_q = urllib.parse.quote(q)
            search_url = f"https://www.linkedin.com/search/results/people/?keywords={enc_q}&origin=GLOBAL_SEARCH_HEADER"
            if page > 1:
                search_url += f"&page={page}"

            await cdp.navigate(search_url)

            # Smooth scrolling to ensure lazy-loaded cards render
            for _ in range(3):
                await cdp.eval("window.scrollBy(0, 650);")
                await asyncio.sleep(0.3)

            # Check for no results
            body_text = (await cdp.eval("document.body ? document.body.innerText : ''") or "").lower()
            if "no results found" in body_text or "try removing filters" in body_text:
                log(f"    Page {page}: No further results for query.")
                break

            cards = await parse_cards_on_page(cdp)
            new_on_page = 0

            for card in cards:
                u = card["url"].rstrip("/").split("?")[0]
                if u in all_scanned_map:
                    continue

                is_valid, score, tier_name = calculate_smart_score(
                    card.get("name", ""),
                    card.get("headline", ""),
                    card.get("full", ""),
                    company_name
                )

                if not is_valid or score <= 0:
                    continue

                card["url"] = u
                card["target_company"] = company_name
                card["score"] = score
                card["tier"] = tier_name
                card["status"] = "PENDING"

                all_scanned_map[u] = card
                new_on_page += 1
                total_new_found += 1

            log(f"    Page {page}: +{new_on_page} new profiles (Total pool: {len(all_scanned_map)})")

            # Check if this category has run out of new profiles
            if new_on_page == 0:
                consecutive_empty_pages += 1
                if consecutive_empty_pages >= 2:
                    log(f"    [>] End of category results reached.")
                    break
            else:
                consecutive_empty_pages = 0

            # Periodic raw flush to /tmp/
            if len(all_scanned_map) % 25 == 0 or page == 1:
                try:
                    with open(raw_tmp_path, "w") as f:
                        json.dump(list(all_scanned_map.values()), f)
                except Exception:
                    pass

            await asyncio.sleep(1.2)

    # Convert to list and perform smart hierarchical sort
    candidate_list = list(all_scanned_map.values())
    candidate_list.sort(key=lambda x: x["score"], reverse=True)

    # Save sorted results to /tmp/ first
    save_employees_to_txt(sorted_tmp_path, candidate_list)

    # Atomically copy to persistent ~/.linkedscript/<company>_employees.txt
    shutil.copyfile(sorted_tmp_path, final_cache_path)

    log(f"\n{BOLD}{GREEN}======================================================{RESET}")
    log(f"{BOLD}{GREEN}  ✓ FULL SCAN & RANKING COMPLETE!                     {RESET}")
    log(f"{BOLD}{GREEN}  Total unique employees scanned: {len(candidate_list)}               {RESET}")
    log(f"{BOLD}{GREEN}  Cached file saved: {final_cache_path} {RESET}")
    log(f"{BOLD}{GREEN}======================================================{RESET}\n")

    log("Top 15 candidates ranked in the cache file:")
    for i, c in enumerate(candidate_list[:15], 1):
        log(f"  {i}. [{c['tier']} | Score {c['score']}] {c['name']} — {c['headline'][:65]}")

    return candidate_list


# ==============================================================================
# SECTION 3: DOUBLE-VERIFIED CONNECTOR (Status updated in ~/.linkedscript/)
# ==============================================================================

async def verify_in_sent_list(cdp: ResilientCDPClient, name: str) -> Tuple[bool, str]:
    log(f"[*] Navigating to Sent Invitations to verify delivery for {name}...")
    await cdp.navigate("https://www.linkedin.com/mynetwork/invitation-manager/sent/")
    await asyncio.sleep(3.5)

    sent_text = await cdp.eval("""
    (() => {
        const main = document.querySelector('main') || document.body;
        return main ? main.innerText : '';
    })()
    """) or ""

    name_clean = name.split()[0].lower() if name.split() else name.lower()
    last_name = name.split()[-1].lower() if len(name.split()) > 1 else ""

    found = (name_clean in sent_text.lower()) or (last_name and last_name in sent_text.lower())
    snippet = sent_text.replace('\n', ' ')[:220]
    return found, snippet


async def send_invite_to_candidate(cdp: ResilientCDPClient, candidate: Dict[str, Any]) -> str:
    url = candidate["url"]
    name = candidate.get("name", "Unknown")
    company = candidate.get("target_company", "")

    clean_url = url.rstrip("/").split("?")[0]
    vanity = clean_url.split("/in/")[-1]
    invite_url = f"https://www.linkedin.com/preload/custom-invite/?vanityName={vanity}"

    log(f"Visiting invite URL: {BOLD}{name}{RESET} ({company}) -> {invite_url}")
    await cdp.navigate(invite_url)
    await asyncio.sleep(3.0)

    page_text = (await cdp.eval("document.body.innerText") or "").lower()

    if "weekly invitation limit" in page_text or "reached the weekly limit" in page_text:
        log(f"{RED}[!] ALERT: LinkedIn Weekly Invitation Limit reached! Halting immediately.{RESET}")
        return "weekly_limit"

    # Privacy check (email required)
    has_email_prompt = await cdp.eval("""
    (() => {
        const body = document.body ? document.body.innerText.toLowerCase() : '';
        const emailInput = document.querySelector('input[type="email"], input#email, input[name="email"]');
        return !!emailInput || body.includes('please enter their email') || body.includes('verify this member knows you') || body.includes('enter an email');
    })()
    """)
    if has_email_prompt:
        log(f"[*] {YELLOW}SKIPPED:{RESET} {name} requires entering an email address.")
        await cdp.eval("""
        (() => {
            const closeBtn = document.querySelector('button[aria-label="Dismiss"], button[aria-label="Close"], .artdeco-modal__dismiss');
            if (closeBtn) closeBtn.click();
        })()
        """)
        return "requires_email"

    if "already connected" in page_text or "invitation sent" in page_text or "pending" in page_text:
        log(f"[*] Already connected or pending invite for {name}. Skipping.")
        return "already_connected"

    click_res = await cdp.eval("""
    (() => {
        const btns = Array.from(document.querySelectorAll('button, a'));
        const sendNoNote = btns.find(b => {
            const t = b.innerText ? b.innerText.trim().toLowerCase() : '';
            return t === 'send without a note' || t === 'send now';
        });

        if (sendNoNote) {
            sendNoNote.click();
            return 'clicked_send_without_note';
        }

        const send = btns.find(b => b.innerText && b.innerText.trim() === 'Send');
        if (send) {
            send.click();
            return 'clicked_send';
        }

        return 'not_found';
    })()
    """)

    if click_res == "not_found":
        log(f"[*] Direct modal not found; checking profile page fallback for {name}...")
        await cdp.navigate(clean_url)
        await asyncio.sleep(3.0)

        # Check if already 1st degree contact on profile
        is_already_contact = await cdp.eval("""
        (() => {
            const body = document.body ? document.body.innerText.toLowerCase() : '';
            if (body.includes('1st degree connection') || body.includes('remove connection')) return true;
            
            const btns = Array.from(document.querySelectorAll('button'));
            const hasConnect = btns.some(b => b.innerText && b.innerText.trim().toLowerCase() === 'connect');
            const hasMessage = btns.some(b => b.innerText && b.innerText.trim().toLowerCase() === 'message');
            return hasMessage && !hasConnect;
        })()
        """)
        if is_already_contact:
            log(f"[*] Profile indicates {name} is already in your contacts (1st degree). Skipping.")
            return "already_connected"

        click_res = await cdp.eval("""
        (() => {
            const btns = Array.from(document.querySelectorAll('button'));
            const connectBtn = btns.find(b => b.innerText && b.innerText.trim().toLowerCase() === 'connect');
            if (connectBtn) {
                connectBtn.click();
                return 'clicked_profile_connect';
            }

            const moreBtn = btns.find(b => b.getAttribute('aria-label') && b.getAttribute('aria-label').includes('More actions'));
            if (moreBtn) {
                moreBtn.click();
                return 'opened_more_menu';
            }

            return 'not_found';
        })()
        """)

        if click_res == "opened_more_menu":
            await asyncio.sleep(1.0)
            click_res = await cdp.eval("""
            (() => {
                const items = Array.from(document.querySelectorAll('div[role="button"], span, li'));
                const connectItem = items.find(i => i.innerText && i.innerText.trim().toLowerCase() === 'connect');
                if (connectItem) {
                    connectItem.click();
                    return 'clicked_profile_connect';
                }
                return 'not_found_in_more';
            })()
            """)

        if click_res == "clicked_profile_connect":
            await asyncio.sleep(1.5)

            # Check if email is required on modal
            profile_email_prompt = await cdp.eval("""
            (() => {
                const body = document.body ? document.body.innerText.toLowerCase() : '';
                const emailInput = document.querySelector('input[type="email"], input#email, input[name="email"]');
                return !!emailInput || body.includes('please enter their email') || body.includes('verify this member knows you') || body.includes('enter an email');
            })()
            """)
            if profile_email_prompt:
                log(f"[*] {YELLOW}SKIPPED:{RESET} {name}'s connect modal requires an email address.")
                await cdp.eval("""
                (() => {
                    const closeBtn = document.querySelector('button[aria-label="Dismiss"], button[aria-label="Close"], .artdeco-modal__dismiss');
                    if (closeBtn) closeBtn.click();
                })()
                """)
                return "requires_email"

            await cdp.eval("""
            (() => {
                const btns = Array.from(document.querySelectorAll('button'));
                const sendNoNote = btns.find(b => {
                    const t = b.innerText ? b.innerText.trim().toLowerCase() : '';
                    return t === 'send without a note' || t === 'send now' || t === 'send';
                });
                if (sendNoNote) sendNoNote.click();
            })()
            """)

    if click_res in ["not_found", "not_found_in_more"]:
        log(f"[-] {RED}ERROR:{RESET} Could not find Connect or Send button for {name}. Aborting.")
        return "failed"

    await asyncio.sleep(2.5)

    is_verified, snippet = await verify_in_sent_list(cdp, name)
    if is_verified:
        log(f"[+] {GREEN}DOUBLE-VERIFIED:{RESET} {name} confirmed in LinkedIn Sent Invitations list!")
        return "connected"
    else:
        log(f"[-] {RED}VERIFICATION FAILED:{RESET} {name} was not detected in Sent Invitations.")
        log(f"    Sent Dashboard preview: {snippet}")
        return "verification_failed"


async def connect_top_candidates_from_cache(cdp: ResilientCDPClient, company_name: str, count: int):
    """
    Reads ~/.linkedscript/<company>_employees.txt and sends invites to top PENDING candidates.
    Updates the 4th column in the txt file live: CONNECTED, ALREADY_CONTACT, SKIPPED_EMAIL.
    """
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)

    if not candidates:
        log(f"{RED}[ERROR] No candidates found in cache file: {cache_path}{RESET}")
        sys.exit(1)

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

        u = c["url"].rstrip("/").split("?")[0]
        name = c.get("name", "Unknown")
        status = c.get("status", "PENDING").upper()

        # Skip non-pending
        if status in ["CONNECTED", "ALREADY_CONTACT"]:
            log(f"[*] Skipping {name}: status is '{status}' in cache. (Progress: {sent_count}/{count})")
            continue
        if status == "SKIPPED_EMAIL":
            log(f"[*] Skipping {name}: marked 'SKIPPED_EMAIL' in cache. (Progress: {sent_count}/{count})")
            continue

        # Check search badge for 1st degree
        headline_meta = c.get("headline", "").lower()
        if "• 1st" in headline_meta or "1st degree" in headline_meta:
            log(f"[*] Skipping {name}: 1st-degree connection already in your contacts. (Progress: {sent_count}/{count})")
            update_candidate_status_in_cache(company_name, u, "ALREADY_CONTACT")
            continue

        log(f"\n-------------------------------------------------------")
        log(f"Candidate #{candidate_idx} (Target {sent_count + 1}/{count}): {BOLD}{name}{RESET} @ {company_name}")
        log(f"Headline: {c.get('headline', '')[:70]}")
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
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Connection invite for {name} could not be verified in Sent Invitations.")
            log(f"Aborting connection sequence as requested by safety safeguard.")
            sys.exit(1)

        if result in ["failed", "exception"]:
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Could not initiate connection to {name}. Aborting.")
            sys.exit(1)

        if result == "requires_email":
            log(f"[*] {name} requires private email. Marking 'SKIPPED_EMAIL' in cache without advancing counter (Progress: {sent_count}/{count}).")
            update_candidate_status_in_cache(company_name, u, "SKIPPED_EMAIL")
            await asyncio.sleep(2.0)
            continue

        if result == "already_connected":
            log(f"[*] {name} is already in contacts. Marking 'ALREADY_CONTACT' in cache without advancing counter (Progress: {sent_count}/{count}).")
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

def parse_args():
    company = None
    count = 10
    force_rescan = False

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
        print("  python3 run.py <company_name> <number_of_connections> [--rescan]")
        print("  python3 run.py --company <company_name> --count <number_of_connections>")
        print(f"\n{BOLD}Examples:{RESET}")
        print('  python3 run.py "Shopify" 5')
        print('  python3 run.py "Mozilla" 10 --rescan\n')
        sys.exit(1)

    return company, count, force_rescan


async def main_unified():
    company_name, connection_count, force_rescan = parse_args()
    cache_path = get_cache_filepath(company_name)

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
            log(f"    (To force a new full scan, pass the --rescan flag: python3 run.py '{company_name}' {connection_count} --rescan)\n")
        else:
            if force_rescan and has_cache:
                log(f"[*] Flag --rescan provided. Re-scanning all employees for {company_name}...")
            else:
                log(f"[*] No existing cache found for {company_name}. Starting FULL company scan...")

            # Full scan: dumps to /tmp/ first, sorts, then stores into ~/.linkedscript/
            await scan_all_employees_to_cache(cdp, company_name)

        # Step 3: Double-Verified Auto-Connector (reads & updates ~/.linkedscript/)
        await connect_top_candidates_from_cache(cdp, company_name, connection_count)

    finally:
        await cdp.close()


def main():
    asyncio.run(main_unified())


if __name__ == "__main__":
    main()
