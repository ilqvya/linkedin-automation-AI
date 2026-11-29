#!/usr/bin/env python3
"""
LinkedIn Automation - Module 2: Full Company Employee Scanner & Smart Seniority Ranker
Delegates to the unified core in `run.py` to guarantee zero code drift.
"""

import os
import sys
import asyncio

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from run import (
    ResilientCDPClient, check_and_verify_login, scan_all_employees_to_cache
)


async def run_scanner(company_name: str):
    cdp = ResilientCDPClient()
    try:
        await cdp.ensure_connected()
        if not await check_and_verify_login(cdp):
            sys.exit(0)
        await scan_all_employees_to_cache(cdp, company_name)
    finally:
        await cdp.close()


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 2_scanner/scanner.py <company_name>")
        sys.exit(1)

    company = sys.argv[1]
    asyncio.run(run_scanner(company))


if __name__ == "__main__":
    main()
