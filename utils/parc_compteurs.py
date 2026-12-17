"""Nombre de compteurs de référence : celui du dernier export Holley, et non un chiffre recopié à la main.

8 600 était un ancien total (confirmé par l'AER le 17/12/2026). Il est remplacé partout où il avait été enregistré."""
from __future__ import annotations

import re

import pandas as pd

from .parametres import memoriser, valeur

ANCIEN_TOTAL = 8600
DEPART = {"nombre": 36331, "date": "01/12/2026"}  # export livré avec l'application ; remplacé dès qu'un classeur plus récent est ouvert
LIBELLE = "Compteurs à prépaiement installés"
_PHRASES = {  # l'ancien texte attribuait ce nombre aux rapports institutionnels
    "font état de {centrales_op} centrales opérationnelles et de {compteurs_installes} compteurs à prépaiement installés, pour un potentiel de {potentiel_menages} ménages desservables.":
        "font état de {centrales_op} centrales opérationnelles. Le système de gestion du Data Center compte {compteurs_installes} compteurs à prépaiement enregistrés, "
        "pour un potentiel de {potentiel_menages} ménages desservables.",
    "record {centrales_op} operational mini-grids and {compteurs_installes} prepaid meters installed, for a potential of {potentiel_menages} households that can be served.":
        "record {centrales_op} operational mini-grids. The Data Center's management system lists {compteurs_installes} registered prepaid meters, "
        "for a potential of {potentiel_menages} households that can be served.",
}


def parc() -> dict:
    """{"nombre", "date"} du dernier export Holley lu par le tableau de bord des compteurs."""
    v = valeur("compteurs", "parc_holley", None)
    return v if isinstance(v, dict) and v.get("nombre") else DEPART


def retenir(compteurs: pd.DataFrame, sous_titre: str) -> None:
    """Appelé par le tableau de bord des compteurs : les autres pages suivent sans relire le classeur."""
    d = re.search(r"\d{2}/\d{2}/\d{4}", sous_titre or "")
    v = {"nombre": int(len(compteurs)), "date": d.group(0) if d else "date non précisée"}
    if v != parc():
        memoriser("compteurs", "parc_holley", v)


def reference_recettes() -> int:
    """Parc de référence des taux : la valeur saisie par l'utilisateur, sinon l'export Holley."""
    v = valeur("recettes", "parc", 0)
    return int(v) if v and int(v) != ANCIEN_TOTAL else parc()["nombre"]


def memoriser_reference(n: int) -> None:
    memoriser("recettes", "parc", 0 if int(n) == parc()["nombre"] else int(n))  # 0 : suit l'export


def source(p: dict | None = None) -> str:
    p = p or parc()
    return f"Export Holley du {p['date']} : compteurs enregistrés, tous états confondus"


def corriger_references(refs: pd.DataFrame) -> pd.DataFrame:
    """Références du dossier de plaidoyer : l'ancien total est remplacé ; toute autre valeur saisie est conservée."""
    if refs is None or refs.empty:
        return refs
    ligne = (refs["Indicateur"] == LIBELLE)
    suivi = refs["Source"].astype(str).str.startswith("Export Holley du ")  # déjà automatique : suit le dernier export
    m = ligne & ((pd.to_numeric(refs["Valeur"], errors="coerce") == ANCIEN_TOTAL) | suivi)
    p = parc()
    if not m.any() or (refs.loc[m, "Valeur"].eq(p["nombre"]).all() and refs.loc[m, "Source"].eq(source(p)).all()):
        return refs
    refs = refs.copy()
    refs.loc[m, ["Valeur", "Source", "Date", "Statut"]] = [float(p["nombre"]), source(p), p["date"], "Provisoire"]
    return refs


def corriger_texte(t: str) -> str:
    for a, b in _PHRASES.items():
        t = str(t).replace(a, b)
    return t
