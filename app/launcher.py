#!/usr/bin/env python3
"""
launcher.py - the helper that the double-click scripts call.

  launcher.py check   -> shows whether everything is installed (Python, PyMuPDF, OCR)
  launcher.py run     -> anonymizes every PDF in the "input" folder into a new,
                         time-stamped folder inside "output", then opens that folder
  launcher.py debug   -> same as run, plus a structure-only report (no patient data,
                         no file names) saved as output/DEBUG-REPORT_<time>.txt

Everything runs on this computer only. Nothing is uploaded anywhere.
"""
from __future__ import annotations

import datetime as dt
import os
import platform
import shlex
import subprocess
import sys
from pathlib import Path

APP = Path(__file__).resolve().parent          # .../PDF-Anonymizer/app
ROOT = APP.parent                              # .../PDF-Anonymizer
INPUT = ROOT / "input"
OUTPUT = ROOT / "output"
OPTIONS_FILE = ROOT / "options.txt"

LINE = "=" * 72

# Places where the Tesseract installers usually put their language data ("tessdata").
TESSDATA_CANDIDATES = [
    r"C:\Program Files\Tesseract-OCR\tessdata",
    r"C:\Program Files (x86)\Tesseract-OCR\tessdata",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tessdata"),
    "/opt/homebrew/share/tessdata",            # Mac with Apple chip (Homebrew)
    "/usr/local/share/tessdata",               # Mac with Intel chip (Homebrew)
    "/opt/local/share/tessdata",               # MacPorts
    "/usr/share/tesseract-ocr/5/tessdata",     # Linux
    "/usr/share/tesseract-ocr/4.00/tessdata",
    "/usr/share/tessdata",
]


def find_tessdata() -> None:
    """Point PyMuPDF at the Tesseract language data, so the user never has to set it by hand."""
    bundled = APP / "tessdata"                 # filled by the setup script (English)
    if (bundled / "eng.traineddata").is_file():
        os.environ["TESSDATA_PREFIX"] = str(bundled)
        return
    if os.environ.get("TESSDATA_PREFIX") and Path(os.environ["TESSDATA_PREFIX"]).is_dir():
        return
    for c in TESSDATA_CANDIDATES:
        p = Path(c)
        if (p / "eng.traineddata").is_file():
            os.environ["TESSDATA_PREFIX"] = str(p)
            return


def open_folder(path: Path) -> None:
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass  # opening the folder is only a convenience


def read_options() -> list[str]:
    """Extra options from options.txt (lines starting with # are ignored)."""
    if not OPTIONS_FILE.is_file():
        return []
    opts: list[str] = []
    for raw in OPTIONS_FILE.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line and not line.startswith("#"):
            opts += shlex.split(line, posix=True)
    blocked = {"-o", "--output-dir", "--show-values"}
    bad = [o for o in opts if o.split("=")[0] in blocked]
    if bad:
        print(f"NOTE: ignoring {bad} from options.txt (not allowed in this package).")
        opts = [o for o in opts if o.split("=")[0] not in blocked]
    return opts


def ocr_status() -> str:
    import anonymize_pdf as anon  # noqa: E402  (imported here so tessdata is found first)
    reason = anon.ocr_available()
    if reason is None:
        tessdata = Path(os.environ.get("TESSDATA_PREFIX", ""))
        langs = sorted(f.name[:-len(".traineddata")] for f in tessdata.glob("*.traineddata") if f.name != "osd.traineddata") \
            if tessdata.is_dir() else []
        return f"OK (languages: {', '.join(langs) or 'unknown'}; data: {tessdata})"
    return (f"NOT available - {reason}.\n"
            "           Text PDFs work fine. Scanned PDFs need Tesseract: run the setup script again, or see 'START HERE.txt', step 4.")


