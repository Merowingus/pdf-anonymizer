#!/bin/bash
# PDF Anonymizer - anonymize every PDF in the "input" folder.
cd "$(dirname "$0")" || exit 1
if [ ! -x "app/.venv/bin/python" ]; then
  echo " The tool is not installed yet."
  echo " Double-click 1-SETUP-Mac.command first, then run this again."
else
  "app/.venv/bin/python" "app/launcher.py" run
fi
echo
read -n 1 -s -r -p " Press any key to close this window."
echo
