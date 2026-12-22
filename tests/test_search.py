"""Searching: a fake IMAP server (mocked imaplib), Microsoft Graph (mocked HTTP), local folders, zips, dedupe.
All mail here is fictional."""
import datetime as dt
import email
import json
import os
import re
import shutil
import types
import zipfile
from email.message import EmailMessage

import pytest

import find_receipts as fr

REAL_IMAP_ERROR = fr.imaplib.IMAP4.error

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO = os.path.join(ROOT, "examples", "mailboxes.demo.yaml")


def make_mail(mid, date, frm, subject, total, pdf=None):
    m = EmailMessage()
    m["Message-ID"], m["Date"], m["From"], m["To"], m["Subject"] = mid, date, frm, "you@example.com", subject
    m.set_content("plain part")
    m.add_alternative(f"<html><body><p>Thanks!</p><p>Total: ${total}</p></body></html>", subtype="html")
    if pdf:
        m.add_attachment(pdf, maintype="application", subtype="pdf", filename="receipt.pdf")
    return bytes(m)


def args(start="2026-05-04", end="2026-05-06"):
    a = types.SimpleNamespace(start=dt.date.fromisoformat(start), end=dt.date.fromisoformat(end))
    a.booked_from = a.start - dt.timedelta(days=45)
    return a


class FakeIMAP:
    """Just enough of imaplib.IMAP4 to serve stored messages. Records every call so tests can prove read-only."""
    error = REAL_IMAP_ERROR
    servers = {}      # host -> {"password": str, "folders": {name: [raw bytes]}, "all": name or None}
    calls = []

    def __init__(self, host, port, timeout=None):
        self.host, self.srv, self.box = host, FakeIMAP.servers[host], None
        FakeIMAP.calls.append(("connect", host, port))

    def login(self, user, pw):
        FakeIMAP.calls.append(("login", self.host, user))
        if pw != self.srv["password"]:
            raise REAL_IMAP_ERROR("[AUTHENTICATIONFAILED] Invalid credentials")
        return "OK", [b"logged in"]

    def list(self):
        out = []
        for name in self.srv["folders"]:
            flags = "\\HasNoChildren \\All" if name == self.srv.get("all") else "\\HasNoChildren"
            out.append(f'({flags}) "/" "{name}"'.encode())
        return "OK", out

    def select(self, folder, readonly=False):
        FakeIMAP.calls.append(("select", self.host, folder, readonly))
        name = folder.strip('"')
        if name not in self.srv["folders"]:
            return "NO", [b"no such folder"]
        self.box = self.srv["folders"][name]
        return "OK", [str(len(self.box)).encode()]

    def search(self, charset, query):
        FakeIMAP.calls.append(("search", self.host, query))
        want = re.search(r'FROM "([^"]+)"', query).group(1).lower()
        ids = [str(i + 1).encode() for i, raw in enumerate(self.box)
               if want in str(email.message_from_bytes(raw)["From"]).lower()]
        return "OK", [b" ".join(ids)]

    def fetch(self, i, spec):
        FakeIMAP.calls.append(("fetch", self.host, spec))
        raw = self.box[int(i) - 1]
        if "HEADER.FIELDS" in spec:
            msg = email.message_from_bytes(raw)
            raw = "".join(f"{k}: {msg[k]}\r\n" for k in ("From", "Subject", "Date", "Message-ID")).encode()
        return "OK", [(f"{i} (BODY[] {{{len(raw)}}}".encode(), raw), b")"]

    def logout(self):
        FakeIMAP.calls.append(("logout", self.host))


@pytest.fixture
def fake_imap(monkeypatch):
    FakeIMAP.servers, FakeIMAP.calls = {}, []
    monkeypatch.setattr(fr.imaplib, "IMAP4_SSL", FakeIMAP)
    monkeypatch.setattr(fr.imaplib, "IMAP4", FakeIMAP)
    return FakeIMAP


