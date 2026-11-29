#!/usr/bin/env python3
"""
LinkedIn Automation AI - Unified All-in-One Engine
Combines:
  1. Isolated Debug Browser (Brave + CDP on Port 9222 + Single Window Safeguard)
  2. Company Employee Scanner & Priority Ranker (Recruiters > PMs/Execs > Devs)
  3. Double-Verified Auto-Connector (1m + 1-2m ms jitter + Sent List Verification)

Usage:
  python3 run.py <company_name> <number_of_connections>
  python3 run.py "Mozilla" 10
  python3 run.py --company "Shopify" --count 25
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

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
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
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(LOG_FILE, "a") as f:
            f.write(formatted + "\n")
    except Exception:
        pass


def load_state() -> Dict[str, Any]:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r") as f:
                return json.load(f)
        except Exception:
            pass
    return {"connected": [], "skipped": [], "last_run": None}


def save_state(state: Dict[str, Any]):
    state["last_run"] = datetime.now().isoformat()
    os.makedirs(DATA_DIR, exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


# ==============================================================================
# SECTION 1: BROWSER & CDP INFRASTRUCTURE (Single Window Safeguards)
# ==============================================================================

def check_brave_installed() -> bool:
    """Verifies that Brave Browser binary exists."""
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
    """Checks if CDP endpoint responds."""
    try:
        url = f"{CDP_BASE_URL}/json/version"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            data = json.loads(resp.read().decode())
            return "webSocketDebuggerUrl" in data or "Browser" in data
    except Exception:
        return False


def get_page_tabs() -> list:
    """Gets only 'page' type targets from CDP."""
    try:
        url = f"{CDP_BASE_URL}/json"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2.5) as resp:
            data = json.loads(resp.read().decode())
            return [t for t in data if t.get("type") == "page"]
    except Exception:
        return []


def kill_existing_brave():
    """Cleanly terminates existing Brave automation browser process to free port/profile."""
    log("[*] Terminating existing Brave processes associated with automation...")
    try:
        out = subprocess.check_output(["lsof", "-t", "-i", f":{CDP_PORT}"], stderr=subprocess.DEVNULL).decode()
        for pid in out.split():
            if pid.strip():
                try:
                    os.kill(int(pid.strip()), 15)  # SIGTERM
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
                        os.kill(int(pid.strip()), 9)  # SIGKILL
                    except Exception:
                        pass
        except Exception:
            pass
        time.sleep(0.8)


def close_tab(tab_id: str) -> bool:
    """Closes a specific tab via CDP endpoint."""
    try:
        url = f"{CDP_BASE_URL}/json/close/{tab_id}"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=2) as resp:
            return True
    except Exception:
        return False


def enforce_single_tab(preferred_url_contains: str = "linkedin.com") -> Optional[Dict[str, Any]]:
    """
    Safeguard: Guarantees strictly ONE window and ONE tab is open.
    Closes all extra tabs. If extra tabs cannot be pruned, restarts Brave.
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
    """Launches Brave with debugging flags and isolated profile, enforcing a 100% clean single-window run."""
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
    """CDP Client that automatically reconnects if tabs redirect or refresh."""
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
    """Verifies that the LinkedIn user is actively logged in."""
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
# SECTION 2: COMPANY EMPLOYEE SCANNER & RANKER
# ==============================================================================

def has_word(text: str, word: str) -> bool:
    """Checks if exact word or phrase exists with word boundaries."""
    return bool(re.search(r'\b' + re.escape(word) + r'\b', text, re.IGNORECASE))


def has_any(text: str, words: List[str]) -> bool:
    for w in words:
        if has_word(text, w):
            return True
    return False


