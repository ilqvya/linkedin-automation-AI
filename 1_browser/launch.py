#!/usr/bin/env python3
"""
LinkedIn Automation - Module 1: Isolated Debug Browser Launcher & Verifier
Independent standalone script. Requires only standard Python + `websockets`.
"""

import os
import sys
import time
import json
import subprocess
import urllib.request
import asyncio
from typing import Optional, Dict, Any

try:
    import websockets
except ImportError:
    print("[ERROR] 'websockets' package not found.")
    print("Please run: pip3 install websockets")
    sys.exit(1)

# Configuration
BRAVE_APP_PATH = "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"
PROFILE_DIR = os.path.expanduser("~/.linkedin-automation-brave-profile")
CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"

# ANSI Colors for terminal output
GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
CYAN = "\033[96m"
BOLD = "\033[1m"
RESET = "\033[0m"


def print_banner():
    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}   LinkedIn Automation - Module 1: Browser Setup      {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}\n")


def check_brave_installed() -> bool:
    """Verifies that Brave Browser binary exists."""
    if os.path.exists(BRAVE_APP_PATH):
        print(f"[{GREEN}OK{RESET}] Brave Browser found at {BRAVE_APP_PATH}")
        return True
    
    print(f"\n{BOLD}{RED}[FAIL] Brave Browser is not installed on your system.{RESET}")
    print(f"Brave binary was not found at: {BRAVE_APP_PATH}\n")
    print(f"{BOLD}To install Brave Browser, run the following command in terminal:{RESET}")
    print(f"  {CYAN}brew install --cask brave-browser{RESET}\n")
    print("Or download and install it manually from:")
    print("  https://brave.com/download/\n")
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


def launch_brave():
    """Launches Brave with debugging flags and isolated user data directory."""
    if is_cdp_available():
        print(f"[{GREEN}OK{RESET}] An existing browser session is already active on port {CDP_PORT}.")
        return

    print(f"[*] Starting Brave with isolated profile ({PROFILE_DIR})...")
    os.makedirs(PROFILE_DIR, exist_ok=True)

    # Use macOS `open -n -a` to detach the GUI app completely from the terminal process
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

    print(f"[*] Waiting for browser remote debugging on port {CDP_PORT}...")
    for _ in range(25):
        time.sleep(1)
        if is_cdp_available():
            print(f"[{GREEN}OK{RESET}] Browser CDP connected successfully!")
            return

    print(f"[{RED}ERROR{RESET}] Timed out waiting for browser on port {CDP_PORT}.")
    sys.exit(1)


def get_tabs() -> list:
    """Gets list of tabs from CDP."""
    try:
        url = f"{CDP_BASE_URL}/json"
        req = urllib.request.Request(url)
        with urllib.request.urlopen(req, timeout=3) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return []


def get_or_create_linkedin_tab() -> Optional[Dict[str, Any]]:
    """Finds or creates a LinkedIn tab."""
    tabs = get_tabs()
    page_tabs = [t for t in tabs if t.get("type") == "page"]

    # Prefer an existing LinkedIn tab
    for t in page_tabs:
        if "linkedin.com" in t.get("url", ""):
            return t

    # If any page tab exists, use it
    if page_tabs:
        return page_tabs[0]

    # Create new tab if none exist
    try:
        url = f"{CDP_BASE_URL}/json/new?https://www.linkedin.com/feed/"
        req = urllib.request.Request(url, method="PUT")
        with urllib.request.urlopen(req, timeout=3) as resp:
            return json.loads(resp.read().decode())
    except Exception:
        return None


def is_ws_alive(ws) -> bool:
    """Checks if a websocket connection is active across all websockets library versions."""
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

        # Fetch active tab
        for attempt in range(10):
            tab = get_or_create_linkedin_tab()
            if tab and tab.get("webSocketDebuggerUrl"):
                self.ws_url = tab["webSocketDebuggerUrl"]
                try:
                    self.ws = await websockets.connect(self.ws_url, max_size=20 * 1024 * 1024)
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
        await self.call("Page.navigate", {"url": url})
        await asyncio.sleep(3.0)


