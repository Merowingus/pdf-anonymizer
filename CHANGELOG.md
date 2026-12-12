PDF Anonymizer v1.5
Built: 2026-12-11 20:15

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
