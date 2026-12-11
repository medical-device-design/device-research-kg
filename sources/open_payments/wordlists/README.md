# open_payments/wordlists

| File | What | Source / licence |
|---|---|---|
| `english_words.txt.gz` | 63,993 lower-case English words (ASCII letters only, sorted), the "ordinary word" stop-list of D24 (c) | SCOWL via Debian `wamerican` 2020.12.07-2 (`/usr/share/dict/american-english`, entries that are all lower case). Copyright Kevin Atkinson and others, free to use and redistribute with the notice: see `SCOWL_COPYRIGHT.txt` |
| `SCOWL_COPYRIGHT.txt` | The copyright and permission notice of that list (Debian `wamerican` copyright file, unchanged) | as above |
| `name_stop_words.txt` | Hand-kept words that are a surname somewhere in the data but a place, institution or ordinary word in study names (D24 (c)) | this project |

Rebuild `english_words.txt.gz` (on a Debian / Ubuntu host with `wamerican`):

```bash
grep '^[a-z]*$' /usr/share/dict/american-english | LC_ALL=C sort -u | gzip -9n > english_words.txt.gz
```
