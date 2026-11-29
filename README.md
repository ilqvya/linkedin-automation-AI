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
# Default (--important): Connects to ALL candidates with Score >= 720 (Tier 1A down to Tier 3B Engineering Managers)
python3 linkedin-connector.py "Shopify"
python3 linkedin-connector.py "Shopify" --important

# Fixed Count: Connect to top 5 ranked employees at Shopify (scans on first run, uses cache on subsequent runs)
python3 linkedin-connector.py "Shopify" 5

# Fixed Count: Connect to top 10 ranked employees at Mozilla
python3 linkedin-connector.py "Mozilla" 10

# Force a fresh full company re-scan (while preserving already connected/skipped statuses)
python3 linkedin-connector.py "Shopify" --rescan
python3 linkedin-connector.py "Shopify" 5 --rescan

# Scan and build/update the employee cache only (without sending connection invites)
python3 linkedin-connector.py "Shopify" --scan-only

# Re-score and re-sort an existing cache file locally (tier-safe location booster, no browser needed)
python3 linkedin-connector.py "Shopify" --resort

# View offline status, geographic, and seniority tier breakdown of a company's cached pool
python3 linkedin-connector.py "Shopify" --status
```

---

## How It Works

### Stage 1: Clean Isolated Debug Browser (`Brave` + CDP Port `9222`)
* **Clean Run Guarantee:** Terminates any lingering automation browser process at startup and cleans up stale Chromium `SingletonLock` files.
* **Total Profile Isolation:** Uses `~/.linkedin-automation-brave-profile` so your personal Google Chrome tabs, cookies, and shortcuts are never touched.
* **Strict Single-Window / Single-Tab Safeguard:** Automatically prunes extra tabs or popups before and after every navigation.
* **Login Detection:** If you aren't logged into LinkedIn yet, it leaves the Brave window open on the login screen and asks you to log in and re-run the script.

### Stage 2: 9-Shard Geographic & Connection-Degree Full Scan
* **Bypasses LinkedIn's 1,000-Profile Limit:** Instead of a single query that caps at 100 pages, the engine iterates through 9 focused geographic and connection-degree shards (potential pool of up to 9,000 employees per company):
  1. 🇨🇦 **Canada (2nd Degree):** High-acceptance local connections
  2. 🇨🇦 **Canada (3rd+ Degree):** Full sweep of remaining Canadian employees
  3. 🇺🇸 **United States (2nd Degree):** High-value mutual connections in US
  4. 🇺🇸 **United States (3rd+ Degree):** Full sweep of US employees
  5. 🇪🇺 **Europe, UK, Switzerland & Ukraine (2nd Degree):** European hub mutual connections
  6. 🇪🇺 **Europe, UK, Switzerland & Ukraine (3rd+ Degree):** Full European sweep
  7. 🇲🇽 **Mexico:** Single search capturing all Mexico employees
  8. 🇦🇺 🇳🇿 **Australia & New Zealand:** Single search capturing all ANZ employees
  9. 🌐 **Global / All Locations (Rest of World Fallback):** Captures remaining hubs (Singapore, Japan, Israel, Brazil, or profiles without a country tag) with $O(1)$ deduplication
* **Instant In-Memory Deduplication:** Uses canonical URL hashing to ensure any profile seen across multiple shards is only recorded once.
* **Shard & Page-Level Checkpointing:** Automatically saves state to `/tmp/<company>_employees_raw.json` after every page. If interrupted via `Ctrl+C`, it saves all employees gathered so far, and resumes seamlessly on the next run.

### Local Smart Seniority Ranking & Tier-Safe Location Priority
* Filters out past employees, external agencies, and non-relevant roles, then scores active employees by role seniority and geographic priority.
* **Tier-Safe Location Booster:** Within each seniority tier, candidates are prioritized by location:
  * **Vancouver / BC (Lower Mainland):** `+15 points`
  * **Rest of Canada (Toronto, Montreal, Ottawa, etc.):** `+10 points`
  * **United States (Silicon Valley, Seattle, NYC, etc.):** `+5 points`
  * **Global / Other:** `+0 points`
* *Strict Tier Boundary Invariance:* Because adjacent tiers are separated by at least 60 points, the location booster operates strictly as an intra-tier tie-breaker. A German Senior Recruiter (1600 pts) or German Senior Engineer (580 pts) will **never** be outranked by a Vancouver Junior Developer (465 pts).

| Tier | Role Category | Base Score | Score with Vancouver / BC Boost | Example Titles |
| :--- | :--- | :--- | :--- | :--- |
| **Tier 1A** | **Executive Talent Leaders** | **2000** | **2015** | Head of Talent, VP People, CPO, Director of Talent Acquisition, Head of HR |
| **Tier 1B** | **Lead & Manager Recruiters** | **1750** | **1765** | Recruiting Manager, Principal Recruiter, Lead Recruiter, Staff Recruiter, TA Lead |
| **Tier 1C** | **Senior Technical & Senior Recruiters** | **1600** | **1615** | Senior Technical Recruiter, Sr. Recruiter, Senior Talent Partner |
| **Tier 1D** | **Technical Recruiters & Recruiters** | **1400** | **1415** | Technical Recruiter, Recruiter, Talent Acquisition Partner / Specialist |
| **Tier 1E** | **Sourcers & People Operations** | **1250** | **1265** | Lead Sourcer, Talent Sourcer, HRBP, People Partner, People Operations |
| **Tier 2A** | **C-Level & Founders** | **1150** | **1165** | Founder, Co-Founder, CEO, CTO, COO, Chief Product Officer |
| **Tier 2B** | **Product Executives** | **1050** | **1065** | VP of Product, Head of Product, Director of Product |
| **Tier 2C** | **Senior & Lead Product Managers** | **950** | **965** | Principal PM, Group PM, Lead PM, Senior Product Manager, Technical PM |
| **Tier 2D** | **Product Managers** | **850** | **865** | Product Manager, Product Lead, Associate PM |
| **Tier 3A** | **Engineering Directors & VPs** | **780** | **795** | VP of Engineering, Head of Engineering, Director of Engineering |
| **Tier 3B** | **Engineering Managers** | **720** | **735** | Senior Engineering Manager, Engineering Manager, Software Development Manager |
| **Tier 3C** | **Architects & Staff/Principal Engineers** | **650** | **665** | Chief/Principal Architect, Staff Engineer, Principal Engineer, Fellow |
| **Tier 3D** | **Senior Software Engineers** | **580** | **595** | Senior Software Engineer, Senior Developer, Lead Developer |
| **Tier 3E** | **Software Engineers** | **450** | **465** | Software Engineer, Developer, Full Stack, ML Engineer |
| **Tier 4** | **Other Verified Employees** | **200** | **215** | Other active company employees |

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
