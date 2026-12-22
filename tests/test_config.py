"""Mailboxes file: YAML/JSON loading, the built-in YAML reader, validation, and secret hygiene."""
import json
import os

import pytest

import find_receipts as fr

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

THREE = """
# three mailboxes, one of each kind
mailboxes:
  - label: personal-gmail
    type: imap
    host: imap.gmail.com
    user: you@gmail.com
    password_env: RECEIPTS_GMAIL_PASSWORD   # name only
  - label: icloud
    type: imap
    host: imap.mail.me.com
    user: "you@icloud.com"
    password_env: RECEIPTS_ICLOUD_PASSWORD
    folders: ["INBOX", "Archive"]
  - label: work
    type: graph
    tenant: organizations
  - label: photos
    type: folder
    path: ~/Downloads/trip
    recursive: false
    match: all
extra_senders:
  - myairline.example
  - "mycafe.example"
"""


def test_simple_yaml_reader_parses_three_kinds():
    cfg = fr.parse_simple_yaml(THREE)
    assert [b["label"] for b in cfg["mailboxes"]] == ["personal-gmail", "icloud", "work", "photos"]
    assert cfg["mailboxes"][1]["folders"] == ["INBOX", "Archive"]
    assert cfg["mailboxes"][1]["user"] == "you@icloud.com"
    assert cfg["mailboxes"][3]["recursive"] is False
    assert cfg["extra_senders"] == ["myairline.example", "mycafe.example"]


def test_simple_yaml_matches_pyyaml_when_available():
    yaml = pytest.importorskip("yaml")
    assert fr.parse_simple_yaml(THREE) == yaml.safe_load(THREE)


def test_simple_yaml_rejects_tabs_and_bad_indent():
    with pytest.raises(fr.ConfigError):
        fr.parse_simple_yaml("mailboxes:\n\t- label: x\n")
    with pytest.raises(fr.ConfigError):
        fr.parse_simple_yaml("a: 1\n    b: 2\n")


def test_normalize_fills_defaults():
    env = {"GRAPH_CLIENT_ID": "00000000-0000-0000-0000-000000000000"}
    boxes = fr.normalize_mailboxes(fr.parse_simple_yaml(THREE), env, "/base")
    gmail, icloud, work, photos = boxes
    assert gmail["port"] == 993 and gmail["ssl"] is True and gmail["folders"] is None
    assert work["client_id"] == env["GRAPH_CLIENT_ID"] and work["tenant"] == "organizations"
    assert work["token_cache"].endswith(".receipts-graph-work.json")
    assert photos["path"] == os.path.expanduser("~/Downloads/trip") and photos["match"] == "all"


def test_relative_folder_path_is_relative_to_config_file():
    boxes = fr.normalize_mailboxes({"mailboxes": [{"label": "x", "type": "folder", "path": "sub"}]}, {}, "/cfg")
    assert boxes[0]["path"] == os.path.join("/cfg", "sub")


def test_graph_needs_client_id():
    with pytest.raises(fr.ConfigError, match="GRAPH_CLIENT_ID"):
        fr.normalize_mailboxes({"mailboxes": [{"label": "w", "type": "graph"}]}, {})


@pytest.mark.parametrize("key", ["password", "app_password", "token", "Password"])
def test_secret_in_file_is_refused(key):
    box = {"label": "g", "type": "imap", "host": "h", "user": "u", "password_env": "X", key: "hunter2"}
    with pytest.raises(fr.ConfigError) as e:
        fr.normalize_mailboxes({"mailboxes": [box]}, {})
    assert "hunter2" not in str(e.value)


def test_password_env_must_be_a_name_not_a_password():
    box = {"label": "g", "type": "imap", "host": "h", "user": "u", "password_env": "abcd efgh ijkl mnop"}
    with pytest.raises(fr.ConfigError, match="NAME of an environment variable") as e:
        fr.normalize_mailboxes({"mailboxes": [box]}, {})
    assert "abcd" not in str(e.value)


