"""Organisation publiée (utils/referentiel.py) : versions datées, équivalence des totaux, application à toutes les pages."""
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from tests.test_organisation import data, e, page, vierge, _ant, _clic  # noqa: F401
from utils import organisation as O
from utils import referentiel as R

RACINE = Path(__file__).resolve().parent.parent
PAGES = ["Home.py"] + sorted(str(p.relative_to(RACINE)) for p in (RACINE / "vues").glob("*.py"))
AUJ = pd.Timestamp.now(tz="Africa/Douala").tz_localize(None).normalize()


def test_rien_ne_change_sans_publication(e, data):
    assert R.version_a(e) is None and R.appliquer(data, e, None) is data
    assert R.antennes_des_sites(data.sites, None).equals(data.sites["Antenne proposée"])


def test_publier_exige_zones_equipes_et_motif(vierge, e, data):
    _, _, err = R.publier(vierge, R.COMPOSEE, None, "Décision 1", "moi", data.sites)
    assert len(err) == 2
    assert "motif" in R.publier(e, R.COMPOSEE, None, " ", "moi", data.sites)[2][0]


def test_versions_datees_et_retour(e, data):
    n, v1, err = R.publier(e, R.COMPOSEE, AUJ - pd.Timedelta(days=10), "Décision 1", "moi", data.sites)
    assert not err and v1 == "V-01" and not e["versions"]
    assert R.version_a(n, AUJ - pd.Timedelta(days=11)) is None and R.version_a(n)["id"] == "V-01"
    assert R.publier(n, R.CLASSEUR, AUJ - pd.Timedelta(days=11), "x", "moi", data.sites)[2], "l'historique ne se réécrit pas"
    n, v2, _ = R.publier(n, R.CLASSEUR, AUJ + pd.Timedelta(days=5), "Retour", "moi", data.sites)
    assert R.version_a(n)["id"] == v1 and R.version_a(n, AUJ + pd.Timedelta(days=5))["id"] == v2
    assert R.appliquer(data, n, R.version_a(n, AUJ + pd.Timedelta(days=5))) is data
    t = R.table_versions(n, data.sites).set_index("Version")
    assert t["État"].to_dict() == {"V-01": "En vigueur", "V-02": "À venir"} and t.at["V-01", "Au"] == AUJ + pd.Timedelta(days=4)
    relu = O.depuis_table(O.vers_table(n))
    assert relu["versions"] == n["versions"]
    # une version garde son découpage même si l'organisation est modifiée ensuite
    m = O.supprimer_antenne(n, _ant(n, "SUD"))
    assert (R.antennes_des_sites(data.sites, R.version_a(m)) == "SUD").sum() == 61


def test_totaux_conserves(e, data):
    e, _ = O.proposer_affectations(e)
    n, _, _ = R.publier(e, R.COMPOSEE, None, "Décision", "moi", data.sites)
    avant = data.sites.copy()
    x = R.appliquer(data, n, R.version_a(n))
    assert data.sites.equals(avant), "le classeur n'est pas modifié"
    assert len(x.sites) == 499 and x.sites["Puissance (kWc)"].sum() == pytest.approx(data.sites["Puissance (kWc)"].sum())
    assert x.antennes_detail["Nb sites"].sum() == 499 == len(x.repartition) and len(x.antennes_detail) == 8 and len(x.grid) == 14
    assert list(x.sites.columns) == list(data.sites.columns) and x.sites["Distance au centre antenne (km)"].notna().all()
    postes = O.table_postes(n)
    vacants = int(((postes["Poste"] != O.CHEF) & (postes["État"] != "Pourvu")).sum())
    assert x.kpis_rh["TOTAL MANQUES"] == vacants == x.action_plan["Postes manquants"].sum() == x.rh_table.iloc[-1]["Total manques"]
    noms = x.equipes_rows.loc[x.equipes_rows["Statut"] == "OK", "Nom"].tolist() + x.unassigned["Nom"].tolist()
    chefs = sum(1 for a in n["affectations"].values() if a["poste"] == O.CHEF)
    assert len(noms) == len(set(noms)) == sum(p["statut"] == "Actif" for p in n["personnel"].values()) - chefs
    c = R.comparer(data.sites, None, R.version_a(n))
    assert c["Sites"].sum() == 499


@pytest.fixture(scope="module")
def base_publiee(tmp_path_factory, data):
    import sqlite3  # noqa: F401
    url = f"sqlite:///{tmp_path_factory.mktemp('ref') / 'ref.sqlite'}"
    with pytest.MonkeyPatch.context() as m:
        m.setenv("DATABASE_URL", url)
        m.setenv("AER_AUTH_DISABLED", "1")
        from tests.test_organisation import ZONES
        from utils import storage
        x = O.etat_depart(data.equipes_rows, data.unassigned)
        x, _ = O.definir_repartition(x, {_ant(x, a): z for a, z in ZONES.items()}, True)
        x, _ = O.proposer_affectations(O.placer_equipes(x, O.proposer_equipes(x, data.sites)))
        x, _, err = R.publier(x, R.COMPOSEE, None, "Décision", "moi", data.sites)
        assert not err
        storage.enregistrer("rh_organisation", O.vers_table(x), "essai")
    return url


@pytest.mark.parametrize("p", PAGES)
def test_toutes_les_pages_avec_l_organisation_publiee(p, base_publiee, monkeypatch):
    monkeypatch.chdir(RACINE)
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.setenv("DATABASE_URL", base_publiee)
    at = AppTest.from_file(str(RACINE / p), default_timeout=240).run()
    assert not at.exception, [x.value for x in at.exception]
    assert not [w.value for w in at.warning if "n'a pas pu être appliquée" in w.value]
    nom = Path(p).name
    if nom.startswith("2_"):
        assert any("DIRECTION GÉNÉRALE" in d.value.astype(str).to_string() for d in at.dataframe)
    if nom.startswith(("01_", "2_", "4_", "27_", "8_", "5_", "9_", "29_")):
        tout = "".join(d.value.astype(str).to_string() for d in at.dataframe)
        assert "Antenne Bamenda" not in tout and "Antenne Ebolowa" not in tout, f"{nom} montre encore l'ancien découpage"


def test_publication_depuis_la_page(page, monkeypatch):
    from tests.test_organisation import ZONES
    from utils import storage
    at = page()
    x = O.depuis_table(storage.charger("rh_organisation")) if storage.charger("rh_organisation") is not None else None
    assert any("organisation du classeur" in i.value for i in at.info)
    assert not [b for b in at.button if "Appliquer à toute la plateforme" in b.label], "bouton absent tant que rien n'est confirmé"
    d = __import__("utils.data", fromlist=["x"]).load_workbook_data((RACINE / "data.xlsx").read_bytes())
    x = O.etat_depart(d.equipes_rows, d.unassigned)
    x, _ = O.definir_repartition(x, {_ant(x, a): z for a, z in ZONES.items()}, True)
    storage.enregistrer("rh_organisation", O.vers_table(O.placer_equipes(x, O.proposer_equipes(x, d.sites))), "essai")
    at = page()
    _clic(at, "Appliquer à toute la plateforme")
    assert any("motif" in i.value for i in at.error)
    next(t for t in at.text_input if "Motif" in t.label).input("Décision du 16/12")
    _clic(at, "Appliquer à toute la plateforme")
    assert any("Version V-01 publiée" in s.value for s in at.success)
    assert O.depuis_table(storage.charger("rh_organisation"))["versions"]["V-01"]["note"] == "Décision du 16/12"
