"""Classement alphabétique des deux tableaux de la page Répartition régionale."""
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

from utils.tri import cle_alpha

RACINE = Path(__file__).resolve().parent.parent
SOUS_TOTAL = "Sous-total région"


@pytest.fixture
def at(monkeypatch):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    return AppTest.from_file(str(next((RACINE / "vues").glob("4_*.py"))), default_timeout=180).run()


def _table(at, colonne):
    assert not at.exception
    return next(d.value for d in at.dataframe if colonne in d.value.columns)


def _cles(colonne):
    return [cle_alpha(x) for x in colonne]


def test_sites_filtres_puis_classes(at):
    assert len(_table(at, "Nom du site")) == 499
    at.multiselect(key="rep_region").set_value(["Est"]).run()
    for col in ("Nom du site", "Antenne proposée", "Région", "Département"):
        at.selectbox(key="rep_tri").set_value(col).run()
        for sens in ("A → Z", "Z → A"):
            at.segmented_control(key="rep_sens").set_value(sens).run()
            t = _table(at, "Nom du site")
            assert set(t["Région"]) == {"Est"} and len(t) == 49
            assert _cles(t[col]) == sorted(_cles(t[col]), reverse=sens == "Z → A")


def test_synthese_par_region_garde_les_sous_totaux_en_tete(at):
    avant = _table(at, "Niveau")
    for sens in ("A → Z", "Z → A"):
        at.selectbox(key="syn_tri").set_value("Région").run()
        at.segmented_control(key="syn_tri_sens").set_value(sens).run()
        t = _table(at, "Niveau")
        assert len(t) == len(avant) and t["Nb sites"].sum() == avant["Nb sites"].sum()
        assert _cles(t["Région"]) == sorted(_cles(t["Région"]), reverse=sens == "Z → A")
        for _, g in t.groupby("Région"):
            assert g["Niveau"].iloc[0] == SOUS_TOTAL and (g["Niveau"].iloc[1:] != SOUS_TOTAL).all()
            assert _cles(g["Département"].iloc[1:]) == sorted(_cles(g["Département"].iloc[1:]))


def test_synthese_par_departement_sans_sous_totaux(at):
    detail = (_table(at, "Niveau")["Niveau"] != SOUS_TOTAL).sum()
    for col in ("Département", "Arrondissement"):
        at.selectbox(key="syn_tri").set_value(col).run()
        t = _table(at, "Niveau")
        assert SOUS_TOTAL not in set(t["Niveau"]) and len(t) == detail
        assert _cles(t[col]) == sorted(_cles(t[col]))


def test_aucun_arrondissement_compte_deux_fois():
    from utils.data import load_workbook_data, sans_double_comptage
    d = load_workbook_data((RACINE / "data.xlsx").read_bytes())
    s = d.synthese_region
    det, tot = s[s["Niveau"] != SOUS_TOTAL], s[s["Niveau"] == SOUS_TOTAL].set_index("Région")
    assert det["Nb sites"].sum() == 499 and round(det["Puissance totale (kWc)"].sum(), 1) == 32821.6
    for c in ("Nb sites", "Puissance totale (kWc)"):
        assert (det.groupby("Région")[c].sum() - tot[c]).abs().max() < 0.01
    lignes = det[det["Arrondissement"].str.lower().isin(["sa'a", "soa"])].set_index("Arrondissement")["Nb sites"].to_dict()
    assert lignes == {"Sa'a": 4, "Soa": 3}  # deux arrondissements distincts, une ligne chacun
    # chiffres différents : ce ne sont pas des doublons, rien n'est retiré
    x = det.tail(2).assign(Région="R", Département="D", Arrondissement=["Aa", "AA"], **{"Nb sites": [1, 2]})
    assert len(sans_double_comptage(x)) == 2
