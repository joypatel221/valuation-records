<p align="center"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="app/static/logo-white.png">
  <img src="app/static/logo-black.png" width="96" alt="">
</picture></p>
<h1 align="center">Valuation Records</h1>
<p align="center">A Windows desktop program that takes a property valuation from the bank's allotment letter<br>
to the final signed report. Offline, encrypted, and built for one valuer's own laptop.</p>

![The lock screen](docs/screenshots/lock.png)

## Contents

- [About](#about)
- [Features](#features)
- [Screenshots](#screenshots)
- [Privacy and security](#privacy-and-security)
- [Built with](#built-with)
- [Getting started](#getting-started)
- [How the code is laid out](#how-the-code-is-laid-out)
- [Releasing an update](#releasing-an-update)
- [Roadmap](#roadmap)
- [Reporting a problem](#reporting-a-problem)
- [Rights](#rights)

## About

- **What it is:** case records, valuation arithmetic, documents and reports in one program.
- **Who it is for:** a registered property valuer in Gujarat, India, working for banks and on income-tax cases.
- **What it replaced:** a set of Excel macros and Word mail merges that had to be repaired by hand.
- **What it needs:** Windows 10 or 11. Microsoft Word is needed only to make the final PDF.
- **What it doesn't need:** a server or an account. Only the small Google map needs the internet.

## Features

### Cases
- Six stages: allotted, site visit, drafted, sent, invoiced and paid.
- Each case shows the one thing to do next, and the dashboard shows work in progress and fees owed.
- The dashboard draws the cases as plots on a plan: filled in to do, hatched when the fee is still to come. Click a plot to open its case.
- Each case has a sketch of its property and its four neighbours, drawn from the form as it is typed.
- The property form is in pages, saves as you move on, and marks what is missing without blocking.
- A small Google map shows the place from a link, coordinates or a name, so a wrong pin is seen at once.
- Switches for yes/no, buttons for short choices, a calendar for dates, and searchable lists.

### Valuation
- **Land and building:** land + depreciated building + interiors, rounded to the lakh.
- **Industrial:** each building at its own area and rate, then a discounting factor the valuer decides.
- **Composite:** area × composite rate, rounded to ₹10,000.
- Realisable, distress, insurance and Jantri (government rate) values, rate ranges and amounts in words.
- Age is counted to the valuation date, so an old case never changes when it is reopened.

### Checks before a report goes out
- Missing answers, and site and document areas that differ.
- A value below Jantri.
- Photos taken away from the site or on another day.
- The rules of income-tax Form 170.

### Formats the valuer can change
- Rename, reorder, hide or add questions for each bank's report, with no programmer.
- Includes Form 170 for immovable property, agricultural land, and plant and machinery.

### Formulas the valuer can change
On **Formats → Formulas** the valuer can add a value of their own or change one of the nine built-in steps
(land, building, composite, total, market, insurance, Jantri, realisable and distress value). For example,
after adding a "Parking spaces" field:

```
Parking value  =  {x_parking_spaces} * 250000
Total value    =  ROUND({composite_value} + {furniture} + IFBLANK({calc_parking_value}, 0), 0)
```

- The window reads the formula back in the form's own words, says what is wrong with it, and shows the result
  on a real case beside the present figure.
- A formula has a **starting date** and applies to valuations dated from then on. Earlier ones keep their
  figures, and changing a formula from a later date keeps the old version for older cases.
- Before saving, the cases whose figures would change are listed, with those already sent pointed out.
- If a formula can't be worked out, that figure and everything resting on it is left empty with the reason. The
  standard figure is never quietly used instead.
- A formula can be limited to one kind of case or one report format. Own values appear in the case and can be
  used in Word templates.
- Formulas are read by a small parser in [`app/formulas.py`](app/formulas.py) that knows only arithmetic,
  comparisons and a dozen functions. Nothing in a formula is ever run as code.

### Reports
- Filled from Word templates, with letterhead and stamp per firm, and photo pages.
- The Word file can be changed freely before **Make final PDF**. Nothing already made is overwritten.
- A finished report can be imported as a template: its merge fields keep working, and the client's values and
  photos are taken out.

### Documents
- Deeds, plans and photos are stored encrypted with the case and open inside the program.

### Easy on the eyes
- Four text sizes, light and dark, and plain wording throughout.

## Screenshots

*Every name, address and amount in these pictures is invented.*

| | |
|---|---|
| **Dashboard** ![Dashboard](docs/screenshots/dashboard.png) | **Property form** ![Property form](docs/screenshots/property.png) |
| **A case** ![A case](docs/screenshots/case.png) | **Formulas** ![Formulas](docs/screenshots/formulas.png) |
| **Dark** ![Dark](docs/screenshots/dark.png) | |

## Privacy and security

### In this repository
- No client records, reports, workbooks, photos or passwords. Demo cases and test figures are invented.
- Records, backups, keys, office files and the practice's own logo are git-ignored.
- The demo password in `app/seed.py` opens only the invented demo data.

### In the program

| Risk | Protection |
|---|---|
| Stolen laptop or pen drive | Documents and backups are encrypted with a random key, itself unlocked only by the password. |
| Forgotten password | A recovery key, shown once at setup and kept on paper. |
| Laptop dies, files deleted | A checked daily backup, also to a pen drive, disk or synced folder. 14 days and one per month are kept. |
| Power cut during a save | SQLite write-ahead logging with full sync. Backups and restores happen in one step or not at all. |
| Program left open | Locks after 30 minutes, on Ctrl+L and on restart. |
| Internet use | Only the map: opening the Property & location page sends that property's location to Google. Nothing else leaves the laptop. |
| Harmful files | Files are checked by content, not name, up to 100 MB each. |

### Known limits
- The records file itself is not encrypted on the laptop, so BitLocker is recommended. Its backups are encrypted.
- Finished Word and PDF reports are ordinary files in the reports folder.
- If both the password and the recovery key are lost, the encrypted documents and backups can't be opened.

## Built with

| Part | Tools |
|---|---|
| Windows | Python, PySide6 (Qt) |
| Records | SQLAlchemy, SQLite |
| Encryption and signed updates | `cryptography` |
| Reports | `python-docx`, `lxml`, Microsoft Word for the PDF |
| Viewing PDFs | `pypdfium2` |
| Google map | The web view that comes with Windows (WebView2), through Qt WebView |
| Installer | PyInstaller, Inno Setup |

## Getting started

### Run it with invented data

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
$env:VALUATION_DATA_DIR = "demo-data"
python -m app.seed       # 30 invented cases; the password is in app/seed.py
python -m app.desktop
```

### Run the tests

```powershell
pytest
```

### Good to know
- A new account starts empty: no formats, templates, banks or cases. The dashboard lists what to set up first.
- From the source, records are kept in `instance/` or `VALUATION_DATA_DIR`. The installed program keeps them in
  `%LOCALAPPDATA%\Valuation Records`, so updating or uninstalling never touches them.
- To use a practice's own logo, put `logo-black.png` and `logo-white.png` in a `brand/` folder. It is git-ignored.

## How the code is laid out

| Where | What |
|---|---|
| [`app/fields.py`](app/fields.py) | The form, defined as data, the valuation and the checks |
| [`app/formulas.py`](app/formulas.py) | The valuer's own formulas |
| [`app/services.py`](app/services.py) | Every action: cases, documents, formats, backups, reports |
| [`app/maps.py`](app/maps.py) | Finding a place from a Google link, coordinates or a name |
| [`app/reports.py`](app/reports.py) | Filling Word templates, letterheads, stamps, photos and the PDF |
| [`app/vault.py`](app/vault.py), [`app/backup.py`](app/backup.py), [`app/restore.py`](app/restore.py) | Encryption, backups and restoring |
| [`app/desktop/`](app/desktop) | The windows |
| [`packaging/`](packaging) | The installer and signed updates |
| `app/main.py`, `run.py` | An earlier browser version, kept for its tests |

## Releasing an update

1. Raise `VERSION` in [`app/version.py`](app/version.py).
2. Say what is new in [`packaging/whats-new.txt`](packaging/whats-new.txt).
3. Run `.\packaging\build.ps1`. It makes the setup wizard and a signed `.vrupdate` file in `dist`. The wizard
   needs [Inno Setup 6](https://jrsoftware.org/isdl.php).

The program finds the update on a pen drive, in Downloads, on the desktop or in a backup folder, makes a backup,
installs it and reopens. The first build creates the signing key at
`%USERPROFILE%\.valuation-records\update-signing-key.pem`. Keep a copy somewhere safe and never share it: without
it, installed copies can't accept another update.

## Roadmap

- [ ] Read uploaded documents, Gujarati ones included, to fill in the form
- [ ] One searchable archive of every property's documents
- [ ] Invoices

## Reporting a problem

- Open an issue and say what you did, what you expected and what happened.
- **Never attach real reports, deeds, photos or records.** Issues are public. Use the demo data instead.
- For a security problem, follow [SECURITY.md](SECURITY.md).

## Rights

© 2026 Joy Patel. All rights reserved. The code is public to read; it is not offered under an open-source licence.
