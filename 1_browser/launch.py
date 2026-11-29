#!/usr/bin/env python3
"""
LinkedIn Automation - Module 1: Isolated Debug Browser Launcher & Verifier
Delegates to the unified core in `run.py` to guarantee zero code drift.
"""

import os
import sys
import asyncio

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from run import (
    BOLD, BLUE, GREEN, RESET, PROFILE_DIR, CDP_PORT,
    check_brave_installed, launch_brave, ResilientCDPClient, check_and_verify_login
)


async def main_async() -> bool:
    cdp = ResilientCDPClient()
    try:
        await cdp.ensure_connected()
        ok = await check_and_verify_login(cdp, run_checklist=True)
        if ok:
            print(f"\n{BOLD}{GREEN}======================================================{RESET}")
            print(f"{BOLD}{GREEN}  ✓ BROWSER & LINKEDIN READY FOR SCANNER (MODULE 2)   {RESET}")
            print(f"{BOLD}{GREEN}======================================================{RESET}\n")
            print(f"• Dedicated profile: {PROFILE_DIR}")
            print(f"• CDP Port: {CDP_PORT}")
            print("• You can leave this Brave window open in the background.")
            print("• You can continue using your normal Google Chrome with zero conflicts.\n")
        return ok
    finally:
        await cdp.close()


def main():
    print(f"\n{BOLD}{BLUE}======================================================{RESET}")
    print(f"{BOLD}{BLUE}   LinkedIn Automation - Module 1: Browser Setup      {RESET}")
    print(f"{BOLD}{BLUE}======================================================{RESET}\n")

    if not check_brave_installed():
        sys.exit(1)

    launch_brave()
    is_ready = asyncio.run(main_async())
    if not is_ready:
        sys.exit(0)


if __name__ == "__main__":
    main()
