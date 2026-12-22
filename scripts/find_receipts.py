#!/usr/bin/env python3
"""Find a trip's receipts across all your mailboxes (read-only) and save them as files.

Searches any number of mailboxes in one run, of any mix:
  imap    Gmail, iCloud, Yahoo, Fastmail, Outlook.com, any IMAP host (app passwords)
  graph   Microsoft 365 / Outlook via Microsoft Graph (device-code sign-in, Mail.Read only)
  folder  a local folder of .eml / .mbox exports, PDFs, phone photos and .zip files

Usage:
  find_receipts.py --start 2026-05-04 --end 2026-05-06 --out ~/expenses/springfield/receipts
  find_receipts.py --start ... --end ... --out ... --mailboxes ~/.receipts-mailboxes.yaml --only personal,work
  find_receipts.py --start ... --end ... --out ... --folder ~/Downloads/trip-photos     (no config needed)
  find_receipts.py --list-mailboxes                                                     (check config, no login)

Mailboxes file (YAML or JSON), default ~/.receipts-mailboxes.yaml (or .yml / .json), or RECEIPTS_MAILBOXES:
  mailboxes:
    - label: personal
      type: imap
      host: imap.gmail.com
      user: you@gmail.com
      password_env: RECEIPTS_GMAIL_PASSWORD     # the NAME of an environment variable, never the password
    - label: work
      type: graph
      client_id_env: GRAPH_CLIENT_ID            # your Azure app registration id (see README)
      tenant: organizations
    - label: phone-photos
      type: folder
      path: ~/Downloads/trip-receipts
See templates/mailboxes.example.yaml for every option.

Passwords come only from environment variables. For convenience they may also sit in a KEY=VALUE file
(default ~/.receipts-mail.env, chmod 600, or --env-file); real environment variables win.
This script never prints, logs or saves a password or token value.

Window: --booked-from (default: start - 45 days) up to end + 3 days. Hits before the trip are kept only if
they look like bookings (air/hotel). PDFs and photos in local folders are always kept.

Duplicates: the same receipt found in two mailboxes is kept once and tagged with every mailbox it was in.
Match order: Message-ID, then merchant + date + amount (only across different mailboxes), then identical files.

Output: <out>/<date>_<mailbox>_<subject>.html|.txt plus original PDF/image attachments, and <out>/index.json:
  [{"mailbox","mailboxes","source_type","message_id","date","from","subject","amounts","kind_guess",
    "files","duplicates"}]
Read-only: IMAP folders are opened read-only and fetched with BODY.PEEK (nothing is marked read, moved or
deleted); Graph asks only for Mail.Read. Saved emails and zips are untrusted data: never run anything in them.
Python 3.9+, standard library only (PyYAML is used for the config if installed, otherwise a built-in reader)."""
import argparse
import base64
import datetime as dt
import email
import email.utils
import hashlib
import html as H
import imaplib
import json
import mailbox as mboxlib
import os
import re
import shutil
import stat
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from email.header import decode_header, make_header

TRAVEL_SENDERS = ["uber.com", "lyft.com", "delta.com", "aa.com", "united.com", "southwest", "jetblue", "alaskaair",
                  "spirit", "hyatt.com", "marriott", "hilton", "ihg", "expedia", "booking.com", "hotels.com",
                  "chasetravel", "amextravel", "concur", "navan", "hertz", "avis", "budget", "enterprise",
                  "nationalcar", "doordash", "grubhub", "toast", "square", "opentable", "resy", "parkwhiz",
                  "spothero", "clearme", "gogoair", "viasat", "airbnb", "vrbo"]
RECEIPT_WORDS = re.compile(r"receipt|your trip|trip with uber|ride with lyft|order with uber eats|itinerary|"
                           r"confirmation|folio|bill from your|e-?ticket|invoice|reservation|charged|payment", re.I)
NOISE = re.compile(r"% off|save up|deal|offer|bonus|earn|sale|newsletter|statement is ready|survey|promo|win a|"
                   r"introducing", re.I)
KIND = [("meal", r"uber eats|doordash|grubhub|restaurant|diner|cafe|bistro|grill|toast|resy|opentable|dinner|lunch|breakfast"),
        ("airfare", r"airline|airways|delta|united|american|southwest|jetblue|flight|e-?ticket|boarding"),
        ("hotel", r"hyatt|marriott|hilton|ihg|hotel|inn\b|folio|stay|airbnb|vrbo"),
        ("ground", r"uber|lyft|taxi|\bride|parking|hertz|avis|budget|enterprise|toll|car rental")]
AMOUNT = re.compile(r"(?:Total|TOTAL|Amount|Charged|Paid|Grand total)[^$0-9]{0,30}\$?\s?"
                    r"([0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{2}|[0-9]{1,6}\.[0-9]{2})")
