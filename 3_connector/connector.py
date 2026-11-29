#!/usr/bin/env python3
"""
LinkedIn Automation - Module 3: Double-Verified Auto-Connector
Iterates through candidate manifest with strict anti-bot human cadence:
  - 1 minute (60s) + 1 to 2 minutes random timeout with millisecond precision.
  - Hard rule: Never send notes.
  - Skips profiles requiring private email address.
  - Double-verifies invite delivery in Sent Invitations dashboard; aborts if unconfirmed.
  - Halts immediately on LinkedIn weekly invitation limit.
"""

import os
import sys
import time
import random
import json
import urllib.request
import asyncio
from datetime import datetime
from typing import Dict, Any, List, Tuple

# Configuration
CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"
STATE_FILE = os.path.expanduser("~/dev/linkedin-automation-AI/data/connect_state.json")
LOG_FILE = os.path.expanduser("~/dev/linkedin-automation-AI/data/connector.log")

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
BOLD = "\033[1m"
RESET = "\033[0m"


def log(msg: str):
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    formatted = f"[{ts}] {msg}"
    print(formatted)
    sys.stdout.flush()
    try:
        os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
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
    os.makedirs(os.path.dirname(STATE_FILE), exist_ok=True)
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


class CDPClient:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._msg_id = 0

    async def connect(self):
        import websockets
        self.ws = await websockets.connect(self.ws_url, max_size=20 * 1024 * 1024)

    async def close(self):
        if self.ws:
            try:
                await self.ws.close()
            except Exception:
                pass

    async def call(self, method: str, params: dict = None) -> dict:
        self._msg_id += 1
        msg_id = self._msg_id
        payload = {"id": msg_id, "method": method, "params": params or {}}
        await self.ws.send(json.dumps(payload))
        while True:
            resp = json.loads(await self.ws.recv())
            if resp.get("id") == msg_id:
                if "error" in resp:
                    raise RuntimeError(f"CDP error: {resp['error']}")
                return resp.get("result", {})

    async def eval(self, expr: str):
        res = await self.call("Runtime.evaluate", {
            "expression": expr,
            "returnByValue": True,
            "awaitPromise": True
        })
        return res.get("result", {}).get("value")

    async def navigate(self, url: str):
        await self.call("Page.navigate", {"url": url})
        await asyncio.sleep(3.5)


def get_active_linkedin_tab() -> Dict[str, Any]:
    url = f"{CDP_BASE_URL}/json"
    req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=3) as resp:
        tabs = json.loads(resp.read().decode())
    
    page_tabs = [t for t in tabs if t.get("type") == "page"]
    for t in page_tabs:
        if "linkedin.com" in t.get("url", ""):
            return t
    if page_tabs:
        return page_tabs[0]
    raise RuntimeError("No active browser tabs found on port 9222.")


async def verify_in_sent_list(cdp: CDPClient, name: str) -> Tuple[bool, str]:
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


