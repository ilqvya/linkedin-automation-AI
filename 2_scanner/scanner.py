#!/usr/bin/env python3
"""
LinkedIn Automation - Module 2: Company Employee Scanner & Ranker
Scans employees for a target company and ranks them according to priority:
  1. Recruiters / HR (Higher rank first: Head, Lead, Senior, Technical, Sourcer)
  2. Executives & PMs (CEO, CTO, VP Product, Directors, PMs)
  3. Engineering Management & Senior ICs (EMs, Directors, Architects, Staff, Senior Devs)
  4. Other employees
"""

import os
import sys
import time
import json
import urllib.parse
import urllib.request
import asyncio
import re
from typing import List, Dict, Any, Tuple

# Configuration
CDP_PORT = 9222
CDP_BASE_URL = f"http://127.0.0.1:{CDP_PORT}"

GREEN = "\033[92m"
YELLOW = "\033[93m"
RED = "\033[91m"
BLUE = "\033[94m"
BOLD = "\033[1m"
RESET = "\033[0m"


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
    Ranks a candidate based on strict priority:
    1. Recruiters / HR (Score 1000 - 1300)
    2. Executive & Product: CEO, CTO, VP, PM (Score 800 - 990)
    3. Eng Leadership, Architects, Senior Devs (Score 500 - 790)
    4. Other employees (Score 200)
    """
    combined = f"{name} {headline} {full_text}".lower()
    co_lower = target_company.lower()

    # Negative exclusions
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

    # 1. Recruiters & HR (Top Priority)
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

    # 2. Executive & Product (Second Priority)
    if has_any(combined, ["chief executive", "ceo", "chief technology", "cto", "co-founder", "founder"]):
        return True, 990, "CEO / CTO / Founder"
    if has_any(combined, ["vp of product", "vp product", "head of product", "director of product", "director, product"]):
        return True, 920, "Product Executive"
    if has_any(combined, ["principal product manager", "lead product manager", "group product manager"]):
        return True, 870, "Lead / Principal PM"
    if has_any(combined, ["senior product manager", "sr. product manager", "sr product manager", "product manager", "technical product manager"]) or has_word(combined, "pm"):
        return True, 820, "Product Manager"

    # 3. Engineering Management & Senior ICs (Third Priority)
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

    # 4. Other verified employees
    return True, 200, "Employee"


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


async def parse_cards_on_page(cdp: CDPClient) -> List[Dict[str, str]]:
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


async def scan_company_employees(company_name: str, max_candidates: int = 100) -> List[Dict[str, Any]]:
    """
    Executes tiered employee scanning on LinkedIn for the given company.
    Sorts candidates strictly according to the user's priority hierarchy.
    """
    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}   Module 2: Scanning Employees at [{company_name}]   {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}\n")

    tab = get_active_linkedin_tab()
    cdp = CDPClient(tab["webSocketDebuggerUrl"])
    await cdp.connect()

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

    try:
        for cat_name, q in queries:
            if len(candidates_pool) >= max_candidates * 2:
                break

            print(f"[*] Sourcing: [{BOLD}{cat_name}{RESET}] Query: {q}")
            for page in range(1, 4):  # Up to 3 pages per category
                enc_q = urllib.parse.quote(q)
                search_url = f"https://www.linkedin.com/search/results/people/?keywords={enc_q}&origin=GLOBAL_SEARCH_HEADER"
                if page > 1:
                    search_url += f"&page={page}"

                await cdp.navigate(search_url)

                # Smooth human scrolling to load dynamic cards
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

                print(f"    Page {page}: +{added_this_page} profiles (Pool total: {len(candidates_pool)})")
                if len(candidates_pool) >= max_candidates * 2 or added_this_page == 0:
                    break
                await asyncio.sleep(1.2)

    finally:
        await cdp.close()

    # Sort strictly descending by Score (Recruiters first -> PM/Execs -> Eng Leads/Devs)
    candidates_pool.sort(key=lambda x: x["score"], reverse=True)
    sorted_candidates = candidates_pool[:max_candidates]

    print(f"\n[{GREEN}OK{RESET}] Scanned {len(candidates_pool)} verified employees. Top {len(sorted_candidates)} sorted by rank:")
    for i, c in enumerate(sorted_candidates[:10], 1):
        print(f"  {i}. [{c['tier']} | Score {c['score']}] {c['name']} — {c['headline'][:65]}")

    if len(sorted_candidates) > 10:
        print(f"  ... and {len(sorted_candidates) - 10} more.")

    return sorted_candidates


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 2_scanner/scanner.py <company_name> [max_candidates]")
        print("Example: python3 2_scanner/scanner.py 'Shopify' 50")
        sys.exit(1)

    company = sys.argv[1]
    max_c = int(sys.argv[2]) if len(sys.argv) > 2 else 50

    results = asyncio.run(scan_company_employees(company, max_c))
    
    out_dir = os.path.expanduser("~/dev/linkedin-automation-AI/data")
    os.makedirs(out_dir, exist_ok=True)
    slug = re.sub(r'[^a-zA-Z0-9_-]', '_', company.lower())
    out_file = os.path.join(out_dir, f"candidates_{slug}.json")

    with open(out_file, "w") as f:
        json.dump(results, f, indent=2)

    print(f"\n[{GREEN}SAVED{RESET}] Candidate list saved to: {out_file}\n")


if __name__ == "__main__":
    main()
