"""Classement alphabétique de la liste des sites (page Parc solaire)."""
from pathlib import Path

import pandas as pd
from streamlit.testing.v1 import AppTest

from utils.tri import classer, cle_alpha

RACINE = Path(__file__).resolve().parent.parent


def test_accents_majuscules_nombres_et_vides():
    d = pd.DataFrame({"n": ["Zoa", "Mbang 10", None, "Éboko", "ebodje", "MBANG 2"]})
    assert classer(d, "n")["n"].tolist()[:5] == ["ebodje", "Éboko", "MBANG 2", "Mbang 10", "Zoa"]
    z = classer(d, "n", decroissant=True)["n"].tolist()
    assert z[0] == "Zoa" and pd.isna(z[-1])


def test_egalite_departagee_par_le_nom():
    d = pd.DataFrame({"r": ["Sud", "Est", "Sud"], "n": ["b", "c", "a"]})
    assert classer(d, "r", "n", decroissant=True)["n"].tolist() == ["a", "b", "c"]


def test_page_filtre_puis_classe(monkeypatch):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    page = next((RACINE / "vues").glob("2_*.py"))
    at = AppTest.from_file(str(page), default_timeout=180).run()
    sites = lambda: next(d.value for d in at.dataframe if "Nom du site" in d.value.columns)  # noqa: E731
    origine = sites()["Nom du site"].tolist()
    assert len(origine) == 499
    next(m for m in at.multiselect if m.label == "Région").set_value(["Est"]).run()
    n = len(sites())
    at.selectbox(key="parc_tri").set_value("Nom du site").run()
    assert not at.exception
    noms = sites()["Nom du site"].tolist()
    assert 0 < n < 499 and len(noms) == n and set(sites()["Région"]) == {"Est"}
    assert [cle_alpha(x) for x in noms] == sorted(cle_alpha(x) for x in noms)
    at.segmented_control(key="parc_tri_sens").set_value("Z → A").run()
    cles = [cle_alpha(x) for x in sites()["Nom du site"]]
    assert not at.exception and cles == sorted(cles, reverse=True)
