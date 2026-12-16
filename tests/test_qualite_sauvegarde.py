"""Qualité des données, sauvegarde complète et fichiers nominatifs."""
import io
import json
import zipfile
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from sqlalchemy import insert, select, text
from streamlit.testing.v1 import AppTest

from tests.test_organisation import data, vierge  # noqa: F401
from utils import fichiers, qualite as Q, sauvegarde as S, storage

RACINE = Path(__file__).resolve().parent.parent


@pytest.fixture
def base(monkeypatch, tmp_path):
    monkeypatch.chdir(RACINE)
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'q.sqlite'}")
    st.session_state.clear()
    st.cache_data.clear()
    yield
    st.session_state.clear()


def _page(prefixe):
    return AppTest.from_file(str(next((RACINE / "vues").glob(f"{prefixe}*.py"))), default_timeout=240).run()


# ----------------------------------------------------------------------------- sauvegarde
def test_aller_retour_complet(base):
    from dc import depot, modele as m
    depot.initialiser() if hasattr(depot, "initialiser") else m.meta.create_all(storage._eng())
    d = pd.DataFrame({"mois": pd.to_datetime(["2026-01-01"]), "recettes": [12.5]})
    storage.enregistrer("recharges_datacenter", d)
    storage.enregistrer_fichiers("pv_perf_zip_essai_abc", [{"fichier": "a.zip", "contenu": bytes(range(256)) * 50}])
    storage.enregistrer("tableau_compteurs_plan", pd.DataFrame({"ID": ["PA-0001"], "Statut": ["Fait"]}))
    with storage._eng().begin() as cx:
        cx.execute(insert(m.evenement).values({c.name: v for c, v in ((c, {"horodatage": depot.maintenant()}.get(c.name, "x" if not c.nullable else None))
                                                                      for c in m.evenement.columns if c.name != "id") if v is not None}))
        avant = {t.name: [tuple(r) for r in cx.execute(select(t))] for t in m.meta.sorted_tables}
        reg = dict(tuple(r) for r in cx.execute(text("SELECT nom, contenu FROM aer_registres")))
    z = S.creer()
    man = S.examiner(z)
    assert {"recharges_datacenter", "pv_perf_zip_essai_abc", "tableau_compteurs_plan", "dc_evenement"} <= {x["nom"] for x in man["entrees"]}
    assert "b64" not in zipfile.ZipFile(io.BytesIO(z)).namelist() and pd.ExcelFile(io.BytesIO(zipfile.ZipFile(io.BytesIO(z)).read("lecture.xlsx"))).sheet_names[0] == "A lire"
    with storage._eng().begin() as cx:
        cx.execute(text("DELETE FROM aer_registres WHERE nom LIKE 'pv_%'"))
        cx.execute(text("UPDATE aer_registres SET contenu = 'abîmé'"))
        for t in reversed(m.meta.sorted_tables):
            cx.execute(t.delete())
    storage.enregistrer("projets_register", pd.DataFrame({"a": [1]}))
    faits = S.restaurer(z)
    assert faits["registres"] == len(reg) and faits["tables"] == len(avant)
    with storage._eng().connect() as cx:
        assert {t.name: [tuple(r) for r in cx.execute(select(t))] for t in m.meta.sorted_tables} == avant
        apres = dict(tuple(r) for r in cx.execute(text("SELECT nom, contenu FROM aer_registres")))
    assert {k: apres[k] for k in reg} == reg and "projets_register" in apres, "ce qui est né après la sauvegarde est conservé"
    assert storage.charger_fichiers("pv_perf_zip_essai_abc")[0]["contenu"] == bytes(range(256)) * 50


def test_archive_abimee_refusee_et_base_intacte(base):
    storage.enregistrer("projets_register", pd.DataFrame({"a": [1]}))
    z = zipfile.ZipFile(io.BytesIO(S.creer()))
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as n:
        for nom in z.namelist():
            n.writestr(nom, z.read(nom).replace(b'"a":1', b'"a":9') if nom.startswith("registres/") else z.read(nom))
    with pytest.raises(ValueError, match="modifié ou abîmé"):
        S.restaurer(buf.getvalue())
    with pytest.raises(ValueError, match="pas une sauvegarde"):
        S.examiner(b"rien")
    assert storage.charger("projets_register")["a"].tolist() == [1]


def test_erreur_pendant_la_restauration_ne_change_rien(base, monkeypatch):
    storage.enregistrer("projets_register", pd.DataFrame({"a": [1]}))
    z = S.creer()
    storage.enregistrer("projets_register", pd.DataFrame({"a": [2]}))
    monkeypatch.setattr(S, "_tables_dc", lambda cx: (_ for _ in ()).throw(RuntimeError("panne")))
    with pytest.raises(RuntimeError):
        S.restaurer(z)
    assert storage.charger("projets_register")["a"].tolist() == [2]


