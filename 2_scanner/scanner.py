#!/usr/bin/env python3
"""
LinkedIn Automation - Module 2: Full Company Employee Scanner & Smart Seniority Ranker
Scans ALL employees across multiple categories until exhausted.
Saves sorted TSV to /tmp/ and atomically persists to ~/.linkedscript/<company>_employees.txt
"""

import os
import sys
import time
import json
import urllib.parse
import urllib.request
import asyncio
import re
import shutil
from typing import List, Dict, Any, Tuple

# Configuration
CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"
CACHE_DIR = os.path.expanduser("~/.linkedscript")
os.makedirs(CACHE_DIR, exist_ok=True)

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
BOLD = "\033[1m"
RESET = "\033[0m"


def has_word(text: str, word: str) -> bool:
    return bool(re.search(r'\b' + re.escape(word) + r'\b', text, re.IGNORECASE))


def has_any(text: str, words: List[str]) -> bool:
    for w in words:
        if has_word(text, w):
            return True
    return False


def calculate_smart_score(name: str, headline: str, full_text: str, target_company: str) -> Tuple[bool, int, str]:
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

    # Tier 1: Talent & Recruiting
    if has_any(combined, ["chief people", "cpo", "vp people", "vp, people", "vp talent", "head of talent", "head of recruiting", "head of talent acquisition", "director of talent", "director of recruiting", "director, talent acquisition", "director of talent acquisition", "global head of talent"]):
        return True, 2000, "Executive Talent Leader"
    if has_any(combined, ["lead recruiter", "principal recruiter", "staff recruiter", "talent acquisition lead", "lead technical recruiter", "principal technical recruiter", "recruiting lead"]):
        return True, 1750, "Lead / Principal Recruiter"
    if has_any(combined, ["senior technical recruiter", "sr. technical recruiter", "sr technical recruiter", "senior recruiter", "sr. recruiter", "sr recruiter", "senior talent partner", "senior talent acquisition"]):
        return True, 1600, "Senior Technical Recruiter"
    if has_any(combined, ["technical recruiter", "recruiter", "talent acquisition partner", "talent acquisition specialist", "talent acquisition"]):
        return True, 1400, "Technical Recruiter"
    if has_any(combined, ["lead sourcer", "senior sourcer", "talent sourcer", "sourcer", "people operations", "people partner", "hr business partner", "hrbp", "people experience"]) or has_word(combined, "hr"):
        return True, 1250, "Sourcer / People Partner"

    # Tier 2: Executive Leadership & Product Management
    if has_any(combined, ["chief executive", "ceo", "chief technology", "cto", "co-founder", "founder", "chief product officer"]):
        return True, 1150, "Founder / CEO / CTO"
    if has_any(combined, ["vp of product", "vp product", "head of product", "director of product", "director, product", "director of product management"]):
        return True, 1050, "Product Executive"
    if has_any(combined, ["principal product manager", "lead product manager", "group product manager", "staff product manager", "senior product manager", "sr. product manager", "sr product manager", "lead technical product manager", "senior technical product manager"]):
        return True, 950, "Senior / Lead Product Manager"
    if has_any(combined, ["product manager", "technical product manager", "associate product manager"]) or has_word(combined, "pm"):
        return True, 850, "Product Manager"

    # Tier 3: Engineering Management & Senior Tech
    if has_any(combined, ["vp of engineering", "vp, engineering", "vp engineering", "head of engineering", "director of engineering", "director, engineering"]):
        return True, 780, "Engineering Director / VP"
    if has_any(combined, ["senior engineering manager", "engineering manager", "software engineering manager", "dev manager", "development manager", "engineering lead", "tech lead manager"]) or has_word(combined, "em"):
        return True, 720, "Engineering Manager"
    if has_any(combined, ["chief architect", "principal architect", "software architect", "solutions architect", "enterprise architect", "architect", "distinguished engineer", "fellow", "staff engineer", "staff software engineer", "principal engineer", "principal software engineer"]):
        return True, 650, "Architect / Staff Engineer"
    if has_any(combined, ["senior software engineer", "sr. software engineer", "senior developer", "sr. developer", "senior engineer", "sr engineer", "lead developer", "lead engineer"]):
        return True, 580, "Senior Engineer"
    if has_any(combined, ["software engineer", "developer", "backend engineer", "frontend engineer", "full stack"]):
        return True, 450, "Software Engineer"

    return True, 200, "Employee"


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


async def parse_cards_on_page(cdp: CDPClient) -> List[Dict[str, str]]:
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


