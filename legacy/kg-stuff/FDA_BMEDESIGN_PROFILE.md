# FDA schema profile `bmedesign-2026-10` and the Fuseki import workflow

Graph builder 0.4.0. Evidence comes from read-only inspections of the VM release:
`localkg-work/fda-release-inspection-quick.txt` and `…-targeted.txt`, 2026-10-25.
The `mdkg-legacy` profile (medicaldevice.com) is unchanged, and legacy FDA catalogs keep their identity.

## 1. What is loaded: full datasets vs samples

| Kind | Files | Named graph in Fuseki |
|---|---|---|
| **Full FDA datasets** (complete) | The 19 data files listed in `/srv/medical-device-kg/work/bigtest6/load_list.txt`: k510, pma, hde, classification, clia, ivd_home_use, devices_fda, tplc, recalls, recall_db, recall_class, registrationlisting, standards, cfr, naics, geospatial, mammography, postmarket_522, xray_assembler | `urn:mdkg:fda:bmedesign-2026-10:<file>` |
| FDA ontologies | `dq-fixes/ontology/ontology.ttl`, `udi_extension.ttl` (also in the manifest) | `urn:mdkg:ontology:fda-bmedesign-2026-10:<file>` |
| **MAUDE sample** (not complete) | `bigtest6/event_parts/*.ttl`: only reports with product codes DSP or BTR, patched by `patch_event_ttl.py` v0.0.6 | `urn:mdkg:fda-sample:bmedesign-2026-10:<file>` |
| **UDI sample** (not complete) | `bigtest6/udi_sample.ttl`: only DSP/BTR/FRN devices and their identifiers | `urn:mdkg:fda-sample:bmedesign-2026-10:udi_sample` |
| Not loaded | Full MAUDE `out-2026-10-09/event.ttl` (44 GB), narratives `event_text.ttl` (33 GB), full UDI `udi.ttl` (15 GB) | — |
| PubMed main | `urn:mdkg:scraper:<topic>:publications-bNN` (asserted, category, derived, machine-extracted and text-mined statements) | same |
| PubMed candidates | `urn:mdkg:scraper:<topic>:candidates-bNN`, review only (`--candidates omit` leaves them out) | same |

The graph `<urn:mdkg:catalog>` describes every named graph with `dcterms:type` (`fda-full`, `fda-sample`, `fda-ontology`,
`pubmed-main`, `pubmed-candidates`, `pubmed-ontology`), `dcterms:description` and `dcterms:source`.

Sample graphs say SAMPLE in their names, in the catalog, in `extra.json` (`maude_scope: sample`) and in the column names of
the query results (for example `sample_reports_with_same_product_code`). MAUDE counts from them are never totals. The
release's own documentation (`void.ttl`) gives the same warning.

## 2. Schema mapping (what changed besides the namespace)

| Concept | mdkg-legacy | bmedesign-2026-10 (verified on the VM) | Code |
|---|---|---|---|
| Namespaces | `http://medicaldevice.com/ontology/`, instances `…/ontology/<type>/…`, `…/resource/…` | `ex:` = `https://bmedesign.org/medical-device-kg/ns/`; instances `https://bmedesign.org/medical-device-kg/id/<type>/…` | `fdaprofile.py` |
| 510(k) | `ex:k510Number` | `ex:kNumber`; IRI `…/id/k510/k192764` | catalog |
| De Novo | `ex:DeNovoRecord` / `ex:deNovoNumber` | `ex:K510Record` with `ex:kNumber "DEN170009"`, IRI `…/id/k510/den170009`; not typed `DeNovoRecord` | catalog maps the `DEN` prefix to De Novo |
| PMA | `pmaNumber` (+ `supplementNumber`), separate design-change file | Same literals. Base record `…/id/pma/p020050`; supplements `…/pma/p020050/supplement/s043` with `ex:supplementOf` pointing to the base. No `PMAChangeMemo` in the release files | catalog; resolution rules unchanged (a bare number never resolves to a supplement) |
| HDE | `HumanitarianDeviceExemption` | Same class; `…/id/hde/h980008[/supplement/s001]`, `ex:supplementOf` | catalog |
| Product code | Text code, two IRI forms | Hub node `…/id/product-code/lzs` (`ex:productCode`, `ex:hasClassificationRecord`); every record has `ex:productCode` and `ex:hasProductCode`; the hub is also typed (as a stub) in k510/pma/hde/tplc files | catalog (single IRI form) |
| IVD home-use | `ex:document` | `ex:documentNumber` (+ `ex:relatedK510Record` / `ex:relatedPMARecord`) | fdaextra |
| CLIA waived analyte | `CliaWaivedAnalyte` + `analyteName` | Same (also typed `ex:CliaAnalyte`) in `clia.ttl` | fdaextra |
| MAUDE report | `…/resource/report/<n>`, `ex:involvesDevice` a device with `ex:label` | `…/id/report/<n>`; `ex:reportNumber`, `ex:hasProductCode`, `ex:deviceName`, `ex:udiDI`, and **`ex:relatedK510Record` / `ex:relatedPMARecord`** (73% / 0.3% of the sample). **No device node.** `ex:MedicalDevice` is a legacy stub; `ex:label` does not exist | fdaextra; queries |
| Device layer | — | `ex:UDIDeviceRecord` (+ `relatedK510Record`); only a sample is loaded | — |

