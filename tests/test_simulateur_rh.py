"""Simulateur des besoins en personnel : règles de dimensionnement, plan, coût, et accord avec le classeur et la paie."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from utils import simulateur_rh as H
from utils.data import load_workbook_data
from utils.paie import simuler_recrutement
from utils.paie_moteur import charger_parametres

RACINE = Path(__file__).resolve().parent.parent
PAGE = str(RACINE / "vues" / "29_rh_Simulateur_besoins_personnel.py")
P = charger_parametres(str(RACINE / "data" / "parametres_paie_aer.json"))


@pytest.fixture(scope="module")
def classeur():
    return load_workbook_data((RACINE / "data.xlsx").read_bytes())


def test_effectif_et_besoin_du_classeur(classeur):
    t, n = H.effectif_present(classeur.equipes_rows, classeur.unassigned)
    sites = classeur.antennes_detail.set_index("Antenne")["Nb sites"]
    assert n == 16 and sites.sum() == 499
    b = H.besoin(H.normes_defaut(), n, sites, 36331)
    assert b.to_dict() == {"Ingénieur": 16, "Technicien": 32, "Chauffeur": 16}
    assert (t["En équipe"] <= b.values).all() and not {"Nom"} & set(t.columns)


def test_regle_des_antennes_redonne_63_agents(classeur):
    """Feuille « Antennes — Détail solaire » : 2 fixes par antenne, 1 ingénieur / 25 sites, 1 agent communautaire / 30 sites."""
    sites = classeur.antennes_detail.set_index("Antenne")["Nb sites"]
    v = np.nan
    n = pd.DataFrame([("Encadrement", True, 0, 2, v, v, 0, 10, "Aucun"), ("Ingénieur", True, 0, 0, 25, v, 0, 10, "Aucun"),
                      ("Communautaire", True, 0, 0, 30, v, 0, 6, "Aucun")], columns=H.COL_NORMES)
    assert H.besoin(n, 0, sites, 0).sum() == classeur.antennes_detail["Effectif total"].sum() == 63


def test_plan_comble_le_manque_dans_le_delai():
    b = {a: pd.Series({"Technicien": 10}) for a in range(2027, 2032)}
    p = H.planifier(b, pd.Series({"Technicien": 3}), etalement=3)
    assert p["Recrutements"].tolist() == [3, 2, 2, 0, 0] and p["Manque"].tolist() == [4, 2, 0, 0, 0]


def test_departs_cumules_et_remplaces():
    b = {a: pd.Series({"Technicien": 10}) for a in range(2027, 2037)}
    p = H.planifier(b, pd.Series({"Technicien": 10}), etalement=1, departs=0.05)
    assert p["Départs"].sum() == 5 and p["Recrutements"].sum() == 5 and (p["Fin d'année"] == 10).all()


def test_surplus_jamais_licencie():
    p = H.planifier({2027: pd.Series({"Chauffeur": 2})}, pd.Series({"Chauffeur": 5}))
    assert p[["Recrutements", "Fin d'année", "Au-dessus du besoin"]].iloc[0].tolist() == [0, 5, 3]


def test_plan_saisi():
    b = {a: pd.Series({"Ingénieur": 5}) for a in (2027, 2028)}
    p = H.planifier(b, pd.Series({"Ingénieur": 1}), saisi=pd.DataFrame({"Profil": ["Ingénieur"], "2027": [1], "2028": [None]}))
    assert p["Recrutements"].tolist() == [1, 0] and p["Manque"].iloc[-1] == 3


def test_cout_identique_a_la_page_masse_salariale():
    n = H.normes_defaut()
    plan = H.planifier({a: pd.Series({"Technicien": 2}) for a in (2027, 2028, 2029)}, pd.Series(dtype=float), etalement=1)
    c, ex = H.cout_plan(plan, n, P, mois_embauche=3, treizieme=False)
    prof = pd.DataFrame([{"Profil / poste": "Technicien", "Nombre": 2, "Statut": "Recruté AER", "Catégorie": 7, "Échelon": "A", "Palier": "Aucun",
                          "Enfants mineurs": 0, "Date d'embauche": "2027-03-01", "Durée d'essai (mois)": None, "Essai renouvelé": "Non"}])
    det, _ = simuler_recrutement(prof, "2027-01-01", "2029-12-01", P, avancement=True)
    assert ex.empty and c["Coût net"].sum() == pytest.approx(det["Coût employeur"].sum())


def test_treizieme_mois_entree_et_departs():
    n = H.normes_defaut()
    plan = H.planifier({2027: pd.Series({"Technicien": 1})}, pd.Series(dtype=float), etalement=1)
    sans, avec = (H.cout_plan(plan, n, P, treizieme=t, cout_entree=100_000)[0].iloc[0] for t in (False, True))
    base = P["GRILLE"]["7"][0]
    assert avec["13e mois"] >= base and sans["13e mois"] == 0 and sans["Entrée (équipement, formation)"] == 100_000
    p2 = H.planifier({2027: pd.Series({"Technicien": 1})}, pd.Series({"Technicien": 2}), departs=0.5)
    assert H.cout_plan(p2, n, P)[0]["Coût net"].iloc[0] == pytest.approx(-H.cout_agent(7, "Aucun", P)["an"])


def test_categorie_invalide_signalee():
    n = H.normes_defaut(); n.loc[n["Profil"] == "Chauffeur", "Catégorie"] = np.nan
    plan = H.planifier({2027: pd.Series({"Chauffeur": 1})}, pd.Series(dtype=float))
    assert H.cout_plan(plan, n, P)[1]["Profil"].tolist() == ["Chauffeur"]


def test_page_et_ses_modes(monkeypatch, classeur):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    at = AppTest.from_file(PAGE, default_timeout=180).run()
    assert not at.exception
    v = {m.label: m.value for m in at.metric}
    assert v["Agents nécessaires"] == "64"
    at.radio(key="rh_mode").set_value("sites").run()
    assert not at.exception and {m.label: m.value for m in at.metric}["Agents nécessaires"] == "84"  # 21 équipes × 4
    at.toggle(key="rh_manuel").set_value(True).run()
    assert not at.exception
    noms = [str(x) for x in classeur.equipes_rows["Nom"].dropna() if "MANQUANT" not in str(x)]
    affiche = " ".join(d.value.to_string() for d in at.dataframe) + " ".join(c.value for c in at.caption)
    assert not any(x in affiche for x in noms)  # aucune donnée nominative
    at.toggle(key="rh_manuel").set_value(False).run(); at.radio(key="rh_mode").set_value("actuel").run()
    assert not at.exception


def test_page_refusee_au_lecteur(monkeypatch):
    monkeypatch.delenv("AER_AUTH_DISABLED", raising=False)
    at = AppTest.from_file(PAGE, default_timeout=120)
    at.session_state["auth_user"] = {"login": "l", "nom": "L", "role": "lecteur"}
    at.secrets["auth"] = {"users": {"l": {"role": "lecteur", "password_hash": "x"}}}
    at.run()
    assert any("ne donne pas accès" in w.value for w in at.warning)
