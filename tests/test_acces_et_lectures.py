"""Zone protégée sans connexion, réglages partagés entre sessions, lectures répétées de la base."""
from pathlib import Path

import pandas as pd
import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from tests.test_qualite_sauvegarde import base, _page  # noqa: F401
from utils import fichiers, parametres, storage

RACINE = Path(__file__).resolve().parent.parent


def _boutons(at):
    return [b.label for b in at.button]


def test_sauvegarde_fermee_en_ligne_sans_connexion(base, monkeypatch):
    monkeypatch.setattr(storage, "en_ligne", lambda: True)
    monkeypatch.delenv("ADMIN_CODE", raising=False)
    at = _page("14_")
    assert not at.exception and "Préparer la sauvegarde" not in _boutons(at) and any("fermé" in e.value for e in at.error)
    monkeypatch.setenv("ADMIN_CODE", "court")
    assert "Préparer la sauvegarde" not in _boutons(_page("14_"))
    monkeypatch.setenv("ADMIN_CODE", "un-code-assez-long")
    at = _page("14_")
    assert "Préparer la sauvegarde" not in _boutons(at)
    champ = next(t for t in at.text_input if "code d'administration" in t.label)
    champ.input("mauvais")
    next(b for b in at.button if b.label == "Ouvrir").click()
    at.run()
    assert any("incorrect" in e.value for e in at.error) and "Préparer la sauvegarde" not in _boutons(at)
    next(t for t in at.text_input if "code d'administration" in t.label).input("un-code-assez-long")
    next(b for b in at.button if b.label == "Ouvrir").click()
    at.run()
    assert not at.exception and "Préparer la sauvegarde" in _boutons(at)


def test_en_local_rien_n_est_demande(base):
    assert "Préparer la sauvegarde" in _boutons(_page("14_"))


def test_deux_sessions_ne_s_effacent_pas_leurs_reglages(base):
    parametres.memoriser("p", "a", 1)
    session_1 = dict(st.session_state)          # session restée ouverte avec sa copie des réglages
    st.session_state.clear()
    parametres.memoriser("p", "b", 2)           # une autre personne enregistre un réglage
    st.session_state.clear()
    for k, v in session_1.items():
        st.session_state[k] = v
    parametres.memoriser("p", "a", 10)
    st.session_state.clear()
    assert parametres.valeur("p", "a") == 10 and parametres.valeur("p", "b") == 2


def test_consulter_ne_relit_que_si_la_version_change(base, monkeypatch):
    storage.enregistrer("projets_register", pd.DataFrame({"a": [1]}))
    lus = []
    vrai = storage._charger_versionne
    monkeypatch.setattr(storage, "_charger_versionne", lambda n: lus.append(n) or vrai(n))
    d = storage.consulter("projets_register")
    d.loc[0, "a"] = 99  # la copie rendue est indépendante
    assert storage.consulter("projets_register")["a"].tolist() == [1] and len(lus) == 1
    storage.enregistrer("projets_register", pd.DataFrame({"a": [2]}))
    assert storage.consulter("projets_register")["a"].tolist() == [2] and len(lus) == 2
    assert storage.consulter("revolving_register") is None


@pytest.mark.parametrize("p", ["41_", "48_", "8_", "00_"])
def test_un_clic_ne_relit_pas_le_classeur(base, monkeypatch, p):
    assert fichiers.copier_dans_la_base("classeur_principal") == ""
    at = _page(p)
    lus = []
    vrai = storage._charger_versionne
    monkeypatch.setattr(storage, "_charger_versionne", lambda n: lus.append(n) or vrai(n))
    at.run()
    assert not at.exception and "classeur_principal" not in lus, lus
