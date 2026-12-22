# PDF Anonymizer (local)

Replaces patient data (PHI) in PDFs (**text-based and scanned**) with **fake demo data**
(fairy-tale style names, `xxx-555-01xx` phones, `9xx-xx-xxxx` SSNs, random IDs, ...), so real reports
can be turned into realistic demo / AI-training PDFs. The original text is replaced by **new readable
text**, not by black boxes.

* Runs **100% on your computer**. No internet, no cloud, nothing is uploaded.
* The original text is **really removed** from the PDF (PDF redaction), not just covered by a box.
* After writing each file it runs a **leak check**: it re-reads the output and confirms that
  none of the detected original values are still inside.
* Logs show **counts per category only**, never the real values (unless you ask with `--show-values`).

> **Detection is never 100%.** A person must open and review every output file before it is
> shared. Unusual layouts, free-text notes and scanned pages can contain data the script misses.

## Files

| File | What it is |
|---|---|
| `anonymize_pdf.py` | The script. |
| `fake_data.json` | Pools of fake values: first names, last names, streets, cities, facilities, phone/SSN/ZIP templates. **Edit freely.** |
| `rules.json` | Which categories are on, field labels (e.g. `DOB`, `Patient Name`, `MRN`) and words never to replace. **Edit freely.** |
| `make_sample_pdf.py` | Creates a synthetic test PDF and a "scanned" (picture-only) copy of it. All people are invented. |
| `sample/` | Synthetic inputs (text + scanned), their anonymized outputs, and PNG previews. |
| `requirements.txt` | Python dependency (PyMuPDF). |

## Install (once)

Python 3.9+ is needed.

```bash
cd pdf-anonymizer
python -m venv .venv
# Windows:      .venv\Scripts\activate
# macOS/Linux:  source .venv/bin/activate
pip install -r requirements.txt
```

### OCR for scanned PDFs (Tesseract)

Scanned pages are read with the free **Tesseract OCR** program. The setup scripts
(`1-SETUP-Windows.bat`, `1-SETUP-Mac.command`) install it if missing (winget / Homebrew) and download
the English language data `eng` (tessdata_fast) into `app/tessdata`. `launcher.py` points
`TESSDATA_PREFIX` there automatically. Manual install, if you run the script yourself:

* **Windows:** installer from https://github.com/UB-Mannheim/tesseract/wiki (keep "English" selected),
  or `winget install UB-Mannheim.TesseractOCR`. Set `TESSDATA_PREFIX` to a folder with the `.traineddata` files.
* **macOS:** `brew install tesseract`
* **Ubuntu/Debian:** `sudo apt install tesseract-ocr`

Check: `tesseract --version`. If Tesseract is missing, the script still works for text PDFs and
reports scanned pages instead of changing them.

### PyMuPDF version

Use PyMuPDF **1.24 - 1.28** (the requirements file pins this). PyMuPDF 2.x moves the rest of a
line after a redaction, so the fake text overlaps; the script prints a warning if 2.x is installed.

## Run

```bash
# one file -> out/report_anonymized.pdf
python anonymize_pdf.py report.pdf -o out

# a whole folder (sub-folders included)
python anonymize_pdf.py ./real_pdfs -o ./demo_pdfs

# 5 different demo versions of every file (report_demo01.pdf ... report_demo05.pdf)
python anonymize_pdf.py report.pdf -o out --variants 5

# repeatable result: same seed + same input = same fake values
python anonymize_pdf.py report.pdf -o out --seed 42

# also replace ALL dates (visit dates, report dates), not only dates of birth
python anonymize_pdf.py report.pdf -o out --all-dates

# scanned PDFs: higher resolution
python anonymize_pdf.py scan.pdf -o out --ocr-dpi 400

# only some categories
python anonymize_pdf.py report.pdf -o out --categories name,dob,phone,mrn
```

Try it on the synthetic sample first:

```bash
python make_sample_pdf.py sample/sample_input.pdf     # also writes sample/sample_input_scanned.pdf
python anonymize_pdf.py sample -o sample_out --seed 7
```

### All options

| Option | Meaning |
|---|---|
| `-o, --output-dir` | Folder for output files (required). |
| `--variants N` | Make N differently-faked copies of each input. |
| `--seed N` | Fixed random seed for repeatable output. |
| `--all-dates` | Replace every date, not only dates of birth. |
| `--categories a,b,c` | Override `enabled_categories` from `rules.json`. |
| `--mapping-file map.json` | Load/save the real -> fake mapping so the same patient gets the same fake name across runs. **This file contains real patient data. Keep it private and never share it.** |
| `--keep-annotations` | Keep PDF comments/annotations (by default they are deleted, because they can contain PHI). |
| `--no-ocr` | Do not OCR scanned pages (they are reported and the file is not written). |
| `--ocr-lang` | Tesseract language(s), default `eng`. **The detection rules know English only:** another language here makes scans readable, but patient data in them is not found. |
| `--ocr-dpi` | OCR resolution, default 300. |
| `--allow-scanned` | Write the output even if some scanned pages could **not** be OCR-ed. Those pages stay **unchanged**. |
| `--debug` | Print the structure of every page (text layer yes/no, fonts, spans, images, drawings, form fields, which known labels were seen). File names are replaced by "file 1 of N". **No values are printed**, so it is safe to share. |
| `--allow-unchanged` | Write the output even if nothing was replaced. By default such a file is **not written** and reported as `NOT WRITTEN - 0 replacements`, because it would be the same as the original. |
| `--show-values` | Print real -> fake pairs to the console. **Prints PHI.** Off by default. |
| `--fake-data`, `--rules` | Use other JSON files instead of the defaults. |

