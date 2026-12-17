"""Charges d'exploitation : calculs, reprise des données existantes, classeur, et parcours de la page."""
import io
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from utils import charges as C
from utils import storage
from utils.data import load_workbook_data
from utils.organisation import etat_depart
from utils.paie_moteur import Agent, calculer_paie, charger_parametres

RACINE = Path(__file__).resolve().parent.parent
PAGE = str(next((RACINE / "vues").glob("55_*.py")))
P = charger_parametres(str(RACINE / "data" / "parametres_paie_aer.json"))


def _d(nat, *lignes):
    return C.normaliser(nat, pd.DataFrame(list(lignes)))


def _pers(*lignes, paie=None, hyp=True, annees=range(2020, 2030), **kw):
    return C.lignes_personnel(C.chiffrer_personnel(_d(C.PERSONNEL, *lignes), P, paie, hyp), list(annees), P, **kw)


def test_agent_compte_depuis_son_annee_d_acces():
    p = _pers({"Nom": "A", "Année d'accès": 2022, "Mois d'accès": 7, "Année de sortie": 2024, "Temps consacré (%)": 50, "Coût mensuel saisi (FCFA)": 100_000},
              {"Nom": "Sans année", "Coût mensuel saisi (FCFA)": 1})
    assert p.set_index("Année")["Montant"].to_dict() == {2022: 300_000, 2023: 600_000, 2024: 600_000}
    assert p["Équivalent temps plein"].tolist() == [0.25, 0.5, 0.5]


def test_cout_du_moteur_de_paie_avec_13e_mois():
    """Le coût annuel redonne onze mois ordinaires et un mois de décembre avec 13e mois."""
    a = dict(categorie=7, echelon="A", poste="Aucun")
    u, d = calculer_paie(Agent(**a), P)["cout_employeur"], calculer_paie(Agent(**a, treizieme_ce_mois="Oui", mois_presence=12), P)["cout_employeur"]
    p = _pers({"Nom": "T", "Catégorie": 7, "Nombre": 2, "Année d'accès": 2024}, annees=[2024])
    assert p["Montant"].iloc[0] == pytest.approx(2 * (11 * u + d)) and d > u


def test_ordre_des_bases_de_cout():
    paie = pd.DataFrame([{"Nom": "DUPONT Jean", "Catégorie": 9, "Échelon": "B", "Palier": "Aucun"}])
    d = _d(C.PERSONNEL, {"Nom": "Dupont  Jéan", "Fonction": "Ingénieur"}, {"Nom": "X", "Fonction": "Ingénieur"}, {"Nom": "Y", "Fonction": "Directeur"},
           {"Nom": "Z", "Catégorie": 5, "Coût mensuel saisi (FCFA)": 9}, {"Nom": "W", "Catégorie": 5})
    assert C.chiffrer_personnel(d, P, paie)["Base du coût"].tolist() == ["Registre de paie", "Hypothèse par fonction", "Non chiffré", "Coût saisi", "Catégorie saisie"]
    assert C.chiffrer_personnel(d, P, paie, False)["Base du coût"].tolist()[1] == "Non chiffré"


def test_hausse_seulement_apres_la_derniere_annee():
    p = _pers({"Nom": "A", "Année d'accès": 2024, "Coût mensuel saisi (FCFA)": 100}, annees=[2024, 2025, 2026, 2027], derniere=2025, hausse=0.1)
    assert p["Montant"].round(6).tolist() == [1200, 1200, 1320, 1452]


def test_montants_des_missions_et_du_carburant():
    t, f, s = "Taux par agent et par jour (FCFA)", "Transport et autres frais (FCFA)", "Montant total saisi (FCFA)"
    m = C.montant(C.MISSIONS, _d(C.MISSIONS, {"Agents": 3, "Jours": 5, t: 10_000, f: 20_000}, {"Agents": 3, "Jours": 5, t: 10_000, s: 99}, {f: 7}, {"Agents": 3, "Jours": 5, f: 7}))
    assert m[:3].tolist() == [170_000, 99, 7] and pd.isna(m[3]), "séjour sans taux : incomplet, pas 7 F"
    assert C.montant(C.CARBURANT, _d(C.CARBURANT, {"Litres": 10, "Prix du litre (FCFA)": 800})).tolist() == [8000]


def test_marche_etale_partiel_et_annule():
    d = _d(C.MARCHES, {"Année": 2024, "Référence": "M1", "Montant TTC (FCFA)": 900, "Part exploitation (%)": 50, "Durée (années)": 3, "Statut": C.ENGAGE},
           {"Année": 2024, "Référence": "M2", "Montant TTC (FCFA)": 1000, "Statut": C.ANNULE})
    L = C.lignes_depenses(C.MARCHES, d)
    assert L.set_index("Année")["Montant"].to_dict() == {2024: 150, 2025: 150, 2026: 150}


