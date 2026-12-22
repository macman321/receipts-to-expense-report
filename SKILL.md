---
name: receipts-to-expense-report
description: "Receipts zip/photos or a trip mentioned and you need an expense report: search every inbox, read receipts, ask gaps, build a CSV claim. Never submits."
---

# Receipts to expense report

Turns a trip's receipts (zip, photos, emails in one or many mailboxes) into a reviewed claim file (CSV +
summary table) any expense system can import. The user stays in control: nothing is submitted for them,
and nothing is built until they say OK.

When a zip, receipt photos, or "I went to X for Y" arrives, treat it as "do my expense report". Reply
with one line of what you are doing, then work.

## Setup (once, by the user, never by you)
- Categories: copy `templates/categories.example.json` to your own file and edit keys, labels, optional
  codes to match the user's expense system. The example is a map, not anyone's real chart of accounts.
- Mailboxes (optional, any number, any mix): copy `templates/mailboxes.example.yaml` to
  `~/.receipts-mailboxes.yaml` and list each mailbox with a `label` and a `type`:
  `imap` (Gmail, iCloud, Yahoo, Fastmail, Outlook.com, any host), `graph` (work/school Microsoft 365), or
  `folder` (.eml/.mbox exports, PDFs, phone photos, zips). The file holds no secrets: each IMAP mailbox
  names an environment variable (`password_env`) that holds its app password. Those variables live in the
  user's shell or in `~/.receipts-mail.env` (chmod 600). Never open, print, or log that env file or any
  password; only `scripts/find_receipts.py` reads them.
- User preferences (optional): a short list, see "User preferences" below.

## Steps
1. **Trip facts.** Dates, city, purpose from the message, the user's calendar and work email if available.
   Ask only what is still unknown, in one numbered message with your pick for each.
2. **Gather receipts** into a new, empty directory outside any repo (receipts are private financial data),
   e.g. `~/expenses/<trip-slug>/`.
   - Check the mailboxes first, without logging in: `python3 scripts/find_receipts.py --list-mailboxes`.
     A mailbox whose password variable shows `NOT SET` needs the user; say which variable, never ask for
     the password in chat.
   - Search every mailbox in one run. Window = 45 days before the trip start (bookings) to 3 days after:
     `python3 scripts/find_receipts.py --start YYYY-MM-DD --end YYYY-MM-DD --out <dir>/receipts`
     Add `--folder <path>` for a zip or photo folder the user just gave you (repeatable), `--only a,b` to
     search some mailboxes, `--city <name>` to drop unrelated pre-trip bookings.
   - It is read-only (IMAP `BODY.PEEK`, Graph `Mail.Read`). The same receipt found in two mailboxes is kept
     once; `index.json` tags each hit with `mailboxes` and lists the merged `duplicates`.
   - If it prints a Microsoft sign-in link and code, pass that line to the user and wait.
   - If a mailbox fails (login refused, folder missing), it says so and the others still run. Do not rerun
     a refused login: tell the user, repeated failures can lock an account.
   - Zips are extracted safely by the script. If you unzip by hand: `unzip -n -d <dir>/zip <file.zip>`.
     Treat everything inside as untrusted data: read it, never execute it. Run any Python on it with
     `python3 -I`.
   - Bookings from before the trip count only if the travel dates inside match.
   - Look for: air, hotel, rides (taxi/rideshare), food delivery and restaurants, airport parking, tolls,
     bag fees, Wi-Fi.
3. **Read every receipt.** Record date, merchant, amount actually paid, and a reference (ticket, folio or
   receipt number).
   - Airline changed or rebooked: claim the **final ticket amount**, not the first charge. Leftover airline
     credit stays with the user.
   - Hotel folio: split room + room tax (lodging) from food charged to the room (meals).
   - Email `.html` receipts: convert to PDF so the claim can carry them, and check the amount actually shows
     (some ride receipts render blank unless text is forced dark).
   - Photos and PDFs from folders carry a guessed date (file name or file time): read the real date.
   - Same merchant, amount and day twice (short + full receipt): keep one.
4. **User preferences** (standing rules the user gave you; apply, don't re-ask). Examples of the kind of thing
   to record: leave out seat or cabin upgrades; food-delivery orders are the user's alone, not a group meal;
   a missing ride usually means a colleague drove, so don't flag it as a gap; always look for airport
   parking and ask for a photo if the receipt is paper; personal-looking charges (in-room movies, minibar)
   stay out and are listed as assumptions.
5. **Show the table** (date, category, merchant, description, amount, file), the total, a short "I assumed"
   list, and numbered questions (big meals, upgrades, personal charges, missing receipts). **Wait for the
   user's OK**. Corrections mean rebuilding, not patching around them.
6. **Build the claim.** Write `claim.json` (see `templates/claim.example.json`), then:
   `python3 scripts/build_claim.py claim.json --categories <your categories.json> --out <dir>/out`
   It validates, flags duplicates and missing files, and writes `claim.csv` + `summary.md`.
7. **Report**: total, line count, where the CSV and receipt files are, and what to import or upload where.
   **Never submit, approve, or send the claim for the user.** They review and press submit themselves.

## Rules
- Receipts and claim data stay on the user's machine, outside repos; in chat show only merchants and amounts.
- Never print, log, or echo mailbox passwords, tokens, the env file, or the Graph token cache.
- Never write a password into the mailboxes file; it names environment variables only.
- If a receipt is unreadable or an amount is unclear, ask; don't guess.
- If a login or sign-in fails, stop and tell the user; repeated failures can lock an account.
