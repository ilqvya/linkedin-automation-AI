# LinkedIn Connector (`linkedin-connector.py`)

Single-file, anti-bot resilient LinkedIn employee scanner, seniority ranker, and double-verified auto-connector controlled directly over Chrome DevTools Protocol (CDP) via an isolated **Brave Browser** session.

---

## Prerequisites

1. **Brave Browser** (runs completely isolated from your personal Google Chrome):
   ```bash
   brew install --cask brave-browser
   ```
2. **Python 3.9+** with `websockets`:
   ```bash
   pip3 install websockets
   ```

---

## Quick Start

```bash
# Connect to top 5 ranked employees at Shopify (scans on first run, uses cache on subsequent runs)
python3 linkedin-connector.py "Shopify" 5

# Connect to top 10 ranked employees at Mozilla
python3 linkedin-connector.py "Mozilla" 10

# Force a fresh full company re-scan (while preserving already connected/skipped statuses)
python3 linkedin-connector.py "Shopify" 5 --rescan
```

---

## How It Works

### Stage 1: Clean Isolated Debug Browser (`Brave` + CDP Port `9222`)
* **Clean Run Guarantee:** Terminates any lingering automation browser process at startup and cleans up stale Chromium `SingletonLock` files.
* **Total Profile Isolation:** Uses `~/.linkedin-automation-brave-profile` so your personal Google Chrome tabs, cookies, and shortcuts are never touched.
* **Strict Single-Window / Single-Tab Safeguard:** Automatically prunes extra tabs or popups before and after every navigation.
* **Login Detection:** If you aren't logged into LinkedIn yet, it leaves the Brave window open on the login screen and asks you to log in and re-run the script.

### Stage 2: Classic Company Employee Scan & Local Smart Seniority Sort
* **Zero Role Keywords in LinkedIn Search:** Visits `https://www.linkedin.com/company/<company>/` to resolve the official `currentCompany` filter (`origin=COMPANY_PAGE_CANNED_SEARCH`), avoiding LinkedIn's AI semantic search and keeping the classic filter UI.
* **Page-Level Checkpoint & Resume:** Walks through the company's employee pages (`page=1..100` until the `Next` button ends), checkpointing every page to `/tmp/<company>_employees_raw.json`. Pressing `Ctrl+C` mid-scan immediately sorts and saves all employees collected so far.
* **Local Smart Seniority Ranking:** Filters out past employees, external agencies, and non-relevant roles, then sorts active employees locally by title seniority:

| Tier | Role Category | Score | Example Titles |
| :--- | :--- | :--- | :--- |
| **Tier 1A** | **Executive Talent Leaders** | **2000** | Head of Talent, VP People, CPO, Director of Talent Acquisition, Head of HR |
| **Tier 1B** | **Lead & Manager Recruiters** | **1750** | Recruiting Manager, Principal Recruiter, Lead Recruiter, Staff Recruiter, TA Lead |
| **Tier 1C** | **Senior Technical & Senior Recruiters** | **1600** | Senior Technical Recruiter, Sr. Recruiter, Senior Talent Partner |
| **Tier 1D** | **Technical Recruiters & Recruiters** | **1400** | Technical Recruiter, Recruiter, Talent Acquisition Partner / Specialist |
| **Tier 1E** | **Sourcers & People Operations** | **1250** | Lead Sourcer, Talent Sourcer, HRBP, People Partner, People Operations |
| **Tier 2A** | **C-Level & Founders** | **1150** | Founder, Co-Founder, CEO, CTO, COO, Chief Product Officer |
| **Tier 2B** | **Product Executives** | **1050** | VP of Product, Head of Product, Director of Product |
| **Tier 2C** | **Senior & Lead Product Managers** | **950** | Principal PM, Group PM, Lead PM, Senior Product Manager, Technical PM |
| **Tier 2D** | **Product Managers** | **850** | Product Manager, Product Lead, Associate PM |
| **Tier 3A** | **Engineering Directors & VPs** | **780** | VP of Engineering, Head of Engineering, Director of Engineering |
| **Tier 3B** | **Engineering Managers** | **720** | Senior Engineering Manager, Engineering Manager, Software Development Manager |
| **Tier 3C** | **Architects & Staff/Principal Engineers** | **650** | Chief/Principal Architect, Staff Engineer, Principal Engineer, Fellow |
| **Tier 3D** | **Senior Software Engineers** | **580** | Senior Software Engineer, Senior Developer, Lead Developer |
| **Tier 3E** | **Software Engineers** | **450** | Software Engineer, Developer, Full Stack, ML Engineer |
| **Tier 4** | **Other Verified Employees** | **200** | Other active company employees |

### Stage 3: Persistent Cache (`~/.linkedscript/`) & Double-Verified Connector
* Sorted employee lists are stored in `~/.linkedscript/<company_name>_employees.txt` as a 4-column Tab-Separated file (TSV):
  ```text
  # Full Name	LinkedIn URL	Headline	Status
  Tuesday Laporte	https://www.linkedin.com/in/tuesday-laporte-09955765	Head of Talent Acquisition, GTM & Support at Shopify	PENDING
  Ben Baker-Ostiguy	https://www.linkedin.com/in/benjaminbaker-ostiguy	Senior Recruiter @ Shopify	CONNECTED
  John Smith	https://www.linkedin.com/in/johnsmith	Technical Recruiter at Shopify	SKIPPED_EMAIL
  Alex Brown	https://www.linkedin.com/in/alexbrown	Staff Engineer at Shopify	ALREADY_CONTACT
  ```
* **4th Column Live Statuses:**
  * `PENDING`: Queued for connection.
  * `CONNECTED`: Invite sent ("Send without a note") and double-verified in `https://www.linkedin.com/mynetwork/invitation-manager/sent/`.
  * `ALREADY_CONTACT`: Already a 1st-degree contact or pending invite (skipped without advancing your target counter).
  * `SKIPPED_EMAIL`: Profile requires entering an email address (skipped without advancing your target counter).
  * `SKIPPED_NO_CONNECT`: Follow-only / restricted profile with no Connect option (skipped without advancing your target counter).
* **Anti-Bot Cadence:** Waits **1 minute (60s) + 1 to 2 minutes randomized timeout** with millisecond precision (`120.000s`–`180.000s`) between verified invitations.
