"""Report output: Word templates filled from a case, his own reports turned into templates, letterheads."""

import io
import os
import zipfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402
from docx import Document  # noqa: E402
from docx.shared import Cm  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QColor, QImage  # noqa: E402

from app import fields, reports, services  # noqa: E402
from app.db import Case, Document as Doc, Letterhead, ReportFormat, SessionLocal  # noqa: E402

from .conftest import FLAT  # noqa: E402
from .test_desktop import _case, key, no_background_backup, qapp  # noqa: E402,F401

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


# ---------------------------------------------------------------- helpers: Word files made in the test

def _png(w: int, h: int, color: str = "#b03030") -> bytes:
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(color))
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def _field_runs(code: str, result: str) -> str:
    """A complex Word field, as Word writes it: begin, code, separate, shown result, end."""
    return (f'<w:r><w:fldChar w:fldCharType="begin"/></w:r>'
            f'<w:r><w:instrText xml:space="preserve"> {code} </w:instrText></w:r>'
            f'<w:r><w:fldChar w:fldCharType="separate"/></w:r>'
            f'<w:r><w:rPr><w:b/></w:rPr><w:t>{result}</w:t></w:r>'
            f'<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _if_purchase() -> str:
    """{ IF "{ MERGEFIELD Purchase }" = "Yes" "{ MERGEFIELD Purchaser_Name }" "{ MERGEFIELD Owners_Name }" },
    the way his reports pick who the report is under."""
    nested = lambda name, shown: (  # noqa: E731
        f'<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText> MERGEFIELD {name} </w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:instrText>{shown}</w:instrText></w:r>'
        f'<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    return ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> IF "</w:instrText></w:r>'
            + nested("Purchase", "No") + '<w:r><w:instrText xml:space="preserve">" = "Yes" "</w:instrText></w:r>'
            + nested("Purchaser_Name", "Old Buyer") + '<w:r><w:instrText xml:space="preserve">" "</w:instrText></w:r>'
            + nested("Owners_Name", "Old Owner") + '<w:r><w:instrText xml:space="preserve">" </w:instrText></w:r>'
            '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>Old Owner</w:t></w:r>'
            '<w:r><w:fldChar w:fldCharType="end"/></w:r>')


def _docx(paragraphs: list[str], table_row: list[str] | None = None, header_picture: bytes | None = None,
          body_pictures: list[tuple[bytes, float, float]] | None = None, mail_merge: bool = False) -> bytes:
    """A Word file whose paragraphs hold the given raw run XML."""
    from lxml import etree
    doc = Document()
    if header_picture:
        doc.sections[0].header.paragraphs[0].add_run().add_picture(io.BytesIO(header_picture), width=Cm(18))
    for pic, w, h in body_pictures or []:
        doc.add_paragraph().add_run().add_picture(io.BytesIO(pic), width=Cm(w), height=Cm(h))
    for xml in paragraphs:
        p = doc.add_paragraph()
        for el in etree.fromstring(f'<w:p xmlns:w="{W}">{xml}</w:p>'):
            p._p.append(el)
    if table_row:
        t = doc.add_table(rows=2, cols=len(table_row))
        t.rows[0].cells[0].text = "Header"
        for i, text in enumerate(table_row):
            t.rows[1].cells[i].text = text
    out = io.BytesIO()
    doc.save(out)
    data = out.getvalue()
    if mail_merge:
        parts, infos = reports._read(data)
        parts["word/settings.xml"] = parts["word/settings.xml"].replace(
            b"</w:settings>", b'<w:mailMerge><w:mainDocumentType w:val="formLetters"/><w:linkToQuery/>'
                              b'<w:dataType w:val="native"/></w:mailMerge></w:settings>')
        data = reports._write(parts, infos)
    return data


def _text(docx: bytes) -> str:
    d = Document(io.BytesIO(docx))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:
        for row in t.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    return "\n".join(parts)


def _values(data: dict | None = None, **case_kw):
    from types import SimpleNamespace
    case = SimpleNamespace(ref_no=905, purpose="Housing loan", allotted_by="", allotment_date=None,
                           inspection_date=None, report_date=None, branch=None, clients=[], **case_kw)
    d = fields.clean({**FLAT, **(data or {})})
    r = fields.compute(d, {})
    return reports.values_for(case, d, r, {"valuer_name": "Tester"}), d, r


# ---------------------------------------------------------------- the values

def test_workbook_names_follow_word():
    assert reports.word_names(["Owner's_Name", "North", "North", "RV%", "RV", "Survey/Block no.",
                               "Comp_Fixture, Furniture", "Mob. Of Owner"]) == \
        ["Owners_Name", "North", "North1", "RV", "RV1", "SurveyBlock_no", "Comp_Fixture_Furniture", "Mob_Of_Owner"]


def test_workbook_values_follow_his_formulas():
    v, d, r = _values({"purchase": "Yes", "purchaser_name": "Mr. Buyer", "north_site": "Garden"})
    wb = v.workbook
    assert wb["MV"] == "65,00,000" and wb["RV"] == "90" and wb["RV1"] == "58,50,000"   # RV% comes first
    assert wb["MV_in_Word"] == "(Rupees Sixty Five Lakh Only)"
    assert wb["North"] == "Road" and wb["North1"] == "Garden"
    assert wb["Report_Type"] == "Composite" and wb["Land_Rate"] == ""                  # L&B-only, blank here
    assert wb["Floor"] == "Fourth floor"                                                  # from flat no. A-404
    assert wb["Purchase"] == "Yes" and wb["Owners_Name"] == "Mr. Kinjal Mehta"
    assert v.app["market_value"] == "65,00,000" and v.app["market_value_words"] == "Rupees Sixty Five Lakh Only"
    assert v.app["valuer_name"] == "Tester" and v.app["ref_no"] == "905"


def test_industrial_property_says_as_per_table():
    v, _, _ = _values({"report_type": "L&B", "property_type": "Property", "year_built": "2018"})
    assert v.workbook["Const_Year"] == reports.TABLE_TEXT and v.workbook["Age"] == reports.TABLE_TEXT


# ---------------------------------------------------------------- filling

def test_fill_merge_fields_if_fields_and_tags():
    tpl = _docx([
        _field_runs('MERGEFIELD Owners_Name', "«Owners_Name»"),
        _field_runs('MERGEFIELD Valuation_Date \\@ "dd MMMM yyyy"', "01 January 2020"),
        _if_purchase(),
        '<w:r><w:t>Value ₹ {market</w:t></w:r><w:r><w:rPr><w:b/></w:rPr><w:t>_value}/- for {bank_short}</w:t></w:r>',
        '<w:r><w:t>Typo: {no_such_name}</w:t></w:r>',
        _field_runs("MERGEFIELD Not_A_Column", "x"),
        _field_runs("PAGE", "3"),
    ])
    v, _, _ = _values({"purchase": "Yes", "purchaser_name": "Mr. Buyer", "valuation_date": "2026-12-01"})
    out = reports.fill(tpl, v)
    text = _text(out.content)
    assert "Mr. Kinjal Mehta" in text and "01 December 2026" in text
    assert "Mr. Buyer" in text and "Old Owner" not in text          # IF picked the purchaser
    assert "Value ₹ 65,00,000/- for " in text
    assert "{no_such_name}" in text                                   # unknown tags stay visible
    assert out.unknown == ["no_such_name", "Not_A_Column"]
    assert "3" in text                                                # PAGE is left to Word


def test_table_rows_repeat_for_each_entry():
    tpl = _docx(["<w:r><w:t>Co-owners</w:t></w:r>"], table_row=["{co_owners.n}", "{co_owners.name}", "{co_owners.share}"])
    v, _, _ = _values()
    v.tables["co_owners"] = [{"n": "1", "name": "A. Shah", "share": "60"}, {"n": "2", "name": "B. Shah", "share": "40"}]
    text = _text(reports.fill(tpl, v).content)
    assert "1 | A. Shah | 60" in text and "2 | B. Shah | 40" in text and "{co_owners" not in text


def test_his_report_becomes_a_template():
    report = _docx([_field_runs("MERGEFIELD Owners_Name", "Mr. Old Client"), _if_purchase()],
                   body_pictures=[(_png(400, 300), 8.7, 6.5), (_png(60, 60, "#2030a0"), 2.2, 2.2)],
                   header_picture=_png(1600, 200), mail_merge=True)
    tpl, count = reports.template_from_report(report)
    text = _text(tpl)
    assert count == 2 and "Mr. Old Client" not in text and "«Owners_Name»" in text
    parts, _ = reports._read(tpl)
    assert b"mailMerge" not in parts["word/settings.xml"]
    body = parts["word/document.xml"].decode()
    assert body.count("<w:drawing>") == 1                   # the photo went, the small stamp stayed
    media = [n for n in parts if n.startswith("word/media/")]
    assert len(media) == 2                                    # the photo's file went too; stamp + letterhead
    assert reports.header_picture(tpl) is not None


def test_letterhead_is_swapped_added_or_taken_out():
    old, new = _png(1600, 200, "#b03030"), _png(1645, 200, "#2030a0")
    tpl = _docx(["<w:r><w:t>Hello</w:t></w:r>"], header_picture=old)
    swapped = reports.apply_letterhead(tpl, new)
    assert reports.header_picture(swapped) == new
    plain = reports.apply_letterhead(tpl, None)
    assert reports.header_picture(plain) is None
    added = reports.apply_letterhead(_docx(["<w:r><w:t>Hello</w:t></w:r>"]), new)
    assert reports.header_picture(added) == new


def test_starting_template_lists_the_formats_fields():
    view = fields.FormatView("SBI", "SBI", {})
    tpl = reports.starting_template(view, {})
    merge, tags = reports.names_used(tpl)
    assert {"owner_name", "market_value", "valuer_name"} <= tags
    v, _, _ = _values()
    assert reports.unknown_names(tpl, v) == []


# ---------------------------------------------------------------- services

def test_import_report_keeps_its_letterhead_for_the_firm(key, tmp_path):
    path = tmp_path / "2025-01-15_N_Mr. Some Client_R_Flat_UBI, Drive in road.docx"
    path.write_bytes(_docx([_field_runs("MERGEFIELD Owners_Name", "Mr. Some Client")], header_picture=_png(1600, 200)))
    with SessionLocal() as db:
        done = services.import_report(db, "SBI", path, fields.COMP)
        assert done["template"].title == "Flat, UBI (Composite)"   # no client name in it
        assert done["letterhead"] == "N" and db.get(Letterhead, "N") is not None
        done2 = services.import_report(db, "SBI", path, fields.COMP)
        assert done2["letterhead"] == "" and done2["template"].title == "Flat, UBI (Composite) (2)"
        with pytest.raises(services.Problem):
            bad = tmp_path / "plain.docx"
            bad.write_bytes(_docx(["<w:r><w:t>No fields at all</w:t></w:r>"]))
            services.import_report(db, "SBI", bad)


def test_make_report_saves_word_and_keeps_a_copy(key, tmp_path):
    cid = _case({**FLAT, "firm": "N"})
    with SessionLocal() as db:
        fmt = next(f for f in services.formats(db) if f.name == "SBI")
        services.starting_template(db, fmt)
        db.add(Letterhead(code="N", filename="n.png", content=_png(1645, 200)))
        db.commit()
        case = db.get(Case, cid)
        ts = services.templates_for_case(db, case.property.data)
        assert [t.title for t in ts] == ["Starting template"]
        res = services.make_report(db, case, ts[0], key, "firm", word=False, folder=tmp_path)
        assert res["docx"].exists() and res["unknown"] == [] and list(tmp_path.glob("*.pdf")) == []
        text = _text(res["docx"].read_bytes())
        assert "65,00,000" in text and "Mr. Kinjal Mehta" in text
        assert reports.header_picture(res["docx"].read_bytes()) is not None
        kinds = [d.kind for d in db.query(Doc).filter(Doc.case_id == cid)]
        assert kinds == ["Valuation report"]
        again = services.make_report(db, case, ts[0], key, "none", word=False, folder=tmp_path)
        assert again["docx"].name.endswith("(2).docx")                       # never overwrites
        assert reports.header_picture(again["docx"].read_bytes()) is None


def _made(key, folder):
    """A case with its report's Word file made, without Word."""
    cid = _case({**FLAT, "firm": "N"})
    with SessionLocal() as db:
        t = services.starting_template(db, next(f for f in services.formats(db) if f.name == "SBI"))
        t = t if t is not None else services.templates(db)[0]
        res = services.make_report(db, db.get(Case, cid), t, key, "none", word=False, folder=folder)
    return cid, res["docx"]


def _in_word(path, old, new):
    """Change the wording of a Word file, as he would by hand."""
    data = path.read_bytes()
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(data)) as z, zipfile.ZipFile(out, "w") as w:
        for n in z.namelist():
            part = z.read(n)
            if n == "word/document.xml":
                assert old.encode() in part
                part = part.replace(old.encode(), new.encode())
            w.writestr(n, part)
    path.write_bytes(out.getvalue())


