---
name: linkedin-automation
description: Modular AI-driven LinkedIn automation suite for scanning candidates, building verified target lists, and connecting at human scale.
---

# LinkedIn Automation Suite

This repository is a modular, anti-bot resilient system for automating LinkedIn networking at scale while safeguarding account reputation.

## Architecture

The automation is split into 3 independent, decoupled modules plus a unified all-in-one runner:

```text
linkedin-automation-AI/
├── 1_browser/          # Module 1: Isolated Debug Browser & Session Readiness
│   ├── SKILL.md        # Browser management instructions & single-window safeguard
│   └── launch.py       # Standalone launcher & session verification script
├── 2_scanner/          # Module 2: Company-based candidate search & ranker
│   ├── SKILL.md        # Scanner heuristics, exclusion rules, & scoring hierarchy
│   └── scanner.py      # Standalone employee scanner
├── 3_connector/        # Module 3: Double-verified invitation loop
│   ├── SKILL.md        # Rate-limiting, anti-bot delays, sent-list verification
│   └── connector.py    # Standalone verified connector
├── data/               # Persistent states, candidate manifests, logs
├── run.py              # Unified single-file runner combining all 3 stages
└── SKILL.md            # Root automation orchestrator (this document)
```

## Quick Start (Unified Single Script)

Run the full pipeline with two arguments (Company name and Number of connections):

```bash
python3 run.py "<company_name>" <number_of_connections>
```

### Examples:
```bash
python3 run.py "Mozilla" 10
python3 run.py --company "Shopify" --count 25
```

### What `run.py` Does:
1. **Stage 1 (Browser)**: Checks Brave, terminates any prior zombie sessions for a clean run, launches Brave with `--remote-debugging-port=9222`, enforces strict single-window & single-tab safeguards, and verifies LinkedIn authentication.
2. **Stage 2 (Scanner)**: Scans LinkedIn employees for the company, filters out non-relevant profiles and alumni, and sorts them hierarchically:
   - **Tier 1**: Recruiters & HR (Higher rank first: Head of Talent > Lead Recruiter > Senior Recruiter > Technical Recruiter > Sourcer)
   - **Tier 2**: Executive & Product (CEO/CTO/Founder > VP Product > Director > Lead PM > PM)
   - **Tier 3**: Engineering Management & Senior ICs (VP Eng > EM > Architect > Staff Dev > Senior Dev)
   - **Tier 4**: Other verified employees
3. **Stage 3 (Connector)**: Takes the top N people, sends connection requests ("Send without a note"), skips profiles requiring email, and **double-verifies delivery** via the Sent Invitations list. If verified, waits **1 minute + 1 to 2 minutes random timeout with millisecond precision** before processing the next invite.

## Individual Standalone Modules

You can also run any module independently:

* **Launch & Verify Browser**:
  ```bash
  python3 1_browser/launch.py
  ```
* **Scan Company Employees**:
  ```bash
  python3 2_scanner/scanner.py "Mozilla" 50
  ```
* **Connect to Candidate List**:
  ```bash
  python3 3_connector/connector.py data/candidates_mozilla.json 10
  ```
