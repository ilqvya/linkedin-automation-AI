---
name: linkedin-automation
description: Modular AI-driven LinkedIn automation suite for scanning candidates, building verified target lists, and connecting at human scale.
---

# LinkedIn Automation Suite

This repository is a modular, anti-bot resilient system for automating LinkedIn networking at scale while safeguarding account reputation.

## Architecture

The automation is split into 3 independent, decoupled modules:

```text
linkedin-automation-AI/
├── 1_browser/          # Module 1: Isolated Debug Browser & Session Readiness
│   ├── SKILL.md        # Browser management instructions & troubleshooting
│   └── launch.py       # Standalone launcher & session verification script
├── 2_scanner/          # Module 2: Company-based candidate search & filtering
│   ├── SKILL.md        # Scanner heuristics, exclusion rules, & schema
│   └── ...
├── 3_connector/        # Module 3: Verified invitation loop with evasion cadence
│   ├── SKILL.md        # Rate-limiting, anti-bot delays, verification protocols
│   └── ...
└── SKILL.md            # Root automation orchestrator (this document)
```

## System Requirements & Prerequisites

1. **Browser**: [Brave Browser](https://brave.com/) (recommended) or Chromium/Chrome.
2. **Runtime**: Python 3.9+ with `websockets` (`pip install websockets`).
3. **Debugging Protocol**: Chrome DevTools Protocol (CDP) on `http://127.0.0.1:9222`.
4. **Data Isolation**: Dedicated profile directory `~/.linkedin-automation-brave-profile`.

## Execution Workflow

1. **Step 1: Launch & Verify Browser**
   - Run `python3 1_browser/launch.py`.
   - Ensures isolated Brave instance is running on port 9222.
   - Verifies active LinkedIn login session and checks permissions.
2. **Step 2: Scan & Build Target List** *(Module 2)*
   - Queries LinkedIn for candidates at a target company (e.g., Mozilla, Stripe, etc.).
   - Filters out non-relevant roles, third-party recruiters, or unwanted affiliations.
   - Produces a verified candidate manifest JSON.
3. **Step 3: Verified Connection Loop** *(Module 3)*
   - Iterates through the manifest with a strict 10-minute human cadence (600s + 0–60s jitter).
   - "Send without note" enforcement.
   - Double-verifies sent status via LinkedIn Sent Invitations dashboard.