def test_final_pdf_is_made_from_the_word_file_as_he_changed_it(key, tmp_path, monkeypatch):
    cid, docx = _made(key, tmp_path)
    used = []

    def word(docx_path, pdf_path, his=False):
        used.append((_text(docx_path.read_bytes()), his))
        pdf_path.write_bytes(b"%PDF-1.4 " + str(len(used)).encode())
    monkeypatch.setattr(reports, "finish_in_word", word)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        st = services.draft_state(db, case)
        assert st.path == docx and st.to_finish and not (st.edited or st.outdated or st.missing)
        _in_word(docx, "65,00,000", "65,00,000 (his own note)")
        assert services.draft_state(db, case).edited
        res = services.make_final(db, case, key)
        assert "his own note" in used[0][0] and used[0][1] is True
        assert res["pdf"] == docx.with_suffix(".pdf") and res["pdf"].exists() and res["kept_all"]
        assert "his own note" in _text(docx.read_bytes())                     # his file is left as he had it
        st = services.draft_state(db, case)
        assert not st.to_finish and st.pdf == res["pdf"] and st.edited
        names = [d.filename for d in db.query(Doc).filter(Doc.case_id == cid)]
        assert sorted(n[-4:] for n in names) == [".pdf", "docx", "docx"]       # as made, as changed, the PDF
        _in_word(docx, "his own note", "a second change")
        assert services.draft_state(db, case).changed_since_final
        services.make_final(db, case, key)
        assert res["pdf"].read_bytes().endswith(b"2")                          # the PDF is replaced, not doubled
        assert sorted(p.suffix for p in tmp_path.iterdir()) == [".docx", ".pdf"]


