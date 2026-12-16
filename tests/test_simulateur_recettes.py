"""Simulateur de recettes : formule, conventions de calcul et cohérence avec les données de l'application."""
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from utils import simulateur_recettes as S
from utils.recharges import lire_classeur_recharges

RACINE = Path(__file__).resolve().parent.parent
PAGE = str(RACINE / "vues" / "28_sim_Simulateur_de_recettes.py")
JAN = pd.Period("2027-01", "M")


def hyp(**kw):
    d = {"Phase": ["Phase 1", "Phase 2"], "Abonnés": [100, 300], "Prix moyen (F/mois)": [1000.0, 1000.0],
         "Part qui achète (%)": [100.0, 100.0], "Nouveaux abonnés/mois": [0.0, 0.0], "Plafond d'abonnés": [np.nan, np.nan],
         "Mise en service": [None, None]}
    return pd.DataFrame({**d, **kw})


@pytest.fixture(scope="module")
def fiables():
    d = lire_classeur_recharges((RACINE / "data" / "recharges_datacenter.xlsx").read_bytes())
    return S.mois_fiables(d, pd.Timestamp("2026-12-16"))


def test_formule_de_base():
    p = S.projeter(hyp(), JAN, 12)
    assert S.par_annee(p)[2027].to_dict() == {"Phase 1": 1_200_000, "Phase 2": 3_600_000, "Total": 4_800_000}
    b = S.bilan_phases(p, 2027)
    assert b["Part des recettes"].tolist() == [0.25, 0.75] and b["Recettes par mois"].tolist() == [100_000, 300_000]


def test_nouveaux_abonnes_paient_le_mois_suivant_et_plafond():
    p = S.projeter(hyp(**{"Nouveaux abonnés/mois": [10.0, 0.0], "Plafond d'abonnés": [115.0, 50.0]}), JAN, 4)
    assert p[p["Phase"] == "Phase 1"]["abonnes"].tolist() == [100, 110, 115, 115]
    assert p[p["Phase"] == "Phase 2"]["abonnes"].tolist() == [300] * 4  # un plafond sous le parc ne supprime personne


def test_phase_future_sans_recette_avant_mise_en_service():
    p = S.projeter(hyp(**{"Mise en service": [None, pd.Timestamp("2027-03-15")]}), JAN, 4)
    assert p[p["Phase"] == "Phase 2"]["recettes"].tolist() == [0, 0, 300_000, 300_000]


def test_tarif_et_energie():
    p = S.projeter(hyp(), JAN, 3, tarif=100, hausse_tarif=0.2, mois_tarif=pd.Period("2027-02", "M"), baisse_conso=0.1)
    q = p[p["Phase"] == "Phase 1"]
    assert q["recettes"].round(6).tolist() == [100_000, 108_000, 108_000]
    assert q["energie_kwh"].round(6).tolist() == [1000, 900, 900]


def test_departs_et_evolution_annuels():
    p = S.projeter(hyp(), JAN, 13, departs=0.12, evolution_prix=0.05)
    q = p[p["Phase"] == "Phase 1"]
    assert q["abonnes"].iloc[12] == pytest.approx(88) and q["prix"].iloc[12] == pytest.approx(1050)


def test_ajout_mensuel_reparti_au_prorata():
    p = S.projeter(hyp(), JAN, 2, ajout_mensuel=40)
    assert p[p["mois_num"] == 2]["abonnes"].tolist() == [110, 330]


def test_total_etale_et_effet():
    cal = S.calendrier_total({"Phase 1": 30, "Phase 2": 0}, JAN, 3)
    avec, sans = S.projeter(hyp(), JAN, 12, raccordements=cal), S.projeter(hyp(), JAN, 12)
    assert avec[avec["Phase"] == "Phase 1"]["abonnes"].tolist()[:5] == [100, 110, 120, 130, 130]
    e = S.effet_raccordements(avec, sans, 2027).set_index("Phase")
    assert e.at["Phase 1", "Nouveaux raccordements"] == 30 and e.at["Phase 2", "Recettes ajoutées"] == 0
    assert e.at["Total", "Recettes ajoutées"] == pytest.approx((10 + 20 + 30 * 9) * 1000)


def test_programme_annuel():
    cal = S.calendrier_annuel(pd.DataFrame({"Phase": ["Phase 1"], "2027": [120.0], "2028": [None]}))
    p = S.projeter(hyp(), JAN, 24, raccordements=cal)
    q = p[p["Phase"] == "Phase 1"]["abonnes"].tolist()
    assert q[1] == 110 and q[12] == pytest.approx(220) and q[23] == pytest.approx(220)


