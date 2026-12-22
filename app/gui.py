#!/usr/bin/env python3
"""
PDF Anonymizer - window for anonymize_pdf.py.

Runs anonymize_pdf.py as a separate process, so detection, replacement and the leak check
are exactly the same as in 2-RUN. Everything stays on this computer.

The log never shows patient values or file names (a file name can contain a patient name).
"""
from __future__ import annotations

import datetime as dt
import os
import queue
import re
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk

import launcher

# === Constants === #

APP = Path(__file__).resolve().parent
ROOT = APP.parent
ENGINE = APP / "anonymize_pdf.py"
ASSETS = APP / "assets"

HEADER_BG = "#0B3E5D"
MIDNIGHT = "#011631"
PAGE_BG = "#F4F8FB"
CARD_BG = "#FFFFFF"
MUTED = "#4A5A6E"
SUCCESS = "#0B7A3E"
DANGER = "#C2410C"
HEADER_H = 104
UI_FONT = ("Segoe UI", 10)
UI_BOLD = ("Segoe UI Semibold", 10)
EYEBROW_FONT = ("Consolas", 9)
LOG_FONT = ("Consolas", 10)
WIN_SIZE = (860, 860)
WIN_MIN = (840, 740)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

OCR_LANG = "eng"        # detection rules know only English labels, so other languages are unsafe
LANG_NOTE = "English documents only. In other languages, patient data can stay in the result."
REVIEW_NOTE = "A person must open and read every result before it is shared."

# Engine lines that are safe to show: counts and page numbers only, never names or values.
SAFE_LINES = (
    re.compile(r"pages: \d+$"),
    re.compile(r"distinct values detected: "),
    re.compile(r"replacements made: "),
    re.compile(r"scanned pages "),
    re.compile(r"NOTE: \d+ page"),
)


# === Helpers === #

def find_pdfs(folder: Path) -> list[Path]:
    return sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix.lower() == ".pdf")


def result_names(files: list[Path], neutral: bool) -> list[tuple[str, str]]:
    """Per file: (name the engine writes, final name)."""
    return [
        (f"{f.stem}_anonymized.pdf",
         f"document_{i:03d}_anonymized.pdf" if neutral else f"{f.stem}_anonymized.pdf")
        for i, f in enumerate(files, 1)
    ]


def duplicate_numbers(files: list[Path]) -> list[int]:
    """Numbers of files whose results would overwrite each other (same name, other folder)."""
    seen: dict[str, list[int]] = {}
    for i, f in enumerate(files, 1):
        seen.setdefault(f.stem.lower(), []).append(i)
    return sorted(n for group in seen.values() if len(group) > 1 for n in group)


# === Window === #