RIDE = dict(mid="<ride-1@uber.com>", date="Mon, 04 May 2026 18:40:00 -0500",
            frm="Uber Receipts <noreply@uber.com>", subject="Your trip with Uber", total="38.75")


def imap_box(label, host, env_name):
    return {"label": label, "type": "imap", "enabled": True, "host": host, "user": f"you@{host}",
            "password_env": env_name, "ssl": True, "port": 993, "folders": None}


def test_imap_is_read_only_and_finds_receipts(fake_imap):
    fake_imap.servers["imap.gmail.example"] = {"password": "pw1", "all": "[Gmail]/All Mail", "folders": {
        "INBOX": [], "[Gmail]/All Mail": [
            make_mail(**RIDE),
            make_mail("<p@uber.com>", "Tue, 05 May 2026 10:00:00 -0500", "Uber <promo@uber.com>",
                      "Save 50% off your next ride - special offer", "0.00"),
            make_mail("<n@example.org>", "Tue, 05 May 2026 10:00:00 -0500", "Friend <a@example.org>",
                      "dinner receipt?", "10.00")]}}
    box = imap_box("personal", "imap.gmail.example", "PW1")
    hits = fr.search_imap(box, args(), fr.TRAVEL_SENDERS, {"PW1": "pw1"}, fr.make_hit_filter(fr.TRAVEL_SENDERS))
    assert [h["subject"] for h in hits] == ["Your trip with Uber"]
    assert hits[0]["amounts"] == ["38.75"] and hits[0]["mailbox"] == "personal" and hits[0]["kind_guess"] == "ground"
    selects = [c for c in fake_imap.calls if c[0] == "select"]
    assert selects == [("select", "imap.gmail.example", '"[Gmail]/All Mail"', True)]  # found via \All, read-only
    fetches = [c[2] for c in fake_imap.calls if c[0] == "fetch"]
    assert fetches and all("BODY.PEEK[" in f for f in fetches)  # never marks mail as read
    assert not any(c[0] in ("store", "expunge", "copy", "move") for c in fake_imap.calls)
    assert fake_imap.calls[-1][0] == "logout"


def test_imap_missing_password_env_fails_without_connecting(fake_imap):
    with pytest.raises(fr.MailboxError, match="PW_MISSING is not set"):
        fr.search_imap(imap_box("x", "h", "PW_MISSING"), args(), [], {}, lambda s, t: True)
    assert fake_imap.calls == []


def test_imap_bad_login_is_reported_once_without_secret(fake_imap):
    fake_imap.servers["h"] = {"password": "right", "folders": {"INBOX": []}}
    with pytest.raises(fr.MailboxError) as e:
        fr.search_imap(imap_box("x", "h", "PW"), args(), [], {"PW": "wrong-secret"}, lambda s, t: True)
    assert "wrong-secret" not in str(e.value) and "Not retrying" in str(e.value)
    assert sum(1 for c in fake_imap.calls if c[0] == "login") == 1


