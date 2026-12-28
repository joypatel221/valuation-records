"""The case screen's Report panel, in two steps: make the Word file from a template, then, once he has
changed whatever he likes in Word, make the final PDF from it. Both run in the background, since Word
takes a few seconds."""

from __future__ import annotations

import subprocess
from pathlib import Path

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import QComboBox, QFileDialog, QHBoxLayout, QMessageBox

from .. import reports, services
from ..db import Case, ReportTemplate, SessionLocal
from .widgets import Panel, Segmented, button, label

PAPER = {"Firm's": "firm", "None": "none", "Template's": "template"}


class _Work(QThread):
    """Runs work(db, case) away from the screen; done carries its result, or the Problem to show."""
    done = Signal(object)

    def __init__(self, case_id: int, work):
        super().__init__()
        self.case_id, self.work = case_id, work

    def run(self):
        try:
            with SessionLocal() as db:
                result = self.work(db, db.get(Case, self.case_id))
        except services.Problem as e:
            result = e
        except Exception as e:  # noqa: BLE001 - shown to him rather than crashing the program
            result = services.Problem(f"The report couldn't be made: {e}")
        self.done.emit(result)


class ReportPanel(Panel):
    def __init__(self, win, on_made=None):
        super().__init__("Report", "Word file, then the final PDF")
        self.win, self.on_made = win, on_made
        self.case_id: int | None = None
        self.format_name = ""
        self.errors = 0
        self.worker: _Work | None = None
        self.state: services.DraftState | None = None
        self.seen = None               # the Word file's time and size when last looked at

        self.none_note = label("", "sub", wrap=True)
        self.add(self.none_note)
        self.to_formats = button("Add a template on the Formats screen", "secondary",
                                 lambda: win.go("formats", format_name=self.format_name))
        self.add(self.to_formats)
        self.file_label = label("The Word file", "flabel")
        self.add(self.file_label)
        self.file_name = label("", wrap=True)
        self.add(self.file_name)
        self.file_note = label("", "sub", wrap=True)
        self.add(self.file_note)
        self.warning = label("", wrap=True)
        self.add(self.warning)
        row = QHBoxLayout()
        self.edit = button("Open in Word", "secondary", self.open_word)
        self.final = button("Make final PDF", on_click=self.finish)
        for b in (self.edit, self.final):
            row.addWidget(b)
        row.addStretch(1)
        self.add(row)
        self.final_note = label("", "sub", wrap=True)
        self.add(self.final_note)
        out = QHBoxLayout()
        self.open_pdf = button("Open PDF", "secondary", self._open_pdf)
        self.show_folder = button("Show in folder", "secondary", self._show)
        self.other = button("Use another Word file…", "link", self.choose_file)
        for b in (self.open_pdf, self.show_folder, self.other):
            out.addWidget(b)
        out.addStretch(1)
        self.add(out)

        self.template_label = label("Template", "flabel")
        self.add(self.template_label)
        self.template = QComboBox()
        self.add(self.template)
        self.paper_label = label("Letterhead", "flabel")
        self.add(self.paper_label)
        self.paper = Segmented(list(PAPER))
        self.paper.set_value("Firm's")
        self.paper.changed.connect(self._paper_hint)
        self.add(self.paper)
        self.paper_hint = label("", "sub", wrap=True)
        self.add(self.paper_hint)
        self.make = button("Make report", on_click=self.start)
        self.add(self.make)
        self.status = label("", "sub", wrap=True)
        self.add(self.status)

        self.watch = QTimer(self)          # notices when he saves in Word
        self.watch.setInterval(2000)
        self.watch.timeout.connect(self._look)
        self.watch.start()
        self.has_word = reports.word_available()

    # ---------------------------------------------------------------- showing the case
    def load(self, db, case: Case, data: dict, errors: int):
        if case.id != self.case_id:
            self._say("")
        self.case_id, self.errors = case.id, errors
        view = services.view_for(db, data.get("report_format"))
        self.format_name = view.name
        ts = services.templates_for_case(db, data) if data else []
        chosen = self.template.currentData()
        self.template.clear()
        for t in ts:
            self.template.addItem(t.title + (f"  ·  {t.method} only" if t.method else ""), t.id)
        if chosen is not None and self.template.findData(chosen) >= 0:
            self.template.setCurrentIndex(self.template.findData(chosen))
        firm = data.get("firm", "")
        has_lh = bool(firm) and firm in services.letterheads(db)
        self.firm = firm
        self.has_letterhead = has_lh
        ready = bool(ts)
        if not data:
            self.none_note.setText("Fill in the property details first.")
        elif not ts:
            self.none_note.setText("Add a report format first, on the Formats screen." if not view.name else
                                   f"There is no Word template for {view.name} yet. Import one of your finished "
                                   f"reports, or make a starting template, on the Formats screen.")
        for w in (self.template_label, self.template, self.paper_label, self.paper, self.paper_hint, self.make):
            w.setVisible(ready)
        self.status.setVisible(ready and bool(self.status.text()))
        self.none_note.setVisible(not ready)
        self.to_formats.setVisible(bool(data) and not ts)
        self.show_state(services.draft_state(db, case))
        self._paper_hint()

    def _paper_hint(self):
        choice = PAPER.get(self.paper.value(), "firm")
        if choice == "firm":
            text = (f"Firm {self.firm}'s letterhead, set in Settings." if self.has_letterhead else
                    f"No letterhead is set for firm {self.firm or '(none chosen)'} in Settings, so the template's "
                    "own is used.")
        elif choice == "none":
            text = "No letterhead picture: for printing on pre-printed letterhead paper."
        else:
            text = "The letterhead as it is in the template."
        self.paper_hint.setText(text)

    # ---------------------------------------------------------------- the Word file and its PDF
    def _say(self, text: str):
        self.status.setText(text)
        self.status.setVisible(bool(text))

    @staticmethod
    def _stamp(path: Path):
        try:
            st = path.stat()
            return st.st_mtime_ns, st.st_size
        except OSError:
            return None

    def show_state(self, st: services.DraftState | None):
        self.state = st
        self.seen = self._stamp(st.path) if st else None
        self.make.setText("Make report" if st is None else "Make it again from the case")
        self.make.setObjectName("" if st is None else "secondary")
        self.make.style().unpolish(self.make)
        self.make.style().polish(self.make)
        for w in (self.file_label, self.file_name, self.file_note, self.edit, self.show_folder, self.other):
            w.setVisible(st is not None)
        self.warning.setVisible(False)
        self.final.setVisible(st is not None and self.has_word)
        self.open_pdf.setVisible(bool(st and st.pdf))
        self.final_note.setVisible(st is not None)
        if st is None:
            return
        self.file_name.setText(st.path.name)
        self.edit.setEnabled(not st.missing)
        self.show_folder.setEnabled(not st.missing)
        self.final.setEnabled(not st.missing and self.worker is None)
        if st.missing:
            self.file_note.setText(f"It isn't in {st.path.parent} any more. If you moved or renamed it, choose it "
                                   "with Use another Word file.")
        elif st.edited:
            self.file_note.setText("You have changed this file. The final PDF is made from it exactly as you saved it.")
        else:
            self.file_note.setText("Open it in Word to change any wording, label, table or picture, then save and "
                                   "close it. What you change there is for this report only.")
        if st.outdated:
            self.warning.setText("The case has changed since this file was made. Change the file too, or make it again.")
            self.warning.setVisible(True)
        if not self.has_word:
            self.final_note.setText("Microsoft Word isn't installed, so the PDF can't be made here.")
        elif st.final_at is None:
            self.final_note.setText("No final PDF yet.")
        elif st.changed_since_final:
            self.final_note.setText(f"You changed the Word file after the PDF of {st.final_at:%d-%m-%Y %H:%M}. "
                                    "Make the final PDF again.")
        else:
            self.final_note.setText(f"Final PDF made {st.final_at:%d-%m-%Y %H:%M}."
                                    + ("" if st.pdf else " It isn't in the folder any more; a copy is with this "
                                                         "case's documents."))

    def _look(self):
        """While the case is on screen: has the Word file been saved, moved or put back?"""
        if self.state is None or self.worker is not None or not self.isVisible() \
                or self._stamp(self.state.path) == self.seen:
            return
        with SessionLocal() as db:         # only this panel: he may be typing elsewhere on the case page
            case = db.get(Case, self.case_id)
            if case is not None:
                self.show_state(services.draft_state(db, case))

    def open_word(self):
        if self.state and self.state.path.exists():
            services.open_file(self.state.path)
        else:
            self.win.flash("That file isn't there any more.", error=True)

    def _open_pdf(self):
        if self.state and self.state.pdf and self.state.pdf.exists():
            services.open_file(self.state.pdf)
        else:
            self.win.flash("That file isn't there any more.", error=True)

    def _show(self):
        if self.state and self.state.path.exists():
            subprocess.Popen(["explorer", "/select,", str(self.state.path)])  # noqa: S603,S607 - Windows' own window

    def choose_file(self):
        start = str(self.state.path.parent) if self.state else ""
        name, _ = QFileDialog.getOpenFileName(self, "Use another Word file", start, "Word files (*.docx)")
        if not name:
            return
        try:
            with SessionLocal() as db:
                services.use_word_file(db, db.get(Case, self.case_id), Path(name))
        except (services.Problem, OSError) as e:
            self.win.flash(str(e), error=True)
            return
        self._say("")
        if self.on_made:
            self.on_made()

    def _ask(self, title: str, text: str) -> bool:
        return QMessageBox.question(self, title, text, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) == QMessageBox.Yes

    def _run(self, work, then, btn, text: str):
        self.make.setEnabled(False)
        self.final.setEnabled(False)
        btn.setText(text)
        self.worker = _Work(self.case_id, work)
        self.worker.done.connect(lambda result: self._done(result, then))
        self.worker.start()

    def _done(self, result, then):
        self.worker.wait()
        here = self.worker.case_id == self.case_id      # he may have gone to another case meanwhile
        self.worker = None
        self.make.setEnabled(True)
        self.final.setText("Make final PDF")
        failed = isinstance(result, Exception)
        if self.on_made:
            self.on_made()                 # shows the case, and this panel, as they now stand
        if failed:
            self.win.flash(str(result), error=True)
        if here or not failed:
            then(None if failed else result, str(result) if failed else "")

    # ---------------------------------------------------------------- step 1: the Word file
    def start(self):
        if self.worker is not None or self.template.currentData() is None:
            return
        if self.state and self.state.edited and not self._ask(
                "Make the report again",
                "You have changed this report's Word file by hand. A new one is filled from the case and won't have "
                "those changes.\n\nYour changed file stays in the folder. Make a new one?"):
            return
        if self.errors and not self._ask(
                "Make report",
                f"{self.errors} problem{'s are' if self.errors > 1 else ' is'} still marked under Checks. "
                "Make the report anyway?"):
            return
        template_id, key = self.template.currentData(), self.win.key
        paper = PAPER.get(self.paper.value(), "firm")
        self._say("")
        self._run(lambda db, case: services.make_report(db, case, db.get(ReportTemplate, template_id), key, paper),
                  self._made, self.make, "Making the report…")

    def _made(self, result, problem: str):
        if result is None:
            self._say(problem)
            return
        lines = [x for x in (result["word_problem"], result["note"]) if x]
        if result["unknown"]:
            lines.append("The template asks for names nothing fills, so they were left blank: "
                         + ", ".join(result["unknown"][:12]) + ("…" if len(result["unknown"]) > 12 else "")
                         + ". Check their spelling on the Formats screen.")
        self._say("\n".join(lines))
        self.win.flash("The Word file is ready. Change what you like in it, then make the final PDF.")

    # ---------------------------------------------------------------- step 2: the final PDF
    def finish(self):
        if self.worker is not None or self.state is None:
            return
        if self.state.outdated and not self._ask(
                "Make final PDF",
                "The case has changed since this Word file was made, so the PDF will show what the Word file says, "
                "not the case as it is now.\n\nMake the PDF anyway?"):
            return
        key = self.win.key
        self._run(lambda db, case: services.make_final(db, case, key), self._finished, self.final,
                  "Making the PDF…")

    def _finished(self, result, problem: str):
        if result is None:
            self.final_note.setText(problem)
            return
        self.win.flash("Final PDF made. A copy is kept with this case's documents." if result["kept_all"] else
                       "Final PDF made. It is over 25 MB, so no copy was kept with the case's documents.")
