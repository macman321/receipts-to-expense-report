"""build_claim.py: validation, CSV and summary output from the fictional example claim."""
import csv
import json
import os
import subprocess
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "scripts", "build_claim.py")
CATS = os.path.join(ROOT, "templates", "categories.example.json")


def run(*args):
    return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True)


def test_example_claim_builds(tmp_path):
    r = run(os.path.join(ROOT, "templates", "claim.example.json"), "--categories", CATS, "--out", str(tmp_path),
            "--no-file-check")
    assert r.returncode == 0, r.stderr
    rows = list(csv.DictReader(open(tmp_path / "claim.csv")))
    assert len(rows) == 6
    assert rows[0]["Category"] == "Air Fare" and rows[0]["CategoryCode"] == "TRAVEL-AIR"
    assert round(sum(float(x["Amount"]) for x in rows), 2) == 735.75
    summary = (tmp_path / "summary.md").read_text()
    assert "| **Total** | **735.75** |" in summary and "Not submitted anywhere" in r.stdout


def write_claim(tmp_path, lines):
    p = tmp_path / "claim.json"
    p.write_text(json.dumps({"title": "t", "date": "2026-05-08", "lines": lines}))
    return str(p)


def test_bad_lines_are_refused(tmp_path):
    p = write_claim(tmp_path, [{"date": "05/04/2026", "category": "air", "merchant": "m", "amount": "x"},
                               {"date": "2026-05-04", "category": "nope", "merchant": "m", "amount": -1}])
    r = run(p, "--categories", CATS, "--no-file-check")
    assert r.returncode != 0
    assert "date must be YYYY-MM-DD" in r.stderr and "amount must be a number" in r.stderr
    assert "category 'nope' not in categories file" in r.stderr and "must be positive" in r.stderr
    assert not (tmp_path / "claim.csv").exists()


def test_duplicate_and_missing_file_warnings(tmp_path):
    line = {"date": "2026-05-04", "category": "meals", "merchant": "Sample Diner", "amount": 27.1,
            "file": "receipts/missing.jpg"}
    r = run(write_claim(tmp_path, [line, dict(line)]), "--categories", CATS)
    assert r.returncode == 0
    assert "duplicate of line 1" in r.stdout and "receipt file not found" in r.stdout