def test_three_mailboxes_one_run_dedupe_and_tags(fake_imap, tmp_path, monkeypatch, capsys):
    """Gmail + iCloud over (fake) IMAP + a local folder, searched together; the ride is in all three."""
    pdf = b"%PDF-1.4 fake folio 289.00"
    fake_imap.servers["imap.gmail.example"] = {"password": "g", "all": "[Gmail]/All Mail",
                                               "folders": {"[Gmail]/All Mail": [make_mail(**RIDE)]}}
    fake_imap.servers["imap.icloud.example"] = {"password": "i", "folders": {"INBOX": [
        make_mail(**RIDE),  # same Message-ID (forwarded copy)
        make_mail("<folio-9@hilton.com>", "Wed, 06 May 2026 07:30:00 -0500", "Hilton <folio@hilton.com>",
                  "Your folio from Hilton", "289.00", pdf=pdf)]}}
    photos = tmp_path / "photos"
    photos.mkdir()
    (photos / "IMG_20260506_parking.jpg").write_bytes(b"\xff\xd8\xff fake jpeg")
    (photos / "folio-copy.pdf").write_bytes(pdf)  # identical to the emailed attachment
    (photos / "uber.eml").write_bytes(make_mail(  # exported copy: new Message-ID, same merchant/date/amount
        "<export-1@uber.com>", RIDE["date"], RIDE["frm"], RIDE["subject"], RIDE["total"]))
    cfg = tmp_path / "mailboxes.yaml"
    cfg.write_text(f"""mailboxes:
  - label: gmail
    host: imap.gmail.example
    user: you@gmail.example
    password_env: R_GMAIL
  - label: icloud
    type: imap
    host: imap.icloud.example
    user: you@icloud.example
    password_env: R_ICLOUD
  - label: photos
    type: folder
    path: {photos}
""")
    monkeypatch.setenv("RECEIPTS_MAIL_ENV", str(tmp_path / "none.env"))
    monkeypatch.setenv("R_GMAIL", "g")
    monkeypatch.setenv("R_ICLOUD", "i")
    out = tmp_path / "out"
    rc = fr.main(["--mailboxes", str(cfg), "--start", "2026-05-04", "--end", "2026-05-06", "--out", str(out)])
    assert rc == 0
    index = json.loads((out / "index.json").read_text())
    by_subject = {r["subject"]: r for r in index}
    ride = by_subject["Your trip with Uber"]
    assert ride["mailbox"] == "gmail" and ride["mailboxes"] == ["gmail", "icloud", "photos"]
    assert {d["reason"] for d in ride["duplicates"]} == {"same Message-ID", "same merchant, date and amount"}
    folio = by_subject["Your folio from Hilton"]
    assert folio["mailboxes"] == ["icloud", "photos"] and folio["duplicates"][0]["reason"] == "identical file"
    parking = by_subject["IMG_20260506_parking.jpg"]
    assert parking["date"] == "2026-05-06" and parking["mailbox"] == "photos" and parking["kind_guess"] == "ground"
    assert len(index) == 3
    for r in index:
        assert all(os.path.isfile(f) for f in r["files"])
    printed = capsys.readouterr().out
    assert "g" not in [line.strip() for line in printed.splitlines()]  # sanity: no bare secret lines
    assert "3 candidate receipts (3 duplicate(s) merged)" in printed


def test_one_failing_mailbox_does_not_stop_the_others(fake_imap, tmp_path, monkeypatch, capsys):
    folder = tmp_path / "f"
    folder.mkdir()
    (folder / "r.eml").write_bytes(make_mail(**RIDE))
    cfg = tmp_path / "m.json"
    cfg.write_text(json.dumps({"mailboxes": [
        {"label": "broken", "type": "imap", "host": "nowhere", "user": "u", "password_env": "R_UNSET_X"},
        {"label": "local", "type": "folder", "path": str(folder)}]}))
    monkeypatch.setenv("RECEIPTS_MAIL_ENV", str(tmp_path / "none.env"))
    monkeypatch.delenv("R_UNSET_X", raising=False)
    rc = fr.main(["--mailboxes", str(cfg), "--start", "2026-05-04", "--end", "2026-05-06",
                  "--out", str(tmp_path / "out")])
    out = capsys.readouterr().out
    assert rc == 0 and "[broken] search failed" in out and "local            ok       1 hit(s)" in out


def test_same_amount_twice_in_one_mailbox_is_kept():
    """Two identical rides on one day in the same mailbox are two receipts, not a duplicate."""
    a = fr.hit_from_message(email.message_from_bytes(make_mail(**RIDE)), "gmail", "imap")
    b = fr.hit_from_message(email.message_from_bytes(make_mail(**dict(RIDE, mid="<ride-2@uber.com>"))),
                            "gmail", "imap")
    assert len(fr.dedupe([a, b])) == 2


