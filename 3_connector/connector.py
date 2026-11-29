#!/usr/bin/env python3
"""
LinkedIn Automation - Module 3: Double-Verified Auto-Connector from Persistent Cache
Delegates to the unified core in `run.py` to guarantee zero code drift.
"""

import os
import sys
import asyncio

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from run import (
    ResilientCDPClient, check_and_verify_login, connect_top_candidates_from_cache
)


async def run_connector(company_name: str, count: int):
    cdp = ResilientCDPClient()
    try:
        await cdp.ensure_connected()
        if not await check_and_verify_login(cdp):
            sys.exit(0)
        await connect_top_candidates_from_cache(cdp, company_name, count)
    finally:
        await cdp.close()


def main():
    if len(sys.argv) < 2:
        print("Usage: python3 3_connector/connector.py <company_name> [count]")
        sys.exit(1)

    company = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    asyncio.run(run_connector(company, count))


if __name__ == "__main__":
    main()
