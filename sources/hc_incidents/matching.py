"""Health Canada preferred-name code -> FDA product code matcher.

A Health Canada PREF_NAME_CODE such as ``87JDN`` is a 2-digit FDA review-panel number
(87 = Orthopedic) followed by three letters. Most of the time the three letters ARE the
FDA product code for the same device type, but Health Canada also minted its own codes,
and FDA later re-used some of those letter combinations for unrelated devices
(e.g. ``84QKQ`` "CLAMP, SKULL" vs FDA ``QKQ`` digital-pathology software). So the
suffix alone is never trusted: every candidate is checked on two independent signals:

1. name similarity of the Health Canada description vs the FDA product-code label
   (normalised tokens: punctuation removed, abbreviations expanded, plural stripped,
   stop-words dropped; word order is irrelevant because sets are compared), and
2. whether the 2-digit panel number agrees with the FDA medical specialty of the code
   (from ``ex:medicalSpecialtyDescription``, falling back to the 21 CFR part of the
   regulation number).

Classes (``match_class``; the finer ``rule`` and fixed ``confidence`` are in CONFIDENCE):
  agree            names agree (normalised token Jaccard or containment >= 0.5)
  partial          some name overlap (0.25-0.5), or no overlap but same panel (possible FDA rename)
  collision        suffix shared by an unrelated FDA code (incl. all Health Canada Q-Z codes)
  unverifiable     FDA code exists but the KG holds no official name for it (only MAUDE brand names)
  no_fda_code      no FDA product code with these letters
  hc_general_code  Health Canada catch-all "<panel>ZZZ GENERAL CODE" / "99ZZZ UNASSIGNED"
A link node is asserted (``linked``) only when confidence >= LINK_THRESHOLD (0.6): every
agree and every partial with some name overlap. Possible renames (no name overlap, same
panel), unverifiable and collision candidates are recorded as rejected candidates.
"""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pandas as pd

METHOD = "pref-code-suffix+name-check"

# FDA review-panel numbers used as the 2-digit prefix (21 CFR 862-892 device panels)
PANEL = {
    "73": "Anesthesiology",
    "74": "Cardiovascular",
    "75": "Clinical Chemistry",
    "76": "Dental",
    "77": "Ear, Nose, Throat",
    "78": "Gastroenterology, Urology",
    "79": "General, Plastic Surgery",
    "80": "General Hospital",
    "81": "Hematology",
    "82": "Immunology",
    "83": "Microbiology",
    "84": "Neurology",
    "85": "Obstetrics/Gynecology",
    "86": "Ophthalmic",
    "87": "Orthopedic",
    "88": "Pathology",
    "89": "Physical Medicine",
    "90": "Radiology",
    "91": "Clinical Toxicology",
}
# 21 CFR part -> possible specialties (some parts hold two panels)
CFR_PART = {
    "862": {"Clinical Chemistry", "Clinical Toxicology"},
    "864": {"Hematology", "Pathology"},
    "866": {"Immunology", "Microbiology"},
    "868": {"Anesthesiology"},
    "870": {"Cardiovascular"},
    "872": {"Dental"},
    "874": {"Ear, Nose, Throat"},
    "876": {"Gastroenterology, Urology"},
    "878": {"General, Plastic Surgery"},
    "880": {"General Hospital"},
    "882": {"Neurology"},
    "884": {"Obstetrics/Gynecology"},
    "886": {"Ophthalmic"},
    "888": {"Orthopedic"},
    "890": {"Physical Medicine"},
    "892": {"Radiology"},
}

STOP = {
    "AND",
    "OR",
    "OF",
    "FOR",
    "THE",
    "WITH",
    "A",
    "AN",
    "TO",
    "IN",
    "ON",
    "BY",
    "USE",
    "USED",
    "W",
    "DEVICE",
}
ABBREV = {
    "CONC": "CONCENTRATION",
    "ACCY": "ACCESSORY",
    "ACCYS": "ACCESSORY",
    "ACCESS": "ACCESSORY",
    "ACCESSORIES": "ACCESSORY",
    "ASSY": "ASSEMBLY",
    "INSTR": "INSTRUMENT",
    "INSTRUMENTATION": "INSTRUMENT",
    "SURG": "SURGICAL",
    "ELECTR": "ELECTRODE",
    "ELEC": "ELECTRIC",
    "ELECTRICAL": "ELECTRIC",
    "DIAG": "DIAGNOSTIC",
    "STIM": "STIMULATOR",
    "SYS": "SYSTEM",
    "TRANS": "TRANSCUTANEOUS",
    "EXT": "EXTERNAL",
    "IMPL": "IMPLANTABLE",
    "IMPLANTED": "IMPLANTABLE",
    "IV": "INTRAVASCULAR",
    "INTRAVENOUS": "INTRAVASCULAR",
    "OPHTHALMIC": "OPHTHALMIC",
    "ORTHOPAEDIC": "ORTHOPEDIC",
    "ANAESTHESIA": "ANESTHESIA",
    "ANAESTHETIC": "ANESTHETIC",
    "HAEMODIALYSIS": "HEMODIALYSIS",
    "HEMO": "HEMODIALYSIS",
    "CATH": "CATHETER",
    "TUBING": "TUBE",
    "NONSTERILE": "NON STERILE",
    "DISPOSABLE": "SINGLE USE",
    "REPROCESSED": "REPROCESSED",
    "MGMT": "MANAGEMENT",
    "PROSTH": "PROSTHESIS",
    "ULTRASONIC": "ULTRASOUND",
    "REAGENTS": "REAGENT",
}
_PUNCT = re.compile(r"[^A-Z0-9]+")