def check() -> int:
    print(LINE)
    print(" PDF Anonymizer - installation check")
    print(LINE)
    print(f" Python:    {platform.python_version()}  ({sys.executable})")
    try:
        import anonymize_pdf as anon
    except SystemExit as exc:   # anonymize_pdf exits with a message if PyMuPDF is missing
        print(f" PyMuPDF:   NOT installed ({exc}). Run the setup script again.")
        return 1
    ver = anon.pymupdf.VersionBind
    ok = anon._ver < (2, 0)
    print(f" PyMuPDF:   {ver}  {'OK' if ok else 'WRONG VERSION - run the setup script again'}")
    print(f" OCR/scans: {ocr_status()}")
    print(LINE)
    return 0 if ok else 1


class Tee:
    """Write to the console and to a file at the same time."""
    def __init__(self, *streams):
        self.streams = streams

    def write(self, s):
        for st in self.streams:
            st.write(s)

    def flush(self):
        for st in self.streams:
            st.flush()


def run(debug: bool = False) -> int:
    INPUT.mkdir(exist_ok=True)
    OUTPUT.mkdir(exist_ok=True)
    pdfs = [p for p in INPUT.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf"]
    print(LINE)
    print(" PDF Anonymizer")
    print(LINE)
    if not pdfs:
        print(" The 'input' folder has no PDF files.")
        print(f"   1. Put your PDF files into:  {INPUT}")
        print("   2. Run this again.")
        print(" (Opening the input folder for you now.)")
        open_folder(INPUT)
        return 1

    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
    out_dir = OUTPUT / (stamp + ("_debug" if debug else ""))
    extra = read_options() + (["--debug"] if debug else [])
    print(f" Found {len(pdfs)} PDF file(s) in 'input'.")
    print(f" Results go to:  output{os.sep}{out_dir.name}")
    if extra:
        print(f" Extra options from options.txt: {' '.join(extra)}")
    print(" Working... (scanned PDFs can take up to a minute per page)")

    import anonymize_pdf as anon
    report_file = OUTPUT / f"DEBUG-REPORT_{stamp}.txt"
    real_stdout = sys.stdout
    fh = open(report_file, "w", encoding="utf-8") if debug else None
    if fh:
        sys.stdout = Tee(real_stdout, fh)
    try:
        code = anon.main([str(INPUT), "-o", str(out_dir), *extra])
    except SystemExit as exc:            # e.g. a typo in options.txt
        code = exc.code if isinstance(exc.code, int) else 1
    finally:
        if fh:
            sys.stdout = real_stdout
            fh.close()

    made = sorted(out_dir.glob("*.pdf")) if out_dir.is_dir() else []
    print()
    print(LINE)
    if code == 0:
        print(f" DONE. {len(made)} of {len(pdfs)} file(s) written to:  {out_dir}")
    else:
        print(f" FINISHED WITH WARNINGS. {len(made)} of {len(pdfs)} file(s) written to:  {out_dir}")
        print(" Read the SUMMARY above. Files marked NOT WRITTEN were not changed, so no copy was made.")
        if not debug:
            print(" To find out why: run 3-DEBUG and send the DEBUG-REPORT file (it has no patient data).")
    if debug:
        print(f" Debug report saved:  {report_file}")
        print(" It contains only structure (page sizes, counts, label words) - no names, values or")
        print(" file names. Please still open it and look before you send it.")
    print()
    print(" !!  A PERSON MUST OPEN AND READ EVERY OUTPUT FILE BEFORE IT IS SHARED.  !!")
    print(" !!  Automatic detection is never 100%. Check names, dates of birth,     !!")
    print(" !!  phones, addresses, IDs, images, headers/footers and small print.    !!")
    print(LINE)
    if debug:
        open_folder(report_file)
    elif made:
        open_folder(out_dir)
    return code


def main() -> int:
    sys.path.insert(0, str(APP))
    os.chdir(ROOT)
    find_tessdata()
    cmd = sys.argv[1] if len(sys.argv) > 1 else "run"
    if cmd == "check":
        return check()
    if cmd == "run":
        return run()
    if cmd == "debug":
        return run(debug=True)
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
