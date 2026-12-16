"""Liste harmonisée (utils/tableau.py) : filtres, classement, export Excel — seule, puis sur toutes les pages qui l'utilisent."""
import io
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from utils.tableau import classeur, colonnes_de_tri, decrire, libelle
from utils.tri import cle_alpha

RACINE = Path(__file__).resolve().parent.parent
PAGES = sorted(p for p in (RACINE / "vues").glob("*.py") if "utils.tableau import" in p.read_text(encoding="utf-8"))


def _lire(contenu):
    wb = openpyxl.load_workbook(io.BytesIO(contenu))
    ws = wb.worksheets[0]
    h = next(r for r in range(1, 12) if ws.cell(r, 1).value == "Rang")
    return wb, ws, h


def test_outils():
    assert decrire({"Région": ["Est", "Sud"], "Nom": "", "Phase": []}) == ["Région = Est, Sud"]
    assert libelle("date_prevue") == "Date prévue" and libelle("Puissance (kWc)") == "Puissance (kWc)"
    assert libelle("x", {"x": st.column_config.TextColumn("Mon titre")}) == "Mon titre"
    d = pd.DataFrame({"a": ["x", "y"], "b": [1, 2], "c": ["z", "z"], "d": ["long " * 20, "texte " * 20]})
    assert colonnes_de_tri(d) == ["a"]


def test_classeur_types_total_et_texte_en_egal():
    d = pd.DataFrame({"Site": ["=1+1", "B"], "Montant": [10.5, 4.5], "Taux": [0.5, 1.0], "Le": [pd.Timestamp("2026-12-16 08:30", tz="UTC"), pd.NaT],
                      "Oui ?": [True, False], "Mélange": [["a"], None]})
    _, ws, h = _lire(classeur({"Liste": d}, "Titre", ["Filtres : aucun"], {"Taux": st.column_config.NumberColumn(format="percent")}, ["Montant"]))
    l1 = ws[h + 1]
    assert l1[1].value == "=1+1" and l1[1].data_type == "s"
    assert l1[3].number_format == "0.0%" and l1[4].value.hour == 8 and l1[5].value == "Oui"
    assert ws.cell(h + 3, 1).value == "Total" and ws.cell(h + 3, 3).value == 15 and ws.auto_filter.ref == f"A{h}:G{h + 2}"


def test_grand_volume_reste_lisible():
    d = pd.DataFrame({"n": [f"=c{i}" for i in range(4000)], "v": range(4000)})
    _, ws, h = _lire(classeur({"Liste": d}, "T"))
    assert ws.cell(h + 4000, 2).value == "=c3999" and ws.cell(h + 4000, 2).data_type == "s" and ws.cell(h + 4001, 1).value == "Total"


def _script():
    import pandas as pd
    from utils.tableau import tableau
    d = pd.DataFrame({"Nom": ["Zoa", "Éboko", "ebodje", "Mbang 10", "Mbang 2"], "Région": ["Sud", "Est", "Est", "Sud", "Est"], "kWc": [1, 2, 3, 4, 5]})
    tableau(d, "t", "Essai", "essai", filtres=["Région"], recherche=True, totaux=["kWc"])


def test_filtre_recherche_et_classement(monkeypatch):
    fichiers = {}
    monkeypatch.setattr("streamlit.delta_generator.DeltaGenerator.download_button",
                        lambda self, label, data, *a, **k: fichiers.__setitem__(k["key"], data))
    at = AppTest.from_function(_script).run()
    noms = lambda: at.dataframe[0].value["Nom"].tolist()  # noqa: E731
    assert noms() == ["Zoa", "Éboko", "ebodje", "Mbang 10", "Mbang 2"]
    at.selectbox(key="t_tri").set_value("Nom").run()
    assert noms() == ["ebodje", "Éboko", "Mbang 2", "Mbang 10", "Zoa"]
    at.segmented_control(key="t_sens").set_value("Z → A").run()
    assert noms()[0] == "Zoa"
    at.multiselect(key="t_f_Région").set_value(["Est"]).run()
    assert noms() == ["Mbang 2", "Éboko", "ebodje"]
    _, ws, h = _lire(fichiers["t_xlsx"]())
    assert [ws.cell(h + i, 2).value for i in (1, 2, 3)] == noms() and ws.cell(h + 4, 4).value == 10
    infos = " ".join(str(ws.cell(r, 1).value) for r in range(1, h))
    assert "Région = Est" in infos and "Nom, de Z à A" in infos and "3 ligne(s) sur 5" in infos
    at.text_input(key="t_q").set_value("EBOK").run()
    assert noms() == ["Éboko"] and not at.exception
    at.text_input(key="t_q").set_value("introuvable").run()
    assert noms() == [] and not at.exception


