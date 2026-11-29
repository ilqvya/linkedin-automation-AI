---
name: linkedin-employee-scanner
description: Guides full company employee scanning using LinkedIn currentCompany facet IDs and smart seniority ranking.
---

# Module 2: Full Company Employee Scanner & Smart Seniority Ranker

This module resolves the target company's official LinkedIn `currentCompany` ID (e.g., `784652` for Shopify, `13948` for Mozilla), performs multi-page scanning across role categories, filters out past employees and external agencies, and ranks active employees strictly by their current role seniority.

## Smart Seniority Scoring Hierarchy

| Tier | Role Category | Priority Score | Target Titles |
| :--- | :--- | :--- | :--- |
| **Tier 1A** | **Executive Talent Leaders** | **2000** | Head of Talent, VP People, CPO, Director of Talent Acquisition, Global Head of Talent |
| **Tier 1B** | **Lead & Manager Recruiters** | **1750** | Recruiting Manager, Principal Recruiter, Lead Recruiter, Staff Recruiter, TA Lead |
| **Tier 1C** | **Senior Technical & Senior Recruiters** | **1600** | Senior Technical Recruiter, Sr. Technical Recruiter, Senior Recruiter, Senior Talent Partner |
| **Tier 1D** | **Technical Recruiters & Recruiters** | **1400** | Technical Recruiter, Recruiter, Talent Acquisition Partner, Talent Acquisition Specialist |
| **Tier 1E** | **Sourcers & People Operations** | **1250** | Lead Sourcer, Senior Talent Sourcer, Sourcer, HRBP, People Operations |
| **Tier 2A** | **C-Level & Founders** | **1150** | Founder, Co-Founder, CEO, CTO, COO, Chief Product Officer |
| **Tier 2B** | **Product Executives** | **1050** | VP of Product, Head of Product, Director of Product |
| **Tier 2C** | **Senior & Lead Product Managers** | **950** | Principal PM, Group PM, Lead PM, Senior Product Manager, Technical PM |
| **Tier 2D** | **Product Managers** | **850** | Product Manager, Product Lead, Associate PM |
| **Tier 3A** | **Engineering Directors & VPs** | **780** | VP of Engineering, Head of Engineering, Director of Engineering |
| **Tier 3B** | **Engineering Managers** | **720** | Senior Engineering Manager, Engineering Manager, Software Development Manager |
| **Tier 3C** | **Architects & Staff/Principal Engineers** | **650** | Chief/Principal Architect, Staff Engineer, Principal Engineer, Fellow |
| **Tier 3D** | **Senior Software Engineers** | **580** | Senior Software Engineer, Senior Developer, Lead Developer |
| **Tier 3E** | **Software Engineers** | **450** | Software Engineer, Developer, Full Stack, ML Engineer |
| **Tier 4** | **Other Verified Employees** | **200** | Other verified company employees |

## Safeguards & Filtering
* **Official `currentCompany` Facet Resolution**: Queries `/search/results/companies/` first to extract the official numeric Company ID and lock search results to active employees.
* **Strict Current-Role Scoring**: Evaluates title keywords strictly against `headline` and `Current:` lines—never `Past:` lines or `mutual connection` footers.
* **Rescan Status Preservation**: Preserves existing `CONNECTED`, `ALREADY_CONTACT`, `SKIPPED_EMAIL`, and `SKIPPED_NO_CONNECT` statuses when `--rescan` is run.
* **Humanized Anti-Bot Pagination**: Randomized dwell times, variable scroll steps, and automatic 10–16s breathers every 15 pages.