def test_simulation_reel_puis_prevision():
    L = pd.concat([C.lignes_depenses(C.CARBURANT, _d(C.CARBURANT, *[{"Année": a, "Objet": "x", "Montant total saisi (FCFA)": m, "Statut": s} for a, m, s in
                   [(2024, 100, C.PAYE), (2025, 300, C.ENGAGE), (2025, 5000, C.PREVU), (2027, 1000, C.PREVU)]]))])
    assert C.reference(L, C.CARBURANT, 2025, 1) == 300 and C.reference(L, C.CARBURANT, 2025, 5) == 200
    r = {C.CARBURANT: {"base": 300, "hausse": 0.1, "moteur": "Nombre de sites", "methode": C.METHODES[0]}}
    f = lambda: C.simuler(_pers(), L, [2024, 2025, 2026, 2027], 2025, r, {2024: 10, 2025: 10, 2026: 20, 2027: 20}).query("Nature == @C.CARBURANT")["Montant"].round(6).tolist()  # noqa: E731
    assert f() == [100, 300, 660, 1000], "le prévu ne compte pas dans le réel ; ensuite le plus élevé des deux"
    r[C.CARBURANT]["methode"] = "Tendance"; assert f()[-1] == 726
    r[C.CARBURANT]["methode"] = "Lignes saisies"; assert f()[2:] == [0, 1000]


def test_volume_lie_a_l_effectif():
    pers = _pers({"Nom": "A", "Année d'accès": 2024}, {"Nom": "B", "Nombre": 2, "Année d'accès": 2026}, annees=[2025, 2026], derniere=2025)
    r = {C.MISSIONS: {"base": 100, "hausse": 0, "moteur": "Effectif", "methode": "Tendance"}}
    s = C.simuler(pers, C.lignes_depenses(C.MISSIONS, _d(C.MISSIONS)), [2025, 2026], 2025, r, {2025: 1, 2026: 1})
    assert s.query("Nature == @C.MISSIONS and Année == 2026")["Montant"].iloc[0] == 300


def test_anomalies_signalees():
    d = {C.PERSONNEL: _d(C.PERSONNEL, {"Nom": "A"}, {"Nom": "a", "Année d'accès": 2025, "Année de sortie": 2020}),
         C.MARCHES: _d(C.MARCHES, {"Référence": "BC 1", "Année": 2024}, {"Référence": "BC1", "Montant TTC (FCFA)": 1})}
    t = " | ".join(C.anomalies(d, C.chiffrer_personnel(d[C.PERSONNEL], P))["À corriger"])
    for x in ("année d'accès manquante", "sortie avant", "plusieurs fois : à vérifier", "montant manquant", "année manquante", "double compte"):
        assert x in t


def test_reprises_sans_double():
    j = pd.DataFrame({"ID véhicule": ["VH-001"] * 3, "Date": pd.to_datetime(["2025-01-02", "2025-06-02", "2025-07-01"]),
                      "Type d'événement": ["Plein de carburant", "Plein de carburant", "Vidange"], "Quantité carburant (L)": [10, 20, None], "Coût (FCFA)": [8000, 16000, 5000]})
    v = C.depuis_vehicules(j)
    assert C.montant(C.CARBURANT, v[C.CARBURANT]).tolist() == [24000] and C.montant(C.AUTRES, v[C.AUTRES]).tolist() == [5000]
    main = _d(C.CARBURANT, {"Année": 2025, "Objet": "saisi à la main", "Montant total saisi (FCFA)": 1})
    une = C.reprendre(main, C.CARBURANT, v[C.CARBURANT])
    assert len(une) == 2 and C.reprendre(une, C.CARBURANT, v[C.CARBURANT]).equals(une)
    b = C.depuis_budget(pd.read_csv(RACINE / "data" / "budget_sdmse_2027.csv", dtype=str).assign(Exercice="2027"))
    s = {n: C.montant(n, d).sum() for n, d in b.items()}
    assert s[C.MISSIONS] == 17_900_000 and s[C.CARBURANT] == 13_468_000 and sum(s.values()) == 120_108_000  # 264 108 000 moins l'investissement
    assert all((d["Statut"] == C.PREVU).all() for d in b.values())