def calculate_candidate_score(name: str, headline: str, full_text: str, target_company: str) -> Tuple[bool, int, str]:
    """
    Ranks candidates strictly by priority:
    1. Recruiters & HR (Score 1000 - 1300)
    2. Executive & Product (Score 800 - 990)
    3. Eng Leadership, Architects, Senior Devs (Score 500 - 790)
    4. Other employees (Score 200)
    """
    combined = f"{name} {headline} {full_text}".lower()
    co_lower = target_company.lower()

    if "openvpn" in combined or "open vpn" in combined:
        return False, 0, "Excluded (OpenVPN)"
    if any(k in combined for k in ["voiceover", "voice talent", "student", "intern", "campus ambassador", "volunteer"]):
        return False, 0, "Excluded (Non-relevant)"
    if any(k in combined for k in [f"ex-{co_lower}", f"former {co_lower}", f"alum: {co_lower}", f"alumni: {co_lower}"]):
        return False, 0, "Excluded (Alumni/Former)"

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

    # Tier 1: Recruiters & HR (Top Priority)
    if has_any(combined, ["chief people", "cpo", "vp people", "vp, people", "vp talent", "head of talent", "head of recruiting", "director of talent", "director of recruiting"]):
        return True, 1300, "HR/Recruiting Executive"
    if has_any(combined, ["lead recruiter", "principal recruiter", "lead talent", "principal talent"]):
        return True, 1200, "Lead Recruiter"
    if has_any(combined, ["senior technical recruiter", "sr. technical recruiter", "sr technical recruiter", "senior recruiter", "sr. recruiter", "sr recruiter", "senior talent"]):
        return True, 1100, "Senior Recruiter"
    if has_any(combined, ["technical recruiter", "recruiter", "talent acquisition", "talent partner", "talent specialist"]):
        return True, 1050, "Technical Recruiter"
    if has_any(combined, ["talent sourcer", "sourcer", "people operations", "people partner", "hr business partner", "hrbp", "human resources"]) or has_word(combined, "hr"):
        return True, 1000, "Sourcer / HR"

    # Tier 2: Executive & Product (Second Priority)
    if has_any(combined, ["chief executive", "ceo", "chief technology", "cto", "co-founder", "founder"]):
        return True, 990, "CEO / CTO / Founder"
    if has_any(combined, ["vp of product", "vp product", "head of product", "director of product", "director, product"]):
        return True, 920, "Product Executive"
    if has_any(combined, ["principal product manager", "lead product manager", "group product manager"]):
        return True, 870, "Lead / Principal PM"
    if has_any(combined, ["senior product manager", "sr. product manager", "sr product manager", "product manager", "technical product manager"]) or has_word(combined, "pm"):
        return True, 820, "Product Manager"

    # Tier 3: Engineering Management & Senior ICs (Third Priority)
    if has_any(combined, ["vp of engineering", "vp, engineering", "vp engineering", "head of engineering", "director of engineering", "director, engineering"]):
        return True, 780, "Engineering Director / VP"
    if has_any(combined, ["engineering manager", "software engineering manager", "dev manager", "development manager", "engineering lead"]) or has_word(combined, "em"):
        return True, 740, "Engineering Manager"
    if has_any(combined, ["chief architect", "principal architect", "software architect", "solutions architect", "enterprise architect", "architect"]):
        return True, 700, "Architect"
    if has_any(combined, ["distinguished engineer", "fellow", "staff engineer", "staff software engineer", "principal engineer", "principal software engineer"]):
        return True, 660, "Staff / Principal Engineer"
    if has_any(combined, ["senior software engineer", "sr. software engineer", "senior developer", "sr. developer", "senior engineer", "sr engineer", "lead developer", "lead engineer"]):
        return True, 610, "Senior Engineer"
    if has_any(combined, ["software engineer", "developer", "backend engineer", "frontend engineer", "full stack"]):
        return True, 520, "Software Engineer"

    # Tier 4: Other verified employees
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


