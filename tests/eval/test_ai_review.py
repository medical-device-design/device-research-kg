"""The committed AI review scores reproduce from the committed verdicts and keys."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
D = ROOT / "eval" / "review" / "ai_review"


def test_ai_review_scores_reproduce(tmp_path):
    before = json.loads((D / "ai_review_score.json").read_text())
    subprocess.run([sys.executable, str(D / "score_ai_review.py")], check=True, capture_output=True)
    after = json.loads((D / "ai_review_score.json").read_text())
    assert after == before
    assert after["items"] == 560
    assert (
        after["Abbott numbers"]["decoys_caught"]["correct"] == after["Abbott numbers"]["decoys_caught"]["n"]
    )
    assert after["agreement"]["all"]["n"] == 132


def test_blind_inputs_have_no_answer_columns():
    for f in (D / "blind").glob("*.csv"):
        header = f.read_text(encoding="utf-8").splitlines()[0].lower()
        for leak in ("system_status", "is_decoy", "confidence", "match_class", "stratum", "band"):
            assert leak not in header.split(","), (f.name, leak)
