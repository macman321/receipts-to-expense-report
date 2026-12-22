# Changelog

## 1.0.0 (2026-12-22)

First public release.

- `SKILL.md`: the agent workflow, from trip facts to a reviewed claim. Never submits anything.
- `scripts/find_receipts.py`: read-only receipt search across any number of mailboxes in one run.
  - Mailbox types: `imap` (Gmail, iCloud, Yahoo, Fastmail, Outlook.com, any host), `graph` (Microsoft 365 /
    Outlook through Microsoft Graph, device-code sign-in, `Mail.Read` only), and `folder` (`.eml`, `.mbox`,
    PDFs, phone photos, `.zip`).
  - One mailboxes file, YAML or JSON. Passwords come only from environment variables named in the file;
    the script refuses a file with a secret in it.
  - Duplicates across mailboxes are merged (Message-ID, then merchant + date + amount, then identical
    files) and every receipt is tagged with the mailboxes it was found in.
  - Gmail's *All Mail* is found automatically in any language. A refused login is never retried.
  - Safe zip extraction: no absolute paths, `..` or symlinks; file count and size limits.
  - `--list-mailboxes`, `--only`, `--folder`, `--city`, `--booked-from`, `--extra-senders`, `--env-file`.
- `scripts/build_claim.py`: `claim.json` to `claim.csv` + `summary.md`, with validation, duplicate and
  missing-file warnings, and your own category labels and codes.
- Fictional sample mail for a 10-second demo with three mailboxes.
- pytest suite (fake IMAP server, mocked Graph, zips, dedupe, config) and GitHub Actions on Python 3.9 to 3.13.