def _verifier(at, fichiers: dict, attendus: tuple = ()):
    """Classe chaque liste affichée, puis fabrique et relit tous les fichiers de la page."""
    assert not at.exception, [e.value for e in at.exception]
    tris = [s.key for s in at.selectbox if str(s.key).endswith("_tri") and s.options[0] == "Ordre par défaut" and len(s.options) > 1]
    for k in tris:
        at.selectbox(key=k).select_index(1)
    if tris:
        at.run()
        assert not at.exception, [e.value for e in at.exception]
    assert set(attendus) <= {k[:-5] for k in fichiers if k.endswith("_xlsx")}, sorted(fichiers)
    for cle, fabrique in fichiers.items():
        contenu = fabrique()
        assert contenu, cle
        if cle.endswith("_csv"):
            continue
        _, ws, h = _lire(contenu)
        assert str(ws["A2"].value).startswith("Édité le"), cle
        if cle.endswith("_xlsx") and f"{cle[:-5]}_tri" in tris and ws.max_row < 3000:
            choisi = at.selectbox(key=f"{cle[:-5]}_tri").value
            col = next((c for c in range(2, ws.max_column + 1) if ws.cell(h, c).value == libelle(choisi)), None)
            if col:
                v = [x for x in (cle_alpha(ws.cell(r, col).value) for r in range(h + 1, ws.max_row)) if x]
                assert v == sorted(v), cle


@pytest.fixture
def fichiers(monkeypatch):
    """Fichiers différés proposés par la page : clé du bouton → fonction qui fabrique le contenu."""
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.chdir(RACINE)
    recus, vrai = {}, st.delta_generator.DeltaGenerator.download_button

    def capter(self, label, data, *a, **k):
        if callable(data):
            recus[k.get("key")] = data
        return vrai(self, label, data, *a, **k)

    monkeypatch.setattr("streamlit.delta_generator.DeltaGenerator.download_button", capter)
    return recus


def _page(prefixe):
    return AppTest.from_file(str(next((RACINE / "vues").glob(f"{prefixe}_*.py"))), default_timeout=240)


@pytest.mark.parametrize("page", PAGES, ids=lambda p: p.stem)
def test_pages_classement_et_fichiers(page, fichiers):
    _verifier(AppTest.from_file(str(page), default_timeout=240).run(), fichiers)


@pytest.mark.parametrize("module", ["accueil", "equipements", "di", "bi", "planning", "stocks", "achats", "ressources", "budgets", "analyses"])
def test_modules_gmao(module, fichiers):
    at = _page("23")
    at.session_state["gm_mod"] = module
    t = pd.Timestamp("2026-06-01")
    at.session_state["gmao_di"] = pd.DataFrame([{"id": f"DI-2026-000{i}", "date": t, "site": x, "statut": "Nouvelle", "description": "Essai"}
                                                for i, x in enumerate(("Zoa", "Baiso"), 1)])
    at.session_state["gmao_bi"] = pd.DataFrame([{"id": f"BI-2026-000{i}", "site": x, "type": "Correctif", "priorite": "URGENT", "statut": "Planifié",
                                                 "systeme": "Batterie", "description": "Essai", "date_prevue": t, "equipe": "Équipe 1"}
                                                for i, x in enumerate(("Zoa", "Baiso"), 1)])
    _verifier(at.run(), fichiers, {"di": ("di_liste",), "bi": ("bi_liste",), "planning": ("bi_retard",), "ressources": ("eq_charge",), "stocks": ("stk_liste",),
                                   "analyses": ("gm_pc", "gm_rec", "gm_retard", "gm_pieces", "gm_tout")}.get(module, ()))