FILE_EXT = (".pdf", ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".tif", ".tiff")
TYPES = ("imap", "graph", "folder")
SECRET_KEYS = {"password", "pass", "passwd", "app_password", "secret", "token", "access_token", "refresh_token",
               "client_secret"}
ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ZIP_MAX_FILES, ZIP_MAX_BYTES = 2000, 500 * 1024 * 1024


class ConfigError(Exception):
    pass


class MailboxError(Exception):
    pass


# ---------------------------------------------------------------- small helpers

def dec(v):
    try:
        return str(make_header(decode_header(v or "")))
    except Exception:
        return v or ""


def text_of(s):
    t = re.sub(r"<(style|script)[^>]*>.*?</\1>", " ", s or "", flags=re.S | re.I)
    return re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", " ", t)))


def slug(s, n=40):
    return re.sub(r"[^A-Za-z0-9]+", "_", s or "").strip("_")[:n] or "receipt"


def parse_date(v):
    try:
        d = email.utils.parsedate_to_datetime(v)
        return d.isoformat() if d else ""
    except Exception:
        return ""


def merchant_of(sender):
    """Sender's base domain (receipts@mail.example-air.example -> example-air.example), '' if none."""
    addr = (email.utils.parseaddr(sender or "")[1] or "").lower()
    if "@" not in addr:
        return ""
    parts = [p for p in addr.split("@", 1)[1].split(".") if p]
    if len(parts) >= 3 and len(parts[-1]) == 2 and len(parts[-2]) <= 3:  # example.co.uk
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def norm_mid(v):
    v = (v or "").strip().strip("<>").strip().lower()
    return v or None


# ---------------------------------------------------------------- config

def _strip_comment(line):
    out, q = [], None
    for i, ch in enumerate(line):
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t"):
            break
        out.append(ch)
    return "".join(out).rstrip()


def _split_commas(s):
    parts, cur, q = [], [], None
    for ch in s:
        if q:
            if ch == q:
                q = None
        elif ch in "\"'":
            q = ch
        elif ch == ",":
            parts.append("".join(cur))
            cur = []
            continue
        cur.append(ch)
    parts.append("".join(cur))
    return [p.strip() for p in parts if p.strip()]


def _scalar(s):
    s = s.strip()
    if s == "":
        return None
    if len(s) >= 2 and s[0] in "\"'" and s[-1] == s[0]:
        return s[1:-1].replace('\\"', '"') if s[0] == '"' else s[1:-1].replace("''", "'")
    if s.startswith("[") and s.endswith("]"):
        return [_scalar(x) for x in _split_commas(s[1:-1])]
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    if s.lower() in ("null", "~"):
        return None
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return s


def _is_item(c):
    return c == "-" or c.startswith("- ")


def _block(lines, i, indent):
    if _is_item(lines[i][1]):
        return _list(lines, i, indent)
    return _map(lines, i, indent)


def _map(lines, i, indent):
    d = {}
    while i < len(lines) and lines[i][0] == indent and not _is_item(lines[i][1]):
        _, content, ln = lines[i]
        key, sep, rest = content.partition(":")
        if not sep or not key.strip():
            raise ConfigError(f"line {ln}: expected 'key: value'")
        key, rest = key.strip().strip("\"'"), rest.strip()
        i += 1
        if rest:
            d[key] = _scalar(rest)
        elif i < len(lines) and lines[i][0] > indent:
            d[key], i = _block(lines, i, lines[i][0])
        elif i < len(lines) and lines[i][0] == indent and _is_item(lines[i][1]):
            d[key], i = _list(lines, i, indent)
        else:
            d[key] = None
    if i < len(lines) and lines[i][0] > indent:
        raise ConfigError(f"line {lines[i][2]}: unexpected indentation")
    return d, i


def _list(lines, i, indent):
    out = []
    while i < len(lines) and lines[i][0] == indent and _is_item(lines[i][1]):
        _, content, ln = lines[i]
        rest = content[1:].lstrip()
        if not rest:
            i += 1
            if i < len(lines) and lines[i][0] > indent:
                v, i = _block(lines, i, lines[i][0])
            else:
                v = None
            out.append(v)
        elif re.match(r"[A-Za-z_][\w.-]*\s*:(\s|$)", rest):  # "- key: value" opens a mapping
            sub = indent + len(content) - len(rest)
            lines[i] = (sub, rest, ln)
            v, i = _map(lines, i, sub)
            out.append(v)
        else:
            out.append(_scalar(rest))
            i += 1
    return out, i


