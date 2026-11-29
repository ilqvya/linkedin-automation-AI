#!/usr/bin/env python3
"""
LinkedIn Automation - Module 3: Double-Verified Auto-Connector from Persistent Cache
Reads ~/.linkedscript/<company>_employees.txt, connects to top PENDING candidates,
and updates the 4th column in the cache file live: CONNECTED, ALREADY_CONTACT, SKIPPED_EMAIL.
"""

import os
import sys
import time
import random
import json
import urllib.request
import asyncio
import re
from datetime import datetime
from typing import Dict, Any, List, Tuple

# Configuration
CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"
CACHE_DIR = os.path.expanduser("~/.linkedscript")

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


def get_cache_filepath(company_name: str) -> str:
    slug = re.sub(r'[^a-zA-Z0-9_-]', '_', company_name.lower().strip())
    return os.path.join(CACHE_DIR, f"{slug}_employees.txt")


def load_cached_employees(company_name: str) -> List[Dict[str, Any]]:
    cache_path = get_cache_filepath(company_name)
    if not os.path.exists(cache_path):
        return []

    candidates = []
    with open(cache_path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t")
            if len(parts) >= 3:
                candidates.append({
                    "name": parts[0].strip(),
                    "url": parts[1].strip(),
                    "headline": parts[2].strip(),
                    "status": parts[3].strip() if len(parts) >= 4 else "PENDING",
                    "target_company": company_name
                })
    return candidates


def update_candidate_status_in_cache(company_name: str, candidate_url: str, new_status: str):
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
                    name, url, headline = parts[0].strip(), parts[1].strip(), parts[2].strip()
                    if url.rstrip("/").split("?")[0] == clean_target:
                        updated_lines.append(f"{name}\t{url}\t{headline}\t{new_status}\n")
                    else:
                        updated_lines.append(line if line.endswith("\n") else line + "\n")
                else:
                    updated_lines.append(line if line.endswith("\n") else line + "\n")

        with open(cache_path, "w", encoding="utf-8") as f:
            f.writelines(updated_lines)
    except Exception as e:
        log(f"[-] Error updating cache {cache_path}: {e}")


class CDPClient:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._msg_id = 0

    async def connect(self):
        import websockets
        self.ws = await websockets.connect(self.ws_url, max_size=25 * 1024 * 1024)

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
        await asyncio.sleep(3.2)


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
        log(f"[*] Custom invite modal not found; checking profile page fallback for {name}...")
        await cdp.navigate(clean_url)
        await asyncio.sleep(3.0)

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
        return "verification_failed"


async def run_connector_cached(company_name: str, count: int):
    cache_path = get_cache_filepath(company_name)
    candidates = load_cached_employees(company_name)

    if not candidates:
        log(f"{RED}[ERROR] Cache file not found or empty: {cache_path}{RESET}")
        print(f"Please run scanner first: python3 2_scanner/scanner.py '{company_name}'")
        sys.exit(1)

    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}   Module 3: Connecting to Top {count} Candidates     {RESET}")
    print(f"   Cache: {cache_path}")
    print(f"{BOLD}{BLUE}======================================================{RESET}\n")

    sent_count = 0
    candidate_idx = 0

    while sent_count < count and candidate_idx < len(candidates):
        c = candidates[candidate_idx]
        candidate_idx += 1

        u = c["url"].rstrip("/").split("?")[0]
        name = c.get("name", "Unknown")
        status = c.get("status", "PENDING").upper()

        if status in ["CONNECTED", "ALREADY_CONTACT", "SKIPPED_EMAIL"]:
            continue

        log(f"\n-------------------------------------------------------")
        log(f"Candidate #{candidate_idx} (Target {sent_count + 1}/{count}): {BOLD}{name}{RESET} @ {company_name}")
        log(f"Headline: {c.get('headline', '')[:70]}")
        log(f"-------------------------------------------------------")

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
            log(f"Aborting connection sequence.")
            sys.exit(1)

        if result == "failed":
            log(f"\n{RED}[CRITICAL ERROR]{RESET} Could not initiate connection to {name}. Aborting.")
            sys.exit(1)

        if result == "requires_email":
            log(f"[*] {name} requires private email. Marking 'SKIPPED_EMAIL' in cache (Progress: {sent_count}/{count}).")
            update_candidate_status_in_cache(company_name, u, "SKIPPED_EMAIL")
            await asyncio.sleep(2.0)
            continue

        if result == "already_connected":
            log(f"[*] {name} is already in contacts. Marking 'ALREADY_CONTACT' in cache (Progress: {sent_count}/{count}).")
            update_candidate_status_in_cache(company_name, u, "ALREADY_CONTACT")
            await asyncio.sleep(2.0)
            continue

        if result == "connected":
            update_candidate_status_in_cache(company_name, u, "CONNECTED")
            sent_count += 1
            log(f"[+] Total sent in this session: {sent_count}/{count}")

            if sent_count >= count:
                log(f"[DONE] Achieved target goal of {count} sent connections!")
                break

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
        log(f"\n{YELLOW}[NOTICE]{RESET} Finished list in cache. Total sent: {sent_count}/{count}.")


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 3_connector/connector.py <company_name> [count]")
        sys.exit(1)

    company = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 5

    asyncio.run(run_connector_cached(company, count))


if __name__ == "__main__":
    main()