def save_employees_to_txt(filepath: str, candidates: List[Dict[str, Any]]):
    os.makedirs(os.path.dirname(os.path.abspath(filepath)), exist_ok=True)
    with open(filepath, "w", encoding="utf-8") as f:
        f.write("# Full Name\tLinkedIn URL\tHeadline\tStatus\n")
        for c in candidates:
            name = c.get("name", "Unknown").replace("\t", " ").replace("\n", " ").strip()
            url = c.get("url", "").strip()
            headline = c.get("headline", "").replace("\t", " ").replace("\n", " ").strip()
            status = c.get("status", "PENDING").strip()
            f.write(f"{name}\t{url}\t{headline}\t{status}\n")


async def scan_all_employees(company_name: str) -> List[Dict[str, Any]]:
    slug = re.sub(r'[^a-zA-Z0-9_-]', '_', company_name.lower().strip())
    raw_tmp_path = f"/tmp/{slug}_employees_raw.json"
    sorted_tmp_path = f"/tmp/{slug}_employees_sorted.txt"
    final_cache_path = os.path.join(CACHE_DIR, f"{slug}_employees.txt")

    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}   Module 2: FULL Scan & Rank Employees at [{company_name}]   {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}\n")

    tab = get_active_linkedin_tab()
    cdp = CDPClient(tab["webSocketDebuggerUrl"])
    await cdp.connect()

    queries = [
        ("Tier 1: Recruiters", f'{company_name} recruiter'),
        ("Tier 1: Talent Acquisition", f'{company_name} "talent acquisition"'),
        ("Tier 1: Technical Recruiters", f'{company_name} "technical recruiter"'),
        ("Tier 1: Head of Talent", f'{company_name} "head of talent"'),
        ("Tier 1: Sourcers & People Ops", f'{company_name} "talent sourcer" OR "people partner"'),
        ("Tier 2: Product Managers", f'{company_name} "product manager"'),
        ("Tier 2: Product Directors", f'{company_name} "director of product"'),
        ("Tier 2: Executives", f'{company_name} CEO OR CTO OR founder'),
        ("Tier 3: Engineering Managers", f'{company_name} "engineering manager"'),
        ("Tier 3: Engineering Directors", f'{company_name} "director of engineering"'),
        ("Tier 3: Architects", f'{company_name} architect'),
        ("Tier 3: Senior Developers", f'{company_name} "senior software engineer"'),
        ("Tier 4: General Employees", f'{company_name}')
    ]

    all_scanned_map = {}

    try:
        for cat_label, q in queries:
            print(f"[*] Sourcing: [{BOLD}{cat_label}{RESET}] Query: {q}")
            consecutive_empty = 0

            for page in range(1, 21):
                enc_q = urllib.parse.quote(q)
                search_url = f"https://www.linkedin.com/search/results/people/?keywords={enc_q}&origin=GLOBAL_SEARCH_HEADER"
                if page > 1:
                    search_url += f"&page={page}"

                await cdp.navigate(search_url)

                for _ in range(3):
                    await cdp.eval("window.scrollBy(0, 650);")
                    await asyncio.sleep(0.3)

                body_text = (await cdp.eval("document.body ? document.body.innerText : ''") or "").lower()
                if "no results found" in body_text or "try removing filters" in body_text:
                    print(f"    Page {page}: No further results.")
                    break

                cards = await parse_cards_on_page(cdp)
                added_on_page = 0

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
                    added_on_page += 1

                print(f"    Page {page}: +{added_on_page} new profiles (Total pool: {len(all_scanned_map)})")

                if added_on_page == 0:
                    consecutive_empty += 1
                    if consecutive_empty >= 2:
                        break
                else:
                    consecutive_empty = 0

                await asyncio.sleep(1.2)

    finally:
        await cdp.close()

    candidate_list = list(all_scanned_map.values())
    candidate_list.sort(key=lambda x: x["score"], reverse=True)

    save_employees_to_txt(sorted_tmp_path, candidate_list)
    shutil.copyfile(sorted_tmp_path, final_cache_path)

    print(f"\n{BOLD}{GREEN}======================================================{RESET}")
    print(f"{BOLD}{GREEN}  ✓ FULL SCAN COMPLETE! Scanned {len(candidate_list)} employees.      {RESET}")
    print(f"{BOLD}{GREEN}  Persistent cache file: {final_cache_path} {RESET}")
    print(f"{BOLD}{GREEN}======================================================{RESET}\n")

    return candidate_list


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 2_scanner/scanner.py <company_name>")
        sys.exit(1)

    company = sys.argv[1]
    asyncio.run(scan_all_employees(company))


if __name__ == "__main__":
    main()
