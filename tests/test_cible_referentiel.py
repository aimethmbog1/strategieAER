"""Étape 1 de la nouvelle base, sur PostgreSQL. Base JETABLE, vidée à chaque test :
    ESSAI_PG_URL=postgresql://postgres@localhost:5432/essai pytest -q tests/test_cible_referentiel.py"""
import os

import pandas as pd
import pytest
import streamlit as st
from sqlalchemy import text

from tests.test_organisation import ZONES, _ant, data, vierge  # noqa: F401
from tests.test_qualite_sauvegarde import _page
from cible import base as B, referentiel as RC
from utils import organisation as O, referentiel as R, sauvegarde as S, storage

URL = os.environ.get("ESSAI_PG_URL")
pg = pytest.mark.skipif(not URL, reason="ESSAI_PG_URL non défini")
AUJ = pd.Timestamp.now(tz="Africa/Douala").tz_localize(None).normalize()


@pytest.fixture
def neuve(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", URL)
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    st.session_state.clear()
    storage._engine.clear()
    with B.moteur().begin() as cx:
        for s in ("ref", "qualite", "securite", "public"):
            cx.execute(text(f"DROP SCHEMA IF EXISTS {s} CASCADE"))
        cx.execute(text("CREATE SCHEMA public"))
    storage._engine.clear()
    assert B.migrer() == [1] and B.migrer() == []
    yield
    st.session_state.clear()


@pytest.fixture
def publiee(vierge, data):
    x, _ = O.definir_repartition(vierge, {_ant(vierge, a): z for a, z in ZONES.items()}, True)
    x = O.placer_equipes(x, O.proposer_equipes(x, data.sites))
    return R.publier(x, R.COMPOSEE, AUJ, "Décision", "moi", data.sites)[0]


def _ok(data, e):
    c, d = RC.comparer(data.sites, e)
    assert c["Écarts"].sum() == 0 and d.empty, d.head()
    return c


@pg
def test_copie_identique_et_repetable(neuve, data, vierge):
    b = RC.synchroniser(data.sites, vierge, "moi")
    assert b["sites ajoutés"] == 499 and b["découpages ajoutés"] == 1
    assert len(_ok(data, vierge)) == 12
    assert not any(RC.synchroniser(data.sites, vierge, "moi").values()), "relancer sans changement n'écrit rien"
    l = RC.lire_sites()
    cols = [*RC.COLONNES, "Antenne proposée"]
    pd.testing.assert_frame_equal(l[cols], data.sites.sort_values(["Phase", "N°"], ignore_index=True)[cols], check_dtype=False)


@pg
def test_antennes_a_chaque_date(neuve, data, publiee):
    e = R.publier(publiee, R.CLASSEUR, AUJ + pd.Timedelta(days=30), "Retour", "moi", data.sites)[0]
    RC.synchroniser(data.sites, e, "moi")
    _ok(data, e)
    n = lambda j: RC.lire_sites(j)["Antenne proposée"].nunique()  # noqa: E731
    assert [n(AUJ - pd.Timedelta(days=1)), n(AUJ), n(AUJ + pd.Timedelta(days=29)), n(AUJ + pd.Timedelta(days=30))] == [9, 8, 8, 9]
    e2 = R.publier(e, R.COMPOSEE, AUJ + pd.Timedelta(days=30), "Autre avis le même jour", "moi", data.sites)[0]
    RC.synchroniser(data.sites, e2, "moi")
    _ok(data, e2)
    assert n(AUJ + pd.Timedelta(days=30)) == 8 and len(RC.lire_decoupages()) == 3


@pg
def test_changements_du_classeur(neuve, data, vierge):
    RC.synchroniser(data.sites, vierge, "moi")
    s = data.sites.copy()
    s.loc[0, "Puissance (kWc)"] += 10
    s = s.drop(index=5).reset_index(drop=True)
    c, d = RC.comparer(s, vierge)
    assert c["Écarts"].sum() > 0 and {"Présence", "Puissance (kWc)"} <= set(d["Champ"])
    b = RC.synchroniser(s, vierge, "moi")
    assert b["sites modifiés"] == 1 and b["sites retirés du classeur"] == 1
    assert RC.comparer(s, vierge)[0]["Écarts"].sum() == 0
    RC.synchroniser(data.sites, vierge, "moi")  # le site revient : même identifiant, rien de perdu
    _ok(data, vierge)
    with B.moteur().connect() as cx:
        assert cx.execute(text("SELECT count(*), max(id) FROM ref.site")).fetchone() == (499, 499)
        assert cx.execute(text("SELECT count(*) FROM securite.journal")).scalar() >= 4


@pg
def test_tout_ou_rien(neuve, data, vierge):
    s = data.sites.copy()
    s.loc[498, "Latitude (N)"] = 45.0
    with pytest.raises(Exception, match="latitude"):
        RC.synchroniser(s, vierge, "moi")
    assert RC.lire_sites().empty


@pg
def test_lieux_a_trancher(neuve, data, vierge):
    RC.synchroniser(data.sites, vierge, "moi")
    t = RC.a_trancher()
    assert len(t["noms"]) == 22 and len(t["paires"]) == 9 and len(t["doubles"]) == 4
    assert not any({O.k(x["nom"]), O.k(y["nom"])} == {"saa", "soa"} for x, y in t["paires"]), "Sa'a et Soa sont deux arrondissements"
    x, y = t["paires"][0]
    RC.meme_lieu(x["id"], y["id"], "moi")
    a, b = t["paires"][1]
    RC.lieux_differents(b["id"], a["id"], "moi")
    for z in t["noms"]:
        RC.retenir_nom(z["niveau"], z["id"], z["nom"], "moi")
    t2 = RC.a_trancher()
    assert len(t2["paires"]) == 7 and len(t2["noms"]) == 0
    _ok(data, vierge)  # les noms du classeur restent lisibles tels quels
    assert not any(RC.synchroniser(data.sites, vierge, "moi").values()), "une nouvelle copie ne défait pas les décisions"
    v = RC.lire_sites(orthographe_validee=True)
    assert y["nom"] not in set(v["Arrondissement"]) and len(v) == 499
    with pytest.raises(ValueError):
        g = t["doubles"][0]
        RC.meme_lieu(g[0]["id"], g[1]["id"], "moi")


@pg
def test_attente_avant_bascule(neuve, data, vierge):
    RC.synchroniser(data.sites, vierge, "moi")
    c = RC.comparer(data.sites, vierge)[0]
    RC.noter_comparaison(c, "moi"); RC.noter_comparaison(c, "moi")
    assert len(RC.historique()) == 1 and not RC.preparation()["pret"]
    with B.moteur().begin() as cx:
        for j in (8, 5, 3):
            cx.execute(text("INSERT INTO qualite.comparaison (domaine, le, par, conforme, ecarts, detail) VALUES ('referentiel', now() - make_interval(days => :j), 'x', true, 0, '[]')"), {"j": j})
    assert RC.preparation()["pret"]
    ko = c.copy(); ko.loc[0, "Écarts"] = 1
    RC.noter_comparaison(ko, "moi")
    assert RC.preparation() == {"jours": 0, "ecoules": 0, "pret": False}


@pg
def test_sauvegarde_comprend_la_nouvelle_base(neuve, data, publiee):
    RC.synchroniser(data.sites, publiee, "moi")
    x, y = RC.a_trancher()["paires"][0]
    RC.meme_lieu(x["id"], y["id"], "moi")
    avant, dec = RC.lire_sites(orthographe_validee=True), RC.lire_decoupages()
    z = S.creer()
    with B.moteur().begin() as cx:
        cx.execute(text("TRUNCATE ref.region CASCADE")); cx.execute(text("DELETE FROM ref.decoupage"))
    S.restaurer(z)
    pd.testing.assert_frame_equal(RC.lire_sites(orthographe_validee=True), avant)
    pd.testing.assert_frame_equal(RC.lire_decoupages(), dec)
    assert not any(RC.synchroniser(data.sites, publiee, "moi").values())
    s = data.sites.copy(); s.loc[0, "N°"] = 9999
    assert RC.synchroniser(s, publiee, "moi")["sites ajoutés"] == 1, "les compteurs d'identifiants ont repris au bon endroit"


@pg
def test_page(neuve, data, monkeypatch):
    with B.moteur().begin() as cx:
        for s in ("ref", "qualite", "securite"):
            cx.execute(text(f"DROP SCHEMA {s} CASCADE"))
        cx.execute(text("DROP TABLE public.cible_migration"))
    at = _page("54_")
    assert not at.exception
    next(b for b in at.button if "Créer et remplir" in b.label).click()
    at.run()
    assert not at.exception, [x.value for x in at.exception]
    assert any("499 sites ajoutés" in s.value for s in at.success)
    assert any(m.value == "12 / 12" for m in at.metric)
    next(b for b in at.button if b.label.startswith("Même lieu")).click()
    at.run()
    assert not at.exception and any("réunis" in s.value for s in at.success)
    assert next(m for m in at.metric if m.label == "Lieux à trancher").value == "34"


def test_sans_postgresql_rien_ne_change(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'x.sqlite'}")
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    st.session_state.clear()
    assert not B.disponible() and not B.creee()
    at = _page("54_")
    assert not at.exception and any("PostgreSQL" in i.value for i in at.info)


def test_migration_et_modele_cible_concordent():
    """Les colonnes essentielles du modèle validé sont dans la migration."""
    from pathlib import Path
    racine = Path(__file__).resolve().parent.parent
    m = (racine / "cible/migrations/001_referentiel.sql").read_text(encoding="utf-8")
    for t in ("ref.region", "ref.departement", "ref.arrondissement", "ref.site", "ref.antenne", "ref.decoupage", "ref.decoupage_site", "securite.journal"):
        assert f"CREATE TABLE {t} " in m
