"""Fichiers de travail : lus dans la base s'ils y ont été déposés, sinon dans le fichier de départ livré avec l'application.

Plusieurs de ces fichiers contiennent des données personnelles. Ils doivent être dans la base (accès contrôlé) et non dans le code."""
from __future__ import annotations

from pathlib import Path

import streamlit as st

from .storage import charger_fichiers, enregistrer_fichiers, version_base

RACINE = Path(__file__).resolve().parent.parent
COMPTEURS = "tableau_compteurs_classeur"
# registre : (fichier de départ, contenu, données personnelles)
NOMINATIFS = {
    "classeur_principal": ("data.xlsx", "Parc solaire et équipes", "noms et postes des agents"),
    COMPTEURS: ("data/tableau_de_bord_compteurs_AER.xlsx", "Compteurs et abonnés", "noms et adresses des abonnés"),
    "gmao_defauts": ("data/gmao_journaux.xlsx", "Journaux de maintenance", "noms des intervenants"),
}


@st.cache_data(show_spinner=False, max_entries=3)
def _lire_base(nom: str, version: str) -> tuple[str, bytes]:
    f = charger_fichiers(nom)
    if not f:
        raise LookupError(nom)  # une erreur n'est pas mise en cache : la lecture sera retentée
    return f[-1]["fichier"], f[-1]["contenu"]


def fichier_de_travail(nom: str) -> tuple[bytes | None, str]:
    """(contenu, provenance). Le contenu n'est relu dans la base que s'il a changé."""
    v = version_base(nom)
    if v:
        try:
            fichier, contenu = _lire_base(nom, v)
            return contenu, f"base de données : {fichier}"
        except LookupError:
            pass
    p = RACINE / NOMINATIFS[nom][0]
    return (p.read_bytes(), "fichier de départ livré avec l'application") if p.exists() else (None, "")


def emplacement(nom: str) -> dict:
    return {"base": bool(version_base(nom)), "code": (RACINE / NOMINATIFS[nom][0]).exists()}


def copier_dans_la_base(nom: str) -> str:
    """Copie le fichier de départ dans la base, puis relit la copie pour vérifier qu'elle est identique. Rend un message d'erreur ou une chaîne vide."""
    p = RACINE / NOMINATIFS[nom][0]
    if not p.exists():
        return "Le fichier de départ n'existe plus."
    if version_base(nom):
        return "Des données sont déjà dans la base : elles ne sont pas remplacées."
    if nom == "gmao_defauts":
        import pandas as pd
        from . import gmao_ui
        from .storage import charger
        st.session_state.pop("_gmao_tables", None)
        gmao_ui.charger_tables()
        attendu = len(pd.read_excel(p, sheet_name="defauts"))
        lu = charger(nom)
        return "" if lu is not None and len(lu) == attendu else "La copie est incomplète."
    contenu = p.read_bytes()
    if not enregistrer_fichiers(nom, [{"fichier": p.name, "contenu": contenu}], f"copie du fichier de départ : {p.name}"):
        return "L'enregistrement a échoué."
    lu = charger_fichiers(nom)
    return "" if lu and lu[-1]["contenu"] == contenu else "La copie relue n'est pas identique à l'original."
