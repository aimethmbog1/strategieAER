"""Classeur Excel de la liste des sites filtrée."""
import io
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from utils.data import load_workbook_data
from utils.export_sites import classement_standard, classeur_sites
from utils.tranches import tranche_des_sites

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def sites():
    s = load_workbook_data((RACINE / "data.xlsx").read_bytes()).sites.copy()
    s.insert(1, "Tranche", tranche_des_sites(s))
    return s


def _lire(contenu):
    wb = openpyxl.load_workbook(io.BytesIO(contenu))
    ws = wb["Sites"]
    h = next(r for r in range(1, 12) if ws.cell(r, 1).value == "Rang")
    return wb, ws, h


def test_contenu_total_et_mise_en_forme(sites):
    v = classement_standard(sites[sites["Tranche"] == "Tranche 2"])
    wb, ws, h = _lire(classeur_sites(v, ["tranche de la Phase 3 = Tranche 2"], "standard", pd.Timestamp("2026-12-16"), 499))
    tete = [c.value for c in ws[h]]
    noms = [ws.cell(r, tete.index("Nom du site") + 1).value for r in range(h + 1, h + 63)]
    assert noms == v["Nom du site"].tolist() and ws.cell(h + 63, 1).value == "Total"
    assert ws.cell(h + 63, tete.index("Puissance (kWc)") + 1).value == 3618.0
    assert ws.auto_filter.ref and ws.freeze_panes and ws.page_setup.orientation == "landscape"
    assert "62 site(s) sur 499" in ws["A2"].value and "Tranche 2" in ws["A3"].value
    s = wb["Synthèse"]
    totaux = [[s.cell(r, c).value for c in (2, 4)] for r in range(1, s.max_row + 1) if s.cell(r, 1).value == "Total"]
    assert totaux == [[62, 3618.0]] * 3


def test_classement_standard(sites):
    v = classement_standard(sites)
    assert len(v) == 499 and v["Phase"].tolist() == sorted(v["Phase"])
    assert v[v["Phase"] == "Phase 3"]["Tranche"].tolist() == ["Tranche 1"] * 87 + ["Tranche 2"] * 62


def test_tranche_absente_vide_et_formules(sites):
    _, ws, h = _lire(classeur_sites(sites[sites["Phase"] == "Phase 1"], [], "x", pd.Timestamp("2026-12-16"), 499))
    assert "Tranche" not in [c.value for c in ws[h]]
    d = sites.head(1).assign(**{"Nom du site": "=1+1"})
    _, ws, h = _lire(classeur_sites(d, [], "x", pd.Timestamp("2026-12-16"), 499))
    assert all(c.data_type != "f" for c in ws[h + 1])


def test_page_sans_resultat(monkeypatch):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    at = AppTest.from_file(str(next((RACINE / "vues").glob("2_*.py"))), default_timeout=180).run()
    next(t for t in at.text_input if t.label == "Rechercher un site").set_value("zzzz").run()
    assert not at.exception