def test_a_failed_final_pdf_leaves_everything_as_it_was(key, tmp_path, monkeypatch):
    cid, docx = _made(key, tmp_path)
    before, pdf = docx.read_bytes(), docx.with_suffix(".pdf")
    pdf.write_bytes(b"%PDF earlier")

    def broken(docx_path, pdf_path, his=False):
        raise RuntimeError("Word didn't write the PDF")
    monkeypatch.setattr(reports, "finish_in_word", broken)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        with pytest.raises(services.Problem, match="Your Word file is safe"):
            services.make_final(db, case, key)
        assert docx.read_bytes() == before and pdf.read_bytes() == b"%PDF earlier"
        assert services.draft_state(db, case).to_finish
        docx.rename(tmp_path / "his own name.docx")
        assert services.draft_state(db, case).missing
        with pytest.raises(services.Problem, match="Use another Word file"):
            services.make_final(db, case, key)
        with pytest.raises(services.Problem, match="Word file"):
            services.use_word_file(db, case, pdf)
        services.use_word_file(db, case, tmp_path / "his own name.docx")
        st = services.draft_state(db, case)
        assert st.path.name == "his own name.docx" and st.edited and not st.missing


def test_a_report_open_in_word_is_not_turned_into_a_pdf(key, tmp_path, monkeypatch):
    msvcrt = pytest.importorskip("win32file")
    cid, docx = _made(key, tmp_path)
    monkeypatch.setattr(reports, "finish_in_word", lambda *a, **k: pytest.fail("Word was started"))
    h = msvcrt.CreateFile(str(docx), 0xC0000000, 1, None, 3, 0, None)          # held as Word holds it
    try:
        with SessionLocal() as db, pytest.raises(services.Problem, match="still open in Word"):
            services.make_final(db, db.get(Case, cid), key)
    finally:
        h.Close()