def test_registres_remplis(fichiers):
    """Pages vides au départ : chaque registre reçoit quelques lignes d'essai."""
    t = pd.Timestamp("2026-12-01")
    cas = {
        "17": ({"supervision_mesures": pd.DataFrame({"Centrale": ["B", "A"] * 3, "Date": [t + pd.Timedelta(days=i // 2) for i in range(6)],
                                                     "Production (kWh)": [10.0] * 6, "Consommation (kWh)": [8.0] * 6, "Alarmes": [0.0] * 6})}, ("sup_etat",)),
        "18": ({"ventes_register": pd.DataFrame({"Date": [t, t], "Compteur": ["1", "2"], "Montant (FCFA)": [500.0, 900.0], "Énergie (kWh)": [5.0, 9.0],
                                                 "Localité": ["Zoa", "Baiso"]})}, ("rec_loc",)),
        "9": ({"projets_register": pd.DataFrame({"N° projet": ["P1", "P2"], "Site": ["Zoa", "Baiso"], "Région": ["Nord-Ouest", "Est"],
                                                 "Antenne proposée": ["Antenne Bamenda", "Antenne Bertoua"], "Phase": ["Phase 1", "Phase 2"],
                                                 "Statut": ["Suspendu", "Planifié"], "Date de dernier mouvement": [t, t], "Motif de blocage": ["x", "y"],
                                                 "Responsable désigné": ["R", "S"], "Notes": ["", ""]})}, ("prj_relance", "prj_detail")),
        "7": ({"revolving_register": pd.DataFrame({"N° dossier": ["F1", "F2"], "Date d'enregistrement": [t, t], "Délégation régionale": ["Est", "Centre"],
                                                   "Délégation commerciale": ["E", "C"], "Agent en charge": ["Z", "A"], "Localité / site": ["Zoa", "Baiso"],
                                                   "Coût total du raccordement (FCFA)": [60000.0, 50000.0],
                                                   "Frais initial payé par le ménage (FCFA)": [2000.0, 2000.0], "Durée de remboursement (ans)": [6.0, 7.0],
                                                   "Montant remboursé à ce jour (FCFA)": [1000.0, 0.0], "Statut": ["En cours", "Litige"],
                                                   "Notes": ["", ""]})}, ("fr_dossiers",)),
        "25": ({"ci_operations": pd.DataFrame([{"id": f"OP-2026-000{i}", "date": t, "client": c, "type": "Recharge", "site": s, "quantite": 10, "prix_unitaire": 100,
                                                "montant_ht": 1000} for i, (c, s) in enumerate((("MTN", "Zoa"), ("IHS", "Baiso")), 1)]),
                "ci_factures": pd.DataFrame([{"id": "FA-2026-0001", "date": t, "client": "IHS", "objet": "Recharges", "montant_ht": 1000, "taux_tva": 19.25,
                                              "montant_tva": 192.5, "montant_ttc": 1192.5, "echeance": t, "annulee": False}]),
                "ci_paiements": pd.DataFrame([{"id": "PAY-2026-0001", "date": t, "facture_id": "FA-2026-0001", "client": "IHS", "montant": 500,
                                               "mode": "Virement"}])}, ("ci_ops", "ci_fact", "ci_pay")),
    }
    for prefixe, (registres, attendus) in cas.items():
        fichiers.clear()
        at = _page(prefixe)
        for nom, d in registres.items():
            at.session_state[nom] = d
        _verifier(at.run(), fichiers, attendus)


def test_data_center_rempli(moteur_dc, fichiers):
    from dc import depot, exploitation as ex
    depot.initialiser()
    eq = depot.equipements()
    for e in eq.head(2).itertuples():
        ctl = depot.controles_pour(eq.set_index("id", drop=False).loc[e.id])
        depot.enregistrer_inspection(int(e.id), "Essai", "Journalier", [{"controle_id": int(c), "statut": "KO"} for c in ctl["id"].head(3)])
    ex.signaler("Critique", "Essai", "Zoa", int(eq["id"].iloc[0]))
    ex.ajouter_evenement("Autre" if "Autre" in __import__("dc.modele", fromlist=["x"]).CATEGORIES_EVENEMENT
                         else __import__("dc.modele", fromlist=["x"]).CATEGORIES_EVENEMENT[0], "Essai de main courante")
    for prefixe, attendus in (("31", ("dca_manq",)), ("32", ("dch_liste",)), ("34", ("dcal_liste",)), ("35", ("dcmc_liste",)), ("38", ("dcp_audit",))):
        fichiers.clear()
        _verifier(_page(prefixe).run(), fichiers, attendus)


@pytest.mark.parametrize("rubrique, attendus", [
    ("Vue d'ensemble", ("cpt_tout",)), ("Par localité", ("cpt_loc",)), ("Par période", ("cpt_per",)), ("Localité × période", ("cpt_croise",)),
    ("Par phase", ("cpt_phase_per",)), ("Par région", ("cpt_reg",)), ("Saturation des sites", ("cpt_satur",)), ("Qualité des données", ("cpt_doubl",))])
def test_statistiques_des_compteurs(rubrique, attendus, fichiers):
    """Deux lots Holley d'essai, dont un numéro en double."""
    lots = {}
    for nom, sn in (("01-10-2024.xlsx", ["25100000001", "24100000002", "24100000003"]), ("01-11-2025.xlsx", ["25100000001", "50000000004", "50000000005"])):
        buf = io.BytesIO()
        pd.DataFrame({"Full Address": ["GOUNA", "ZOA", "BAISO"], "Template Code": ["Domestic|SOLAR"] * 3, "Holley System ID": ["31K433", "31K434", "31K433"],
                      "Old Consumer No.": ["1", "2", "3"], "SN": sn}).to_excel(buf, index=False)
        lots[nom] = buf.getvalue()
    at = _page("8")
    from utils.storage import version_base
    at.session_state["_cpt_lots"] = lots
    at.session_state["_cpt_lots_version"] = version_base("compteurs_lots")
    at.run()
    radio = at.sidebar.radio(key="cpt_nav_radio")
    radio.set_value(next(o for o in radio.options if o.endswith(rubrique)))
    fichiers.clear()
    _verifier(at.run(), fichiers, attendus)


def test_masse_salariale_avec_agents(fichiers):
    at = _page("13").run()
    reg = at.session_state["paie_registre"].copy()
    reg["Catégorie"], reg["Échelon"] = 7, "A"
    fichiers.clear()
    at = _page("13")
    at.session_state["paie_registre"] = reg
    _verifier(at.run(), fichiers, ("paie_liste", "paie_cnps"))
    wb, _, _ = _lire(fichiers["paie_liste_xlsx"]())
    assert wb.sheetnames[:3] == ["Liste", "Toutes les colonnes", "Par antenne"]