def _stem(tok: str) -> str:
    if len(tok) > 4 and tok.endswith("IES"):
        return tok[:-3] + "Y"
    if len(tok) > 3 and tok.endswith("S") and not tok.endswith(("SS", "US", "IS")):
        return tok[:-1]
    return tok


def tokens(text: str | None) -> frozenset:
    if not text:
        return frozenset()
    t = text.upper().replace("&", " AND ")
    t = t.replace("NON-", "NON ")
    out = []
    for w in _PUNCT.split(t):
        if not w:
            continue
        w = ABBREV.get(w, w)
        for part in w.split():
            if part in STOP:
                continue
            out.append(_stem(part))
    return frozenset(out)


def raw_tokens(text: str | None) -> frozenset:
    """Probe-rule tokens (2026-12-08 probe): upper-case alphanumeric runs, nothing else."""
    return frozenset(w for w in _PUNCT.split((text or "").upper()) if w)


def jaccard(a: frozenset, b: frozenset) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def containment(a: frozenset, b: frozenset) -> float:
    return len(a & b) / min(len(a), len(b)) if a and b else 0.0


def _unq(v: str) -> str:
    v = v.strip()
    if v.startswith('"') and '"' in v[1:]:
        v = v[1 : v.rindex('"')]
    if v.startswith("<") and v.endswith(">"):
        v = v[1:-1]
    return v.replace('\\"', '"')


def load_fda_codes(path: Path) -> pd.DataFrame:
    """Read the FRINK product-code TSV (SPARQL TSV results: ?pc ?code ?label ?spec ?reg ?cls ?alts)."""
    rows = []
    with open(path, encoding="utf-8") as fh:
        rd = csv.reader(fh, delimiter="\t", quoting=csv.QUOTE_NONE)
        header = [h.lstrip("?") for h in next(rd)]
        for rec in rd:
            rec = rec + [""] * (len(header) - len(rec))
            d = {h: _unq(v) for h, v in zip(header, rec, strict=False)}
            reg = d.get("reg", "")
            m = re.search(r"/regulation/(\d{3})_", reg)
            rows.append(
                {
                    "fda_code": d["code"],
                    "fda_iri": d["pc"],
                    "fda_label": d.get("label") or None,
                    "fda_specialty": d.get("spec") or None,
                    "fda_cfr_part": m.group(1) if m else None,
                    "fda_alt": d.get("alts") or None,
                }
            )
    df = pd.DataFrame(rows)
    # one row per code (GROUP BY may yield duplicates if a code has two labels)
    return df.drop_duplicates("fda_code").set_index("fda_code", drop=False)


def specialty_agree(prefix: str, fda_specialty: str | None, cfr_part: str | None):
    """True / False / None (unknown) - does the HC panel number fit the FDA code's specialty?"""
    expected = PANEL.get(prefix)
    if expected is None:
        return None
    if fda_specialty and fda_specialty not in ("Unknown", ""):
        return fda_specialty == expected
    if cfr_part and cfr_part in CFR_PART:
        return expected in CFR_PART[cfr_part]
    return None


def score(hc_desc: str, fda_label: str | None, fda_alt: str | None) -> dict:
    a = tokens(hc_desc)
    label = fda_label
    used_alt = False
    if not (isinstance(label, str) and label) and isinstance(fda_alt, str) and fda_alt:
        label = fda_alt.split(" || ")[0]
        used_alt = True
    b = tokens(label)
    j = jaccard(a, b)
    c = containment(a, b)
    name_sim = max(j, 0.85 * c if min(len(a), len(b)) >= 2 else 0.0)
    return {
        "jaccard_raw": round(jaccard(raw_tokens(hc_desc), raw_tokens(fda_label)), 3),
        "jaccard_norm": round(j, 3),
        "containment": round(c, 3),
        "name_sim": round(name_sim, 3),
        "used_alt_label": used_alt,
        "shared_tokens": " ".join(sorted(a & b)),
    }


HC_OWN_LETTERS = set("QRSTUVWXYZ")
LINK_THRESHOLD = 0.6

