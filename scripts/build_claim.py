#!/usr/bin/env python3
"""Turn a claim.json of receipt lines into a CSV any expense system can import, plus a summary table.

Usage:
  build_claim.py claim.json [--categories categories.json] [--out DIR] [--no-file-check]

claim.json:
  {"title": str, "date": "YYYY-MM-DD", "currency": "USD", "traveler": str (optional),
   "lines": [{"date": "YYYY-MM-DD", "category": key, "merchant": str, "description": str,
              "amount": number, "ref": str (optional), "file": path (optional)}]}
categories.json (optional): {"air": {"label": "Air Fare", "code": "TRAVEL-AIR"}, ...}
  If omitted, the category key is used as its own label with no code.

Writes DIR/claim.csv and DIR/summary.md (default DIR: next to claim.json) and prints the summary.
Offline only: no network, no logins. It never submits anything anywhere."""
import argparse, csv, datetime as dt, json, os, sys
from collections import OrderedDict


def die(msg):
    sys.exit("build_claim: " + msg)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("claim")
    ap.add_argument("--categories")
    ap.add_argument("--out")
    ap.add_argument("--no-file-check", action="store_true", help="do not require receipt files to exist")
    a = ap.parse_args()

    spec = json.load(open(a.claim, encoding="utf-8"))
    cats = json.load(open(a.categories, encoding="utf-8")) if a.categories else {}
    base = os.path.dirname(os.path.abspath(a.claim))
    out = a.out or base
    os.makedirs(out, exist_ok=True)
    cur = spec.get("currency", "USD")
    lines = spec.get("lines") or die("claim has no lines")
    problems, warnings = [], []
    rows, seen = [], {}

    for n, ln in enumerate(lines, 1):
        try:
            dt.date.fromisoformat(ln["date"])
        except Exception:
            problems.append(f"line {n}: date must be YYYY-MM-DD")
        try:
            amt = round(float(ln["amount"]), 2)
        except Exception:
            problems.append(f"line {n}: amount must be a number")
            continue
        if amt <= 0:
            problems.append(f"line {n}: amount must be positive")
        key = ln.get("category", "")
        if cats and key not in cats:
            problems.append(f"line {n}: category '{key}' not in categories file ({', '.join(cats)})")
        c = cats.get(key, {})
        f = ln.get("file", "")
        if f and not a.no_file_check:
            p = f if os.path.isabs(f) else os.path.join(base, f)
            if not os.path.isfile(p):
                warnings.append(f"line {n}: receipt file not found: {f}")
        elif not f:
            warnings.append(f"line {n}: no receipt file attached")
        dup = (ln.get("date"), ln.get("merchant", ""), amt)
        if dup in seen:
            warnings.append(f"line {n}: looks like a duplicate of line {seen[dup]} (same date, merchant, amount)")
        seen.setdefault(dup, n)
        rows.append({"Date": ln.get("date", ""), "Category": c.get("label", key), "CategoryCode": c.get("code", ""),
                     "Merchant": ln.get("merchant", ""), "Description": ln.get("description", ""),
                     "Amount": f"{amt:.2f}", "Currency": cur, "Reference": ln.get("ref", ""), "ReceiptFile": f,
                     "_amt": amt})
    if problems:
        die("fix these first:\n  " + "\n  ".join(problems))

    rows.sort(key=lambda r: r["Date"])
    fields = ["Date", "Category", "CategoryCode", "Merchant", "Description", "Amount", "Currency", "Reference", "ReceiptFile"]
    csv_path = os.path.join(out, "claim.csv")
    with open(csv_path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    by_cat = OrderedDict()
    for r in rows:
        by_cat[r["Category"]] = round(by_cat.get(r["Category"], 0) + r["_amt"], 2)
    total = round(sum(r["_amt"] for r in rows), 2)
    md = [f"# {spec.get('title', 'Expense claim')}", ""]
    if spec.get("traveler"):
        md.append(f"Traveler: {spec['traveler']}  ")
    md.append(f"Claim date: {spec.get('date', '')}  Currency: {cur}")
    md += ["", "| # | Date | Category | Merchant | Description | Amount | Ref | File |", "|---|---|---|---|---|---:|---|---|"]
    for i, r in enumerate(rows, 1):
        md.append(f"| {i} | {r['Date']} | {r['Category']} | {r['Merchant']} | {r['Description']} | {r['Amount']} | {r['Reference']} | {os.path.basename(r['ReceiptFile'])} |")
    md += ["", "| Category | Subtotal |", "|---|---:|"]
    md += [f"| {k} | {v:.2f} |" for k, v in by_cat.items()]
    md.append(f"| **Total** | **{total:.2f}** |")
    if warnings:
        md += ["", "Warnings:"] + [f"- {w}" for w in warnings]
    text = "\n".join(md) + "\n"
    with open(os.path.join(out, "summary.md"), "w", encoding="utf-8") as fh:
        fh.write(text)
    print(text)
    print(f"wrote {csv_path} and {os.path.join(out, 'summary.md')} ({len(rows)} lines, total {total:.2f} {cur}). Not submitted anywhere.")


if __name__ == "__main__":
    main()
