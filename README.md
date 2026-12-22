# PDF Anonymizer

Local tool that finds patient data in PDF files (names, dates of birth, phones, addresses, SSN, MRN,
insurance/provider IDs, emails, provider and facility names) and replaces it with readable **fake demo data**,
so the files can be used for demos, tests and training. Photos are covered with a black box.
**English documents only:** in other languages, patient data can stay in the result.
Everything runs on the local machine; nothing is uploaded. A person must review every result.

**Never commit real or test patient PDFs to this repository** (`.gitignore` blocks `input/` and `output/`).

![PDF Anonymizer window with sample files](docs/screenshot.png)

## Use
Windows: run `1-SETUP-Windows.bat` once, then open `PDF-Anonymizer-Windows.bat`. [Download the latest version](https://github.com/Merowingus/pdf-anonymizer/releases/latest/download/PDF-Anonymizer.zip).

See `START HERE.txt` (end-user steps): `1-SETUP` once, put PDFs into `input/`, run `2-RUN`, read `output/`.
`3-DEBUG` writes a structure-only report (no patient data) for troubleshooting. Technical details: `app/ADVANCED-README.md`.

## How it is built (`app/anonymize_pdf.py`, Python + PyMuPDF)
1. **Read** each page. Text pages: characters with coordinates. Scans: the whole page is rendered and read with the
   `tesseract` program (TSV words -> per-letter boxes); PyMuPDF's built-in OCR is only a fallback.
2. **Detect** values three ways: `Label: value` / label + value below / table columns (`rules.json` labels);
   format patterns anywhere (phone, SSN, email, street address, city/state/ZIP); names without a label
   (`Dr. X`, `X Y, RN`, `SURNAME, FIRST`, wrapped across lines, common first names list). Scans additionally use
   header-cell-above-value detection, format-checked per category. Label words (Phone, Fax ...) are never names.
3. **Replace** with `Faker` values from `fake_data.json` (or generated, `--seed` repeatable). The same real value
   always maps to the same fake one; format and letter case are kept.
4. **Remove the original**: PyMuPDF redaction deletes the text (scans: pixels are blanked) and the fake text is
   written in its place. Metadata, form fields, annotations and attachments are cleaned.
5. **Photos**: embedded pictures and continuous-tone areas inside scans get a black box (trimmed so captions stay).
6. **Leak check**: the output is re-read (scans re-OCR'd) and searched for every detected original value.
   It cannot see what was never detected, so human review is required.

Known limits: handwriting is not read by OCR; very poor scans; age is not recomputed after the date of birth changes;
organisation names appear only when labelled (Facility, Clinic ...).

## Layout
`1-SETUP / 2-RUN / 3-DEBUG` (.bat for Windows, .command for Mac) - launchers; `app/launcher.py` - input/output folder logic;
`app/anonymize_pdf.py` - engine; `app/rules.json`, `app/fake_data.json` - editable rules and fake-data pools;
`app/make_sample_pdf.py` - builds the synthetic examples in `examples/`; `VERSION.txt` - change log.
