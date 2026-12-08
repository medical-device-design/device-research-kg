"""Generate resources/vocab/invitro-mesh-2026.json from the NLM MeSH descriptor file (desc2026.xml.gz).

Run: python scripts/build_invitro_vocab.py /path/to/desc2026.gz
  d25        descriptors in tree D25 (Biomedical and Dental Materials) minus invitro.D25_EXCLUDE: PubTator3 chemicals with these UIs are materials
  materials  curated material label (scraperkg.invitro.MATERIALS) -> [UI, MeSH name] by exact (normalized) term match, else null
  pubtypes   publication-type name -> UI (tree V), so processed scraper tables (names only) map to MeSH IRIs
No UI is typed by hand; everything is looked up in the descriptor file.
"""
import gzip
import json
import sys
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from mdkg.detect import norm_phrase  # noqa: E402
from mdkg.scraperkg.invitro import D25_EXCLUDE, MATERIALS  # noqa: E402

OUT = ROOT / 'resources' / 'vocab' / 'invitro-mesh-2026.json'
# label -> extra MeSH strings to try (synonyms that differ from our label); still matched against the file
ALIASES = {'hydroxyapatite': ['durapatite'], 'polymethyl methacrylate': ['polymethyl methacrylate'], 'polydimethylsiloxane': ['dimethylpolysiloxanes'],
           'silicone': ['silicones'], 'polyurethane': ['polyurethanes'], 'alginate': ['alginates'], 'polyethylene glycol': ['polyethylene glycols'],
           'cobalt-chromium alloy': ['chromium alloys'], 'nitinol': ['nitinol'], 'bioactive glass': ['bioactive glass'], 'carbon nanotubes': ['nanotubes carbon'],
           'silver nanoparticles': ['silver nanoparticles'], 'gold nanoparticles': ['gold nanoparticles'], 'composite resin': ['composite resins'],
           'glass ionomer': ['glass ionomer cements'], 'calcium phosphate': ['calcium phosphates'], 'bone cement': ['bone cements'],
           'polyester (PET)': ['polyethylene terephthalates'], 'decellularized matrix': ['decellularized extracellular matrix'],
           'alumina': ['aluminum oxide'], 'hydrogel': ['hydrogels'],
           'PLGA': ['polylactic acid polyglycolic acid copolymer'], 'resin cement': ['resin cements'], 'fibrin': ['fibrin tissue adhesive']}


def main(desc):
    term_ui, names, d25, pubtypes = {}, {}, {}, {}
    with gzip.open(desc) as f:
        for _, e in etree.iterparse(f, tag='DescriptorRecord', resolve_entities=False, no_network=True):
            ui, name = e.findtext('DescriptorUI'), e.findtext('DescriptorName/String')
            trees = [t.text for t in e.findall('TreeNumberList/TreeNumber') if t.text]
            names[ui] = name
            if any(t.startswith('D25') for t in trees) and name not in D25_EXCLUDE:
                d25[ui] = name
            if any(t.startswith('V') for t in trees):
                pubtypes[name] = ui
            for t in e.findall('ConceptList/Concept/TermList/Term/String'):
                p = norm_phrase(t.text or '')
                if p:
                    term_ui.setdefault(p, set()).add(ui)
            e.clear()
            while e.getprevious() is not None:
                del e.getparent()[0]
    materials = {}
    for label in MATERIALS:
        hit = None
        for cand in [label] + ALIASES.get(label, []):
            uis = term_ui.get(norm_phrase(cand), set())
            if len(uis) == 1:
                ui = next(iter(uis))
                hit = [ui, names[ui]]
                break
        materials[label] = hit
    payload = dict(source=Path(desc).name, d25=d25, materials=materials, pubtypes=pubtypes)
    OUT.write_text(json.dumps(payload, indent=0, sort_keys=True, ensure_ascii=False))
    print(OUT, 'd25', len(d25), 'materials resolved', sum(1 for v in materials.values() if v), 'of', len(materials), 'pubtypes', len(pubtypes))


if __name__ == '__main__':
    main(sys.argv[1])
