# PDF Anonymizer - project notes for Claude Code

## Purpose
Local tool (`app/anonymize_pdf.py`, Python + PyMuPDF, tesseract for scans) that replaces patient data in PDFs
with readable fake demo data. The output is used for demos, tests and training. Everything runs
on the user's machine. See `README.md` (design) and `START HERE.txt` (end-user steps).

## Hard rules
- Patient data must not travel to external services. Never commit PDFs from `input/` or `output/` (blocked by `.gitignore`).
- Only open a user's PDF when they say it is invented/test data. Prefer the structure-only `3-DEBUG` report.
- Delete scratch renders of test pages (images, OCR text dumps) when done; they can contain faces/names.
- The leak check only knows values the script detected. A person must review every output.

## Behaviour the user decided
- Replace identifying data only (names incl. doctors/managers, DOB, phones, addresses, SSN, MRN, insurance/provider IDs,
  emails, facility names). Diagnoses/medications/note text stay. Visit dates stay unless `--all-dates`.
- Replace by deleting the original text and writing fake text (no black boxes) - except photos: black box.
- Age is NOT recomputed after the DOB changes (user declined).
- If nothing was replaced the output file is not written (no silent unchanged copy).

## Versions
- Every build gets a version: update `VERSION.txt` (and `CHANGELOG.md`), zip as `PDF-Anonymizer-vX.Y.zip` with top
  folder `PDF-Anonymizer-vX.Y/`. Zips are not committed (`*.zip` ignored); keep old zips, never overwrite.
- Zip contents: launchers, `app/` with `app/assets/` (no `.venv`/`__pycache__`/`tessdata`), `examples/`, empty `input/` + `output/` placeholders.

## Testing
- Use only synthetic PDFs: `examples/SYNTHETIC_*.pdf` and `app/make_sample_pdf.py`. Run
  `app/.venv/Scripts/python.exe app/anonymize_pdf.py <pdf> -o <outdir> --show-values` and check `LEAK CHECK`.
- Regression after any detection change: text PDF, scanned PDF (OCR), a dense form scan, a PDF with a photo.
- Scans are read via the tesseract program on the whole rendered page (`_ocr_words_cli`); table-column detection is off for OCR.

## Known limits
Handwriting is not read; poor scans lose values; organisations only when labelled; right-aligned text shifts left after replacement.
