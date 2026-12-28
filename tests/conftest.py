import os
import re
import shutil
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp(prefix="valuation-test-"))
os.environ["VALUATION_DATA_DIR"] = str(TMP / "data")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import main, vault  # noqa: E402
from app.config import BACKUP_DIR, FILES_DIR, VAULT_PATH  # noqa: E402
from app.db import Base, engine, init_db  # noqa: E402

PASSWORD = "test-password-123"


class Client(TestClient):
    """Adds the CSRF token to POSTs the way the real forms do. csrf=False sends none."""

    def token(self) -> str:
        html = self.get("/login").text
        m = re.search(r'name="csrf_token" value="([^"]+)"', html)
        if not m:
            html = self.get("/setup").text
            m = re.search(r'name="csrf_token" value="([^"]+)"', html)
        return m.group(1)

    def post(self, url, *args, csrf=True, data=None, **kwargs):
        if csrf:
            data = dict(data or {})
            data.setdefault("csrf_token", self.token())
        return super().post(url, *args, data=data, **kwargs)


def _reset():
    Base.metadata.drop_all(engine)
    init_db()
    VAULT_PATH.unlink(missing_ok=True)
    for d in (FILES_DIR, BACKUP_DIR):
        shutil.rmtree(d, ignore_errors=True)
        d.mkdir(parents=True)
    vault.sessions.end_all()
    main._failures.clear()


@pytest.fixture
def client():
    _reset()
    with Client(main.app, base_url="http://127.0.0.1") as c:
        yield c


@pytest.fixture
def ready(client):
    """Set up, unlocked, with one bank branch."""
    r = client.post("/setup", data={"practice_name": "Test Practice", "valuer_name": "Tester",
                                    "password": PASSWORD, "password2": PASSWORD, "first_ref_no": 904})
    assert "recovery key" in r.text.lower()
    client.recovery = re.search(r'class="recovery">([A-F0-9-]+)<', r.text).group(1)
    client.post("/banks", data={"name": "State Bank of India", "short": "SBI"})
    client.post("/banks/1/branches", data={"name": "Bopal", "city": "Ahmedabad"})
    # setup started an automatic first backup in the background; let it finish
    import time
    for _ in range(50):
        if not main.backup_status["running"]:
            break
        time.sleep(0.1)
    return client


def new_case(client, name="Hetal Shah", **extra):
    data = {"branch_id": "1", "purpose": "Housing loan", "allotment_date": "2026-12-01",
            "client_name": [name], "client_phone": ["9876543210"], "client_role": ["Purchaser"], **extra}
    return client.post("/cases/new", data=data)


FLAT = {"report_type": "Composite", "report_format": "SBI", "owner_name": "Mr. Kinjal Mehta",
        "property_class": "Residential", "property_type": "Flat", "unit_no": "Flat no.- A-404",
        "address1": "Sun Orchid", "locality": "Bopal", "village": "Bopal", "taluka": "Daskroi",
        "tp_scheme": "TPS no.- 1 (Bopal)", "fp_no": "F.P. no.- 77",
        "maps_url": "https://www.google.com/maps/place/x/@23.0336,72.4637,17z",
        "north_doc": "Road", "south_doc": "Flat A-405", "east_doc": "Passage", "west_doc": "Open space",
        "area_unit": "sq. m.", "area_doc": "100", "const_rate": "65,000", "jantri_flat_rate": "20000", "jantri_const_rate": "19800",
        "structure": "R.C.C. Frame Structure", "classification": "Urban", "year_built": "2016",
        "bu_no": "BU/1 dated 20/03/2016", "realisable_pct": "", "distress_pct": ""}