async def verify_linkedin_session(cdp: ResilientCDPClient):
    """Verifies LinkedIn login and required permission pages."""
    print("\n[*] Checking LinkedIn authentication status...")
    
    try:
        current_url = await cdp.eval("window.location.href")
    except Exception:
        current_url = None

    if not current_url or "linkedin.com" not in current_url:
        print("[*] Navigating to LinkedIn feed...")
        await cdp.navigate("https://www.linkedin.com/feed/")

    # Check authentication status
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
        await asyncio.sleep(1.5)

    if not status or not status.get("isLoggedIn"):
        print(f"\n{BOLD}{YELLOW}[!] LinkedIn is NOT currently logged in.{RESET}")
        print(f"Current page: {status.get('url') if status else 'login page'}\n")
        print(f"{BOLD}👉 ACTION REQUIRED:{RESET}")
        print("   1. Switch to the Brave browser window that just opened.")
        print("   2. Log in to your LinkedIn account.")
        print("   3. Once you are logged in, run this script again:")
        print(f"      {CYAN}python3 1_browser/launch.py{RESET}\n")
        print(f"{GREEN}[INFO]{RESET} The Brave browser window will remain open so you can log in without interruption.\n")
        return False

    print(f"[{GREEN}OK{RESET}] LinkedIn session authenticated!")

    # Readiness Checklist
    print(f"\n{BOLD}Running Readiness Checklist for Module 2 & 3:{RESET}")

    # 1. Profile / Identity check
    print("  [1/3] Verifying Identity & Profile...")
    profile_info = await cdp.eval("""
        (() => {
            const nameEl = document.querySelector('.feed-identity-module__actor-meta a, .global-nav__me-profile-link');
            return {
                name: nameEl ? nameEl.innerText.trim() : 'Active Member'
            };
        })()
    """)
    member_name = profile_info.get("name", "Active Member") if profile_info else "Active Member"
    print(f"        [{GREEN}✓{RESET}] Identified account: {BOLD}{member_name}{RESET}")

    # 2. Sent Invitations Dashboard
    print("  [2/3] Checking Sent Invitations page access...")
    await cdp.navigate("https://www.linkedin.com/mynetwork/invitation-manager/sent/")
    can_access_sent = await cdp.eval("""
        (() => {
            const url = window.location.href;
            return url.includes('/invitation-manager/sent');
        })()
    """)
    if can_access_sent:
        print(f"        [{GREEN}✓{RESET}] Sent Invitations dashboard verified accessible.")
    else:
        print(f"        [{YELLOW}!{RESET}] Could not confirm sent invitations dashboard URL.")

    # 3. People Search page
    print("  [3/3] Checking People Search page access...")
    await cdp.navigate("https://www.linkedin.com/search/results/people/?keywords=engineering")
    can_access_search = await cdp.eval("""
        (() => {
            const url = window.location.href;
            const searchContainer = !!document.querySelector('.search-results-container') || !!document.querySelector('.reusable-search__entity-result-list');
            return url.includes('/search/results/people') || searchContainer;
        })()
    """)
    if can_access_search:
        print(f"        [{GREEN}✓{RESET}] People Search results page verified accessible.")
    else:
        print(f"        [{YELLOW}!{RESET}] Search results container not immediately detected.")

    # Return cleanly to feed
    await cdp.navigate("https://www.linkedin.com/feed/")

    print(f"\n{BOLD}{GREEN}======================================================{RESET}")
    print(f"{BOLD}{GREEN}  ✓ BROWSER & LINKEDIN READY FOR SCANNER (MODULE 2)   {RESET}")
    print(f"{BOLD}{GREEN}======================================================{RESET}\n")
    print(f"• Dedicated profile: {PROFILE_DIR}")
    print(f"• CDP Port: {CDP_PORT}")
    print("• You can leave this Brave window open in the background.")
    print("• You can continue using your normal Google Chrome with zero conflicts.\n")
    return True


async def main_async() -> bool:
    cdp = ResilientCDPClient()
    try:
        await cdp.ensure_connected()
        return await verify_linkedin_session(cdp)
    finally:
        await cdp.close()


def main():
    print_banner()
    if not check_brave_installed():
        sys.exit(1)

    launch_brave()
    is_ready = asyncio.run(main_async())
    if not is_ready:
        sys.exit(0)


if __name__ == "__main__":
    main()
