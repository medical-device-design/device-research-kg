"""CVSS v2.0 and v4.0 scores (CSAF `cvss_v2`, `cvss_v4`) next to v3.x: the build must validate, keep every
score with its own version, and take the vulnerability maximum over v3.x scores only. A v4.0 score in a
future ICSMA advisory must not block the monthly update."""

from __future__ import annotations

import importlib.util
import json
import shutil
from decimal import Decimal

import pytest
from fixture_raw import write_raw
from test_validator_mutations import NS, RUN, SRC, _checks, _env, _run

_spec = importlib.util.spec_from_file_location("dc_cvss_for_tests", SRC / "cvss.py")
cvss = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(cvss)

SCORE_CHECK = (
    "CVSS base score agrees with its vector (v2.0, v3.x recomputed; v4.0 vector well-formed, "
    "score 0-10); cvssVersion = vector version"
)
MAX_CHECK = "vulnerability maxCvssV3 / severity = max over its CVSS 3.x scores (none if it has none)"


@pytest.fixture(scope="module")
def built_multi(tmp_path_factory):
    base = tmp_path_factory.mktemp("cvss")
    raw = write_raw(base / "raw", multi_cvss=True)
    expected = base / "expected.json"
    names = [p.stem for p in (SRC / "queries").glob("q*.rq")]
    expected.write_text(json.dumps({n: ({"endpoint_only": True} if n.startswith("q04") else {"min_rows": 0})
                                    for n in names}))  # fmt: skip
    env = _env(raw, expected)
    src = base / "device_cyber"
    for script in ("fetch.py", "eda/run_eda.py", "transform.py"):
        r = _run(script, src, env)
        assert r.returncode == 0, script + r.stdout + r.stderr
    return src, env


def _validate(built, tmp_path, mutate=None) -> dict:
    src0, env = built
    src = tmp_path / "device_cyber"
    shutil.copytree(src0, src)
    if mutate:
        (nt,) = sorted((src / "out" / RUN).glob("*.nt"))
        lines = nt.read_text().splitlines()
        new = mutate(list(lines))
        assert new != lines
        nt.write_text("\n".join(new) + "\n")
    r = _run("validate.py", src, env)
    val = json.loads((src / "runs" / RUN / "validation.json").read_text())
    val["_exit"] = r.returncode
    return val


def _graph(built) -> list[str]:
    (nt,) = sorted((built[0] / "out" / RUN).glob("*.nt"))
    return nt.read_text().splitlines()


def test_v2_and_v4_scores_validate(built_multi, tmp_path):
    val = _validate(built_multi, tmp_path)
    assert val["_exit"] == 0 and val["passed"], [
        c for c in _checks(val).values() if c["status"] in ("fail", "skip")
    ]
    by_ver = _checks(val)[SCORE_CHECK]["by_version"]
    assert by_ver.get("2.0") == 2 and by_ver.get("4.0") == 2 and by_ver.get("3.1", 0) >= 4


def test_each_score_keeps_its_version_and_max_is_v3_only(built_multi):
    g = _graph(built_multi)
    vuln = f"<{NS}id/vulnerability/"

    def obj(cve, pred):
        return [ln.split(" ", 2)[2].rsplit(" .", 1)[0] for ln in g
                if ln.startswith(f"{vuln}{cve}>") and f"/ns/{pred}>" in ln]  # fmt: skip

    versions = sorted(ln.split(" ", 2)[2].split('"')[1] for ln in g
                      if "/ns/cvssVersion>" in ln and "cve_2026_010" in ln.lower())  # fmt: skip
    assert versions == ["2.0", "2.0", "3.1", "4.0", "4.0"], versions
    # CVE-2026-0101: v3.1 9.1, v4.0 9.3 -> the v3 maximum is 9.1, not 9.3
    assert [Decimal(x.split('"')[1]) for x in obj("CVE-2026-0101", "maxCvssV3")] == [Decimal("9.1")]
    # CVE-2026-0102: v4.0 + v2.0 only -> no v3 maximum and no v3 severity
    assert obj("CVE-2026-0102", "maxCvssV3") == [] and obj("CVE-2026-0102", "severity") == []


def _swap(lines, must, old, new):
    for i, ln in enumerate(lines):
        if all(m in ln for m in must) and old in ln:
            lines[i] = ln.replace(old, new, 1)
            return lines
    raise AssertionError(f"no line with {must} / {old}")


@pytest.mark.parametrize(
    "mid,mutate,check",
    [
        ("v4_vector_missing_base_metric",
         lambda L: _swap(L, ["/vector>"], "/SC:N/SI:N/SA:N", "/SC:N/SI:N"), SCORE_CHECK),
        ("v2_score_inconsistent_with_vector",
         lambda L: _swap(L, ["/baseScore>", "/2_0/"], '"7.5"', '"5.0"'), SCORE_CHECK),
        ("v4_labelled_as_v3",
         lambda L: _swap(L, ["/cvssVersion>"], '"4.0"', '"3.1"'), SCORE_CHECK),
        ("v4_score_counted_in_v3_max",
         lambda L: _swap(L, ["/maxCvssV3>", "CVE-2026-0101"], '"9.1"', '"9.3"'), MAX_CHECK),
    ],
)  # fmt: skip
def test_multi_version_mutations_fail(built_multi, tmp_path, mid, mutate, check):
    val = _validate(built_multi, tmp_path, mutate)
    assert val["_exit"] != 0 and not val["passed"], mid
    assert _checks(val)[check]["status"] == "fail", (mid, _checks(val)[check])


@pytest.mark.parametrize(
    "vector,score",
    [("AV:N/AC:L/Au:N/C:P/I:P/A:P", "7.5"), ("AV:N/AC:L/Au:N/C:C/I:C/A:C", "10.0"),
     ("AV:N/AC:M/Au:N/C:P/I:N/A:N", "4.3"), ("(AV:N/AC:L/Au:S/C:P/I:P/A:P)", "6.5"),
     ("AV:A/AC:L/Au:N/C:C/I:C/A:C", "8.3"), ("AV:L/AC:L/Au:N/C:N/I:N/A:N", "0.0")],
)  # fmt: skip
def test_cvss_v2_base_score(vector, score):
    assert cvss.base_score_v2(vector) == Decimal(score)


def test_cvss_check_rejects_version_mismatch_and_bad_v4():
    v31 = "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H"
    v4 = "CVSS:4.0/AV:N/AC:L/AT:N/PR:N/UI:N/VC:H/VI:H/VA:H/SC:N/SI:N/SA:N"
    assert cvss.check(v31, "3.1", Decimal("9.8")) is None
    assert cvss.check(v4, "4.0", Decimal("9.3")) is None
    assert "vector is CVSS 3.1" in cvss.check(v31, "4.0", Decimal("9.8"))
    assert "base metrics" in cvss.check(v4.replace("/AT:N", ""), "4.0", Decimal("9.3"))
    assert "base metrics" in cvss.check(v4.replace("UI:N", "UI:X"), "4.0", Decimal("9.3"))
    assert "outside 0-10" in cvss.check(v4, "4.0", Decimal("10.5"))
    assert cvss.severity_for("2.0", Decimal("7.5")) == "HIGH"
    assert cvss.severity_for("4.0", Decimal("9.3")) == "CRITICAL"
