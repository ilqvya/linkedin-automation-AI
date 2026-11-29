---
name: linkedin-verified-connector
description: Automated double-verified LinkedIn invitation sender with anti-bot randomized timing and sent-list verification.
---

# Module 3: Double-Verified Auto-Connector

This module takes a list of pre-scanned and ranked candidates, sends connection invitations without notes, verifies that each invite landed in LinkedIn's Sent Invitations dashboard, and spaces requests out with human-like randomized delays.

## Operating Rules

1. **Mandatory Double-Verification**:
   - Immediately after sending an invite, navigates to `https://www.linkedin.com/mynetwork/invitation-manager/sent/`.
   - Confirms the candidate's name appears in the sent dashboard.
   - If not verified, logs a critical error and aborts immediately.
2. **Anti-Bot Cadence**:
   - Delay between connections: **1 minute (60s) base + 1 to 2 minutes random timeout**, calculated with millisecond precision (e.g. `147.283s`).
   - Countdown timer displayed in terminal logs.
3. **Email Challenge Handling**:
   - If a member's privacy settings require entering an email address, the script automatically logs and skips the profile.
4. **Zero-Note Rule**:
   - Always sends plain connection requests ("Send without a note").
5. **Weekly Limit Guard**:
   - Detects LinkedIn weekly limit notices and halts immediately to preserve account safety.

## Standalone Usage

```bash
python3 3_connector/connector.py <candidates_json_file> [count]
```

### Example:
```bash
python3 3_connector/connector.py data/candidates_shopify.json 15
```
