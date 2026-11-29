---
name: linkedin-employee-scanner
description: Guides full company employee scanning across multiple pages and hierarchical seniority ranking.
---

# Module 2: Full Company Employee Scanner & Smart Seniority Ranker

This module handles exhaustive multi-page scanning of LinkedIn employees for any specified company name and prioritizes them strictly according to seniority and role type.

## Smart Seniority Scoring Hierarchy

| Tier | Role Category | Priority Score | Target Titles |
| :--- | :--- | :--- | :--- |
| **Tier 1A** | **Executive Talent Leaders** | **1800 – 2000** | Head of Talent, VP People, CPO, Director of Talent Acquisition, Global Head of Talent |
| **Tier 1B** | **Lead & Staff Recruiters** | **1650 – 1790** | Principal Recruiter, Lead Recruiter, Staff Recruiter, Talent Acquisition Lead |
| **Tier 1C** | **Senior Technical & Senior Recruiters** | **1500 – 1640** | Senior Technical Recruiter, Sr. Technical Recruiter, Senior Recruiter, Senior Talent Partner |
| **Tier 1D** | **Technical Recruiters & Recruiters** | **1350 – 1490** | Technical Recruiter, Recruiter, Talent Acquisition Partner, Talent Acquisition Specialist |
| **Tier 1E** | **Sourcers & People Operations** | **1200 – 1340** | Lead Sourcer, Senior Talent Sourcer, Sourcer, HRBP, People Operations |
| **Tier 2A** | **C-Level & Founders** | **1100 – 1190** | Founder, Co-Founder, CEO, CTO, CIO, Chief Product Officer |
| **Tier 2B** | **Product Executives** | **1000 – 1090** | VP of Product, Head of Product, Director of Product |
| **Tier 2C** | **Senior & Lead Product Managers** | **900 – 990** | Principal PM, Group PM, Lead PM, Senior Product Manager, Technical PM |
| **Tier 2D** | **Product Managers** | **800 – 890** | Product Manager, Associate PM |
| **Tier 3A** | **Engineering Directors & VPs** | **730 – 790** | VP of Engineering, Head of Engineering, Director of Engineering |
| **Tier 3B** | **Engineering Managers** | **660 – 720** | Senior Engineering Manager, Engineering Manager, Software Development Manager |
| **Tier 3C** | **Architects & Staff/Principal Engineers** | **600 – 650** | Chief/Principal Architect, Staff Engineer, Principal Engineer |
| **Tier 3D** | **Senior Software Engineers** | **500 – 590** | Senior Software Engineer, Senior Developer, Senior Backend/Frontend |
| **Tier 3E** | **Software Engineers** | **400 – 490** | Software Engineer, Developer, Full Stack |
| **Tier 4** | **Other Verified Employees** | **200** | Other verified company employees |

## Multi-Page Exhaustive Scanning

* Continuously queries: Recruiters, Talent Acquisition, Technical Recruiters, Head of Talent, Sourcers, Product Managers, Product Directors, Executives, Engineering Managers, Engineering Directors, Architects, Senior Developers, and General Employees.
* Iterates pages dynamically until results are exhausted.
* Dumps raw progress to `/tmp/`, sorts by score, and atomically stores into `~/.linkedscript/<company>_employees.txt`.