def test_administration_prepare_la_sauvegarde(base):
    at = _page("14_")
    next(b for b in at.button if "Préparer" in b.label).click()
    at.run()
    assert not at.exception and S.examiner(at.session_state["admin_sauvegarde"][0])


# ----------------------------------------------------------------------------- fichiers nominatifs
@pytest.mark.parametrize("nom", list(fichiers.NOMINATIFS))
def test_copie_dans_la_base(base, nom):
    assert fichiers.emplacement(nom) == {"base": False, "code": True}
    assert fichiers.copier_dans_la_base(nom) == ""
    storage.nouvelle_visite()
    assert fichiers.emplacement(nom)["base"] and "déjà" in fichiers.copier_dans_la_base(nom)


def test_pages_sans_les_fichiers_du_code(base, monkeypatch):
    """Une fois les fichiers retirés du code : les pages marchent avec la base, et s'expliquent sans elle."""
    brut = {n: (RACINE / c[0]).read_bytes() for n, c in fichiers.NOMINATIFS.items()}
    absents = {n: (f"absent/{n}.xlsx", *c[1:]) for n, c in fichiers.NOMINATIFS.items()}
    monkeypatch.setattr(fichiers, "NOMINATIFS", absents)
    monkeypatch.setattr("utils.loader.DEFAULT_PATH", RACINE / "absent.xlsx")
    for p in ("27_", "28_", "53_", "2_", "1_"):
        at = _page(p)
        assert not at.exception, (p, [x.value for x in at.exception])
    storage.enregistrer_fichiers("classeur_principal", [{"fichier": "data.xlsx", "contenu": brut["classeur_principal"]}])
    storage.enregistrer_fichiers(fichiers.COMPTEURS, [{"fichier": "c.xlsx", "contenu": brut[fichiers.COMPTEURS]}])
    for p in ("27_", "28_", "53_", "2_"):
        at = _page(p)
        assert not at.exception and (len(at.metric) or len(at.dataframe) or len(at.markdown) > 5), p


# ----------------------------------------------------------------------------- qualité
def test_controles_sur_les_donnees_reelles(data, vierge):
    c, d = Q.controler(data, None, None, None, vierge)
    r = c.set_index("Contrôle")["Résultat"]
    assert r["Même nombre de sites partout"] == Q.OK == r["La puissance totale est la somme des sites"] == r["Aucun site en double"]
    assert r["Une seule orthographe par département et arrondissement"] == Q.ALERTE
    v = d["Une seule orthographe par département et arrondissement"]
    assert not v["Orthographes trouvées"].str.contains("Soa").any() or not v["Orthographes trouvées"].str.contains(r"Sa'a.*Soa|Soa.*Sa'a").any()


def test_controles_detectent_les_erreurs(data):
    import dataclasses
    s = data.sites.copy()
    s.loc[0, "Latitude (N)"], s.loc[1, "N°"], s.loc[1, "Phase"] = 45.0, s.loc[2, "N°"], s.loc[2, "Phase"]
    s = s.iloc[:-1]
    r = Q.controler(dataclasses.replace(data, sites=s))[0].set_index("Contrôle")["Résultat"]
    for k in ("Même nombre de sites partout", "La puissance totale est la somme des sites", "Aucun site en double", "Coordonnées et puissance plausibles"):
        assert r[k] == Q.ALERTE, k


def test_audit_devient_perime(base):
    storage.enregistrer("budget_register", pd.DataFrame({"a": [1]}))
    assert "référence" in Q.signer("budget", "M. X", "") and "nom" in Q.signer("budget", "", "PV 1")
    assert Q.signer("budget", "M. X", "PV 1") == "" and Q.audit("budget")["a_jour"]
    storage.enregistrer("budget_register", pd.DataFrame({"a": [2]}))
    storage.nouvelle_visite()
    assert not Q.audit("budget")["a_jour"]
    t = Q.tableau_indicateurs().set_index("Indicateur")
    assert t.at["Budget et exécution", "Audit"] == "À refaire" and (t["Audit"] == "Non audité").sum() == len(t) - 1


def test_catalogue_complet():
    for cle, (_l, statut, page, src, methode, limites) in Q.CATALOGUE.items():
        assert statut in Q.COULEURS and methode and limites
        p = next((RACINE / "vues").glob(f"{page}*.py")).read_text(encoding="utf-8")
        assert "bandeau(" in p and f'"{cle}"' in p, f"{cle} n'est pas affiché sur sa page"
        for nom, fichier in src:
            assert nom in storage.REGISTRES and (not fichier or (RACINE / fichier).exists())


def test_page_qualite(base):
    at = _page("53_")
    assert not at.exception, at.exception
    assert len(at.dataframe[0].value) >= 14
    for t in at.text_input:
        if "Vérifié" in t.label:
            t.input("M. X")
        if "Référence" in t.label:
            t.input("PV 12")
    next(b for b in at.button if "Enregistrer l'audit" in b.label).click()
    at.run()
    assert not at.exception and len(storage.charger("qualite_audits")) == 1
