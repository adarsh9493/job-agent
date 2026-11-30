---
name: portal-login
description: Use when creating or logging in to career-portal accounts. Handle password resets and portal OTPs, reuse sessions, and store shared credentials in the vault.
---

# Portal Login

OpenCode is the only harness; the orchestrator is the primary agent.

**Goal:** get authenticated on a company's career portal so `application-fill` can proceed. Used only for jobs whose per-job choice is `Agent applies`. The orchestrator performs the login in the single visible browser page; the `feedback` sub-agent handles narrow portal mail, and `data` owns tracking writes.

## Inputs

- `data/profile/profile.json` — legal name, job email.
- `data/profile/answers-bank.json`.
- `data/vault/credentials.txt` — existing shared credentials.
- Narrow mail queries for OTPs and reset links (portal sender domain + recent since-date).

## Steps

1. **Check the vault before any password reset.** Run `python scripts/runtime/creds.py get --domain <tenant-or-portal>`; it always masks the password and applies portal-specific Workday credentials before the shared fallback. Never reveal a password in tool output or pass it as a tool argument. If secure password entry is unavailable, ask the user to enter it manually.
2. **Try the existing login first** using the saved portal-specific or shared credential. Use "Forgot password" only if the matching credential is absent or the portal explicitly rejects the attempted password as invalid. A stale application page, signed-out session, timeout, or generic portal error is not proof the password is wrong.
3. If no account exists, **create one** with the user's job email.
4. If the account exists but no usable saved password is available, use "Forgot password" and reset it to the shared password. Update the vault only after the reset succeeds, by piping the value to `python scripts/runtime/creds.py set --key <credential-key> --password-stdin`; never put the password on the command line.
5. Handle email verification / OTP through `feedback`: one portal domain plus a recent date window; read only the link or OTP (`AGENTS.md` rule 2). Never open, summarize, or quote other mail.
6. **PASSWORD_MODE = shared.** Use one password for **all** portal accounts (never the user's email password). For a new account, `python scripts/runtime/creds.py new --key <portal-key> --username <job-email>` generates and stores a strong password without printing it. Do not reset a working saved password merely to make accounts match; update only through recovery when the saved password is absent or explicitly rejected.
7. Record portal, URL, username, and date in the vault using the documented portal-row format. `python scripts/runtime/creds.py list` shows accounts without secrets. **Never print a password in chat, tool output, logs, or screenshots.** Do not take a browser snapshot while a password is visible in an input, and do not paste a password if the browser tool may echo field values; if secure entry cannot be guaranteed, ask the user to enter it manually. Restrict the file to the owner (chmod 700 on POSIX; owner-only ACL on Windows).
8. **Reuse the session:** keep the logged-in page for other roles at the same company. Navigate that same page rather than opening another; if unreliable, use the persistent browser profile's cookies.

## Rules

- Clear the consent/cookie banner with a real click before touching the form (`AGENTS.md` rule 8); re-check after fresh navigation.
- One account per portal; one visible page only.
- Never store credentials in the tracking data, UI, or tool configuration.

## Outputs

- Authenticated session; `data/vault/credentials.txt` updated.