def parse_simple_yaml(text):
    """Read the small YAML subset the mailboxes file needs: nested maps, lists, scalars, [inline, lists]."""
    lines = []
    for n, raw in enumerate(text.splitlines(), 1):
        if "\t" in raw[: len(raw) - len(raw.lstrip())]:
            raise ConfigError(f"line {n}: use spaces, not tabs, for indentation")
        c = _strip_comment(raw)
        if c.strip() in ("", "---"):
            continue
        lines.append((len(c) - len(c.lstrip(" ")), c.strip(), n))
    if not lines:
        return {}
    v, i = _block(lines, 0, lines[0][0])
    if i < len(lines):
        raise ConfigError(f"line {lines[i][2]}: unexpected indentation")
    return v


def load_config_file(path):
    text = open(path, encoding="utf-8").read()
    if path.lower().endswith(".json") or text.lstrip().startswith("{"):
        try:
            data = json.loads(text)
        except ValueError as e:
            raise ConfigError(f"{path}: not valid JSON ({e})")
    else:
        try:
            import yaml  # optional
            data = yaml.safe_load(text)
        except ImportError:
            data = parse_simple_yaml(text)
        except Exception as e:
            raise ConfigError(f"{path}: not valid YAML ({str(e)[:160]})")
    if isinstance(data, list):
        data = {"mailboxes": data}
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a 'mailboxes:' list")
    return data


def find_config(explicit=None):
    if explicit:
        p = os.path.expanduser(explicit)
        if not os.path.isfile(p):
            raise ConfigError(f"mailboxes file not found: {explicit}")
        return p
    env = os.environ.get("RECEIPTS_MAILBOXES")
    if env:
        return find_config(env)
    for c in ("~/.receipts-mailboxes.yaml", "~/.receipts-mailboxes.yml", "~/.receipts-mailboxes.json"):
        p = os.path.expanduser(c)
        if os.path.isfile(p):
            return p
    return None


def load_env(env_file=None):
    """os.environ plus KEY=VALUE lines from an optional private file. Real environment variables win."""
    env = {}
    path = os.path.expanduser(env_file or os.environ.get("RECEIPTS_MAIL_ENV", "~/.receipts-mail.env"))
    if os.path.isfile(path):
        mode = os.stat(path).st_mode
        if mode & (stat.S_IRWXG | stat.S_IRWXO):
            print(f"warning: {path} can be read by other users; run: chmod 600 {path}", file=sys.stderr)
        for line in open(path, encoding="utf-8").read().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                env[k.strip().removeprefix("export ").strip()] = v.strip().strip('"').strip("'")
    elif env_file:
        raise ConfigError(f"env file not found: {env_file}")
    env.update(os.environ)
    return env


def normalize_mailboxes(cfg, env, base_dir="."):
    """Validate the mailboxes list and fill defaults. Raises ConfigError with a plain message.
    Relative folder paths are relative to base_dir (the mailboxes file's directory)."""
    boxes = cfg.get("mailboxes")
    if not isinstance(boxes, list) or not boxes:
        raise ConfigError("the config needs a non-empty 'mailboxes:' list")
    out, labels = [], set()
    for n, b in enumerate(boxes, 1):
        if not isinstance(b, dict):
            raise ConfigError(f"mailbox {n}: expected label/type/... fields")
        label = str(b.get("label") or "").strip()
        where = f"mailbox {n} ({label or 'no label'})"
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,40}", label):
            raise ConfigError(f"{where}: label is required (letters, digits, - _ . @, max 41 chars)")
        if label in labels:
            raise ConfigError(f"{where}: label used twice")
        labels.add(label)
        bad = SECRET_KEYS.intersection(k.lower() for k in b)
        if bad:
            raise ConfigError(f"{where}: remove '{sorted(bad)[0]}' from the file. Secrets never go in the mailboxes "
                              f"file: put the password in an environment variable and name it in password_env")
        typ = str(b.get("type") or "imap").lower()
        if typ not in TYPES:
            raise ConfigError(f"{where}: type must be one of {', '.join(TYPES)}")
        box = {"label": label, "type": typ, "enabled": b.get("enabled", True) is not False}
        folders = b.get("folders")
        if folders is not None and not (isinstance(folders, list) and all(isinstance(f, str) for f in folders)):
            raise ConfigError(f"{where}: folders must be a list of folder names")
        if typ == "imap":
            for k in ("host", "user", "password_env"):
                if not b.get(k):
                    raise ConfigError(f"{where}: '{k}' is required for an imap mailbox")
            pe = str(b["password_env"])
            if not ENV_NAME.fullmatch(pe):
                raise ConfigError(f"{where}: password_env must be the NAME of an environment variable "
                                  f"(like RECEIPTS_GMAIL_PASSWORD), not the password itself")
            ssl_on = b.get("ssl", True) is not False
            box.update(host=str(b["host"]), user=str(b["user"]), password_env=pe, ssl=ssl_on,
                       port=int(b.get("port") or (993 if ssl_on else 143)), folders=folders)
        elif typ == "graph":
            cid_env = str(b.get("client_id_env") or "GRAPH_CLIENT_ID")
            cid = b.get("client_id") or env.get(cid_env)
            if not cid:
                raise ConfigError(f"{where}: a graph mailbox needs GRAPH_CLIENT_ID (your Azure app registration "
                                  f"id) in the environment, or client_id / client_id_env. See README, "
                                  f"'Microsoft 365 / Outlook (Graph)'")
            cache = b.get("token_cache") or f"~/.receipts-graph-{label}.json"
            box.update(client_id=str(cid), tenant=str(b.get("tenant") or "organizations"),
                       token_cache=os.path.expanduser(str(cache)))
        else:
            if not b.get("path"):
                raise ConfigError(f"{where}: 'path' is required for a folder mailbox")
            match = str(b.get("match") or "receipts").lower()
            if match not in ("receipts", "travel", "all"):
                raise ConfigError(f"{where}: match must be receipts, travel or all")
            box.update(path=os.path.join(base_dir, os.path.expanduser(str(b["path"]))), recursive=b.get("recursive", True) is not False,
                       match=match)
        out.append(box)
    return out


