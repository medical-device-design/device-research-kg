"""Streaming PubMed XML (baseline/update/EFetch) parser producing normalized rows.

One record at a time; elements are cleared after use so memory stays bounded.
A malformed record is quarantined; it never aborts the file.
"""
import datetime
import gzip
import re

from lxml import etree

PARSER_VERSION = '1.1'   # 1.1: reference-list citation texts (transient) for FDA reference citations
MONTHS = {m: i for i, m in enumerate(['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
SEASONS = {'spring': 3, 'summer': 6, 'fall': 9, 'autumn': 9, 'winter': 12}


def _t(e):
    return ''.join(e.itertext()).strip() if e is not None else None


def _int(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return None


def _month(v):
    if not v:
        return None
    v = v.strip().lower()
    if v.isdigit():
        n = int(v)
        return n if 1 <= n <= 12 else None
    return MONTHS.get(v[:3]) or SEASONS.get(v)


def _date(node):
    if node is None:
        return None, None, None, (None, None)
    y = _int(node.findtext('Year'))
    m = _month(node.findtext('Month') or node.findtext('Season'))
    d = _int(node.findtext('Day'))
    md = node.findtext('MedlineDate')
    if y is None and md:
        m2 = re.search(r'(1[6-9]\d\d|20\d\d)', md)
        y = int(m2.group(1)) if m2 else None
        if y and m is None:
            m3 = re.search(r'\b([A-Za-z]{3})', md)
            m = _month(m3.group(1)) if m3 else None
    date = None
    if y:
        try:
            date = datetime.date(y, m or 1, d or 1)
        except ValueError:
            date = None
    return y, m, d, (md, date)


def _simple_date(node):
    if node is None:
        return None
    y, m, d = _int(node.findtext('Year')), _month(node.findtext('Month')), _int(node.findtext('Day'))
    try:
        return datetime.date(y, m or 1, d or 1) if y else None
    except ValueError:
        return None


def iter_records(path):
    """Yield ('upsert', element) / ('delete', pmid) events from an XML or XML.GZ file or file object."""
    opener = gzip.open if str(path).endswith('.gz') else open
    with (opener(path, 'rb') if isinstance(path, (str, bytes)) or hasattr(path, '__fspath__') else path) as f:
        ctx = etree.iterparse(f, events=('end',), tag=('PubmedArticle', 'PubmedBookArticle', 'DeleteCitation'),
                              resolve_entities=False, no_network=True, huge_tree=True, recover=False)
        for _, e in ctx:
            if e.tag == 'DeleteCitation':
                for p in e.findall('PMID'):
                    yield 'delete', (p.text or '').strip()
            else:
                yield 'upsert', e
            e.clear()
            while e.getprevious() is not None:
                del e.getparent()[0]


def parse_article(e):
    """Return (record dict, transient texts). Raises ValueError for unusable records."""
    book = e.tag == 'PubmedBookArticle'
    c = e.find('BookDocument' if book else 'MedlineCitation')
    if c is None:
        raise ValueError('missing citation element')
    pmid_el = c.find('PMID')
    pmid = _int(pmid_el.text if pmid_el is not None else None)
    if not pmid or pmid <= 0:
        raise ValueError('invalid PMID')
    a = c if book else c.find('Article')
    if a is None:
        raise ValueError('missing Article')
    rec = dict(pmid=pmid, version=_int(pmid_el.get('Version')) or 1, kind='book' if book else 'article')
    title = _t(a.find('ArticleTitle')) or (_t(c.find('Book/BookTitle')) if book else None) or ''
    rec['title'] = title
    rec['vernacular_title'] = _t(a.find('VernacularTitle'))
    j = None if book else a.find('Journal')
    if j is not None:
        rec['journal_title'] = _t(j.find('Title'))
        rec['journal_iso'] = _t(j.find('ISOAbbreviation'))
        for issn in j.findall('ISSN'):
            rec['issn_electronic' if issn.get('IssnType') == 'Electronic' else 'issn_print'] = (issn.text or '').strip()
        ji = j.find('JournalIssue')
        if ji is not None:
            rec['volume'], rec['issue'] = ji.findtext('Volume'), ji.findtext('Issue')
            y, m, d, (md, date) = _date(ji.find('PubDate'))
            rec.update(pub_year=y, pub_month=m, pub_day=d, medline_date=md, pub_date=date)
    else:
        y, m, d, (md, date) = _date(c.find('Book/PubDate'))
        rec.update(pub_year=y, pub_month=m, pub_day=d, medline_date=md, pub_date=date)
        rec['journal_title'] = _t(c.find('Book/BookTitle'))
    info = None if book else c.find('MedlineJournalInfo')
    if info is not None:
        rec['nlm_unique_id'] = info.findtext('NlmUniqueID')
        rec['issn_linking'] = info.findtext('ISSNLinking')
        rec['journal_country'] = info.findtext('Country')
    rec['pages'] = a.findtext('Pagination/MedlinePgn')
    rec['epub_date'] = _simple_date(a.find('ArticleDate'))
    rec['date_completed'] = _simple_date(c.find('DateCompleted'))
    rec['date_revised'] = _simple_date(c.find('DateRevised'))
    pdata = e.find('PubmedBookData' if book else 'PubmedData')
    rec['pubmed_date'] = None
    if pdata is not None:
        for h in pdata.findall('History/PubMedPubDate'):
            if h.get('PubStatus') == 'pubmed':
                rec['pubmed_date'] = _simple_date(h)
        rec['pub_status'] = pdata.findtext('PublicationStatus')
    rec['languages'] = [x.text.strip() for x in (a.findall('Language') if not book else c.findall('Language')) if x.text]
    rec['citation_status'] = None if book else c.get('Status')
    rec['citation_owner'] = None if book else c.get('Owner')

    # identifiers
    ids, doi, pmc = [], None, None
    id_nodes = (pdata.findall('ArticleIdList/ArticleId') if pdata is not None else []) + (c.findall('ArticleIdList/ArticleId') if book else [])
    for x in id_nodes:
        scheme, value = (x.get('IdType') or 'unknown').lower(), (x.text or '').strip()
        if value:
            ids.append((scheme, value, 'ArticleIdList'))
            if scheme == 'doi' and not doi:
                doi = value.lower()
            if scheme == 'pmc' and not pmc:
                pmc = value.upper()
    for x in a.findall('ELocationID'):
        scheme, value = (x.get('EIdType') or 'unknown').lower(), (x.text or '').strip()
        if value:
            ids.append((scheme, value, 'ELocationID'))
            if scheme == 'doi' and not doi:
                doi = value.lower()
    for x in c.findall('OtherID'):
        if x.text and x.text.strip():
            ids.append(('otherid:' + (x.get('Source') or 'unknown').lower(), x.text.strip(), 'OtherID'))
    rec['doi'], rec['pmcid'] = doi, pmc

    authors = []
    for pos, au in enumerate(a.findall('AuthorList/Author'), 1):
        orcid = None
        for ident in au.findall('Identifier'):
            if (ident.get('Source') or '').upper() == 'ORCID' and ident.text:
                m = re.search(r'(\d{4}-\d{4}-\d{4}-\d{3}[\dX])', ident.text)
                orcid = m.group(1) if m else None
        affs = [_t(x.find('Affiliation')) for x in au.findall('AffiliationInfo')]
        aff_ids = [f"{(i.get('Source') or '').lower()}:{(i.text or '').strip()}" for x in au.findall('AffiliationInfo') for i in x.findall('Identifier') if i.text]
        authors.append(dict(pos=pos, last=au.findtext('LastName'), fore=au.findtext('ForeName'), initials=au.findtext('Initials'),
                            suffix=au.findtext('Suffix'), collective=_t(au.find('CollectiveName')), orcid=orcid,
                            equal_contrib=au.get('EqualContrib') == 'Y', affiliations=[x for x in affs if x], affiliation_ids=aff_ids))
    mesh = []
    for pos, h in enumerate(c.findall('MeshHeadingList/MeshHeading'), 1):
        d = h.find('DescriptorName')
        if d is None:
            continue
        qs = h.findall('QualifierName')
        mesh.append(dict(pos=pos, ui=d.get('UI'), name=_t(d), major=d.get('MajorTopicYN') == 'Y',
                         q_uis=[q.get('UI') for q in qs], q_names=[_t(q) for q in qs], q_major=[q.get('MajorTopicYN') == 'Y' for q in qs]))
    pubtypes = [dict(ui=x.get('UI'), name=_t(x)) for x in (a.findall('PublicationTypeList/PublicationType') + (c.findall('PublicationType') if book else []))]
    grants = [dict(grant_id=g.findtext('GrantID'), acronym=g.findtext('Acronym'), agency=g.findtext('Agency'), country=g.findtext('Country'))
              for g in (a.findall('GrantList/Grant') if not book else c.findall('GrantList/Grant'))]
    keywords = [dict(owner=kl.get('Owner'), keyword=_t(k), major=k.get('MajorTopicYN') == 'Y')
                for kl in c.findall('KeywordList') for k in kl.findall('Keyword') if _t(k)]
    chemicals = [dict(ui=(x.find('NameOfSubstance').get('UI') if x.find('NameOfSubstance') is not None else None),
                      name=_t(x.find('NameOfSubstance')), registry=x.findtext('RegistryNumber')) for x in c.findall('ChemicalList/Chemical')]
    suppl = [dict(ui=x.get('UI'), name=_t(x), type=x.get('Type')) for x in c.findall('SupplMeshList/SupplMeshName')]
    corrections = [dict(reftype=x.get('RefType'), ref_pmid=_int(x.findtext('PMID'))) for x in c.findall('CommentsCorrectionsList/CommentsCorrections')]
    refs, ref_citations = [], []
    if pdata is not None:
        for pos, r in enumerate(pdata.findall('ReferenceList/Reference'), 1):
            cit = _t(r.find('Citation'))
            if cit:
                ref_citations.append((pos, cit))     # transient (FDA identifiers in references); never stored as text
            for x in r.findall('ArticleIdList/ArticleId'):
                if x.text and x.text.strip():
                    refs.append(dict(pos=pos, scheme=(x.get('IdType') or 'unknown').lower(), value=x.text.strip()))
    databanks = [dict(bank=b.findtext('DataBankName'), accession=(x.text or '').strip())
                 for b in a.findall('DataBankList/DataBank') for x in b.findall('AccessionNumberList/AccessionNumber') if x.text]
    abstract_parts = []
    for x in a.findall('Abstract/AbstractText'):
        label, body = x.get('Label'), _t(x)
        if body:
            abstract_parts.append(f'{label}: {body}' if label else body)
    abstract = '\n'.join(abstract_parts)
    rec.update(has_abstract=bool(abstract), abstract_chars=len(abstract), n_authors=len(authors), n_mesh=len(mesh), n_refs=len({r['pos'] for r in refs}))
    children = dict(authors=authors, mesh=mesh, pubtypes=pubtypes, ids=[dict(scheme=s, value=v, origin=o) for s, v, o in ids],
                    grants=grants, keywords=keywords, chemicals=chemicals, suppl=suppl, corrections=corrections,
                    refs=refs, databanks=databanks, ref_citations=ref_citations)
    return rec, children, abstract