async def scan_and_rank_company(cdp: ResilientCDPClient, company_name: str, min_needed: int) -> List[Dict[str, Any]]:
    """Scans and ranks employees for a given company."""
    log(f"\n=======================================================")
    log(f"Stage 2: Scanning & Ranking Employees at [{company_name}]")
    log(f"=======================================================")

    # Discrete high-yield search queries supported by LinkedIn search parser
    queries = [
        # Tier 1: Recruiters & HR (Top Priority)
        ("Tier 1: Recruiters", f'{company_name} recruiter'),
        ("Tier 1: Talent Acquisition", f'{company_name} "talent acquisition"'),
        ("Tier 1: Technical Recruiters", f'{company_name} "technical recruiter"'),
        ("Tier 1: Talent Leaders", f'{company_name} "head of talent"'),
        
        # Tier 2: Product & Executives
        ("Tier 2: Product Managers", f'{company_name} "product manager"'),
        ("Tier 2: Product Directors", f'{company_name} "director of product"'),
        ("Tier 2: Executives", f'{company_name} CEO OR CTO OR founder'),

        # Tier 3: Engineering Leadership & Senior Tech
        ("Tier 3: Engineering Managers", f'{company_name} "engineering manager"'),
        ("Tier 3: Engineering Directors", f'{company_name} "director of engineering"'),
        ("Tier 3: Architects", f'{company_name} architect'),
        ("Tier 3: Senior Devs", f'{company_name} "senior software engineer"'),
        
        # Tier 4: General Employees
        ("Tier 4: General Employees", f'{company_name}')
    ]

    candidates_pool = []
    seen_urls = set()

    for cat_name, q in queries:
        if len(candidates_pool) >= min_needed * 2:
            break

        log(f"[*] Sourcing: [{BOLD}{cat_name}{RESET}] Query: {q}")
        for page in range(1, 4):
            enc_q = urllib.parse.quote(q)
            search_url = f"https://www.linkedin.com/search/results/people/?keywords={enc_q}&origin=GLOBAL_SEARCH_HEADER"
            if page > 1:
                search_url += f"&page={page}"

            await cdp.navigate(search_url)

            for _ in range(3):
                await cdp.eval("window.scrollBy(0, 650);")
                await asyncio.sleep(0.4)

            cards = await parse_cards_on_page(cdp)
            added_this_page = 0

            for card in cards:
                u = card["url"].rstrip("/").split("?")[0]
                if u in seen_urls:
                    continue

                is_valid, score, tier_label = calculate_candidate_score(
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
                card["tier"] = tier_label
                candidates_pool.append(card)
                seen_urls.add(u)
                added_this_page += 1

            log(f"    Page {page}: +{added_this_page} profiles (Pool total: {len(candidates_pool)})")
            if len(candidates_pool) >= min_needed * 2 or added_this_page == 0:
                break
            await asyncio.sleep(1.2)

    # Sort strictly descending by Score (Recruiters > PMs/Execs > Devs)
    candidates_pool.sort(key=lambda x: x["score"], reverse=True)

    slug = re.sub(r'[^a-zA-Z0-9_-]', '_', company_name.lower())
    out_file = os.path.join(DATA_DIR, f"candidates_{slug}.json")
    with open(out_file, "w") as f:
        json.dump(candidates_pool, f, indent=2)

    log(f"[{GREEN}OK{RESET}] Scanned {len(candidates_pool)} verified employees. Saved to {out_file}")
    return candidates_pool


# ==============================================================================
# SECTION 3: DOUBLE-VERIFIED CONNECTOR (1m + 1-2m ms Jitter)
# ==============================================================================

async def verify_in_sent_list(cdp: ResilientCDPClient, name: str) -> Tuple[bool, str]:
    """Navigates to Sent Invitations and double-verifies candidate delivery."""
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
    """Sends invitation, clicks send without note, handles email requirement, and double-verifies."""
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

        # Already connected check on profile
        is_already_contact = await cdp.eval("""
        (() => {
            const body = document.body ? document.body.innerText.toLowerCase() : '';
            if (body.includes('1st degree connection') || body.includes('remove connection')) return true;
            
            const btns = Array.from(document.querySelectorAll('button'));
            const hasConnect = btns.some(b => b.innerText && b.innerText.trim().toLowerCase() === 'connect');
            const hasMessage = btns.some(b => b.innerText && b.innerText.trim().toLowerCase() === 'message');
            
            // If primary action is Message and there is no Connect button even in profile actions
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
            # Check if modal asks for email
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

    # Double Verification
    is_verified, snippet = await verify_in_sent_list(cdp, name)
    if is_verified:
        log(f"[+] {GREEN}DOUBLE-VERIFIED:{RESET} {name} confirmed in LinkedIn Sent Invitations list!")
        return "connected"
    else:
        log(f"[-] {RED}VERIFICATION FAILED:{RESET} {name} was not detected in Sent Invitations.")
        log(f"    Sent Dashboard preview: {snippet}")
        return "verification_failed"


async def connect_top_candidates(cdp: ResilientCDPClient, candidates: List[Dict[str, Any]], count: int):
    """Processes candidates until exactly count new invitations are sent, skipping existing contacts."""
    log(f"\n=======================================================")
    log(f"Stage 3: Connecting to Top {count} Candidates")
    log(f"Rules: No Notes | Double-Verification | 1m + 1-2m ms Jitter")
    log(f"Goal: Send exactly {count} NEW invitations (existing contacts skipped without advancing count)")
    log(f"=======================================================")

    state = load_state()
    log(f"Target count: {count} | Active in state: {len(state['connected'])} connected, {len(state['skipped'])} skipped.")

    sent_count = 0
    candidate_idx = 0

    while sent_count < count and candidate_idx < len(candidates):
        c = candidates[candidate_idx]
        candidate_idx += 1

        u = c["url"].rstrip("/").split("?")[0]
        name = c.get("name", "Unknown")
        company = c.get("target_company", "")

        # 1. Skip if already in connected state
        if any(u in x for x in state["connected"]):
            log(f"[*] Skipping {name}: already in contacts / connected list. (Progress: {sent_count}/{count})")
            continue

        # 2. Skip if previously skipped
        if any(u in x for x in state["skipped"]):
            log(f"[*] Skipping {name}: previously marked skipped. (Progress: {sent_count}/{count})")
            continue

        # 3. Skip if search snippet already showed 1st-degree connection
        full_meta = (c.get("full", "") + " " + c.get("headline", "")).lower()
        if "• 1st" in full_meta or "1st degree" in full_meta:
            log(f"[*] Skipping {name}: 1st-degree connection already in your contacts. (Progress: {sent_count}/{count})")
            state["connected"].append(u)
            save_state(state)
            continue

        log(f"\n-------------------------------------------------------")
        log(f"Candidate #{candidate_idx} (Target {sent_count + 1}/{count}): {BOLD}{name}{RESET} [{c.get('tier', 'Unknown')}] @ {company}")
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
            log(f"[*] {name} requires private email. Moving to next candidate without advancing counter (Progress: {sent_count}/{count}).")
            state["skipped"].append(u)
            save_state(state)
            await asyncio.sleep(2.5)
            continue

        if result == "already_connected":
            log(f"[*] {name} is already in contacts. Moving to next candidate without advancing counter (Progress: {sent_count}/{count}).")
            state["connected"].append(u)
            save_state(state)
            await asyncio.sleep(2.0)
            continue

        if result == "connected":
            state["connected"].append(u)
            save_state(state)
            sent_count += 1
            log(f"[+] Total sent in this session: {sent_count}/{count} (Overall database: {len(state['connected'])})")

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
        log(f"\n{YELLOW}[NOTICE]{RESET} Processed all {len(candidates)} available candidates. Total sent: {sent_count}/{count}.")

    log(f"\n{BOLD}{GREEN}======================================================{RESET}")
    log(f"{BOLD}{GREEN}  ✓ BATCH COMPLETE: {sent_count} invites sent & double-verified! {RESET}")
    log(f"{BOLD}{GREEN}======================================================{RESET}\n")


# ==============================================================================
# SECTION 4: UNIFIED ORCHESTRATOR
# ==============================================================================

def parse_args():
    company = None
    count = 10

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
        print("  python3 run.py <company_name> <number_of_connections>")
        print("  python3 run.py --company <company_name> --count <number_of_connections>")
        print(f"\n{BOLD}Examples:{RESET}")
        print('  python3 run.py "Mozilla" 10')
        print('  python3 run.py "Shopify" 25')
        print('  python3 run.py --company "Stripe" --count 15\n')
        sys.exit(1)

    return company, count


async def main_unified():
    company_name, connection_count = parse_args()

    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}       LinkedIn Automation AI - Unified Engine         {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}")
    print(f"• Target Company: {BOLD}{company_name}{RESET}")
    print(f"• Connections to send: {BOLD}{connection_count}{RESET}")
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

        # Step 2: Employee Scanner & Priority Ranker (scan enough to fulfill target after skips)
        scan_target = max(connection_count * 3, 25)
        candidates = await scan_and_rank_company(cdp, company_name, min_needed=scan_target)
        if not candidates:
            log(f"{RED}[!] No valid candidates found for {company_name}. Aborting.{RESET}")
            sys.exit(1)

        # Step 3: Double-Verified Auto-Connector
        await connect_top_candidates(cdp, candidates, connection_count)

    finally:
        await cdp.close()


def main():
    asyncio.run(main_unified())


if __name__ == "__main__":
    main()