Exit code: `0` = all good, `2` = something needs attention (scanned pages, leak check failed, error).

## What is detected

| Category | How |
|---|---|
| `name` | Value after a label (`Patient Name:`, `Patient:`, `Guardian:`, `Emergency Contact:` ...) or in a table column with that header. Then **every part** of the name is replaced everywhere in the document (`Mrs. Thompson`, `THOMPSON`, `Margaret`). |
| `dob` | Date after `DOB`, `Date of Birth`, ... or in a `DOB` column. **Visit / report dates are kept by default**; set `"replace_all_dates": true` in `rules.json` or use `--all-dates` to replace every date. |
| `phone` | Labeled (`Phone`, `Cell`, `Fax`, `Pager` ...), and any US-style phone/fax number anywhere. |
| `email`, `ssn` | Pattern anywhere. |
| `address`, `city`, `zip` | Labeled fields, plus street addresses (`123 Oak Ridge Dr, Apt 4B`) and `City, ST 12345` anywhere. State codes are kept (set `keep_state_codes` to `false` to replace with `ZZ`). |
| `mrn`, `insurance_id` | Labeled fields / columns (`MRN`, `Patient ID`, `Account #`, `Claim #`, `Authorization #`, `Accession #`, `Member ID`, `Medicare ID`, ...). Replaced by random letters/digits with the same format (length, dashes, leading zeros). |
| `provider_id` | `NPI`, `DEA`, `Tax ID`, `License #`. Same random format-keeping replacement. |
| `provider` | Physician / NP names (`Physician:`, `Provider:`, `PCP:` ...). Titles like `Dr.` and `MD`/`NP` are kept. |
| `facility` | Facility / clinic name after a label, then everywhere. |

Layouts handled: `Label: value` on one line, `Label:` with the value on the line below, `Label` and
value in two separate cells without a colon, table columns, filled form fields (matched by field name
or by the printed label next to the box), letter-spaced text, landscape / rotated pages.
Pages that need OCR (Tesseract): scans (also scans cut into strips), pages where the text was turned
into drawn outlines, and pages whose fonts cannot be decoded.

Also cleaned: document metadata (title, author), XMP metadata, comments/annotations,
form-field values, bookmarks, embedded file attachments.

Same real value -> same fake value inside one run (and across runs with `--mapping-file`).
Fake values are chosen with a similar length to the original, so the layout stays tidy.

The script replaces **identifiers** (who the patient is, how to reach them). It does **not** change
clinical content such as diagnoses, medications or notes text, except names/IDs found inside it.

### Randomizer (variety of fake data)

`fake_data.json` -> `"source"` controls where fake names, streets, cities and facilities come from:

* `"mix"` (default): the hand-written lists **plus** generated values. This gives thousands of
  different names (e.g. `Lorina Juniperbrook`, `153 Oakglen Court, Dragonhaven`).
* `"pools"`: only the lists (edit them to your taste).
* `"random"`: only generated values.

The generator parts are in `fake_data.json` -> `"randomizer"` (name starts/ends, place endings, street
and facility types). Phones, SSNs, ZIP codes, IDs, emails and dates of birth are always random.
Everything is reproducible with `--seed`. Phones always use the `555-01xx` range reserved for fiction,
SSNs start with 9 (never issued), emails use `example.com/.org/.net`.

### Adapting to your reports

* **A label is not recognised?** Add it to the right list in `rules.json` -> `labels`.
* **A word is wrongly replaced** (e.g. a patient named "May" and the month "May")? Add it to `never_replace_words`.
* **Want plain numbered names** like `First0001 Last0001`? Set `"name_style": "numbered"` in `fake_data.json`.
* **Want other fake values?** Edit the lists in `fake_data.json`. Templates use `#` for a running number,
  e.g. `"phone_template": "555-555-01##"`.

## Known limitations

* **Scanned pages** are handled with OCR: the area of each replaced word is blanked on the picture
  (the original pixels are removed) and the fake text is written there. OCR can misread text
  (bad scans, handwriting, stamps), and then that text is **not** replaced. Review scans extra carefully.
  If Tesseract is not installed, scanned pages are reported and the file is not written.
* Scans that already have a hidden text layer ("searchable PDF") use that layer; its quality depends on
  whoever OCR-ed it before.
* **Images are never checked** (logos, photos, signatures, stamps). Pages with images are counted in the log.
* Names are only found if they appear **after a known label or in a labeled table column** at least once.
  A name that only appears inside free text (e.g. "Seen with her neighbour John Brown") is **not** found.
* A label above its value (on the line below) is not detected; label and value must be on the same line,
  or the label must be a table column header.
* Replacement text is written in Helvetica, so it can look slightly different from the original font
  (on scans it is clean digital text on a white patch).
* Very long fake values are shrunk to fit; check that nothing overlaps.
* US formats are assumed for phones, dates (MM/DD/YYYY) and addresses.

## Review checklist (before sharing a file)

1. The console shows `LEAK CHECK: OK` and no `WARNING`. (For scans the check OCRs the output again.)
2. Open the output PDF and read every page: names, dates of birth, phones, addresses, IDs.
3. Look at images, headers/footers and small print.
4. Never share the `--mapping-file` JSON or the original files.