def test_word_file_is_marked_when_the_case_changes_after_it(key, tmp_path):
    cid, docx = _made(key, tmp_path)
    with SessionLocal() as db:
        case = db.get(Case, cid)
        assert not services.draft_state(db, case).outdated
        case.property.data = {**case.property.data, "owner_name": "Someone Else"}
        db.commit()
        assert services.draft_state(db, case).outdated
        t = services.templates(db)[0]
        again = services.make_report(db, case, t, key, "none", word=False, folder=tmp_path)
        st = services.draft_state(db, case)
        assert st.path == again["docx"] != docx and docx.exists() and not st.outdated


def test_report_panel_goes_from_word_file_to_final_pdf(qapp, key, tmp_path, monkeypatch):
    from app.desktop import report_panel
    from app.desktop.window import MainWindow
    cid, docx = _made(key, tmp_path)
    w = MainWindow()
    w.unlocked(key)
    screen = w.screens["case"]
    screen.report_panel.has_word = True
    w.go("case", case_id=cid)
    p = screen.report_panel
    assert p.file_name.text() == docx.name and not p.final.isHidden() and p.open_pdf.isHidden()
    assert p.make.text() == "Make it again from the case"
    screen.notes.setPlainText("half typed")
    _in_word(docx, "65,00,000", "65,00,000 only")
    monkeypatch.setattr(p, "isVisible", lambda: True)
    p._look()                                                                  # he saved in Word
    assert "exactly as you saved it" in p.file_note.text()
    assert screen.notes.toPlainText() == "half typed"
    asked = []
    monkeypatch.setattr(report_panel.QMessageBox, "question",
                        lambda *a, **k: asked.append(a[2]) or report_panel.QMessageBox.No)
    p.start()                                                                  # would leave his changes behind
    assert p.worker is None and "by hand" in asked[0]
    monkeypatch.setattr(reports, "finish_in_word", lambda d, f, his=False: f.write_bytes(b"%PDF-1.4"))
    p.finish()
    p.worker.wait()
    for _ in range(50):
        qapp.processEvents()
        if p.worker is None:
            break
    assert "Final PDF made" in p.final_note.text() and not p.open_pdf.isHidden()
    w.close()


def test_templates_follow_a_renamed_format_and_go_with_a_deleted_one(key):
    with SessionLocal() as db:
        sbi = next(f for f in services.formats(db) if f.name == "SBI")
        copy = services.copy_format(db, sbi, "SBI 2027")
        services.starting_template(db, copy)
        services.rename_format(db, copy, "SBI 2028")
        assert [t.format_name for t in services.templates(db)] == ["SBI 2028"]
        services.delete_format(db, db.get(ReportFormat, copy.id))
        assert services.templates(db) == []


# ---------------------------------------------------------------- screens

def test_case_screen_offers_the_formats_templates(qapp, key):
    from app.desktop.window import MainWindow
    cid = _case(FLAT)
    with SessionLocal() as db:
        fmt = next(f for f in services.formats(db) if f.name == "SBI")
        services.starting_template(db, fmt, fields.COMP)
        services.starting_template(db, fmt, fields.LB)          # not for a Composite case
    w = MainWindow()
    w.unlocked(key)
    w.go("case", case_id=cid)
    panel = w.screens["case"].report_panel
    assert [panel.template.itemText(i) for i in range(panel.template.count())] == \
        ["Starting template  ·  Composite only"]
    assert not panel.make.isHidden()
    w.go("formats", format_name="SBI")
    tp = w.screens["formats"].templates
    assert tp.table.rowCount() == 2 and tp.title.text() == "Word templates for SBI"
    w.close()


