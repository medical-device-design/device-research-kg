"""Regulatory and registry identifier recognition, normalized to FDA graph literal conventions.

FDA literals keep source case: k510Number "K123456", deNovoNumber "DEN123456",
pmaNumber "P123456"/"N12345" + supplementNumber "S001", hdeNumber "H123456",
productCode "ABC". Matching is done on these literals, never on reconstructed IRIs.
"""
import re

WINDOW = 80
_CTX = {
    '510k': re.compile(r'510\s*\(?\s*k\s*\)?|premarket notification|\bFDA\b|clearance|cleared|K[- ]?numbers?', re.I),
    'pma': re.compile(r'\bPMA\b|pre-?market approval|\bFDA\b|approval order|supplement', re.I),
    'denovo': re.compile(r'de\s*novo|\bFDA\b|classification request', re.I),
    'hde': re.compile(r'\bHDE\b|humanitarian device|\bFDA\b|\bHUD\b', re.I),
}
_SEP = r'\s?[-\u2010-\u2015]?\s?'
# PMA/HDE supplement after the number: "/S012", " S012", "-S012", "/S-12", ", S12" (normalized to S + 3 digits)
_SUPP = r'(?:\s*[/,]?\s*[-\u2010-\u2015]?\s*(S\s?-?\d{1,4}))?'
_PATTERNS = [
    # scheme, regex, groups -> (number, supplement). Case-insensitive; a lowercase prefix (k123456, p123456) is accepted
    # only with regulatory context nearby, because lowercase letter+digits also occur in DOIs and URLs.
    ('510k', re.compile(r'(?<![A-Za-z0-9])(K)' + _SEP + r'(\d{6})(?![0-9])', re.I)),
    ('denovo', re.compile(r'(?<![A-Za-z0-9])(DEN)' + _SEP + r'(\d{6})(?![0-9])', re.I)),
    ('pma', re.compile(r'(?<![A-Za-z0-9])(P)' + _SEP + r'(\d{6})' + _SUPP + r'(?![0-9])', re.I)),
    ('pma-n', re.compile(r'(?<![A-Za-z0-9])(N)' + _SEP + r'(\d{5})' + _SUPP + r'(?![0-9])', re.I)),
    ('hde', re.compile(r'(?<![A-Za-z0-9])(H)' + _SEP + r'(\d{6})' + _SUPP + r'(?![0-9])', re.I)),
]
NCT = re.compile(r'(?<![A-Za-z0-9])NCT\s?(\d{8})(?![0-9])', re.I)
# label case-insensitive ("Product code", "PRODUCT CODE", "procode"); the codes themselves must be upper case
PRODUCT_CODE = re.compile(r'(?i:product\s+codes?|procodes?)\s*(?:\(s\))?\s*[:=(#]?\s*((?:[A-Z]{3}(?![A-Za-z])(?:\s*(?:,|and|/|&)\s*)?)+)')
GS1_DI = re.compile(r'\(01\)\s?(\d{14})')
# reference-list citations: an FDA identifier counts only when the citation itself is about an FDA document
REF_CTX = re.compile(r'accessdata\.fda\.gov|cdrh_docs|\bFDA\b|Food and Drug Administration|510\s*\(?\s*k\s*\)?|premarket|pre-market'
                     r'|\bPMA\b|summary of safety|\bSSED\b|de\s*novo|decision summary|\bHDE\b|humanitarian device', re.I)


def _context(text, start, end, scheme):
    lo, hi = max(0, start - WINDOW), min(len(text), end + WINDOW)
    return bool(_CTX[scheme].search(text, lo, hi)) if scheme in _CTX else True


def normalize_supplement(raw):
    """'S12' / 'S-012' / 's 0012' -> 'S012' (FDA supplementNumber literals are S + 3 digits)."""
    if not raw:
        return None
    digits = re.sub(r'\D', '', raw)
    return 'S' + (digits.zfill(3) if len(digits) <= 3 else digits.lstrip('0').zfill(3)) if digits else None


def _fda_ids(text, location, ctx_fn):
    out = []
    for scheme, rx in _PATTERNS:
        for m in rx.finditer(text):
            prefix, digits = m.group(1), m.group(2)
            supp = normalize_supplement(m.group(3)) if m.lastindex and m.lastindex >= 3 else None
            ctx_scheme = 'pma' if scheme == 'pma-n' else scheme
            ctx = ctx_fn(m, ctx_scheme)
            if (scheme == 'pma-n' or not prefix.isupper()) and not ctx:
                continue      # N-numbers and lowercase prefixes only with explicit regulatory context
            value = ('N' if scheme == 'pma-n' else {'510k': 'K', 'denovo': 'DEN', 'pma': 'P', 'hde': 'H'}[scheme]) + digits
            out.append(dict(scheme='pma' if scheme == 'pma-n' else scheme, value=value, supplement=supp, location=location,
                            context=ctx, start=m.start()))
    return out


def extract(text, location):
    """Return identifier mentions: dicts(scheme, value, supplement, location, context, start)."""
    if not text:
        return []
    out = _fda_ids(text, location, lambda m, sch: _context(text, m.start(), m.end(), sch))
    for m in NCT.finditer(text):
        out.append(dict(scheme='nct', value='NCT' + m.group(1), supplement=None, location=location, context=True, start=m.start()))
    for m in PRODUCT_CODE.finditer(text):
        for code in re.findall(r'[A-Z]{3}', m.group(1)):
            out.append(dict(scheme='product-code', value=code, supplement=None, location=location, context=True, start=m.start()))
    for m in GS1_DI.finditer(text):
        out.append(dict(scheme='udi-di', value=m.group(1), supplement=None, location=location, context=True, start=m.start()))
    return out


def is_reference(location):
    return (location or '').startswith('reference')


def extract_references(citations):
    """FDA identifiers in reference-list citations [(position, citation text)] -> mentions with location 'reference:<position>'.
    Only citations that are themselves about an FDA document (FDA URL, 510(k), PMA, SSED, De Novo, HDE ...) count; the first
    citing reference is kept. NCT numbers and product codes in references are ignored."""
    out, seen = [], set()
    for pos, text in citations or []:
        if not text or not REF_CTX.search(text):
            continue
        for m in _fda_ids(text, f'reference:{pos}', lambda m, sch: True):
            k = (m['scheme'], m['value'], m['supplement'])
            if k not in seen:
                seen.add(k)
                out.append(m)
    return out


def normalize_fda_literal(scheme, value):
    """Normalize an FDA-graph literal into (scheme, number) or None. Dirty source values are tolerated."""
    if value is None:
        return None
    v = re.sub(r'&nbsp;|\s+', '', str(value)).upper()
    if scheme == 'product-code':
        m = re.match(r'([A-Z]{3})', v)
        return m.group(1) if m else None
    pats = {'510k': r'K\d{6}', 'denovo': r'DEN\d{6}', 'pma': r'[PN]\d{5,6}', 'hde': r'H\d{6}', 'supplement': r'S\d{3,4}'}
    m = re.fullmatch(pats[scheme], v)
    return m.group(0) if m else None


def normalize_nct(value):
    m = re.fullmatch(r'NCT\s?(\d{8})', (value or '').strip(), re.I)
    return 'NCT' + m.group(1) if m else None
