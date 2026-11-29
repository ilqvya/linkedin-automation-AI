---
name: linkedin-verified-connector
description: Double-verified connection loop reading from and updating ~/.linkedscript/<company>_employees.txt live.
---

# Module 3: Double-Verified Auto-Connector from Persistent Cache

This module reads `~/.linkedscript/<company_name>_employees.txt`, connects to top candidates whose status is `PENDING`, and writes status updates directly to the 4th column of the cache file in real time.

## 4th Column Status Lifecycle

* **`PENDING`**: Candidate is queued for invitation.
* **`CONNECTED`**: Invite sent and double-verified in Sent Invitations dashboard.
* **`ALREADY_CONTACT`**: Candidate is already in your contacts or has a pending invite (skipped without advancing quota).
* **`SKIPPED_EMAIL`**: Candidate requires private email address (skipped without advancing quota).
* **`SKIPPED_NO_CONNECT`**: Candidate has a Follow-only / restricted profile with no Connect option (skipped without advancing quota).

## Rules & Safeguards

1. **Sent Dashboard Verification (Vanity Slug + Full Name)**: Navigates to `/mynetwork/invitation-manager/sent/` after each invite and polls for React hydration. Matches the candidate's unique `/in/<vanity>` link or full first+last name. Aborts immediately if a clicked invite fails to appear.
2. **Top-Card Scoped Profile Fallback**: When falling back from `/preload/custom-invite/` to a profile page, strictly scopes button queries to the main profile top card (`main section:first-of-type`) so it never clicks "Connect" on strangers in the "People also viewed" sidebar, and properly opens the `"More"` dropdown menu for Creator Mode profiles.
3. **Anti-Bot Cadence**: 1 minute (60s) base + 1 to 2 minutes random timeout with millisecond precision (`round(60.0 + random.uniform(60.0, 120.0), 3)`).
4. **No Notes**: Plain connection requests only ("Send without a note").
5. **Atomic Cache Updates**: Writes changes back to `~/.linkedscript/<company>_employees.txt` atomically via `.tmp` rename after each candidate.