def test_raccordements_au_dela_du_plafond_signales():
    p = S.projeter(hyp(**{"Plafond d'abonnés": [120.0, np.nan]}), JAN, 3, raccordements={("Phase 1", JAN): 50})
    q = p[p["Phase"] == "Phase 1"]
    assert q["abonnes"].tolist() == [100, 120, 120] and q["raccordes"].sum() == 20 and q["refuses"].sum() == 30


def test_raccordements_avant_mise_en_service():
    h = hyp(Abonnés=[100, 0], **{"Mise en service": [None, pd.Timestamp("2027-03-01")]})
    p = S.projeter(h, JAN, 4, raccordements={("Phase 2", JAN): 50})
    assert p[p["Phase"] == "Phase 2"]["recettes"].tolist() == [0, 0, 50_000, 50_000]


def test_objectif():
    a = S.pour_atteindre(S.projeter(hyp(), JAN, 12), 2027, 9_600_000)
    assert a["prix"] == pytest.approx(2000) and a["abonnes"] == pytest.approx(800)


def test_parc_par_phase_complet():
    p = S.parc_par_phase((RACINE / "data" / "tableau_de_bord_compteurs_AER.xlsx").read_bytes())
    assert p["Abonnés"].sum() == 36331 and p["Centrales"].sum() == 499
    assert p["Abonnés prévus"].sum() == 82086  # même total que la page « Tableau de bord des compteurs »


def test_mois_douteux_ecarte(fiables):
    f, e = fiables
    assert e["libelle"].tolist() == ["Nov-2026"] and len(f) == 70


def test_saisonnalite_neutre_sur_l_annee(fiables):
    c = S.saisonnalite(fiables[0])
    assert c.mean() == pytest.approx(1) and len(c) == 12


def test_prix_observe_redonne_les_recettes_reelles(fiables):
    f = fiables[0]
    prix = S.prix_moyen_par_abonne(f, 36331, 12)
    h = hyp(Phase=["Phase 1", "Phase 2"], Abonnés=[10000, 26331], **{"Prix moyen (F/mois)": [prix, prix]})
    assert S.projeter(h, JAN, 12, coef_mois=S.saisonnalite(f))["recettes"].sum() == pytest.approx(f["recettes"].tail(12).sum())


def test_prevision_encadree_et_atterrissage(fiables):
    f = fiables[0]
    comp = S.comparer_methodes(f)
    for m in S.METHODES:
        q = S.prevision_historique(f, pd.Period("2027-12", "M"), m, comp)
        assert len(q) == 14 and (q["bas"] <= q["prevision"]).all() and (q["prevision"] <= q["haut"]).all()
        a = S.atterrissage(f, q, 2026)
        assert a["mois_reels"] == 10 and a["mois_estimes"] == 2


def test_ventes_mesurees_par_phase():
    v = pd.DataFrame({"Date": ["2026-01-05", "2026-01-20", "2026-02-03", "2026-02-04"], "Compteur": ["25100000001", "25100000001", "24100000001", "54700000001"],
                      "Montant (FCFA)": [1000, 500, 2000, 500]})
    g = S.ventes_par_phase(v).set_index("Phase")
    assert g.at["Phase 1", "Recettes"] == 1500 and g.at["Phase 1", "Prix moyen par acheteur (F/mois)"] == 1500
    assert g["Part des recettes"].sum() == pytest.approx(1)


def test_page_suit_le_prix_saisi(monkeypatch):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    at = AppTest.from_file(PAGE, default_timeout=180).run()
    assert not at.exception
    at.number_input(key="sim_prix").set_value(2000.0).run()
    assert not at.exception
    tot = next(m.value for m in at.metric if m.label.startswith("Recettes") and "toutes phases" in m.label)
    assert tot == "871,9 M"  # 36 331 × 2 000 × 12
    at.selectbox(key="sim_ref").set_value(3).run()  # changer la période remet le prix observé
    at.selectbox(key="sim_ref").set_value(12).run()
    assert not at.exception and at.number_input(key="sim_prix").value == 1271


def test_page_raccordements_par_phase(monkeypatch):
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    at = AppTest.from_file(PAGE, default_timeout=180).run()
    at.number_input(key="sim_racc_tot_Phase 3").set_value(1200.0).run()
    assert not at.exception
    v = {m.label: m.value for m in at.metric}
    assert v["Nouveaux compteurs à fin 2031"] == "1 200" and float(v["Recettes ajoutées"].split()[0].replace(",", ".")) > 15
    for m in ("annee", "mois", "total"):  # chaque mode s'affiche ; les saisies d'un autre mode ne s'additionnent pas
        at.segmented_control(key="sim_racc_mode").set_value(m).run()
        assert not at.exception, m
        assert ("Recettes ajoutées" in {x.label for x in at.metric}) == (m == "total")
    at.button[[b.label for b in at.button].index("↺ Revenir aux données du parc")].click().run()
    assert not at.exception and at.number_input(key="sim_racc_tot_Phase 3").value == 0