### Consequences for the PubMed links
- **Exact identifier links** (`pmx:FdaIdentifierLink`), product-code categories, IVD links, cited MAUDE report numbers and
  reference citations now point to `bmedesign.org` IRIs, taken from the catalog. No IRIs are invented.
- **Derived MAUDE device matches** (`pmx:MaudeDeviceMatch`) are not produced with this profile, because the release has no
  MAUDE device nodes. Two query-time relationships replace them, both computed in the FDA graph and never stored in the
  PubMed graph:
  - **`maude_reports_linked_to_cited_record`:** the paper cites FDA record R, and a report has
    `ex:relatedK510Record`/`ex:relatedPMARecord` = R (or the base PMA/HDE of a cited supplement). The report→record link
    comes from the FDA release itself; Raham should confirm how it was derived (§4).
  - **`maude_same_product_code_category`:** the paper's stated or cited product code equals a report's product code
    (category only).

  Neither relationship means the paper reports those adverse events. With the bigtest6 sample, both only cover DSP/BTR
  reports.
- **Validators and shapes** accept FDA IRIs from either namespace. Whether an FDA IRI exists is checked against the
  catalog built for the active profile.

## 3. Commands

### Build with this profile
Use a new catalog folder and a new output folder. Existing builds are not touched.
```bash
bash KG-stuff/scripts/run_in_vitro_vm.sh ... --fda-catalog NEW_CATALOG --out NEW_OUT \
     --fda-profile bmedesign-2026-10 --fda-manifest /srv/medical-device-kg/work/bigtest6/load_list.txt \
     --fda-sample /srv/medical-device-kg/work/bigtest6/event_parts/event_01.ttl --fda-sample /srv/medical-device-kg/work/bigtest6/udi_sample.ttl
```

### Fuseki (Jena 5.2.0)
This builds a **new** TDB2 store offline:
- every source is staged as N-Quads with its graph name;
- one `tdb2.tdbloader --loader=parallel` run loads them all;
- read-only checks follow, and the build refuses to write into an existing, protected or running store.

```bash
python -m mdkg.fusekiload plan   --jena J --loc NEW_TDB2 --fda-manifest load_list.txt --sample ... --pubmed RELEASE/rdf/current
python -m mdkg.fusekiload build  (same arguments)
python -m mdkg.fusekiload verify --jena J --loc NEW_TDB2
python -m mdkg.fusekiload config --loc NEW_TDB2 --dataset mdkg-integrated --out NEW_CONFIG.ttl
FUSEKI_HOME=/srv/medical-device-kg/tools/fuseki FUSEKI_BASE=NEW_EMPTY_DIR \
  java -Xmx4G -cp $FUSEKI_HOME/fuseki-server.jar org.apache.jena.fuseki.cmd.FusekiCmd --localhost --port=3031 --config=NEW_CONFIG.ttl
```

The served dataset is **read-only**: query and graph-store read only, so SPARQL Update and GSP PUT return HTTP 405. Its
default graph is the union of all named graphs, and `GRAPH ?g` still separates full data, samples and candidates.

The full server writes `system/`, `databases/` and `configuration/` into `FUSEKI_BASE`, so give it its own empty folder.
Never point it at the running server's `run/` folder. Starting this second server is your decision; it does not stop or
change the server on port 3030.

**Tested locally** with the official Jena and Fuseki 5.2.0 releases (checksums verified):
- build, verify, serve on a spare port, query, and refused writes;
- the store had 19 graphs, 2,303 triples, union queries working, and update and PUT refused with HTTP 405.

## 4. Decisions for Raham / the FDA graph owner
1. **Report→record links.** Is `ex:relatedK510Record`/`ex:relatedPMARecord` on MAUDE reports authoritative (from openFDA, or
   derived by the FDA pipeline)? This decides whether `maude_reports_linked_to_cited_record` can be presented as more than
   a review aid.
2. **Full MAUDE and UDI.** Load the full data instead of the samples? That is 44 GB + 15 GB of Turtle; TDB2 and the disk
   can take it, at the cost of time.
3. **The `pmx` namespace.** Keep `http://medicaldevice.com/ontology/pubmed/`, or move it under `bmedesign.org`? A move
   would be a pmx 3.0 change.
4. **Which store queries go to.** Use a separate read-only integrated dataset (this workflow), or load the PubMed graphs
   into `/pubmed-invitro-v2`?