@pytest.mark.parametrize("boxes,msg", [
    ([], "non-empty"),
    ([{"type": "imap"}], "label is required"),
    ([{"label": "a", "type": "folder", "path": "x"}, {"label": "a", "type": "folder", "path": "y"}], "twice"),
    ([{"label": "a", "type": "pop3"}], "type must be"),
    ([{"label": "a", "type": "imap", "host": "h"}], "'user' is required"),
    ([{"label": "a", "type": "folder"}], "'path' is required"),
])
def test_validation_messages(boxes, msg):
    with pytest.raises(fr.ConfigError, match=msg):
        fr.normalize_mailboxes({"mailboxes": boxes}, {})


def test_json_config_and_bare_list(tmp_path):
    p = tmp_path / "m.json"
    p.write_text(json.dumps([{"label": "a", "type": "folder", "path": "x"}]))
    assert fr.load_config_file(str(p))["mailboxes"][0]["label"] == "a"


def test_example_templates_are_valid(tmp_path):
    env = {"GRAPH_CLIENT_ID": "id"}
    for name in ("mailboxes.example.yaml", "mailboxes.example.json"):
        path = os.path.join(ROOT, "templates", name)
        cfg = fr.load_config_file(path)
        boxes = fr.normalize_mailboxes(cfg, env, tmp_path)
        assert len(boxes) >= 3
        assert {b["type"] for b in boxes} == {"imap", "graph", "folder"}
    single = fr.load_config_file(os.path.join(ROOT, "templates", "mailboxes.one.example.yaml"))
    assert len(fr.normalize_mailboxes(single, env)) == 1


def test_env_file_is_read_but_real_env_wins(tmp_path, monkeypatch):
    f = tmp_path / "mail.env"
    f.write_text("export RECEIPTS_A=from-file\nRECEIPTS_B='quoted'\n# comment\n")
    os.chmod(f, 0o600)
    monkeypatch.setenv("RECEIPTS_A", "from-env")
    env = fr.load_env(str(f))
    assert env["RECEIPTS_A"] == "from-env" and env["RECEIPTS_B"] == "quoted"


def test_list_mailboxes_never_prints_secret(tmp_path, monkeypatch, capsys):
    cfg = tmp_path / "m.yaml"
    cfg.write_text("mailboxes:\n  - label: g\n    host: imap.example.com\n    user: you@example.com\n"
                   "    password_env: RECEIPTS_TEST_PW\n")
    monkeypatch.setenv("RECEIPTS_TEST_PW", "s3cret-value-123")
    monkeypatch.setenv("RECEIPTS_MAIL_ENV", str(tmp_path / "none.env"))
    assert fr.main(["--mailboxes", str(cfg), "--list-mailboxes"]) == 0
    out = capsys.readouterr().out
    assert "RECEIPTS_TEST_PW (set)" in out and "s3cret" not in out


def test_only_unknown_label_is_an_error(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("RECEIPTS_MAIL_ENV", str(tmp_path / "none.env"))
    demo = os.path.join(ROOT, "examples", "mailboxes.demo.yaml")
    assert fr.main(["--mailboxes", demo, "--only", "nope", "--list-mailboxes"]) == 2
    assert "no mailbox labelled nope" in capsys.readouterr().err


def test_skill_frontmatter_is_valid_yaml():
    """skills.sh and agents parse the SKILL.md header as YAML: a bare ': ' in the description breaks install."""
    text = open(os.path.join(ROOT, "SKILL.md"), encoding="utf-8").read()
    assert text.startswith("---\n")
    front = fr.parse_simple_yaml(text.split("---\n")[1])
    assert front["name"] == "receipts-to-expense-report"
    assert "expense report" in front["description"] and len(front["description"]) <= 200
    yaml = pytest.importorskip("yaml")
    assert yaml.safe_load(text.split("---\n")[1]) == front
