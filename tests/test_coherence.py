"""Tests de cohérence multi-utilisateurs / multi-onglets du stockage (utils/storage.py).

Deux sessions Streamlit (deux utilisateurs, ou deux onglets du navigateur) partagent la même base :
  - ce qu'une session enregistre est vu par l'autre dès sa visite de page suivante ;
  - une copie de travail reste stable pendant une même visite (pas de données qui changent sous les doigts) ;
  - une écriture faite à partir d'une version périmée n'écrase jamais celle de l'autre (verrou optimiste) :
    l'utilisateur choisit de recharger ou d'écraser sciemment.
"""
from pathlib import Path

import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

RACINE = Path(__file__).resolve().parent.parent
REG = "budget_register"


def _script():
    import sys

    import pandas as pd
    import streamlit as st

    sys.path.insert(0, ".")
    from utils.storage import mettre_a_jour, session_ou_stockage

    df = session_ou_stockage("budget_register", lambda: pd.DataFrame({"x": [0]}))
    st.markdown(f"valeur={int(df['x'].iloc[0])}")
    v = st.session_state.pop("_ecrire", None)
    if v is not None:
        mettre_a_jour("budget_register", pd.DataFrame({"x": [v]}), "test")


@pytest.fixture()
def base(monkeypatch, tmp_path):
    monkeypatch.chdir(RACINE)
    monkeypatch.setenv("AER_AUTH_DISABLED", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'coherence.sqlite'}")
    yield


def _session():
    return AppTest.from_function(_script, default_timeout=60)


def _valeur(at) -> int:
    return int(next(m.value for m in at.markdown if m.value.startswith("valeur=")).split("=")[1])


def _base() -> int:
    from sqlalchemy import create_engine, text
    import os
    eng = create_engine(os.environ["DATABASE_URL"])
    with eng.connect() as cx:
        row = cx.execute(text("SELECT contenu FROM aer_registres WHERE nom = :n"), {"n": REG}).fetchone()
    eng.dispose()
    return int(pd.read_json(__import__("io").StringIO(row[0]), orient="table")["x"].iloc[0])


def _ecrire(at, v: int):
    at.session_state["_ecrire"] = v
    return at.run()


def _nouvelle_visite(at):
    at.session_state["_visite"] = int(at.session_state["_visite"] if "_visite" in at.session_state else 0) + 1
    return at.run()


def test_propagation_entre_sessions(base):
    a, b = _session().run(), _session().run()
    _ecrire(a, 1)                           # A crée le registre
    b = _nouvelle_visite(b)
    assert _valeur(b) == 1                  # B voit la valeur de A à sa visite suivante
    _ecrire(b, 2)
    assert _base() == 2
    a.run()
    assert _valeur(a) == 1                  # pendant la même visite, A garde une copie stable…
    _nouvelle_visite(a)
    assert _valeur(a) == 2                  # …puis voit la valeur de B en changeant de page
    assert not a.exception and not b.exception


def test_pas_d_ecrasement_silencieux(base):
    a = _session().run()
    _ecrire(a, 1)
    b = _nouvelle_visite(_session().run())
    assert _valeur(b) == 1
    _ecrire(b, 2)                           # B enregistre en premier
    _ecrire(a, 3)                           # A enregistre à partir d'une version périmée
    assert _base() == 2, "la version de B a été écrasée sans avertissement"
    assert any("modifié par quelqu'un d'autre" in e.value for e in a.error)
    a.run()                                 # le bandeau de conflit propose les deux choix
    assert any("pendant que vous travailliez" in e.value for e in a.error)
    next(bt for bt in a.button if bt.label.startswith("⚠️ Enregistrer quand même")).click().run()
    assert _base() == 3                     # écrasement choisi explicitement
    assert not any("pendant que vous travailliez" in e.value for e in a.error)


def test_conflit_resolu_en_rechargeant(base):
    a = _session().run()
    _ecrire(a, 1)
    b = _nouvelle_visite(_session().run())
    _ecrire(b, 5)
    _ecrire(a, 9)
    a.run()
    next(bt for bt in a.button if bt.label.startswith("🔄 Charger la version")).click().run()
    assert _valeur(a) == 5 and _base() == 5
    _ecrire(a, 6)                           # après rechargement, A enregistre normalement
    assert _base() == 6 and not a.error


def test_modification_locale_non_ecrasee_par_revalidation(base, monkeypatch):
    """Une copie de session modifiée mais pas encore enregistrée (base indisponible) n'est jamais remplacée."""
    a = _session().run()
    _ecrire(a, 1)
    a.session_state["budget_register"] = pd.DataFrame({"x": [42]})   # modification locale non enregistrée
    b = _nouvelle_visite(_session().run())
    _ecrire(b, 7)
    _nouvelle_visite(a)
    assert _valeur(a) == 42


def test_changement_de_page_ouvre_une_nouvelle_visite(base):
    """Home.py incrémente la visite à chaque changement de page et sur « Actualiser les données »."""
    at = AppTest.from_file(str(RACINE / "Home.py"), default_timeout=180).run()
    v = at.session_state["_visite"]
    page = next(p for p in sorted((RACINE / "vues").glob("21_*.py")))
    at.switch_page(str(page.relative_to(RACINE))).run()
    assert at.session_state["_visite"] == v + 1 and not at.exception
    at.run()
    assert at.session_state["_visite"] == v + 1          # simple réexécution : même visite
    at.button(key="_actualiser_donnees").click().run()
    assert at.session_state["_visite"] == v + 2
