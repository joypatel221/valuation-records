"""The small Google map under Google location. Nothing here reaches the internet."""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest  # noqa: E402

from app import fields, maps  # noqa: E402

from .conftest import FLAT  # noqa: E402
from .test_desktop import _case, key, no_background_backup, qapp, still  # noqa: E402,F401

SHORT = "https://maps.app.goo.gl/AbCd1234"
PIN = "https://www.google.com/maps/place/Some+Tower/@23.0300,72.5000,17z/data=!3m1!4b1!4m6!3m5!1s0x0:0x1!8m2!3d23.0412!4d72.5307"


@pytest.fixture
def web(monkeypatch):
    """Google as far as these tests go: address -> where it leads, "" for a page, or an error."""
    pages = {"https://www.google.com/generate_204": "", SHORT: PIN}
    asked = []

    def ask(url):
        asked.append(url)
        answer = pages.get(url, maps.NotFound())
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(maps, "_ask", ask)
    ask.pages, ask.asked = pages, asked
    return ask


def test_the_pin_is_read_not_the_middle_of_the_screen():
    assert fields.coords_from_maps(PIN) == (23.0412, 72.5307)
    assert fields.coords_from_maps("https://www.google.com/maps/@23.03,72.5,17z") == (23.03, 72.5)


@pytest.mark.parametrize("text, short", [
    (SHORT, True), ("Some Tower\nhttps://maps.app.goo.gl/AbCd1234", True), ("maps.app.goo.gl/AbCd1234", True),
    ("https://goo.gl/maps/xyz", True), (PIN, False), ("Some Tower, Bopal", False), ("", False),
    ("https://maps.app.goo.gl.example.com/x", False)])
def test_short_links_are_known(text, short):
    assert maps.is_short(text) is short


@pytest.mark.parametrize("url, ok", [
    ("https://www.google.com/maps", True), ("https://maps.google.co.in/?q=1", True), ("https://consent.google.com/m", True),
    ("http://www.google.com/maps", False), ("https://google.com.example.org/", False), ("https://notgoogle.com/", False),
    ("file:///C:/x", False), ("https://127.0.0.1/", False)])
def test_only_google_is_contacted(url, ok):
    assert maps.is_google(url) is ok


def test_a_short_link_is_followed_to_its_place(web):
    assert maps.find(SHORT, None).coords == (23.0412, 72.5307)
    assert web.asked == [SHORT]                              # the long page itself is never fetched
    web.pages[SHORT] = "https://www.google.com/maps?q=Some+Tower,+Bopal&ftid=0x0:0x1"
    assert maps.find(SHORT, None) == ("Some Tower, Bopal", None)
    web.pages[SHORT] = "https://consent.google.com/m?continue=https%3A%2F%2Fwww.google.com%2Fmaps%3Fq%3D23.05%2C72.55"
    assert maps.find(SHORT, None).coords == (23.05, 72.55)


def test_a_link_leading_elsewhere_is_refused(web):
    for target in ("https://example.com/maps?q=23.05,72.55", "http://127.0.0.1/", "https://www.google.com/", SHORT):
        web.pages[SHORT] = target
        with pytest.raises(maps.NotFound):
            maps.find(SHORT, None)
    assert not [u for u in web.asked if not maps.is_google(u)]
    with pytest.raises(maps.NotFound):
        maps.find("https://example.com/place", None)


def test_names_and_coordinates(web):
    assert maps.find("anything", (23.05, 72.55)) == ("23.05,72.55", (23.05, 72.55))
    assert maps.find("Some Tower, Bopal", None) == ("Some Tower, Bopal", None)
    assert not web.asked                                     # known at once, without waiting for anything


def test_what_is_typed_cannot_break_out_of_the_page():
    page = maps.page(maps.Place("'><script>alert(1)</script>&output=x", None))
    assert "<script" not in page and page.count("&output=") == 1


# ---------------------------------------------------------------- on the form