# ---------------------------------------------------------------- hits

def receipt_subject(subject):
    return bool(RECEIPT_WORDS.search(subject or "")) and not NOISE.search(subject or "")


def make_hit_filter(senders):
    def hit(sender, subject):
        s = ((sender or "") + " " + (subject or "")).lower()
        return any(k in s for k in senders) and receipt_subject(subject)
    return hit


def kind_of(text):
    return next((k for k, p in KIND if re.search(p, text or "", re.I)), "other")


def new_hit(mailbox, source_type, message_id, date, sender, subject, body, body_ext, attachments, note=None):
    amounts = [a.replace(",", "") for a in AMOUNT.findall(text_of(body or ""))][:4]
    h = {"mailbox": mailbox, "source_type": source_type, "message_id": norm_mid(message_id), "date": date or "",
         "from": sender or "", "subject": subject or "", "amounts": amounts,
         "kind_guess": kind_of((sender or "") + " " + (subject or "")),
         "_body": body, "_ext": body_ext, "_atts": attachments,
         "_hashes": [hashlib.sha256(d).hexdigest() for _, d in attachments if d]}
    if note:
        h["note"] = note
    return h


def _decode_text(part):
    data = part.get_payload(decode=True) or b""
    try:
        return data.decode(part.get_content_charset() or "utf-8", "replace")
    except LookupError:
        return data.decode("utf-8", "replace")


def parse_message(msg):
    """(body, ext, [(filename, bytes)]) from an email.message.Message. Keeps PDFs and images with a filename."""
    html_body = plain = None
    atts = []
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        fn = part.get_filename()
        if fn:
            name = dec(fn)
            if name.lower().endswith(FILE_EXT) or ctype == "application/pdf" or ctype.startswith("image/"):
                data = part.get_payload(decode=True)
                if data:
                    atts.append((name, data))
            continue
        if ctype == "text/html" and html_body is None:
            html_body = _decode_text(part)
        elif ctype == "text/plain" and plain is None:
            plain = _decode_text(part)
    if html_body is not None:
        return html_body, ".html", atts
    if plain is not None:
        return plain, ".txt", atts
    return None, None, atts


def hit_from_message(msg, label, source_type):
    body, ext, atts = parse_message(msg)
    return new_hit(label, source_type, msg.get("Message-ID"), parse_date(msg.get("Date")), dec(msg.get("From")),
                   dec(msg.get("Subject")), body, ext, atts)


def in_window(date_iso, a):
    d = (date_iso or "")[:10]
    if not d:
        return True
    return a.booked_from.isoformat() <= d < (a.end + dt.timedelta(days=4)).isoformat()


# ---------------------------------------------------------------- IMAP

def _quote_box(name):
    return name if name.startswith('"') else '"' + name.replace('"', '\\"') + '"'


def _imap_folders(m, box):
    if box.get("folders"):
        return [_quote_box(f) for f in box["folders"]]
    typ, data = m.list()
    if typ == "OK":
        for line in data or []:
            if isinstance(line, bytes):
                line = line.decode("utf-8", "replace")
            mt = re.match(r'\((?P<flags>[^)]*)\)\s+(?:"[^"]*"|NIL)\s+(?P<name>.+)$', str(line))
            if mt and "\\all" in mt.group("flags").lower():  # Gmail "All Mail", in any language
                return [_quote_box(mt.group("name").strip().strip('"'))]
    return ["INBOX"]


