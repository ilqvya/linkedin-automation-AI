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
4. **Strict Single Window & Single Tab Safeguard**:
   - **Clean Run At Startup**: If any existing Brave automation process or session is alive, the script automatically terminates it to ensure every execution begins with a completely fresh, clean run (1 window, 1 tab, 0 stale tabs).
   - **In the middle of execution**: If extra tabs or popups open (e.g., auth popups or stray links), the script automatically prunes all extra tabs immediately via CDP, keeping only the primary tab. If pruning fails, it restarts the browser to maintain clean state.

## How to Run

From the repository root or `1_browser/` directory:

```bash
python3 1_browser/launch.py
```

### What `launch.py` Does Automatically:
1. **Checks Browser Installation**: Confirms Brave Browser is installed at `/Applications/Brave Browser.app`. If missing, prints the exact command: `brew install --cask brave-browser`.
2. **Clean Run Guarantee**: Terminates any lingering Brave automation processes/ports to start fresh. Spawns Brave with:
   - `--remote-debugging-port=9222`
   - `--user-data-dir=$HOME/.linkedin-automation-brave-profile`
   - `--no-first-run --no-default-browser-check`
3. **CDP Handshake**: Tests `http://127.0.0.1:9222/json/version` until responsive.
4. **Login Verification**:
   - Opens LinkedIn (`https://www.linkedin.com/feed/`).
   - If **not logged in**: displays clear instructions to log into LinkedIn in the opened Brave window, keeps the window open, and instructs you to re-run `python3 1_browser/launch.py`.
   - If **logged in**: proceeds immediately to the readiness checklist.
5. **Readiness Checklist**:
   - [x] Feed / Home page access
   - [x] User Profile identity access
   - [x] Sent Invitations dashboard (`/mynetwork/invitation-manager/sent/`)
   - [x] People Search page (`/search/results/people/`)

Once all checks pass, the environment is confirmed ready for Module 2 (Scanner).