def test_classeur_aller_retour_et_fichier_etranger():
    d = {n: _d(n) for n in C.NATURES}
    d[C.MARCHES] = _d(C.MARCHES, {"Année": 2024, "Référence": "007", "Objet": "Pièces", "Montant TTC (FCFA)": 5.0})
    lus, notes = C.importer(C.classeur(d))
    assert not notes and all(lus[n].equals(d[n]) or (lus[n].empty and d[n].empty) for n in C.NATURES)
    b = io.BytesIO(); pd.DataFrame({"x": [1]}).to_excel(b, index=False, sheet_name=C.MISSIONS)
    lus, notes = C.importer(b.getvalue())
    assert not lus and len(notes) == 5


# ----------------------------------------------------------------------------- page
@pytest.fixture()
def base(monkeypatch, tmp_path):
    monkeypatch.chdir(RACINE)
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'c.sqlite'}")
    st.session_state.clear(); st.cache_data.clear()
    yield
    st.session_state.clear()


def _clic(at, mot):
    next(b for b in at.button if mot in b.label).click().run()
    assert not at.exception, [e.value for e in at.exception]


def test_parcours_de_la_page(base):
    at = AppTest.from_file(PAGE, default_timeout=240).run()
    assert not at.exception and any("Rien n'est encore saisi" in i.value for i in at.info)
    _clic(at, "agents enregistrés")
    d = load_workbook_data((RACINE / "data.xlsx").read_bytes())
    actifs = [p for p in etat_depart(d.equipes_rows, d.unassigned)["personnel"].values() if p["statut"] == "Actif"]
    pers = storage.charger("charges_personnel")
    assert len(pers) == len(actifs) and pers["Année d'accès"].isna().all(), "l'année d'accès n'est jamais devinée"
    # l'utilisateur renseigne une année, puis une dépense
    at.number_input(key="ch_derniere").set_value(2025).run()
    i = int(pers.index[pers["Fonction"] == "Technicien"][0])
    v = at.session_state["_ch_v"]
    at.session_state[f"ch_ed_charges_personnel_{v}"] = {"edited_rows": {i: {"Année d'accès": 2023}}, "added_rows": [], "deleted_rows": []}
    next(b for b in at.button if b.label == "💾 Enregistrer" and "charges_personnel" in (b.form_id or "")).click().run()
    assert not at.exception and storage.charger("charges_personnel")["Année d'accès"].notna().sum() == 1
    v = at.session_state["_ch_v"]
    at.session_state[f"ch_ed_charges_carburant_{v}"] = {"edited_rows": {}, "deleted_rows": [], "added_rows": [{"Année": 2025, "Objet": "Gouna", "Montant total saisi (FCFA)": 2_000_000}]}
    next(b for b in at.button if b.label == "💾 Enregistrer" and "charges_carburant" in (b.form_id or "")).click().run()
    c = storage.charger("charges_carburant")
    assert not at.exception and len(c) == 1 and c["Statut"].iloc[0] == C.PAYE
    attendu = C.cout_annuel(7, "A", "Aucun", P) + 2_000_000
    affiche = {m.label: m.value for m in at.metric}
    assert affiche["Charges 2025"] == f"{attendu / 1e6:.1f}".replace(".", ",") + " M"
    _clic(at, "Suivi budgétaire")
    assert len(storage.charger("charges_missions")) == 6 and {m.label: m.value for m in at.metric}["Charges 2025"] == affiche["Charges 2025"]


def test_page_refusee_au_lecteur(monkeypatch):
    monkeypatch.delenv("AER_AUTH_DISABLED", raising=False)
    at = AppTest.from_file(PAGE, default_timeout=120)
    at.session_state["auth_user"] = {"login": "l", "nom": "L", "role": "lecteur"}
    at.secrets["auth"] = {"users": {"l": {"role": "lecteur", "password_hash": "x"}}}
    at.run()
    assert any("ne donne pas accès" in w.value for w in at.warning)


def test_saisie_gardee_en_revenant_sur_la_page(base):
    """Une saisie du suivi budgétaire était effacée au retour sur la page."""
    at = AppTest.from_file(str(next((RACINE / "vues").glob("16_*.py"))), default_timeout=240).run()
    at.session_state["budget_editor_0"] = {"edited_rows": {0: {"Payé (FCFA)": 777}}, "added_rows": [], "deleted_rows": []}
    at.run()
    del at.session_state["budget_editor_0"]
    at.session_state["_visite"], at.session_state["_page_ouverte"] = 5, 1  # ce que fait Home.py au changement de page
    at.run()
    assert not at.exception and storage.charger("budget_register")["Payé (FCFA)"].iloc[0] == 777