def test_graph_search_with_mocked_api():
    pages = {
        "list": {"value": [
            {"id": "A", "subject": "Your trip with Uber", "receivedDateTime": "2026-05-04T23:40:00Z",
             "hasAttachments": True, "internetMessageId": "<ride-1@uber.com>",
             "from": {"emailAddress": {"name": "Uber", "address": "noreply@uber.com"}}},
            {"id": "B", "subject": "Team lunch?", "receivedDateTime": "2026-05-05T12:00:00Z",
             "from": {"emailAddress": {"name": "Coworker", "address": "c@example.org"}}}],
            "@odata.nextLink": None},
        "A": {"body": {"contentType": "html", "content": "<p>Total: $38.75</p>"}},
        "A/att": {"value": [{"name": "r.pdf", "contentType": "application/pdf",
                             "contentBytes": "JVBERi0xLjQgZmFrZQ=="},
                            {"name": "logo.html", "contentType": "text/html", "contentBytes": "PGI+"}]},
    }
    seen = []

    def gget(tok, url):
        seen.append(url)
        assert tok == "TOKEN"
        if url.endswith("/attachments"):
            return pages["A/att"]
        if "?$select=body" in url:
            return pages["A"]
        assert "receivedDateTime+ge+2026-03-20" in url and "internetMessageId" in url
        return pages["list"]

    box = {"label": "work", "type": "graph", "client_id": "cid", "tenant": "organizations", "token_cache": "/x"}
    hits = fr.search_graph(box, args(), fr.make_hit_filter(fr.TRAVEL_SENDERS), gget=gget, token=lambda b: "TOKEN")
    assert len(hits) == 1
    h = hits[0]
    assert h["mailbox"] == "work" and h["source_type"] == "graph" and h["amounts"] == ["38.75"]
    assert h["message_id"] == "ride-1@uber.com" and [n for n, _ in h["_atts"]] == ["r.pdf"]
    assert all(u.startswith("https://graph.microsoft.com/v1.0/me/messages") for u in seen)


def test_graph_and_imap_copies_of_one_receipt_merge():
    a = fr.hit_from_message(email.message_from_bytes(make_mail(**RIDE)), "personal", "imap")
    g = fr.new_hit("work", "graph", "<RIDE-1@uber.com>", "2026-05-04T23:40:00Z", "Uber <noreply@uber.com>",
                   "Your trip with Uber", "<p>Total: $38.75</p>", ".html", [])
    kept = fr.dedupe([a, g])
    assert len(kept) == 1 and kept[0]["mailboxes"] == ["personal", "work"]


def test_zip_is_extracted_safely(tmp_path):
    z = tmp_path / "evil.zip"
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("../escape.pdf", b"%PDF bad")
        zf.writestr("/abs.pdf", b"%PDF bad")
        zf.writestr("C:/win.pdf", b"%PDF bad")
        zf.writestr("__MACOSX/._x.pdf", b"junk")
        zf.writestr("ok/receipt.pdf", b"%PDF good")
        link = zipfile.ZipInfo("link.pdf")
        link.external_attr = (0o120777 << 16)
        zf.writestr(link, "/etc/passwd")
    dest = tmp_path / "dest"
    skipped = fr.safe_unzip(str(z), str(dest))
    files = sorted(str(p.relative_to(dest)) for p in dest.rglob("*") if p.is_file())
    assert files == [os.path.join("ok", "receipt.pdf")]
    assert not (tmp_path / "escape.pdf").exists()
    assert set(skipped) == {"../escape.pdf", "/abs.pdf", "C:/win.pdf", "link.pdf"}


def test_zip_size_limit(tmp_path):
    z = tmp_path / "big.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("a.pdf", b"0" * 5000)
        zf.writestr("b.pdf", b"0" * 5000)
    skipped = fr.safe_unzip(str(z), str(tmp_path / "d"), max_bytes=6000)
    assert any("stopped" in s for s in skipped)


