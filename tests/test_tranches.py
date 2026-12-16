"""Tranches de la Phase 3 sur la page Parc solaire."""
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from utils.data import load_workbook_data
from utils.tranches import NON_PRECISEE, filtrer_tranches, tranche_des_sites

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def sites():
    s = load_workbook_data((RACINE / "data.xlsx").read_bytes()).sites.copy()
    s["Tranche"] = tranche_des_sites(s)
    return s


def test_87_et_62_localites(sites):
    assert sites[sites["Phase"] == "Phase 3"]["Tranche"].value_counts().to_dict() == {"Tranche 1": 87, "Tranche 2": 62}
    assert (sites[sites["Phase"] != "Phase 3"]["Tranche"] == "").all()
    t = sites.set_index("Nom du site")["Tranche"]
    assert t["Bakelle"] == "Tranche 2" and t["Koula-Manchoutvi"] == "Tranche 2" and t["Melen"] == "Tranche 1"


def test_site_inconnu_non_devine():
    d = pd.DataFrame({"Phase": ["Phase 3", "Phase 1"], "Nom du site": ["Site nouveau", "Site nouveau"]})
    assert tranche_des_sites(d).tolist() == [NON_PRECISEE, ""]


def test_autres_phases_gardees_si_choisies(sites):
    assert len(filtrer_tranches(sites, ["Tranche 2"], [])) == 62
    v = sites[sites["Phase"].isin(["Phase 1", "Phase 3"])]
    r = filtrer_tranches(v, ["Tranche 2"], ["Phase 1", "Phase 3"])
    assert len(r) == 62 + (sites["Phase"] == "Phase 1").sum()


def test_page(monkeypatch):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    at = AppTest.from_file(str(next((RACINE / "vues").glob("2_*.py"))), default_timeout=180).run()
    for t, n in (("Tranche 1", 87), ("Tranche 2", 62)):
        at.multiselect(key="parc_tranche").set_value([t]).run()
        v = next(d.value for d in at.dataframe if "Nom du site" in d.value.columns)
        assert not at.exception and len(v) == n and set(v["Tranche"]) == {t}