# ---------------------------------------------------------------- rate ranges

def test_rate_ranges_are_set_per_case():
    d = fields.clean({**FLAT, "const_rate": "187000"})
    r = fields.compute(d, {})
    assert (r["rate_from"], r["rate_to"]) == (178000, 206000)              # blank: -5%/+10%, to ₹1,000
    assert r["placeholders"]["rate_range_below"] == "5"
    d = fields.clean({**FLAT, "const_rate": "187000", "rate_range_below": "10", "rate_range_above": "5",
                      "rate_range_round": "₹100"})
    r = fields.compute(d, {})
    assert (r["rate_from"], r["rate_to"]) == (168300, 196400)
    v = reports.values_for(__import__("types").SimpleNamespace(
        ref_no=1, purpose="", allotted_by="", allotment_date=None, inspection_date=None, report_date=None,
        branch=None, clients=[]), d, r, {})
    assert v.workbook["CR_Range_from"] == "168300" and v.workbook["CR_Range_to"] == "196400"
    land = fields.clean({**FLAT, "report_type": "L&B", "property_type": "Bungalow", "land_rate": "1400",
                         "land_range_round": "₹10"})
    r = fields.compute(land, {})
    assert (r["land_rate_from"], r["land_rate_to"]) == (1330, 1680)
    bad = fields.clean({**FLAT, "rate_range_above": "80"})
    assert any("usually within" in m for _, m in fields.checks(bad, fields.compute(bad, {})))


# ---------------------------------------------------------------- photos

from datetime import datetime  # noqa: E402

from app import photos  # noqa: E402
from app.db import ReportPhoto  # noqa: E402

from .photo_helpers import jpeg, with_geotag  # noqa: E402


def test_geotag_is_read_from_the_camera_record():
    tagged = with_geotag(jpeg(400, 300), 23.0336, 72.4637, datetime(2026, 12, 1, 10, 30))
    g = photos.geotag(tagged)
    assert g.taken_at == datetime(2026, 12, 1, 10, 30)
    assert abs(g.latitude - 23.0336) < 1e-4 and abs(g.longitude - 72.4637) < 1e-4
    assert photos.geotag(jpeg(400, 300)) == photos.Geotag()          # none: nothing guessed
    assert photos.geotag(b"not a picture") == photos.Geotag()


def test_photo_for_report_is_smaller_and_can_be_turned():
    data, w, h = photos.for_report(jpeg(4000, 3000))
    assert (w, h) == (1600, 1200) and data[:2] == b"\xff\xd8"
    _, w, h = photos.for_report(jpeg(4000, 3000), rotation=90)
    assert (w, h) == (1200, 1600)
    assert photos.for_report(b"\x00\x00\x00\x18ftypheic....") is None


def _pictures(n, **kw):
    return [reports.Picture(*photos.for_report(jpeg(800, 600, text=str(i))), **kw) for i in range(n)]


def test_photos_are_laid_out_two_across_with_captions():
    tpl = _docx(["<w:r><w:t>Photographs</w:t></w:r>", "<w:r><w:t>{photos}</w:t></w:r>",
                 "<w:r><w:t>{location_maps}</w:t></w:r>", "<w:r><w:t>{cover_photos}</w:t></w:r>"])
    v, _, _ = _values()
    pics = _pictures(3)
    pics[0].caption = "Front view"
    v.images = {"photos": pics, "cover_photos": pics[:1], "location_maps": []}
    out = reports.fill(tpl, v).content
    parts, _ = reports._read(out)
    body = parts["word/document.xml"].decode()
    assert body.count("<w:drawing>") == 4                        # 3 photos and the cover one
    assert len([n for n in parts if n.startswith("word/media/photo")]) == 3   # the cover photo stored once
    assert "Front view" in body and "{photos}" not in body and "{location_maps}" not in body
    d = Document(io.BytesIO(out))
    grid = d.tables[0]
    assert len(grid.rows) == 2 and len(grid.columns) == 2       # 3 photos: two rows of two
    assert reports.unknown_names(tpl, v) == []
    heading = d.paragraphs[0]._p
    assert heading.find(f"{{{W}}}pPr/{{{W}}}keepNext") is not None   # the heading stays with them


def test_his_report_gets_photo_places_where_its_pictures_were():
    filler = [f"<w:r><w:t>Line {i}</w:t></w:r>" for i in range(20)]
    report = _docx([_field_runs("MERGEFIELD Owners_Name", "Old"), *filler],
                   body_pictures=[(_png(400, 300), 9, 6.5), (_png(400, 300), 9, 6.5)], mail_merge=True)
    # the same report with its site photos and maps at the end, the way his are
    d = Document(io.BytesIO(report))
    for w, h in ((18.2, 7.0), (18.2, 16.6), (8.7, 6.5), (8.7, 6.5)):
        d.add_paragraph().add_run().add_picture(io.BytesIO(_png(400, 300)), width=Cm(w), height=Cm(h))
    buf = io.BytesIO()
    d.save(buf)
    tpl, _ = reports.template_from_report(buf.getvalue())
    text = _text(tpl)
    for tag in ("{cover_photos}", "{jantri_screenshots}", "{location_maps}", "{photos}"):
        assert text.count(tag) == 1, tag
    assert text.index("{cover_photos}") < text.index("{jantri_screenshots}") < text.index("{location_maps}") \
        < text.index("{photos}")


