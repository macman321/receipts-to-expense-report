<p align="center">
  <img src="docs/banner.svg" alt="receipts-to-expense-report: receipts from Gmail, iCloud, Outlook, IMAP, phone photos and zips become one reviewed claim.csv" width="100%">
</p>

<p align="center">
  <a href="LICENSE"><img alt="License: MIT" src="https://img.shields.io/badge/license-MIT-22c55e"></a>
  <img alt="Python 3.9+" src="https://img.shields.io/badge/python-3.9%2B-3776ab?logo=python&amp;logoColor=white">
  <img alt="No dependencies" src="https://img.shields.io/badge/dependencies-none-0ea5e9">
  <a href="https://skills.sh/macman321/receipts-to-expense-report"><img alt="Install with skills.sh" src="https://img.shields.io/badge/skills.sh-npx%20skills%20add-111827"></a>
  <a href="https://github.com/macman321/receipts-to-expense-report/actions/workflows/tests.yml"><img alt="Tests" src="https://github.com/macman321/receipts-to-expense-report/actions/workflows/tests.yml/badge.svg"></a>
</p>

# receipts-to-expense-report

**An agent skill that does the boring part of an expense report.** Give your agent a trip ("I was in
Springfield May 4 to 6 for a client visit"), a zip of receipts or a few phone photos. It searches every
mailbox you keep receipts in, reads each receipt, shows you one table with its questions, waits for your OK,
and writes a `claim.csv` that almost any expense system can import.

It never submits anything. You review the claim and press submit yourself.

Works with [Claude Code](https://docs.anthropic.com/en/docs/claude-code), [OpenClaw](https://github.com/openclaw/openclaw)
and any agent that reads `SKILL.md` skills. The two helper scripts are plain Python 3.9+ with no
dependencies.

**Contents:** [What it does](#what-it-does-in-30-seconds) ·
[Quick start](#quick-start) · [Try it with sample data](#try-it-in-10-seconds-no-accounts-needed) ·
[Mailboxes](#connect-your-mailboxes) · [Example output](#example-output) · [Privacy](#privacy-and-safety) ·
[FAQ](#faq) · [Troubleshooting](#troubleshooting) · [Contributing](#contributing)

## What it does in 30 seconds

- **Searches all your inboxes at once.** Most people keep receipts in personal email, often in two or three
  accounts. List them all: Gmail, iCloud, Yahoo, Fastmail, Outlook.com, any IMAP host, work or school
  Microsoft 365 through Microsoft Graph, and local folders of `.eml`/`.mbox` exports, PDFs, phone photos and
  zips. One run searches every one of them.
- **Keeps one copy of each receipt.** A ride receipt that landed in your personal and your work inbox shows up
  once, tagged with both mailbox names. It matches on Message-ID, then merchant + date + amount, then
  identical files.
- **Reads receipts like a careful person would.** Final airline fare after changes (not the first charge),
  hotel folio split into room + tax versus food, rides, meals, parking, tolls, bag fees, Wi-Fi.
- **Asks before it builds.** You get a table, a total, what it assumed, and numbered questions. Nothing is
  written until you say OK.
- **Writes a clean claim.** `claim.csv` (date, category, code, merchant, description, amount, currency,
  reference, receipt file) and a `summary.md` with subtotals. Your own category names and codes.
- **Read-only and local.** Mail is read with IMAP `BODY.PEEK` (nothing is marked read) or Graph `Mail.Read`.
  Receipts stay on your machine.

```mermaid
%%{init: {"flowchart": {"wrappingWidth": 320, "nodeSpacing": 28, "rankSpacing": 34}}}%%
flowchart TB
    T(["You: 'Springfield trip, May 4-6' · or a zip · or photos"]) --> F
    subgraph F ["find_receipts.py · read-only · every mailbox in one run"]
        direction LR
        G["Gmail · iCloud · Yahoo · any IMAP"] ~~~ M["Microsoft 365 (Graph)"] ~~~ L["Folders: .eml .mbox PDF photos .zip"]
    end
    F --> D["One copy per receipt, tagged with its mailboxes"]
    D --> R["Agent reads every receipt: final fares, folio split"]
    R --> Q{"Table + questions. OK?"}
    Q -- corrections --> R
    Q -- OK --> B["build_claim.py → claim.csv + summary.md"]
    B --> U(["You import it and press submit yourself"])
```

## Quick start

### With skills.sh (any agent)

```sh
npx skills add macman321/receipts-to-expense-report
```

It asks which of your agents to install it for (Claude Code, OpenClaw, Codex, Cursor and others). Add
`-g` to install it for your user instead of the current project.

### By hand

The skill is this folder. Put it where your agent looks for skills:

| Agent | Command |
| --- | --- |
| Claude Code | `git clone https://github.com/macman321/receipts-to-expense-report ~/.claude/skills/receipts-to-expense-report` |
| OpenClaw | `openclaw skills install git:macman321/receipts-to-expense-report` |
| Other agents (`.agents/skills`) | `git clone https://github.com/macman321/receipts-to-expense-report ~/.agents/skills/receipts-to-expense-report` |

### Then

1. Copy your categories: `cp templates/categories.example.json ~/.receipts-categories.json` and rename the
   keys, labels and codes to match your expense system.
2. Optional: [connect your mailboxes](#connect-your-mailboxes).
3. Ask your agent: *"Do my expense report for the Springfield trip, May 4 to 6"*, or drop a zip of receipts
   into the chat.

## Try it in 10 seconds (no accounts needed)

The repository ships fictional sample mail for three "mailboxes": a personal inbox, a work inbox and a
folder of phone photos with a zip. Some receipts are in two places on purpose.

```sh
git clone https://github.com/macman321/receipts-to-expense-report
cd receipts-to-expense-report
python3 scripts/find_receipts.py --mailboxes examples/mailboxes.demo.yaml \
    --start 2026-05-04 --end 2026-05-06 --out /tmp/r2er-demo
```

You get the table below, the receipts as files in `/tmp/r2er-demo`, and `index.json` for the agent.

## Example output

**1. The search** (from the sample data above): 8 hits in three mailboxes, 3 duplicates merged, the promo
email ignored.

| date | kind | amount | mailbox(es) | from | why it was merged |
| --- | --- | ---: | --- | --- | --- |
| 2026‑03‑28 | airfare | 312.40 | personal | Example Airlines | booked before the trip, kept because it is a flight |
| 2026‑05‑04 | ground | 38.75 | personal, work | Example Rides | same Message-ID in both inboxes |
| 2026‑05‑04 | meal | 27.10 | personal, work | Sample Diner | same merchant, date and amount |
| 2026‑05‑06 | hotel | 303.50 | work, phone | Sample Hotel Springfield | folio PDF identical to the one in the zip |
| 2026‑05‑06 | ground | ? | phone | parking photo | photo; the agent reads the amount |

**2. The claim** the agent proposes after reading the receipts, and builds after your OK
(`templates/claim.example.json` → `build_claim.py`):

| # | Date | Category | Merchant | Description | Amount |
| ---: | --- | --- | --- | --- | ---: |
| 1 | 2026‑05‑04 | Air Fare | Example Airlines | Round trip ORD-SPI, final ticket total | 312.40 |
| 2 | 2026‑05‑04 | Ground Transportation | Example Rides | Airport to hotel | 38.75 |
| 3 | 2026‑05‑04 | Meals | Sample Diner | Dinner (traveler only) | 27.10 |
| 4 | 2026‑05‑06 | Lodging | Sample Hotel | 2 nights room + room tax (food split out) | 289.00 |
| 5 | 2026‑05‑06 | Meals | Sample Hotel | Breakfast charged to room (from folio) | 14.50 |
| 6 | 2026‑05‑06 | Ground Transportation | Sample Airport Parking | Parking, 3 days | 54.00 |
| | | | | **Total USD** | **735.75** |

Note line 4 and 5: the folio total was 303.50, and the agent split the breakfast out as a meal.

`claim.csv` columns: `Date, Category, CategoryCode, Merchant, Description, Amount, Currency, Reference,
ReceiptFile`.

## Connect your mailboxes

All mailboxes live in one file, `~/.receipts-mailboxes.yaml` (JSON works too). Each entry has a `label`
(your name for it, shown on every hit) and a `type`:

| type | for | needs |
| --- | --- | --- |
| `imap` | Gmail, iCloud, Yahoo, Fastmail, Outlook.com, any IMAP host | host, user, an app password in an environment variable |
| `graph` | Work or school Microsoft 365 / Outlook (and Outlook.com) | a free app registration id in `GRAPH_CLIENT_ID`, one browser sign-in |
| `folder` | `.eml` / `.mbox` exports, PDFs, phone photos, `.zip` files | a path |

**The file holds no secrets.** An IMAP entry names an environment variable (`password_env`), and the
password lives in that variable. The script refuses to run if it finds a `password`, `token` or `secret`
field in the file, and it never prints a password.

### One mailbox

```yaml
# ~/.receipts-mailboxes.yaml
mailboxes:
  - label: personal
    type: imap
    host: imap.gmail.com
    user: you@gmail.com
    password_env: RECEIPTS_GMAIL_PASSWORD
```

```sh
export RECEIPTS_GMAIL_PASSWORD='abcdefghijklmnop'   # a Gmail app password, not your Google password
python3 scripts/find_receipts.py --list-mailboxes     # checks the file, logs in nowhere
```

### Three mailboxes (personal Gmail, iCloud, work Outlook)

```yaml
mailboxes:
  - label: personal
    type: imap
    host: imap.gmail.com
    user: you@gmail.com
    password_env: RECEIPTS_GMAIL_PASSWORD

  - label: icloud
    type: imap
    host: imap.mail.me.com
    user: you@icloud.com
    password_env: RECEIPTS_ICLOUD_PASSWORD

  - label: work
    type: graph
    tenant: organizations          # work/school; use consumers for Outlook.com / Hotmail

  - label: phone                   # optional: a folder you drop photos and zips into
    type: folder
    path: ~/Downloads/trip-receipts
```

Keep the variables in your shell, your password manager, or a private file the script reads for you:

```sh
cp templates/mail.example.env ~/.receipts-mail.env && chmod 600 ~/.receipts-mail.env   # then edit it
```

```text
$ python3 scripts/find_receipts.py --list-mailboxes
mailboxes file: /Users/you/.receipts-mailboxes.yaml
  personal         imap   you@gmail.com @ imap.gmail.com:993  password from $RECEIPTS_GMAIL_PASSWORD (set)
  icloud           imap   you@icloud.com @ imap.mail.me.com:993  password from $RECEIPTS_ICLOUD_PASSWORD (set)
  work             graph  Microsoft account, tenant organizations  (sign-in cached in ~/.receipts-graph-work.json)
  phone            folder /Users/you/Downloads/trip-receipts  (match: receipts)
```

Every option (folders to search, ports, `enabled: false`, extra sender domains) is in
[`templates/mailboxes.example.yaml`](templates/mailboxes.example.yaml).

### Command line

```text
find_receipts.py --start YYYY-MM-DD --end YYYY-MM-DD --out DIR [options]

  --mailboxes FILE     mailboxes file (default ~/.receipts-mailboxes.yaml, or $RECEIPTS_MAILBOXES)
  --only a,b           search only these labels
  --folder PATH        also search a local folder (repeatable, no config needed)
  --env-file FILE      KEY=VALUE file with the password variables (default ~/.receipts-mail.env)
  --booked-from DATE   how far back to look for bookings (default: start - 45 days)
  --city NAME          keep pre-trip emails only if they mention this city or airport
  --extra-senders a,b  more sender domains to look for
  --list-mailboxes     show the configured mailboxes and exit (no login)
```

The search window runs from 45 days before the trip (flight and hotel bookings) to 3 days after (late
receipts). Before the trip only flights and hotels count. Output: one file per email (`.html` or `.txt`),
each PDF or image attachment, and `index.json`:

```json
{"mailbox": "personal", "mailboxes": ["personal", "work"], "source_type": "folder",
 "date": "2026-05-04T18:40:00-05:00", "from": "Example Rides <receipts@mail.example-rides.example>",
 "subject": "Your trip receipt for Monday evening", "amounts": ["38.75"], "kind_guess": "ground",
 "files": ["/tmp/r2er-demo/2026-05-04_personal_Your_trip_receipt_for_Monday_evening.html"],
 "duplicates": [{"mailbox": "work", "reason": "same Message-ID", "subject": "Your trip receipt for Monday evening"}]}
```

### Microsoft 365 / Outlook (Graph)

Work and school mailboxes usually have IMAP turned off, so the skill talks to Microsoft Graph instead. It
uses the device-code sign-in: the script prints a link and a short code, you sign in once in your browser,
and it remembers the sign-in in `~/.receipts-graph-<label>.json` (only you can read it). It asks for
`Mail.Read` and nothing else.

You need your own free app registration (a one-time, 5-minute step; no client secret):

1. Open the [Microsoft Entra admin center](https://entra.microsoft.com) → **App registrations** →
   **New registration**.
2. Name it, for example `receipts-to-expense-report`. Under **Supported account types** pick
   *Accounts in any organizational directory* (work/school), or the option that also includes *personal
   Microsoft accounts* if you want Outlook.com / Hotmail too. Leave **Redirect URI** empty. Register.
3. **Authentication** → *Advanced settings* → **Allow public client flows: Yes** → Save.
4. **API permissions** → Add a permission → Microsoft Graph → **Delegated** → `Mail.Read` → Add.
5. On **Overview**, copy the **Application (client) ID** and set it as `GRAPH_CLIENT_ID` (it is an id,
   not a secret).
6. Set `tenant:` in the mailbox entry: `organizations` (work/school), `consumers` (Outlook.com / Hotmail),
   `common` (both), or your organization's tenant id.

Some organizations require an administrator to approve new apps. If sign-in says *"Need admin approval"*,
send your IT team the app name and the one permission (`Mail.Read`, delegated).

## Privacy and safety

- **Read-only.** IMAP folders are opened read-only and fetched with `BODY.PEEK`, so nothing is marked as
  read, moved, flagged or deleted. Graph asks only for `Mail.Read`. The tests check this.
- **Never submits.** The skill writes files. It does not log in to your expense system, and it never
  submits, approves or sends a claim. You do that.
- **Receipts stay local.** Saved receipts and the claim are files on your machine. Keep them outside any git
  repository (`~/expenses/<trip>/` is a good place). This repository's `.gitignore` excludes `receipts/`,
  `out/` and `*.env`.
- **No secrets in config.** Passwords live in environment variables or a `chmod 600` file; the mailboxes
  file only names them. The script refuses a config with a password in it, warns if the env file is readable
  by other users, and never prints a password or token. Use app passwords, never your main password, so you
  can revoke access in one click.
- **Zips and emails are untrusted.** Zips are extracted with checks: no absolute paths, no `..`, no
  symlinks, at most 2,000 files and 500 MB. Nothing inside a zip or an email is ever run.
- **One try per login.** A refused login is reported and not retried, so a typo does not lock your account.
- **No network calls except your mail servers** (and Microsoft's sign-in for Graph). No telemetry.

## FAQ

**Which agents does it work with?** Any agent that loads `SKILL.md` skills: Claude Code, OpenClaw, Codex,
Cursor and the others [skills.sh](https://skills.sh) supports. The scripts also work on their own.

**Does it support my expense system?** It writes a plain CSV with category names *and* codes that you
choose, which covers most systems' import screens (Concur, Expensify, Ramp, Navan, SAP, accounting tools).
Where there is no import, the table and the receipt files make manual entry quick.

**Do I need a mailbox at all?** No. A zip or photos in the chat is enough. Mail search is optional.

**How does it find receipts without reading all my mail?** The server does the filtering: it asks for mail
in the trip window from about 40 known travel senders (airlines, hotels, rides, food delivery, parking,
rental cars) plus any you add, then keeps subjects that look like receipts and drops promotions.

**My airline changed my flight twice. Which amount goes in?** The final ticket amount. The skill tells the
agent to claim what you finally paid, and leftover credit stays with you.

**Can I see what it will search before it logs in?** Yes: `--list-mailboxes`.

**Other currencies?** Set `currency` in `claim.json`. One currency per claim.

**Does it need PyYAML?** No. If PyYAML is installed it is used; otherwise a small built-in reader handles
the mailboxes file. Or write the file as JSON.

## Troubleshooting

**Gmail: "login refused" / `AUTHENTICATIONFAILED`.** Gmail needs an app password: turn on
[2-Step Verification](https://myaccount.google.com/security), then create one at
[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords) and use the 16 letters
without spaces. If the page says app passwords are not available, your Google Workspace admin has turned
them off: export the mail with [Google Takeout](https://takeout.google.com) and point a `folder` mailbox at
the `.mbox` file. You do not need to pick folders: Gmail's *All Mail* is found automatically, in any
language.

**iCloud: login refused.** iCloud Mail needs an app-specific password: [account.apple.com](https://account.apple.com)
→ *Sign-In and Security* → *App-Specific Passwords*. Use your full iCloud address as `user` and host
`imap.mail.me.com`.

**Outlook.com / Hotmail: login refused over IMAP.** Microsoft has been turning off password sign-in for IMAP
on personal Outlook accounts. Use `type: graph` with `tenant: consumers` instead, and pick the account type
that includes personal Microsoft accounts when you register the app.

**Work Outlook / Microsoft 365.** Use `type: graph` ([setup](#microsoft-365--outlook-graph)). Common sign-in
errors: `AADSTS7000218` means *Allow public client flows* is off; *Need admin approval* means IT must approve
the app; `AADSTS50020` or *account does not exist in tenant* means the `tenant` value is wrong (try
`organizations`, or `common`).

**Yahoo / AOL.** Create an app password in *Account security* → *Generate app password*. Hosts:
`imap.mail.yahoo.com`, `imap.aol.com`.

**"environment variable RECEIPTS_... is not set".** Export it in the same terminal the agent runs in, or add
it to `~/.receipts-mail.env`. `--list-mailboxes` shows which ones are set.

**"warning: ... can be read by other users".** Run `chmod 600 ~/.receipts-mail.env`.

**A receipt is missing.** Its sender may not be on the built-in list: add the domain with
`extra_senders:` in the mailboxes file or `--extra-senders`. Check the dates too: bookings older than 45
days need `--booked-from`.

**Too many pre-trip bookings.** Add `--city Springfield` (or the airport code) to keep only bookings that
mention it.

**A photo has the wrong date.** Photos and PDFs from folders get the date in the file name
(`IMG_20260506_...`) or else the file's modified time. The agent reads the real date from the receipt.

## Repository layout

```text
SKILL.md                        the instructions your agent follows
scripts/find_receipts.py        read-only search across all mailboxes, dedupe, index.json
scripts/build_claim.py          claim.json -> claim.csv + summary.md (validates, flags duplicates)
templates/                      mailboxes (YAML/JSON, 1 and 3 mailbox examples), env file, categories, claim
examples/                       fictional sample mail, photos and a zip for the 10-second demo
tests/                          pytest suite: fake IMAP server, mocked Graph, zips, dedupe, config, claim
docs/banner.svg                 the header image
```

## Contributing

Issues and pull requests are welcome, especially new sender domains, receipt subject patterns, and notes on
expense systems' CSV import formats.

```sh
python3 -m pip install pytest
python3 -m pytest -q
```

- Keep both scripts standard-library only and Python 3.9 compatible.
- Any change that touches mail must stay read-only (`readonly=True`, `BODY.PEEK`); the tests check it.
- Use fictional data only in examples and tests (`example.com`, `.example` domains, "Alex Example").
  Never commit real receipts.

## License

[MIT](LICENSE). Not affiliated with Google, Apple, Microsoft, Yahoo, Fastmail or any expense system.
