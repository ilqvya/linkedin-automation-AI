---
name: linkedin-employee-scanner
description: Guides searching, scanning, and hierarchical sorting of LinkedIn employees by company name.
---

# Module 2: Company Employee Scanner & Ranker

This module handles targeted multi-query scanning of LinkedIn employees for any specified company name and prioritizes them strictly according to seniority and role type.

## Priority Ranking Hierarchy

The scoring engine evaluates the candidate's headline and current role description according to this strict hierarchy:

| Tier | Role Category | Priority Score | Target Titles |
| :--- | :--- | :--- | :--- |
| **Tier 1** | **Recruiters & HR (Highest Rank First)** | **1000 – 1300** | Head of Talent, VP People, Lead Recruiter, Senior Technical Recruiter, Technical Recruiter, Talent Sourcer |
| **Tier 2** | **Executives & Product Managers** | **800 – 990** | Founder, CEO, CTO, VP of Product, Director of Product, Lead PM, Senior PM, Product Manager |
| **Tier 3** | **Engineering Management & Senior ICs** | **500 – 790** | VP/Director of Engineering, Engineering Manager, Chief/Principal Architect, Staff Engineer, Senior Developer |
| **Tier 4** | **Other Verified Employees** | **200** | Any other verified employee actively at the company |

## Exclusions & Negatives
* **OpenVPN Exclusions**: Hard rule to exclude any profiles mentioning OpenVPN.
* **Alumni / Former Employees**: Profiles with "former", "ex-", or past affiliations are filtered out.
* **Non-relevant Roles**: Students, interns, campus ambassadors, or voice talent are automatically excluded.

## Standalone Usage

```bash
python3 2_scanner/scanner.py "<company_name>" [max_candidates]
```

### Example:
```bash
python3 2_scanner/scanner.py "Mozilla" 50
```

Outputs the ranked results to `data/candidates_<company>.json`.
