---
name: linkedin-automation
description: Modular AI-driven LinkedIn automation suite for full company employee scanning, smart seniority ranking, and verified connection execution.
---

# LinkedIn Automation Suite

This repository is a modular, anti-bot resilient system for automating LinkedIn networking at scale while safeguarding account reputation.

## Architecture

The automation is split into 3 independent, decoupled modules plus a unified all-in-one runner:

```text
linkedin-automation-AI/
├── 1_browser/          # Module 1: Isolated Debug Browser & Single-Window Safeguard
│   ├── SKILL.md        # Browser management instructions & single-window safeguard
│   └── launch.py       # Standalone launcher & session verification script
├── 2_scanner/          # Module 2: Full Company Employee Scanner & Smart Ranker
│   ├── SKILL.md        # Scanner heuristics, exclusion rules, & scoring hierarchy
│   └── scanner.py      # Standalone full company scanner
├── 3_connector/        # Module 3: Double-Verified Auto-Connector from Persistent Cache
│   ├── SKILL.md        # Rate-limiting, anti-bot delays, sent-list verification
│   └── connector.py    # Standalone verified connector
├── run.py              # Unified single-file runner combining all 3 stages
└── SKILL.md            # Root automation orchestrator (this document)
```

## Persistent Cache System (`~/.linkedscript/`)

Scanned employees are stored in:
`~/.linkedscript/<company_name>_employees.txt`

### File Format (Tab-Separated):
```text
# Full Name	LinkedIn URL	Headline	Status
Ben Baker-Ostiguy	https://www.linkedin.com/in/benjaminbaker-ostiguy	Senior Recruiter @ Shopify	CONNECTED
Jane Doe	https://www.linkedin.com/in/janedoe	Head of Talent Acquisition	PENDING
John Smith	https://www.linkedin.com/in/johnsmith	Technical Recruiter	SKIPPED_EMAIL
Alex Brown	https://www.linkedin.com/in/alexbrown	Product Manager	ALREADY_CONTACT
```

### Status Flags (Column 4):
* `PENDING`: Candidate is ready for invitation.
* `CONNECTED`: Invitation sent and confirmed in LinkedIn Sent list.
* `ALREADY_CONTACT`: Member is already a 1st-degree contact (skipped without advancing quota).
* `SKIPPED_EMAIL`: Member requires private email (skipped without advancing quota).

## Execution

### Unified Engine:
```bash
python3 run.py "<company_name>" <number_of_connections>
```

#### Examples:
```bash
# Connect to top 5 candidates at Shopify using cache or fresh scan
python3 run.py "Shopify" 5

# Force a fresh full re-scan of the company:
python3 run.py "Shopify" 10 --rescan
```

### Workflow:
1. **Cache Check**: If `~/.linkedscript/<company_name>_employees.txt` already exists, the script skips scanning and connects directly from the cached list.
2. **Full Scan (If cache missing or `--rescan`)**:
   - Paginates continuously through all department queries until exhausted.
   - Saves progress in `/tmp/` first.
   - Applies the **Smart Seniority Scoring Engine** (Head of Talent > Lead Recruiter > Senior Recruiter > Tech Recruiter > Sourcer > CEO/CTO > PMs > Eng Managers > Senior Devs).
   - Atomically saves the sorted TSV to `~/.linkedscript/<company_name>_employees.txt`.
3. **Double-Verified Connect Loop**:
   - Picks top `PENDING` candidates.
   - Double-verifies invite delivery in Sent dashboard.
   - Updates status column live in `~/.linkedscript/<company_name>_employees.txt`.
   - Waits 1 minute + 1-2 minutes random timeout with millisecond precision between invites.