def test_folder_window_and_noise(tmp_path):
    f = tmp_path / "mail"
    f.mkdir()
    (f / "old.eml").write_bytes(make_mail("<o@x.example>", "Mon, 05 Jan 2026 10:00:00 -0500",
                                          "Shop <r@shop.example>", "Your receipt", "9.99"))
    (f / "promo.eml").write_bytes(make_mail("<p@x.example>", "Mon, 04 May 2026 10:00:00 -0500",
                                            "Shop <r@shop.example>", "Big sale: 30% off", "1.00"))
    (f / "ok.eml").write_bytes(make_mail("<k@x.example>", "Mon, 04 May 2026 10:00:00 -0500",
                                         "Sample Diner <r@diner.example>", "Your receipt from Sample Diner", "27.10"))
    box = {"label": "f", "type": "folder", "path": str(f), "recursive": True, "match": "receipts"}
    hits = fr.search_folder(box, args(), fr.make_hit_filter([]), str(tmp_path))
    assert [h["subject"] for h in hits] == ["Your receipt from Sample Diner"]
    assert hits[0]["kind_guess"] == "meal"


def test_mbox_export(tmp_path):
    import mailbox
    p = tmp_path / "takeout.mbox"
    mb = mailbox.mbox(str(p))
    mb.add(email.message_from_bytes(make_mail(**RIDE)))
    mb.flush()
    mb.close()
    box = {"label": "takeout", "type": "folder", "path": str(tmp_path), "recursive": False, "match": "travel"}
    hits = fr.search_folder(box, args(), fr.make_hit_filter(fr.TRAVEL_SENDERS), str(tmp_path))
    assert [h["amounts"] for h in hits] == [["38.75"]]


def test_city_filter_keeps_trip_window(tmp_path, monkeypatch):
    f = tmp_path / "m"
    f.mkdir()
    (f / "a.eml").write_bytes(make_mail("<a@delta.com>", "Sat, 28 Mar 2026 09:00:00 -0500", "Delta <t@delta.com>",
                                        "Your eTicket receipt: Chicago to Springfield", "312.40"))
    (f / "b.eml").write_bytes(make_mail("<b@delta.com>", "Sun, 29 Mar 2026 09:00:00 -0500", "Delta <t@delta.com>",
                                        "Your eTicket receipt: Boston to Denver", "199.00"))
    monkeypatch.setenv("RECEIPTS_MAIL_ENV", str(tmp_path / "none.env"))
    out = tmp_path / "out"
    fr.main(["--folder", str(f), "--start", "2026-05-04", "--end", "2026-05-06", "--out", str(out),
             "--city", "Springfield"])
    assert [r["subject"] for r in json.loads((out / "index.json").read_text())] == [
        "Your eTicket receipt: Chicago to Springfield"]


def test_demo_config_end_to_end(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RECEIPTS_MAIL_ENV", str(tmp_path / "none.env"))
    out = tmp_path / "demo"
    assert fr.main(["--mailboxes", DEMO, "--start", "2026-05-04", "--end", "2026-05-06", "--out", str(out)]) == 0
    index = json.loads((out / "index.json").read_text())
    summary = [(r["date"][:10], r["kind_guess"], r["amounts"][:1], r["mailboxes"]) for r in index]
    assert summary == [
        ("2026-03-28", "airfare", ["312.40"], ["personal"]),
        ("2026-05-04", "ground", ["38.75"], ["personal", "work"]),
        ("2026-05-04", "meal", ["27.10"], ["personal", "work"]),
        ("2026-05-06", "hotel", ["303.50"], ["work", "phone"]),
        ("2026-05-06", "ground", [], ["phone"]),
    ]
    assert "Weekend deal" not in capsys.readouterr().out
    assert not (out / "_unzipped").exists()