def test_photo_services_order_cover_and_checks(key, tmp_path):
    cid = _case({**FLAT})
    paths = []
    for i, (lat, when) in enumerate([(23.0337, datetime(2026, 12, 1, 10)), (23.0338, datetime(2026, 12, 1, 11)),
                                     (23.20, datetime(2026, 11, 2, 9))]):
        p = tmp_path / f"p{i}.jpg"
        p.write_bytes(with_geotag(jpeg(800, 600, text=str(i)), lat, 72.4637, when))
        paths.append(p)
    (tmp_path / "notes.txt").write_text("x")
    with SessionLocal() as db:
        case = db.get(Case, cid)
        case.inspection_date = datetime(2026, 12, 1).date()
        db.commit()
        added, problems = services.add_photos(db, case, [*paths, tmp_path / "notes.txt"], key)
        assert len(added) == 3 and len(problems) == 1
        services.add_photos(db, case, [paths[0]], key, "Location map")
        docs = services.case_photos(db, case, key)
        assert [d.kind for d in docs] == ["Photo", "Photo", "Photo", "Location map"]
        assert docs[0].photo.latitude and docs[0].photo.thumb
        services.order_photos(db, case, [docs[2].id, docs[0].id, docs[1].id])
        docs = services.case_photos(db, case, key)
        assert [d.filename for d in docs[:3]] == ["p2.jpg", "p0.jpg", "p1.jpg"]
        services.set_photo(db, docs[2], key, place="cover", caption="  Front   view ")
        services.set_photo(db, docs[1], key, place="")
        services.set_photo(db, docs[3], key, place="cover")               # a map can't be on the cover
        assert docs[2].photo.caption == "Front view" and docs[3].photo.place == "photos"
        old = docs[0].photo.thumb
        services.set_photo(db, docs[0], key, turn=90)
        assert docs[0].photo.rotation == 90 and docs[0].photo.thumb != old
        pics = services.report_pictures(docs, key)
        assert [p.caption for p in pics["cover_photos"]] == ["Front view", ""]   # marked one, then the first
        assert len(pics["photos"]) == 2 and len(pics["location_maps"]) == 1
        result = fields.compute(case.property.data, {})
        msgs = [m for _, m in services.photo_checks(docs, case, result)]
        assert any("p2.jpg was taken" in m and "km" in m for m in msgs)
        assert any("1 photo was taken on another day" in m for m in msgs)
        services.delete_document(db, docs[0])
        assert db.get(ReportPhoto, docs[0].id) is None


def test_report_is_made_with_the_cases_photos(key, tmp_path):
    cid = _case({**FLAT})
    p = tmp_path / "front.jpg"
    p.write_bytes(jpeg(800, 600))
    with SessionLocal() as db:
        fmt = next(f for f in services.formats(db) if f.name == "SBI")
        t = services.starting_template(db, fmt)
        case = db.get(Case, cid)
        services.add_photos(db, case, [p, p], key)
        res = services.make_report(db, case, t, key, "template", word=False, folder=tmp_path / "out")
        parts, _ = reports._read(res["docx"].read_bytes())
        assert len([n for n in parts if n.startswith("word/media/photo")]) == 2
        assert "{photos}" not in _text(res["docx"].read_bytes())


def test_photos_panel_shows_the_cases_photos(qapp, key, tmp_path):
    from app.desktop.window import MainWindow
    cid = _case(FLAT)
    p = tmp_path / "front.jpg"
    p.write_bytes(jpeg(800, 600))
    with SessionLocal() as db:
        services.add_photos(db, db.get(Case, cid), [p], key)
    w = MainWindow()
    w.unlocked(key)
    w.go("case", case_id=cid)
    panel = w.screens["case"].photos
    assert panel.list.count() == 1 and panel.list.item(0).text().startswith("1. front.jpg")
    panel.list.item(0).setSelected(True)
    panel.toggle_out()
    panel = w.screens["case"].photos
    assert "Left out" in panel.list.item(0).text()
    assert "front.jpg" not in [w.screens["case"].docs.table.item(r, 1).text()
                               for r in range(w.screens["case"].docs.table.rowCount())
                               if w.screens["case"].docs.table.item(r, 1)]
    w.close()


# ---------------------------------------------------------------- stamps