@pytest.fixture
def form(qapp, key, still, web, monkeypatch):  # noqa: F811
    from PySide6.QtWidgets import QWidget
    from app.desktop import map_panel
    from app.desktop.window import MainWindow
    drawn = []

    class View:
        def loadHtml(self, html):
            drawn.append(html)
    monkeypatch.setattr(map_panel, "_web_view", lambda parent: (View(), QWidget(parent)))
    win = MainWindow()
    win.resize(1500, 950)
    win.show()
    win.unlocked(key)

    def open_(data):
        win.go("property", case_id=_case(data))
        return win.screens["property"]
    open_.win, open_.drawn, open_.web = win, drawn, web
    yield open_
    win.screens["property"].set_dirty(False)                  # or closing would stop to ask about saving
    win.close()


def _wait(test, ms=4000):
    from PySide6.QtTest import QTest
    for _ in range(ms // 20):
        if test():
            return True
        QTest.qWait(20)
    return False


def test_the_map_opens_only_with_its_page(form):
    p = form({**FLAT, "maps_url": "23.0400, 72.5300"})
    assert not form.web.asked and p.map.isHidden()             # nothing sent from the first page
    p.go_page("location")
    assert _wait(lambda: form.drawn) and "23.04%2C72.53" in form.drawn[-1]
    assert not p.map.isHidden() and "23.040000, 72.530000" in p.map.text.text() and not p.dirty
    p.recalc()
    assert not _wait(lambda: len(form.drawn) > 1, 400)         # the same place is not loaded again


def test_a_short_link_fills_the_coordinates_in(form):
    p = form({**FLAT, "maps_url": "23.0400, 72.5300"})
    p.go_page("location")
    p.fields["maps_url"].set_value(SHORT)
    assert _wait(lambda: p.fields["latitude"].value() == "23.0412")
    assert p.fields["longitude"].value() == "72.5307" and p.fields["maps_url"].value() == SHORT
    assert _wait(lambda: "23.0412%2C72.5307" in form.drawn[-1])


def test_a_short_link_that_cannot_be_opened_says_so(form):
    form.web.pages[SHORT] = maps.Offline()
    p = form({**FLAT, "maps_url": "23.0400, 72.5300"})
    p.go_page("location")
    assert _wait(lambda: form.drawn)
    p.fields["maps_url"].set_value(SHORT)
    assert _wait(lambda: "short link" in p.map.text.text())
    assert p.map.web[1].isHidden() and not p.map.again.isHidden()       # the old place is not left on show
    assert p.fields["latitude"].value() == "23.04"
    p.fields["latitude"].set_value("23.0500")                            # typed by hand instead
    assert _wait(lambda: "23.05%2C72.53" in form.drawn[-1])
    form.web.pages[SHORT] = PIN
    p.fields["maps_url"].set_value(SHORT + " ")
    assert _wait(lambda: p.fields["latitude"].value() == "23.0412")


def test_opening_an_old_case_changes_nothing(form):
    p = form({**FLAT, "maps_url": SHORT})
    p.go_page("location")
    assert _wait(lambda: form.drawn and "23.0412" in form.drawn[-1])
    assert not p.dirty and p.fields["latitude"].value() == ""


def test_without_the_internet_it_says_so_and_can_try_again(form):
    home = "https://www.google.com/generate_204"
    form.web.pages[home] = maps.Offline()
    p = form({**FLAT, "maps_url": "23.0400, 72.5300"})
    p.go_page("location")
    assert _wait(lambda: "without the internet" in p.map.text.text()) and p.map.web[1].isHidden()
    form.web.pages[home] = ""
    p.map.again.click()
    assert _wait(lambda: "23.040000" in p.map.text.text() and not p.map.web[1].isHidden())


def test_a_map_left_while_loading_is_drawn_again(form):
    p = form({**FLAT, "maps_url": "23.0400, 72.5300"})
    p.go_page("location")
    assert _wait(lambda: len(form.drawn) == 1)
    p.go_page("boundaries")
    p.go_page("location")
    assert _wait(lambda: len(form.drawn) == 2)
    p.map.drawn_at -= 60                                       # long finished: kept as it is
    p.go_page("boundaries")
    p.go_page("location")
    assert not _wait(lambda: len(form.drawn) > 2, 400)


def test_no_location_no_map_and_another_case_does_not_show_the_last(form):
    p = form({**FLAT, "maps_url": "23.0400, 72.5300"})
    p.go_page("location")
    assert _wait(lambda: form.drawn)
    form.win.go("property", case_id=_case({**FLAT, "maps_url": ""}))
    p.go_page("location")
    assert p.map.isHidden() and form.drawn[-1] == ""
