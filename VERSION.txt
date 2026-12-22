PDF Anonymizer v1.7
Built: 2026-12-22 00:44

Changes in v1.7:
- FIXED (serious, in v1.6): scanned pages could be read as empty, so patient data on them stayed in the result while the leak check said OK. If you used v1.6 on scans, check those results again.
- New window for Windows: PDF-Anonymizer-Windows.bat. 2-RUN still works as before.
- Scanned pages where no text could be read are now reported, so a person looks at them.
- English documents only: setup no longer installs Russian, Ukrainian and Spanish, because the detection rules know English labels only.

Changes in v1.6:
- Setup now installs everything that is missing: Python, Tesseract OCR and OCR language data (English, Russian, Ukrainian, Spanish). Windows: winget, or a direct download if winget is missing. Mac: Homebrew.
- OCR language data is stored in app\tessdata and used automatically (no PATH or TESSDATA_PREFIX settings).
- The installation check lists the OCR languages that are available.
- Setup says 'SETUP INCOMPLETE' (not 'FINISHED') if Tesseract or the language data could not be installed.

Changes in v1.5:
- The black box over a photo is trimmed to the photo: it no longer covers the dark title bar / the 'Resident Name' header below it.

Changes in v1.4:
- Scans: date of birth, record number (MRN), NPI, SSN found under their header cell (format-checked), even when OCR glues header cells together.
- 'Resident #' / 'Resident ID' labels.

Changes in v1.3:
- Scans: whole page is read by the tesseract program (much better than before: SSN, phones, addresses, names in forms).
- Photographs are covered with a black box (embedded pictures, and photos inside scans).
- Fixed: all-caps medical text ('ACUTE KIDNEY FAILURE, UNSPECIFIED') and 'Atlanta, GA' were replaced as names.
- Table-column detection is off for OCR pages (it swallowed whole form sections).

v1.2: SURNAME, FIRST names, wrapped names, more street types, ZIP+4 tail.
v1.1: labels never names; names without label.
v1.0: first package.
