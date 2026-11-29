---
name: linkedin-verified-connector
description: Double-verified connection loop reading from and updating ~/.linkedscript/<company>_employees.txt live.
---

# Module 3: Double-Verified Auto-Connector from Persistent Cache

This module reads `~/.linkedscript/<company_name>_employees.txt`, connects to top candidates whose status is `PENDING`, and writes status updates directly to the 4th column of the cache file in real time.

## 4th Column Status Lifecycle

* **`PENDING`**: Candidate is queued for invitation.
* **`CONNECTED`**: Invite sent and double-verified in Sent Invitations dashboard.
* **`ALREADY_CONTACT`**: Candidate is already in your contacts (skipped without advancing quota).
* **`SKIPPED_EMAIL`**: Candidate requires private email address (skipped without advancing quota).

## Rules & Safeguards

1. **Sent Dashboard Verification**: Navigates to `/mynetwork/invitation-manager/sent/` after each invite. Aborts immediately if not verified.
2. **Anti-Bot Cadence**: 1 minute (60s) base + 1 to 2 minutes random timeout with millisecond precision (`round(60.0 + random.uniform(60.0, 120.0), 3)`).
3. **No Notes**: Plain connection requests only ("Send without a note").
4. **Auto-Dismiss Email Gates**: Closes email modal and skips candidate.
5. **Atomic Cache Updates**: Writes changes back to `~/.linkedscript/<company>_employees.txt` after each candidate.