def search_imap(box, a, senders, env, hit):
    pw = env.get(box["password_env"])
    if not pw:
        raise MailboxError(f"environment variable {box['password_env']} is not set (it should hold the app password)")
    cls = imaplib.IMAP4_SSL if box["ssl"] else imaplib.IMAP4
    m = cls(box["host"], box["port"], timeout=60)
    try:
        try:
            m.login(box["user"], pw)
        except imaplib.IMAP4.error:
            raise MailboxError("login refused. Check the user name and use an app password (see README, "
                               "Troubleshooting). Not retrying, so the account does not get locked")
        since = a.booked_from.strftime("%d-%b-%Y")
        before = (a.end + dt.timedelta(days=4)).strftime("%d-%b-%Y")
        hits = []
        for folder in _imap_folders(m, box):
            if m.select(folder, readonly=True)[0] != "OK":
                print(f"  [{box['label']}] folder {folder} not found, skipped")
                continue
            ids = set()
            for s in senders:  # one server-side search per sender is fast; a header scan of a big inbox is not
                typ, d = m.search(None, f'SINCE {since} BEFORE {before} FROM "{s}"')
                if typ == "OK" and d and d[0]:
                    ids.update(d[0].split())
            for i in sorted(ids, key=int):
                typ, hd = m.fetch(i, "(BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE MESSAGE-ID)])")
                if typ != "OK" or not hd or not isinstance(hd[0], tuple):
                    continue
                h = email.message_from_bytes(hd[0][1])
                if not hit(dec(h["From"]), dec(h["Subject"])):
                    continue
                typ, full = m.fetch(i, "(BODY.PEEK[])")
                if typ != "OK" or not full or not isinstance(full[0], tuple):
                    continue
                hits.append(hit_from_message(email.message_from_bytes(full[0][1]), box["label"], "imap"))
        return hits
    finally:
        try:
            m.logout()
        except Exception:
            pass


# ---------------------------------------------------------------- Microsoft Graph

def _post(url, form):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read() or b"{}")
        except ValueError:
            return {"error": f"HTTP {e.code}"}


