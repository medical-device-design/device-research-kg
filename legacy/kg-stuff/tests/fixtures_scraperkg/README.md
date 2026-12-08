# SYNTHETIC fixtures for mdkg.scraperkg

Everything here is invented test data (PMIDs 93000000x, fake FDA numbers/reports) laid out exactly like
pubmed-scraper v0.1 writes its outputs (raw/<topic>/<run>/efetch-*.xml + manifest.json, pubtator/batch-*.json +
manifest.json, processed/<topic>/<run>/papers.jsonl + entities.csv + relations.csv). Run 20260118-020000 has no
manifest.json on purpose (an unfinished run that must be ignored). The abstract of 930000001 contains the sentinel
SENTINEL-ABSTRACT-TEXT, which must never appear in RDF output.