async def send_invite_to_candidate(cdp: CDPClient, candidate: Dict[str, Any]) -> str:
    """Attempts to send a connection request and verify delivery."""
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

    # Limit check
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

    # Already connected / pending
    if "already connected" in page_text or "invitation sent" in page_text or "pending" in page_text:
        log(f"[*] Already connected or pending invite for {name}. Skipping.")
        return "already_connected"

    # Attempt to click send button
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

    # Fallback to profile page connect if custom-invite did not present send button
    if click_res == "not_found":
        log(f"[*] Custom invite modal not found; falling back to profile page for {name}...")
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
            
            return hasMessage && !hasConnect;
        })()
        """)
        if is_already_contact:
            log(f"[*] Profile indicates {name} is already in your contacts (1st degree). Skipping.")
            return "already_connected"

        click_res = await cdp.eval("""
        (() => {
            const btns = Array.from(document.querySelectorAll('button'));
            // Look for primary Connect button
            const connectBtn = btns.find(b => b.innerText && b.innerText.trim().toLowerCase() === 'connect');
            if (connectBtn) {
                connectBtn.click();
                return 'clicked_profile_connect';
            }

            // Look in More / overflow dropdown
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

            # Dismiss note modal by clicking "Send without a note"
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

    # Double verification
    is_verified, snippet = await verify_in_sent_list(cdp, name)
    if is_verified:
        log(f"[+] {GREEN}DOUBLE-VERIFIED:{RESET} {name} confirmed in LinkedIn Sent Invitations list!")
        return "connected"
    else:
        log(f"[-] {RED}VERIFICATION FAILED:{RESET} {name} was not detected in Sent Invitations.")
        log(f"    Sent Dashboard preview: {snippet}")
        return "verification_failed"


async def run_connector(candidates: List[Dict[str, Any]], count: int):
    """Processes candidates until exactly count new invitations are sent, skipping existing contacts."""
    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}   Module 3: Connecting to Top {count} Candidates     {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}\n")

    state = load_state()
    log(f"Target count: {count} | Active in state: {len(state['connected'])} connected, {len(state['skipped'])} skipped.")

    sent_this_session = 0
    candidate_idx = 0

    while sent_this_session < count and candidate_idx < len(candidates):
        c = candidates[candidate_idx]
        candidate_idx += 1

        u = c["url"].rstrip("/").split("?")[0]
        name = c.get("name", "Unknown")
        company = c.get("target_company", "")

        # Skip if already in connected state
        if any(u in x for x in state["connected"]):
            log(f"[*] Skipping {name}: already in contacts / connected list. (Progress: {sent_this_session}/{count})")
            continue
        if any(u in x for x in state["skipped"]):
            log(f"[*] Skipping {name}: previously marked skipped. (Progress: {sent_this_session}/{count})")
            continue

        # Skip if search snippet already showed 1st-degree connection
        full_meta = (c.get("full", "") + " " + c.get("headline", "")).lower()
        if "• 1st" in full_meta or "1st degree" in full_meta:
            log(f"[*] Skipping {name}: 1st-degree connection already in your contacts. (Progress: {sent_this_session}/{count})")
            state["connected"].append(u)
            save_state(state)
            continue

        log(f"\n-------------------------------------------------------")
        log(f"Candidate #{candidate_idx} (Target {sent_this_session + 1}/{count}): {BOLD}{name}{RESET} [{c.get('tier', 'Unknown')}] @ {company}")
        log(f"-------------------------------------------------------")

        # Connect via fresh CDP session per candidate
        tab = get_active_linkedin_tab()
        cdp = CDPClient(tab["webSocketDebuggerUrl"])
        await cdp.connect()

        try:
            result = await send_invite_to_candidate(cdp, c)
        finally:
            await cdp.close()

        if result == "weekly_limit":
            log(f"{RED}[ABORT]{RESET} Halting immediately due to LinkedIn weekly invitation limit.")
            break

        if result == "verification_failed":
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Connection invite for {name} could not be verified in Sent Invitations.")
            log(f"Aborting connection sequence as requested by safety safeguard.")
            sys.exit(1)

        if result == "failed":
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Could not initiate connection to {name}.")
            log(f"Aborting connection sequence.")
            sys.exit(1)

        if result == "requires_email":
            log(f"[*] {name} requires private email. Moving to next candidate without advancing counter (Progress: {sent_this_session}/{count}).")
            state["skipped"].append(u)
            save_state(state)
            await asyncio.sleep(2.5)
            continue

        if result == "already_connected":
            log(f"[*] {name} is already in contacts. Moving to next candidate without advancing counter (Progress: {sent_this_session}/{count}).")
            state["connected"].append(u)
            save_state(state)
            await asyncio.sleep(2.0)
            continue

        if result == "connected":
            state["connected"].append(u)
            save_state(state)
            sent_this_session += 1
            log(f"[+] Total sent in this session: {sent_this_session}/{count} (Overall: {len(state['connected'])})")

            # Check if finished
            if sent_this_session >= count:
                log(f"[DONE] Successfully achieved target goal of {count} sent connections!")
                break

            # 1 minute + 1 to 2 minute random timeout with millisecond precision
            # 60s base + random uniform(60.0, 120.0) -> 120.000s to 180.000s
            random_jitter = random.uniform(60.0, 120.0)
            total_wait = round(60.0 + random_jitter, 3)

            mins = int(total_wait // 60)
            secs = total_wait % 60
            log(f"[*] {YELLOW}Anti-Bot Cadence:{RESET} Sleeping for {BOLD}{total_wait:.3f}s{RESET} (~{mins}m {secs:.1f}s)...")

            # Countdown in terminal
            start_time = time.time()
            while True:
                remaining = total_wait - (time.time() - start_time)
                if remaining <= 0:
                    break
                log(f"    ... {remaining:.1f}s remaining before next invite")
                await asyncio.sleep(min(30.0, remaining))

    if sent_this_session < count:
        log(f"\n{YELLOW}[NOTICE]{RESET} Processed all {len(candidates)} available candidates. Total sent: {sent_this_session}/{count}.")

            mins = int(total_wait // 60)
            secs = total_wait % 60
            log(f"[*] {YELLOW}Anti-Bot Cadence:{RESET} Sleeping for {BOLD}{total_wait:.3f}s{RESET} (~{mins}m {secs:.1f}s)...")

            # Countdown in terminal
            start_time = time.time()
            while True:
                remaining = total_wait - (time.time() - start_time)
                if remaining <= 0:
                    break
                log(f"    ... {remaining:.1f}s remaining before next invite")
                await asyncio.sleep(min(30.0, remaining))

    log(f"\n{BOLD}{GREEN}======================================================{RESET}")
    log(f"{BOLD}{GREEN}   Connector Finished: {sent_this_session} invites sent & verified   {RESET}")
    log(f"{BOLD}{GREEN}======================================================{RESET}\n")


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 3_connector/connector.py <candidates_json_file> [count]")
        sys.exit(1)

    filepath = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 10

    with open(filepath, "r") as f:
        candidates = json.load(f)

    asyncio.run(run_connector(candidates, count))


if __name__ == "__main__":
    main()
