---
name: linkedin-debug-browser
description: Guides launching, isolating, and validating a Chromium/Brave debug browser over CDP for LinkedIn automation.
---

# Module 1: Isolated Debug Browser

This module provides a standalone environment for controlling LinkedIn without interfering with personal browsing.

## Core Principles

1. **Total Profile Isolation**:
   - Uses a dedicated user data directory: `~/.linkedin-automation-brave-profile`.
   - Your personal browser history, logins, extensions, and cache remain 100% untouched.
2. **Visual & Process Separation**:
   - Uses Brave Browser so it does not collide with Google Chrome in the macOS Dock or share process locks.
3. **Direct CDP Control**:
   - Runs with `--remote-debugging-port=9222`.
   - Allows Python scripts to communicate directly with browser tabs over WebSockets.

## How to Run

From the repository root or `1_browser/` directory:

```bash
python3 1_browser/launch.py
```

### What `launch.py` Does Automatically:
1. **Checks Browser Installation**: Confirms Brave Browser is installed at `/Applications/Brave Browser.app`.
2. **Checks Port 9222**: If already open, attaches to it; otherwise spawns Brave with:
   - `--remote-debugging-port=9222`
   - `--user-data-dir=$HOME/.linkedin-automation-brave-profile`
   - `--no-first-run --no-default-browser-check`
3. **CDP Handshake**: Tests `http://127.0.0.1:9222/json/version` until ready.
4. **Login Verification**:
   - Opens LinkedIn (`https://www.linkedin.com/feed/`).
   - If not logged in, asks you in the terminal to sign in manually, and waits until you're in.
5. **Readiness Checklist**:
   - [x] Feed / Home page access
   - [x] User Profile identity access
   - [x] Sent Invitations dashboard (`/mynetwork/invitation-manager/sent/`)
   - [x] People Search page (`/search/results/people/`)

Once all checks pass, the environment is confirmed ready for Module 2 (Scanner).