def test_the_firms_stamp_replaces_the_templates_everywhere():
    stamp_old, sign = _png(200, 200, "#2030a0"), _png(150, 140, "#303030")
    doc = Document(io.BytesIO(_docx(["<w:r><w:t>Page one</w:t></w:r>"])))
    for _ in range(3):
        doc.add_paragraph().add_run().add_picture(io.BytesIO(stamp_old), width=Cm(2.2), height=Cm(2.2))
    doc.add_paragraph().add_run().add_picture(io.BytesIO(sign), width=Cm(1.5), height=Cm(1.4))
    buf = io.BytesIO()
    doc.save(buf)
    tpl = buf.getvalue()
    parts, _ = reports._read(tpl)
    old = reports.stamp_picture(parts)
    assert parts[old] == stamp_old                                  # the most-shown small square one
    new = _png(300, 300, "#a02020")
    out = reports.apply_stamp(tpl, new)
    parts2, _ = reports._read(out)
    media = [v for k, v in parts2.items() if k.startswith("word/media/")]
    assert media.count(new) == 1 and stamp_old not in media and sign in media
    assert parts2["word/document.xml"].count(b"<w:drawing>") == 4
    plain = _docx(["<w:r><w:t>none</w:t></w:r>"])
    assert reports.apply_stamp(plain, new) == plain                  # no stamp in it: left as it is


def test_report_uses_the_firms_stamp(key, tmp_path):
    from app.db import Stamp
    cid = _case({**FLAT, "firm": "N"})
    stamp = _png(300, 300, "#a02020")
    with SessionLocal() as db:
        fmt = next(f for f in services.formats(db) if f.name == "SBI")
        t = services.starting_template(db, fmt)                      # it has {stamp} under "Yours truly,"
        p = tmp_path / "stamp.png"
        p.write_bytes(stamp)
        services.set_letterhead(db, "N", p, stamp=True)
        assert db.get(Stamp, "N").content == stamp
        res = services.make_report(db, db.get(Case, cid), t, key, "none", word=False, folder=tmp_path / "out")
        parts, _ = reports._read(res["docx"].read_bytes())
        assert stamp in parts.values() and "{stamp}" not in _text(res["docx"].read_bytes())
        services.remove_letterhead(db, "N", stamp=True)
        assert db.get(Stamp, "N") is None


def test_if_field_with_simple_fields_inside_is_shown_once():
    """His reports hold { IF "{MERGEFIELD Occupied}" = "Owner" "Owner Occupied" "" } with the inner field
    written as a simple field: the result must appear once, not once per field."""
    inner = '<w:fldSimple w:instr=" MERGEFIELD Purchase "><w:r><w:t>No</w:t></w:r></w:fldSimple>'
    xml = ('<w:r><w:fldChar w:fldCharType="begin"/></w:r><w:r><w:instrText xml:space="preserve"> IF "</w:instrText></w:r>'
           + inner + '<w:r><w:instrText xml:space="preserve">" = "Yes" "Bought" "Owned" </w:instrText></w:r>'
           '<w:r><w:fldChar w:fldCharType="separate"/></w:r><w:r><w:t>Owned</w:t></w:r>'
           '<w:r><w:fldChar w:fldCharType="end"/></w:r>')
    v, _, _ = _values({"purchase": "Yes", "purchaser_name": "Mr. Buyer"})
    text = _text(reports.fill(_docx([xml]), v).content)
    assert text.count("Bought") == 1 and "Owned" not in text and "No" not in text.split()


def test_blank_range_rounding_suits_the_rate():
    land = fields.clean({**FLAT, "report_type": "L&B", "property_type": "Bungalow", "land_rate": "1000"})
    r = fields.compute(land, {})
    assert (r["land_rate_from"], r["land_rate_to"]) == (950, 1200)          # ₹10 for a small rate, not 1000–1000
    assert r["placeholders"]["land_range_round"] == "₹10"


def test_his_picture_sizes_and_stamp_go_with_the_template():
    from lxml import etree
    filler = [f"<w:r><w:t>Line {i}</w:t></w:r>" for i in range(20)]
    d = Document(io.BytesIO(_docx([_field_runs("MERGEFIELD Owners_Name", "Old"), *filler], mail_merge=True)))
    p = d.add_paragraph()
    p.add_run().add_picture(io.BytesIO(_png(400, 300)), width=Cm(16), height=Cm(12))     # his map, 16 x 12 cm
    buf = io.BytesIO()
    d.save(buf)
    parts, infos = reports._read(buf.getvalue())
    # his stamp floats beside the map in the same paragraph
    stamp = ('<w:r><w:drawing><wp:anchor xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
             'distT="0" distB="0" distL="0" distR="0" simplePos="0" relativeHeight="1" behindDoc="0" locked="0" '
             'layoutInCell="1" allowOverlap="1"><wp:simplePos x="0" y="0"/><wp:extent cx="792480" cy="792480"/>'
             '</wp:anchor></w:drawing></w:r>')
    xml = parts["word/document.xml"].decode("utf-8")
    i = xml.rfind("<w:drawing>")
    xml = xml[:xml.rfind("<w:r>", 0, i)] + stamp + xml[xml.rfind("<w:r>", 0, i):]
    parts["word/document.xml"] = xml.encode("utf-8")
    tpl, _ = reports.template_from_report(reports._write(parts, infos))
    assert b"_vrbox_160_120" in reports._read(tpl)[0]["word/document.xml"]
    v, _, _ = _values()
    v.images["location_maps"] = [reports.Picture(jpeg(400, 400), 400, 400)]
    out = reports.fill(tpl, v).content
    root = etree.fromstring(reports._read(out)[0]["word/document.xml"])
    inline = [e for e in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}inline")]
    ext = inline[-1].find("{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}extent")
    assert int(ext.get("cx")) == int(ext.get("cy")) == 12 * 360000            # fits his 16 x 12 cm box
    para = inline[-1]
    while para.tag != f"{{{W}}}p":
        para = para.getparent()
    assert para.xpath(".//*[local-name()='anchor']")                          # his stamp is still beside it