# (match_class, confidence) for each evidence pattern; see DECISIONS.md D5 for the hand check
CONFIDENCE = {
    "agree/panel-agree": 0.95,
    "agree/panel-unknown": 0.85,
    "agree/panel-disagree": 0.8,
    "agree/alt-label-only": 0.6,
    "partial/panel-agree": 0.7,
    "partial/panel-unknown": 0.65,
    "partial/panel-disagree": 0.6,
    "rename?/panel-agree": 0.5,
    "unverifiable/no-official-name": 0.3,
    "collision/hc-own-letter-range": 0.02,
    "collision/names-disagree": 0.05,
}


def classify(suffix: str, name_sim: float, agree, has_official_name: bool, used_alt: bool) -> tuple[str, str]:
    """Return (match_class, rule) for a Health Canada code whose suffix exists as an FDA code."""
    if suffix[0] in HC_OWN_LETTERS:
        # Health Canada's own codes use Q-Z; FDA only started minting Q/R/S codes after ~2017,
        # so a shared suffix there is a coincidence (0 of 245 such codes had agreeing names).
        return "collision", "collision/hc-own-letter-range"
    if used_alt or not has_official_name:
        if name_sim >= 0.5:
            return "agree", "agree/alt-label-only"
        return "unverifiable", "unverifiable/no-official-name"
    if name_sim >= 0.5:
        if agree is True:
            return "agree", "agree/panel-agree"
        if agree is None:
            return "agree", "agree/panel-unknown"
        if name_sim >= 0.55:
            return "agree", "agree/panel-disagree"
        return "partial", "partial/panel-disagree"
    if name_sim >= 0.25:
        if agree is True:
            return "partial", "partial/panel-agree"
        return "partial", "partial/panel-unknown" if agree is None else "partial/panel-disagree"
    if agree is True:
        return "partial", "rename?/panel-agree"
    return "collision", "collision/names-disagree"


def is_linked(confidence) -> bool:
    return confidence is not None and confidence >= LINK_THRESHOLD


def classify_all(pref: pd.DataFrame, fda: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for r in pref.itertuples(index=False):
        code = r.PREF_NAME_CODE.strip()
        desc = r.PREF_DESC_E.strip()
        pfx, sfx = code[:2], code[2:]
        base = {
            "pref_code": code,
            "panel_prefix": pfx,
            "panel_expected": PANEL.get(pfx),
            "suffix": sfx,
            "hc_desc": desc,
        }
        if sfx == "ZZZ":
            rows.append(
                {
                    **base,
                    "fda_code": None,
                    "fda_label": None,
                    "match_class": "hc_general_code",
                    "rule": "hc-general-code",
                    "baseline_class": "no_fda_code" if sfx not in fda.index else "collision",
                    "linked": False,
                    "confidence": None,
                    "specialty_agree": None,
                }
            )
            continue
        if sfx not in fda.index:
            rows.append(
                {
                    **base,
                    "fda_code": None,
                    "fda_label": None,
                    "match_class": "no_fda_code",
                    "rule": "no-fda-code",
                    "baseline_class": "no_fda_code",
                    "linked": False,
                    "confidence": None,
                    "specialty_agree": None,
                }
            )
            continue
        f = fda.loc[sfx]
        agree = specialty_agree(pfx, f["fda_specialty"], f["fda_cfr_part"])
        s = score(desc, f["fda_label"], f["fda_alt"])
        has_name = isinstance(f["fda_label"], str) and bool(f["fda_label"])
        cls, rule = classify(sfx, s["name_sim"], agree, has_name, s["used_alt_label"])
        s["confidence"] = CONFIDENCE[rule]
        jr = s["jaccard_raw"]
        baseline = "agree" if jr >= 0.5 else ("partial" if jr >= 0.25 else "collision")
        evidence = (
            f"HC {code} '{desc}' vs FDA {sfx} '{f['fda_label'] if has_name else f['fda_alt']}'; "
            f"token Jaccard {s['jaccard_norm']}, containment {s['containment']}; "
            f"panel {pfx} ({PANEL.get(pfx, '?')}) vs FDA specialty "
            f"{f['fda_specialty'] or ('CFR ' + str(f['fda_cfr_part']))}: "
            f"{'agree' if agree else 'disagree' if agree is False else 'unknown'}"
        )
        rows.append(
            {
                **base,
                "fda_code": sfx,
                "fda_label": f["fda_label"] if has_name else f["fda_alt"],
                "fda_specialty": f["fda_specialty"],
                "fda_cfr_part": f["fda_cfr_part"],
                "specialty_agree": agree,
                **s,
                "match_class": cls,
                "rule": rule,
                "baseline_class": baseline,
                "linked": is_linked(s["confidence"]),
                "evidence": evidence,
            }
        )
    return pd.DataFrame(rows)