def _save_tok(cache, r):
    r["expires"] = time.time() + int(r.get("expires_in", 3600))
    os.makedirs(os.path.dirname(cache) or ".", exist_ok=True)
    fd = os.open(cache, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(r, f)
    return r["access_token"]


def graph_token(box):
    base = f"https://login.microsoftonline.com/{box['tenant']}/oauth2/v2.0"
    scope = "Mail.Read offline_access"
    cache = box["token_cache"]
    if os.path.exists(cache):
        try:
            c = json.load(open(cache))
        except ValueError:
            c = {}
        if c.get("expires", 0) > time.time() + 120:
            return c["access_token"]
        if c.get("refresh_token"):
            r = _post(base + "/token", {"client_id": box["client_id"], "grant_type": "refresh_token",
                                        "refresh_token": c["refresh_token"], "scope": scope})
            if "access_token" in r:
                return _save_tok(cache, r)
    dc = _post(base + "/devicecode", {"client_id": box["client_id"], "scope": scope})
    if "device_code" not in dc:
        raise MailboxError("Microsoft sign-in could not start: " + str(dc.get("error_description", dc))[:200])
    print(f"\n>>> [{box['label']}] Microsoft sign-in needed: {dc.get('message')}\n", flush=True)
    deadline = time.time() + int(dc.get("expires_in", 900))
    while time.time() < deadline:
        time.sleep(int(dc.get("interval", 5)))
        r = _post(base + "/token", {"client_id": box["client_id"], "device_code": dc["device_code"],
                                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
        if "access_token" in r:
            return _save_tok(cache, r)
        if r.get("error") not in ("authorization_pending", "slow_down"):
            raise MailboxError("Microsoft sign-in failed: " + str(r.get("error_description", r))[:200])
    raise MailboxError("Microsoft sign-in timed out")


def _gget(tok, url):
    req = urllib.request.Request(url, headers={"Authorization": "Bearer " + tok})
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.load(r)


def search_graph(box, a, hit, gget=_gget, token=graph_token):
    tok = token(box)
    since = a.booked_from.strftime("%Y-%m-%dT00:00:00Z")
    before = (a.end + dt.timedelta(days=4)).strftime("%Y-%m-%dT00:00:00Z")
    root = "https://graph.microsoft.com/v1.0/me/messages"
    url = root + "?" + urllib.parse.urlencode({
        "$filter": f"receivedDateTime ge {since} and receivedDateTime lt {before}",
        "$select": "id,subject,from,receivedDateTime,hasAttachments,internetMessageId",
        "$top": "100", "$orderby": "receivedDateTime"})
    hits = []
    while url:
        page = gget(tok, url)
        for x in page.get("value", []):
            ea = (x.get("from") or {}).get("emailAddress", {})
            sender = f"{ea.get('name', '')} <{ea.get('address', '')}>".strip()
            subject = x.get("subject") or ""
            if not hit(sender, subject):
                continue
            msg = gget(tok, f"{root}/{x['id']}?$select=body")
            atts = []
            if x.get("hasAttachments"):
                for att in gget(tok, f"{root}/{x['id']}/attachments").get("value", []):
                    name = att.get("name", "")
                    if att.get("contentBytes") and (name.lower().endswith(FILE_EXT)
                                                    or att.get("contentType", "").startswith("image/")):
                        atts.append((name, base64.b64decode(att["contentBytes"])))
            body = (msg.get("body") or {})
            ext = ".html" if body.get("contentType", "html").lower() == "html" else ".txt"
            hits.append(new_hit(box["label"], "graph", x.get("internetMessageId"), x.get("receivedDateTime", ""),
                                sender, subject, body.get("content"), ext, atts))
        url = page.get("@odata.nextLink")
    return hits


# ---------------------------------------------------------------- local folders

def safe_unzip(zpath, dest, max_files=ZIP_MAX_FILES, max_bytes=ZIP_MAX_BYTES):
    """Extract an untrusted zip into dest: no absolute paths, no '..', no symlinks, size and count limits."""
    os.makedirs(dest, exist_ok=True)
    root = os.path.realpath(dest)
    skipped, n, total = [], 0, 0
    with zipfile.ZipFile(zpath) as z:
        for info in z.infolist():
            name = info.filename
            if info.is_dir():
                continue
            parts = [p for p in re.split(r"[\\/]+", name) if p not in ("", ".")]
            if (not parts or ".." in parts or name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name)
                    or (info.external_attr >> 16) & 0o170000 == 0o120000):
                skipped.append(name)
                continue
            if parts[0] == "__MACOSX" or parts[-1].startswith("._"):
                continue
            n += 1
            if n > max_files:
                skipped.append(f"(stopped after {max_files} files)")
                break
            target = os.path.join(root, *parts)
            if not os.path.realpath(target).startswith(root + os.sep):
                skipped.append(name)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                while True:
                    chunk = src.read(1 << 20)
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > max_bytes:
                        dst.close()
                        os.remove(target)
                        skipped.append(f"(stopped at {max_bytes // (1024 * 1024)} MB)")
                        return skipped
                    dst.write(chunk)
    return skipped


def file_date(name, path):
    """A date in the file name (IMG_20260506_..., parking-2026-05-06.png) or else the file's modified time."""
    m = re.search(r"(20\d\d)[-_.]?(0[1-9]|1[0-2])[-_.]?(0[1-9]|[12]\d|3[01])", name)
    if m:
        try:
            return dt.date(*map(int, m.groups())).isoformat(), "date taken from the file name; check the receipt"
        except ValueError:
            pass
    when = dt.datetime.fromtimestamp(os.path.getmtime(path)).isoformat(timespec="seconds")
    return when, "date is the file's modified time; read the receipt for the real date"


def search_folder(box, a, hit, work_dir, allow_zip=True, path=None):
    path = path or box["path"]
    if not os.path.isdir(path):
        raise MailboxError(f"folder not found: {path}")
    hits = []

    def keep_msg(msg_hit):
        if not in_window(msg_hit["date"], a):
            return False
        if box["match"] == "all":
            return True
        if box["match"] == "travel":
            return hit(msg_hit["from"], msg_hit["subject"])
        return receipt_subject(msg_hit["subject"])

    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith((".", "__MACOSX"))) if box["recursive"] else []
        for fn in sorted(filenames):
            if fn.startswith("."):
                continue
            p = os.path.join(dirpath, fn)
            low = fn.lower()
            if os.path.islink(p):
                continue
            try:
                if low.endswith(".eml"):
                    with open(p, "rb") as f:
                        h = hit_from_message(email.message_from_binary_file(f), box["label"], "folder")
                    if keep_msg(h):
                        hits.append(h)
                elif low.endswith(".mbox"):
                    for msg in mboxlib.mbox(p, create=False):
                        h = hit_from_message(msg, box["label"], "folder")
                        if keep_msg(h):
                            hits.append(h)
                elif low.endswith(FILE_EXT):
                    with open(p, "rb") as f:
                        data = f.read()
                    when, note = file_date(fn, p)
                    hits.append(new_hit(box["label"], "file", None, when, "", fn, None, None, [(fn, data)],
                                        note=note))
                elif low.endswith(".zip") and allow_zip:
                    dest = os.path.join(work_dir, "_unzipped", box["label"], slug(fn[:-4], 60))
                    skipped = safe_unzip(p, dest)
                    for s in skipped:
                        print(f"  [{box['label']}] {fn}: skipped unsafe or oversized entry {s[:80]}")
                    sub = dict(box, recursive=True)
                    hits.extend(search_folder(sub, a, hit, work_dir, allow_zip=False, path=dest))
            except (OSError, zipfile.BadZipFile, ValueError) as e:
                print(f"  [{box['label']}] could not read {fn}: {type(e).__name__}")
    return hits


# ---------------------------------------------------------------- dedupe + output

def dedupe(hits):
    """Keep the first copy of each receipt; later copies add their mailbox label to it."""
    kept, by_mid, by_mda, by_hash = [], {}, {}, {}
    for h in hits:
        dup, reason = None, None
        mda = None
        if h["amounts"] and h["date"] and merchant_of(h["from"]):
            mda = (merchant_of(h["from"]), h["date"][:10], h["amounts"][0])
        if h["message_id"] and h["message_id"] in by_mid:
            dup, reason = by_mid[h["message_id"]], "same Message-ID"
        elif mda and mda in by_mda and h["mailbox"] not in by_mda[mda]["mailboxes"]:
            dup, reason = by_mda[mda], "same merchant, date and amount"
        else:
            for hs in h["_hashes"]:
                if hs in by_hash:
                    dup, reason = by_hash[hs], "identical file"
                    break
        if dup is not None:
            if h["mailbox"] not in dup["mailboxes"]:
                dup["mailboxes"].append(h["mailbox"])
            dup["duplicates"].append({"mailbox": h["mailbox"], "reason": reason, "subject": h["subject"]})
            continue
        h["mailboxes"], h["duplicates"] = [h["mailbox"]], []
        kept.append(h)
        if h["message_id"]:
            by_mid[h["message_id"]] = h
        if mda:
            by_mda.setdefault(mda, h)
        for hs in h["_hashes"]:
            by_hash.setdefault(hs, h)
    return kept


def write_hits(out, hits):
    used = set()

    def unique(name):
        base, ext = os.path.splitext(name)
        cand, n = name, 2
        while cand in used or os.path.exists(os.path.join(out, cand)):
            cand, n = f"{base}_{n}{ext}", n + 1
        used.add(cand)
        return cand

    index = []
    for h in hits:
        stem = f"{(h['date'] or 'nodate')[:10]}_{slug(h['mailbox'], 20)}_{slug(h['subject'])}"
        files = []
        if h["_body"] is not None:
            p = os.path.join(out, unique(stem + (h["_ext"] or ".txt")))
            with open(p, "w", encoding="utf-8") as f:
                f.write(h["_body"])
            files.append(p)
        for name, data in h["_atts"]:
            if h["source_type"] == "file":
                fname = unique(f"{(h['date'] or 'nodate')[:10]}_{slug(h['mailbox'], 20)}_{re.sub(r'[^A-Za-z0-9._-]', '_', name)}")
            else:
                fname = unique(stem + "_" + re.sub(r"[^A-Za-z0-9._-]", "_", name))
            p = os.path.join(out, fname)
            with open(p, "wb") as f:
                f.write(data)
            files.append(p)
        row = {k: v for k, v in h.items() if not k.startswith("_")}
        row["files"] = files
        index.append(row)
    return index


def keep_rule(h, a):
    """Inside the trip window anything counts; before it only bookings (air/hotel); local files always."""
    if h["source_type"] == "file":
        return True
    d = h["date"][:10]
    if d and d >= a.start.isoformat():
        return True
    return h["kind_guess"] in ("airfare", "hotel")


# ---------------------------------------------------------------- main

def build_parser():
    ap = argparse.ArgumentParser(description="Read-only receipt search across many mailboxes (IMAP, Microsoft "
                                             "Graph, local folders).")
    ap.add_argument("--start", help="first trip day YYYY-MM-DD")
    ap.add_argument("--end", help="last trip day YYYY-MM-DD")
    ap.add_argument("--out", help="new, empty output directory (outside any git repo)")
    ap.add_argument("--mailboxes", help="mailboxes file (YAML or JSON). Default ~/.receipts-mailboxes.yaml")
    ap.add_argument("--only", help="comma-separated mailbox labels to search (default: all enabled)")
    ap.add_argument("--folder", action="append", default=[], help="also search this local folder (repeatable)")
    ap.add_argument("--env-file", help="KEY=VALUE file holding the password variables (default ~/.receipts-mail.env)")
    ap.add_argument("--booked-from", help="how far back to look for bookings (default: start - 45 days)")
    ap.add_argument("--city", help="optional: keep pre-trip emails only if they mention this city/airport")
    ap.add_argument("--extra-senders", help="comma-separated extra sender domains to search for")
    ap.add_argument("--list-mailboxes", action="store_true", help="show configured mailboxes and exit (no login)")
    return ap


def configured_boxes(a, env):
    boxes, extra = [], []
    path = find_config(a.mailboxes)
    if path:
        cfg = load_config_file(path)
        boxes = normalize_mailboxes(cfg, env, os.path.dirname(os.path.abspath(path)))
        extra = [str(s).strip().lower() for s in (cfg.get("extra_senders") or []) if str(s).strip()]
    labels = {b["label"] for b in boxes}
    for f in a.folder:
        base = slug(os.path.basename(os.path.normpath(os.path.expanduser(f))), 30) or "folder"
        label, n = base, 2
        while label in labels:
            label, n = f"{base}-{n}", n + 1
        labels.add(label)
        boxes.append({"label": label, "type": "folder", "enabled": True, "path": os.path.expanduser(f),
                      "recursive": True, "match": "receipts"})
    if a.only:
        want = [x.strip() for x in a.only.split(",") if x.strip()]
        missing = [w for w in want if w not in labels]
        if missing:
            raise ConfigError(f"--only: no mailbox labelled {', '.join(missing)} (have: {', '.join(sorted(labels))})")
        boxes = [b for b in boxes if b["label"] in want]
    return path, boxes, extra


def describe(b, env):
    if b["type"] == "imap":
        ok = "set" if env.get(b["password_env"]) else "NOT SET"
        return f"imap   {b['user']} @ {b['host']}:{b['port']}  password from ${b['password_env']} ({ok})"
    if b["type"] == "graph":
        return f"graph  Microsoft account, tenant {b['tenant']}  (sign-in cached in {b['token_cache']})"
    return f"folder {b['path']}  (match: {b['match']})"


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        env = load_env(a.env_file)
        path, boxes, extra = configured_boxes(a, env)
    except ConfigError as e:
        print(f"config problem: {e}", file=sys.stderr)
        return 2
    if a.list_mailboxes:
        print(f"mailboxes file: {path or '(none found)'}")
        for b in boxes:
            print(f"  {b['label']:<16} {'' if b['enabled'] else '(disabled) '}{describe(b, env)}")
        return 0
    if not (a.start and a.end and a.out):
        print("need --start, --end and --out (or --list-mailboxes)", file=sys.stderr)
        return 2
    if not boxes:
        print("no mailboxes: create ~/.receipts-mailboxes.yaml (see templates/mailboxes.example.yaml) "
              "or pass --folder <dir>", file=sys.stderr)
        return 2
    a.start, a.end = dt.date.fromisoformat(a.start), dt.date.fromisoformat(a.end)
    a.booked_from = dt.date.fromisoformat(a.booked_from) if a.booked_from else a.start - dt.timedelta(days=45)
    os.makedirs(a.out, exist_ok=True)
    senders = TRAVEL_SENDERS + extra + [s.strip().lower() for s in (a.extra_senders or "").split(",") if s.strip()]
    hit = make_hit_filter(senders)

    found, status = [], []
    for b in boxes:
        if not b["enabled"]:
            status.append((b["label"], "disabled", 0))
            continue
        print(f"searching [{b['label']}] {b['type']} ...", flush=True)
        try:
            if b["type"] == "imap":
                hits = search_imap(b, a, senders, env, hit)
            elif b["type"] == "graph":
                hits = search_graph(b, a, hit)
            else:
                hits = search_folder(b, a, hit, a.out)
            found.extend(hits)
            status.append((b["label"], "ok", len(hits)))
        except Exception as e:  # one broken mailbox must not stop the others
            msg = str(e) if isinstance(e, MailboxError) else f"{type(e).__name__}: {str(e)[:120]}"
            print(f"  [{b['label']}] search failed: {msg}")
            status.append((b["label"], "failed", 0))

    keep = [h for h in found if keep_rule(h, a)]
    if a.city:
        c = a.city.lower()
        keep = [h for h in keep if h["source_type"] == "file" or h["date"][:10] >= a.start.isoformat()
                or c in (text_of(h["_body"]) + " " + h["subject"]).lower()]
    order = {b["label"]: n for n, b in enumerate(boxes)}  # same day: the mailbox listed first keeps the receipt
    keep.sort(key=lambda h: (h["date"][:10] or "9999", order.get(h["mailbox"], 0)))
    before = len(keep)
    keep = dedupe(keep)
    index = write_hits(a.out, keep)
    with open(os.path.join(a.out, "index.json"), "w", encoding="utf-8") as f:
        json.dump(index, f, indent=1)
    shutil.rmtree(os.path.join(a.out, "_unzipped"), ignore_errors=True)  # kept files were copied out above

    print()
    print(f"{'date':<10} | {'kind':<8} | {'amount':>10} | {'mailbox(es)':<22} | {'from':<28} | subject")
    for r in index:
        print(f"{r['date'][:10]:<10} | {r['kind_guess']:<8} | {(','.join(r['amounts']) or '?'):>10} | "
              f"{','.join(r['mailboxes'])[:22]:<22} | {r['from'][:28]:<28} | {r['subject'][:60]}")
    print()
    for label, st, n in status:
        print(f"  {label:<16} {st:<8} {n} hit(s)")
    print(f"{len(index)} candidate receipts ({before - len(index)} duplicate(s) merged) saved in {a.out} "
          f"(index.json). Review them with the user before building the claim.")
    return 0 if any(st == "ok" for _, st, _ in status) else 1


if __name__ == "__main__":
    sys.exit(main())