def test_site_photos_are_cut_to_four_by_three():
    """Whatever they were shot at, wide, tall or square; from the middle, never squeezed."""
    from PySide6.QtGui import QImage as Q
    for w, h in ((4000, 3000), (3000, 4000), (4000, 2250), (1000, 1000), (640, 480), (300, 900)):
        data, cw, ch = photos.for_report(jpeg(w, h), shape=True)
        img = Q.fromData(data)
        assert (img.width(), img.height()) == (cw, ch) and abs(cw / ch - 4 / 3) < 0.01, (w, h)
    # the middle is what stays: a tall photo with a red band across its middle
    img = Q(900, 1600, Q.Format_RGB32)
    img.fill(QColor("blue"))
    from PySide6.QtGui import QPainter
    p = QPainter(img)
    p.fillRect(0, 700, 900, 200, QColor("red"))
    p.end()
    buf = QBuffer()
    buf.open(QIODevice.WriteOnly)
    img.save(buf, "PNG")
    data, cw, ch = photos.for_report(bytes(buf.data()), shape=True)
    out = Q.fromData(data)
    assert out.pixelColor(cw // 2, ch // 2).red() > 200 and out.pixelColor(cw // 2, 5).blue() > 200
    assert photos.for_report(jpeg(1000, 500))[1:] == (1000, 500)        # maps and screenshots stay whole


def test_photos_are_cut_but_maps_are_not(key, tmp_path):
    with SessionLocal() as db:
        case = db.get(Case, _case(db))
        for kind, w, h in (("Photo", 900, 1600), ("Location map", 900, 1600)):
            f = tmp_path / f"{kind}.jpg"
            f.write_bytes(jpeg(w, h))
            services.add_photos(db, case, [f], key, kind)
        pics = services.report_pictures(services.case_photos(db, case, key), key)
        assert abs(pics["photos"][0].width / pics["photos"][0].height - 4 / 3) < 0.01
        assert (pics["location_maps"][0].width, pics["location_maps"][0].height) == (900, 1600)


def test_every_photo_page_gets_one_stamp_from_the_footer():
    """His photo pages are a section of their own, stamped by hand: the stamp goes in that section's
    footer, so each page has exactly one however many photos there are."""
    from docx.enum.section import WD_SECTION
    from lxml import etree
    d = Document()
    stamp = _png(200, 200)
    d.sections[0].footer.paragraphs[0].text = "Page foot"
    for _ in range(2):
        d.add_paragraph("Text").add_run().add_picture(io.BytesIO(stamp), width=Cm(2.2))
    d.add_section(WD_SECTION.NEW_PAGE)
    d.add_paragraph("Photographs")
    d.add_paragraph("{photos}")
    d.add_paragraph().add_run().add_picture(io.BytesIO(stamp), width=Cm(2.2))
    buf = io.BytesIO()
    d.save(buf)
    parts, infos = reports._read(buf.getvalue())
    root = etree.fromstring(parts["word/document.xml"])          # his is a floating picture
    wp = "{http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing}"
    inline = list(root.iter(wp + "inline"))[-1]
    inline.tag = wp + "anchor"
    for i, name in enumerate(("positionH", "positionV")):
        pos = etree.Element(wp + name, relativeFrom="paragraph")
        etree.SubElement(pos, wp + "posOffset").text = "9318625"
        inline.insert(i, pos)
    parts["word/document.xml"] = etree.tostring(root)
    v, _, _ = _values()
    v.images = {"photos": _pictures(18)}
    out = reports.fill(reports._write(parts, infos), v).content
    done = Document(io.BytesIO(out))
    foot = done.sections[1].footer
    assert not foot.is_linked_to_previous and "Page foot" in foot.paragraphs[0].text
    assert len(foot._element.xpath(".//wp:anchor")) == 1
    assert not done.sections[0].footer._element.xpath(".//wp:anchor")             # the other pages keep theirs
    body = done.element.body
    assert len(body.xpath(".//wp:anchor")) == 0 and len(body.xpath(".//wp:inline")) == 18 + 2
    new = _png(300, 300, "#0000ff")                                                 # another firm's stamp
    swapped = reports._read(reports.apply_stamp(out, new))[0]
    assert swapped["word/media/firmstamp.png"] == new
    assert any(b"firmstamp" in x for n, x in swapped.items() if n.startswith("word/_rels/footer"))