class AnonymizerApp:
    def __init__(self) -> None:
        self.root = tk.Tk()
        self.root.title("PDF Anonymizer")
        self.root.configure(bg=PAGE_BG)
        self.root.geometry("{}x{}".format(*WIN_SIZE))
        self.root.minsize(*WIN_MIN)
        try:
            self.root.iconbitmap(default=str(ASSETS / "app_icon.ico"))
        except tk.TclError:
            pass

        self.files: list[Path] = []
        self.proc: subprocess.Popen | None = None
        self.stopped = False
        self.last_out: Path | None = None
        self._img: dict[str, tk.PhotoImage] = {}
        self._events: queue.Queue = queue.Queue()

        self.var_out = tk.StringVar(value=str(ROOT / "output"))
        self.var_all_dates = tk.BooleanVar(value=True)
        self.var_neutral = tk.BooleanVar(value=True)

        self._init_style()
        self._build_ui()
        self._refresh_files()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    def _init_style(self) -> None:
        for name in (
            "card", "btn", "btn_hover", "btn_press", "run", "run_hover", "run_press",
            "entry", "entry_focus", "tint",
        ):
            path = ASSETS / "ui" / f"{name}.png"
            self._img[name] = tk.PhotoImage(master=self.root, file=str(path))
        for name in ("header_bg", "header_art"):
            self._img[name] = tk.PhotoImage(master=self.root, file=str(ASSETS / f"{name}.png"))

        st = ttk.Style(self.root)
        img = self._img
        st.element_create("Card.bg", "image", img["card"], border=12, padding=1, sticky="nsew")
        st.element_create("Tint.bg", "image", img["tint"], border=8, padding=1, sticky="nsew")
        st.element_create(
            "Field.bg", "image", img["entry"], ("focus", img["entry_focus"]),
            border=8, padding=1, sticky="nsew",
        )
        for prefix in ("btn", "run"):
            st.element_create(
                f"{prefix}.bg", "image", img[prefix],
                ("disabled", img["btn"]),
                ("pressed", img[f"{prefix}_press"]),
                ("active", img[f"{prefix}_hover"]),
                ("focus", img[f"{prefix}_hover"]),
                border=8, padding=1, sticky="nsew",
            )
        st.layout("Card.TFrame", [("Card.bg", {"sticky": "nsew"})])
        st.layout("Field.TFrame", [("Field.bg", {"sticky": "nsew"})])
        st.layout("Tint.TLabel", [("Tint.bg", {"sticky": "nsew", "children": [
            ("Label.padding", {"sticky": "nsew", "children": [
                ("Label.label", {"sticky": "nsew"})]})]})])
        st.layout("Field.TEntry", [("Field.bg", {"sticky": "nsew", "children": [
            ("Entry.padding", {"sticky": "nsew", "children": [
                ("Entry.textarea", {"sticky": "nsew"})]})]})])
        for style, prefix, bg, fg in (
            ("Card.TButton", "btn", CARD_BG, MIDNIGHT),
            ("Page.TButton", "btn", PAGE_BG, MIDNIGHT),
            ("Run.TButton", "run", PAGE_BG, "white"),
        ):
            st.layout(style, [(f"{prefix}.bg", {"sticky": "nsew", "children": [
                ("Button.padding", {"sticky": "nsew", "children": [
                    ("Button.label", {"sticky": "nsew"})]})]})])
            st.configure(
                style, background=bg, foreground=fg, font=UI_BOLD, padding=(12, 6),
                anchor="center",
            )
            st.map(style, foreground=[("disabled", "#8A97A6")], background=[])
        st.configure("Run.TButton", padding=(26, 9))
        st.configure("Page.TButton", padding=(14, 9))
        st.configure("Card.TFrame", background=PAGE_BG)
        st.configure("Field.TFrame", background=CARD_BG)
        st.configure("Tint.TLabel", background=PAGE_BG, foreground=MIDNIGHT, font=UI_BOLD,
                     padding=(12, 8))
        st.configure("Field.TEntry", background=CARD_BG, foreground=MIDNIGHT, padding=(8, 6))
        st.configure("Card.TCheckbutton", background=CARD_BG, foreground=MIDNIGHT, font=UI_FONT)

    def _build_header(self) -> None:
        cv = tk.Canvas(self.root, height=HEADER_H, bg=HEADER_BG, highlightthickness=0, bd=0)
        cv.pack(fill=tk.X)
        cv.create_image(0, 0, image=self._img["header_bg"], anchor=tk.NW)
        art = cv.create_image(0, 0, image=self._img["header_art"], anchor=tk.NE)
        info = tk.Button(
            cv, text="\u2139", font=("Segoe UI", 13), bg="#285571", fg="white",
            activebackground="#3A6A88", activeforeground="white", relief=tk.FLAT, bd=0,
            cursor="hand2", command=self._show_about,
        )
        info_id = cv.create_window(0, 50, window=info, anchor=tk.E, width=40, height=40)

        def place(event: "tk.Event") -> None:
            cv.coords(art, event.width - 70, 0)
            cv.coords(info_id, event.width - 18, 50)

        cv.bind("<Configure>", place)

    def _card(self, title: str, **pack) -> tk.Frame:
        outer = ttk.Frame(self.root, style="Card.TFrame", padding=(14, 10, 14, 12))
        outer.pack(padx=16, **pack)
        tk.Label(
            outer, text=f"// {title}", bg=CARD_BG, fg=MUTED, font=EYEBROW_FONT,
        ).pack(anchor=tk.W, pady=(0, 4))
        body = tk.Frame(outer, bg=CARD_BG)
        body.pack(fill=tk.BOTH, expand=True)
        return body

    def _build_ui(self) -> None:
        self._build_header()

        files = self._card("FILES", fill=tk.X, pady=(12, 0))
        files.columnconfigure(1, weight=1)
        field = ttk.Frame(files, style="Field.TFrame", padding=5)
        field.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=(0, 8))
        bar = ttk.Scrollbar(field, orient=tk.VERTICAL)
        self.list_files = tk.Listbox(
            field, height=5, font=UI_FONT, relief=tk.FLAT, bd=0, highlightthickness=0,
            activestyle="none", bg=CARD_BG, fg=MIDNIGHT, selectbackground="#DCEFFA",
            selectforeground=MIDNIGHT, yscrollcommand=bar.set,
        )
        bar.configure(command=self.list_files.yview)
        bar.pack(side=tk.RIGHT, fill=tk.Y)
        self.list_files.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        side = tk.Frame(files, bg=CARD_BG)
        side.grid(row=0, column=2, sticky="n")
        self.btn_inputs = [
            ttk.Button(side, text=text, width=12, style="Card.TButton", command=cmd)
            for text, cmd in (
                ("Add PDFs…", self.add_files),
                ("Add folder…", self.add_folder),
                ("Clear list", self.clear_files),
            )
        ]
        for b in self.btn_inputs:
            b.pack(pady=(0, 5))
        tk.Label(files, text="Save results to", bg=CARD_BG, fg=MIDNIGHT, font=UI_FONT).grid(
            row=1, column=0, sticky=tk.W, pady=(6, 0)
        )
        ttk.Entry(
            files, textvariable=self.var_out, style="Field.TEntry", font=UI_FONT,
            state="readonly",
        ).grid(row=1, column=1, sticky="ew", padx=8, pady=(6, 0))
        btn_out = ttk.Button(
            files, text="Browse…", width=12, style="Card.TButton", command=self.browse_out
        )
        btn_out.grid(row=1, column=2, pady=(6, 0))
        self.btn_inputs.append(btn_out)

        opts = self._card("OPTIONS", fill=tk.X, pady=(10, 0))
        for text, var in (
            ("Replace all dates, not only dates of birth (recommended for HIPAA)",
             self.var_all_dates),
            ("Give results neutral names, such as document_001 (a file name can contain a "
             "patient name)", self.var_neutral),
        ):
            ttk.Checkbutton(opts, text=text, variable=var, style="Card.TCheckbutton").pack(
                anchor=tk.W, pady=2
            )
        tk.Label(opts, text=LANG_NOTE, bg=CARD_BG, fg=DANGER, font=UI_BOLD).pack(
            anchor=tk.W, pady=(8, 0)
        )

        btns = tk.Frame(self.root, bg=PAGE_BG)
        btns.pack(fill=tk.X, padx=16, pady=10)
        self.btn_run = ttk.Button(btns, text="Run", style="Run.TButton", command=self.run_task)
        self.btn_run.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_stop = ttk.Button(btns, text="Stop", style="Page.TButton", command=self.stop)
        self.btn_stop.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_open = ttk.Button(
            btns, text="Open results", style="Page.TButton", command=self.open_results
        )
        self.btn_open.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(btns, text="Clear Log", style="Page.TButton", command=self.clear_log).pack(
            side=tk.LEFT
        )
        self.btn_stop.state(["disabled"])
        self.btn_open.state(["disabled"])

        ttk.Label(self.root, text=REVIEW_NOTE, style="Tint.TLabel").pack(
            side=tk.BOTTOM, fill=tk.X, padx=16, pady=(8, 14)
        )
        log_body = self._card("LOG", fill=tk.BOTH, expand=True)
        self.log = scrolledtext.ScrolledText(
            log_body, height=5, font=LOG_FONT, state=tk.DISABLED, wrap=tk.WORD, relief=tk.FLAT,
            bd=0, highlightthickness=0, bg=CARD_BG, fg=MIDNIGHT, spacing1=2,
        )
        self.log.tag_configure("ok", foreground=SUCCESS)
        self.log.tag_configure("bad", foreground=DANGER)
        self.log.pack(fill=tk.BOTH, expand=True)

    # === Files === #

    def add_files(self) -> None:
        picked = filedialog.askopenfilenames(
            title="Choose PDF files", filetypes=[("PDF files", "*.pdf")]
        )
        self._add(Path(p) for p in picked)

    def add_folder(self) -> None:
        p = filedialog.askdirectory(title="Choose a folder with PDF files")
        if not p:
            return
        found = find_pdfs(Path(p))
        if not found:
            messagebox.showinfo("No PDF files", "This folder has no PDF files.")
        self._add(found)

    def _add(self, paths) -> None:
        known = {f.resolve() for f in self.files}
        for p in paths:
            if p.resolve() not in known:
                known.add(p.resolve())
                self.files.append(p)
        self._refresh_files()

    def clear_files(self) -> None:
        self.files.clear()
        self._refresh_files()

    def _refresh_files(self) -> None:
        self.list_files.delete(0, tk.END)
        for i, f in enumerate(self.files, 1):
            self.list_files.insert(tk.END, f"{i}.  {f.name}")
        if not self.files:
            self.list_files.insert(tk.END, "Add PDF files or a folder. The originals never change.")
            self.list_files.itemconfigure(0, foreground=MUTED)

    def browse_out(self) -> None:
        p = filedialog.askdirectory(title="Choose where to save the results")
        if p:
            self.var_out.set(p)

    # === Log === #

    def log_msg(self, text: str, tag: str = "") -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.insert(tk.END, text + "\n", tag)
        self.log.see(tk.END)
        self.log.configure(state=tk.DISABLED)

    def clear_log(self) -> None:
        self.log.configure(state=tk.NORMAL)
        self.log.delete("1.0", tk.END)
        self.log.configure(state=tk.DISABLED)

    # === Run === #

    def run_task(self) -> None:
        if self.proc:
            return
        if not self.files:
            messagebox.showerror("No files", "Add at least one PDF file first.")
            return
        missing = [i for i, f in enumerate(self.files, 1) if not f.is_file()]
        if missing:
            messagebox.showerror("File not found", f"These files no longer exist: {missing}")
            return
        same = duplicate_numbers(self.files)
        if same:
            messagebox.showerror(
                "Same file name",
                f"Files {same} have the same name, so one result would replace the other.\n"
                "Run them separately.",
            )
            return
        base = Path(self.var_out.get())
        if not base.is_dir():
            messagebox.showerror("Folder not found", f"This folder does not exist:\n{base}")
            return

        launcher.find_tessdata()
        out_dir = base / dt.datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        cmd = [sys.executable.replace("pythonw.exe", "python.exe"), "-u", str(ENGINE)]
        cmd += [str(f) for f in self.files]
        cmd += ["-o", str(out_dir), "--ocr-lang", OCR_LANG]
        if self.var_all_dates.get():
            cmd.append("--all-dates")

        env = {**os.environ, "PYTHONUTF8": "1"}
        try:
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                text=True, encoding="utf-8", errors="replace", env=env, creationflags=NO_WINDOW,
            )
        except OSError as exc:
            messagebox.showerror("Could not start", f"{exc.__class__.__name__}: {exc.strerror}")
            return

        self.stopped = False
        self.last_out = out_dir
        self._names = result_names(self.files, self.var_neutral.get())
        self._status: list[dict] = []
        self._in_summary = False
        self._set_running(True)
        self.log_msg(f"--- {len(self.files)} file(s) ---")
        self.log_msg("Working. A scanned page can take up to a minute.")
        threading.Thread(target=self._read_output, args=(self.proc,), daemon=True).start()
        self.root.after(80, self._poll)

    def _read_output(self, proc: subprocess.Popen) -> None:
        for line in proc.stdout:
            self._events.put(line.rstrip("\n"))
        self._events.put(proc.wait())

    def _poll(self) -> None:
        while True:
            try:
                item = self._events.get_nowait()
            except queue.Empty:
                self.root.after(80, self._poll)
                return
            if isinstance(item, int):
                self._finish(item)
                return
            self._handle_line(item)

    def _handle_line(self, raw: str) -> None:
        """Show only known-safe engine lines; everything else (names, paths) is dropped."""
        line = raw.strip()
        if raw.startswith("== "):
            self._status.append({"problem": None, "checked": False})
            self.log_msg(f"\nFile {len(self._status)} of {len(self.files)}")
            return
        if line == "SUMMARY":
            self._in_summary = True
        if self._in_summary or not self._status:
            return
        cur = self._status[-1]
        if line.startswith("ERROR: "):
            cur["problem"] = "could not be processed"
            self.log_msg(f"[ERROR]  {line[7:]}", "bad")
        elif line.startswith("LEAK CHECK: OK"):
            cur["checked"] = True
            self.log_msg("[OK]  Leak check passed: no detected value is left in the text.", "ok")
        elif line.startswith("LEAK CHECK: FAILED"):
            cur["problem"] = "leak check failed"
            counts = line.split("output:", 1)[-1].strip()
            self.log_msg(f"[CHECK]  Original values are still in the result: {counts}", "bad")
        elif line.startswith("WARNING: scanned pages"):
            cur["problem"] = "scanned pages were not read"
            pages = re.search(r"\[[\d, ]*\]", line)
            self.log_msg(f"[CHECK]  Scanned pages {pages[0] if pages else ''} were NOT anonymized.",
                         "bad")
        elif line.startswith("WARNING: no text could be read"):
            cur["problem"] = "a scanned page is blank or unreadable"
            pages = re.search(r"\[[\d, ]*\]", line)
            self.log_msg(f"[CHECK]  No text could be read on scanned pages "
                         f"{pages[0] if pages else ''}. Look at them.", "bad")
        elif line.startswith("WARNING: 0 REPLACEMENTS"):
            cur["problem"] = "nothing was found to replace"
            self.log_msg("[SKIP]  Nothing was found to replace.", "bad")
        elif any(rx.match(line) for rx in SAFE_LINES):
            self.log_msg("  " + re.sub(r"\s+", " ", line))

    def _finish(self, code: int) -> None:
        self.proc = None
        self._set_running(False)
        made, check, renamed_ok = 0, [], True
        for i, (written, final) in enumerate(self._names):
            st = self._status[i] if i < len(self._status) else {"problem": "not processed"}
            problem = st["problem"] or ("" if st["checked"] else "leak check did not finish")
            path = self.last_out / written
            exists = path.is_file()
            if exists:
                made += 1
                if final != written:
                    try:
                        path.rename(self.last_out / final)
                    except OSError:
                        renamed_ok = False
            if problem or not exists:
                state = "saved, do not share yet" if exists else "NOT saved"
                check.append(f"File {i + 1}: {state} ({problem or 'no result'})")
        title = "Stopped" if self.stopped else "Done"
        if code not in (0, 2) and not self.stopped:
            title = "Finished with an error"
        text = f"Results saved: {made} of {len(self._names)}"
        self.log_msg(f"\n--- {title}. {text} ---")
        for c in check:
            self.log_msg(f"[CHECK]  {c}", "bad")
        if not renamed_ok:
            self.log_msg("[CHECK]  A result kept its original name. Rename it yourself.", "bad")
            check.append("A result kept its original file name.")
        if self.last_out.is_dir():
            self.log_msg(f"Folder: {self.last_out}")
            self.btn_open.state(["!disabled"])
        lines = [text]
        if check:
            lines += ["", "Needs attention:"] + check[:8]
            if len(check) > 8:
                lines.append(f"and {len(check) - 8} more, see the log")
        show = messagebox.showwarning if check else messagebox.showinfo
        show(title, "\n".join(lines + ["", REVIEW_NOTE]))

    def _set_running(self, on: bool) -> None:
        for b in (self.btn_run, *self.btn_inputs):
            b.state(["disabled" if on else "!disabled"])
        self.btn_stop.state(["!disabled" if on else "disabled"])
        if on:
            self.btn_open.state(["disabled"])

    def stop(self) -> None:
        if not self.proc:
            return
        self.stopped = True
        if sys.platform == "win32":     # also ends the OCR program started by the engine
            subprocess.run(["taskkill", "/PID", str(self.proc.pid), "/T", "/F"],
                           capture_output=True, creationflags=NO_WINDOW, check=False)
        else:
            self.proc.terminate()

    def open_results(self) -> None:
        if self.last_out and self.last_out.is_dir():
            launcher.open_folder(self.last_out)

    def _show_about(self) -> None:
        messagebox.showinfo(
            "About",
            "PDF Anonymizer 1.7\n"
            "Designed and developed by Merowingus\n\n"
            "Replaces patient data in PDFs with invented data. Files stay on this computer.\n"
            "Works with English documents only.\n\n"
            "Detection is automatic and can miss something. It helps you meet HIPAA "
            "requirements but does not guarantee compliance.\n" + REVIEW_NOTE,
        )

    def _on_close(self) -> None:
        if self.proc:
            if not messagebox.askyesno("Still working", "Stop the work and close the window?"):
                return
            self.stop()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


if __name__ == "__main__":
    AnonymizerApp().run()
