"""Tranches de la Phase 3 (programme de 149 localités) : tranche 1 = 87 localités, tranche 2 = 62 localités.

Source : plan de visite « Solar Phase 3 Part 2 (62L) — Provisional acceptance » (30/11/2026) pour la tranche 2 ; la
tranche 1 est le reste de la Phase 3. Un site de Phase 3 absent de la liste est « Non précisée », jamais deviné."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import pandas as pd

from .tri import cle_alpha

FICHIER = Path(__file__).resolve().parent.parent / "data" / "tranches_phase3.csv"
PHASE = "Phase 3"
NON_PRECISEE = "Non précisée"


@lru_cache(maxsize=1)
def _table() -> dict[str, str]:
    t = pd.read_csv(FICHIER)
    return dict(zip(t["Nom du site"].map(cle_alpha), t["Tranche"]))


def tranche_des_sites(sites: pd.DataFrame) -> pd.Series:
    """« Tranche 1 », « Tranche 2 » ou « Non précisée » pour la Phase 3 ; vide pour les autres phases."""
    t = sites["Nom du site"].map(cle_alpha).map(_table()).fillna(NON_PRECISEE)
    return t.where(sites["Phase"].astype(str).str.strip() == PHASE, "")


def filtrer_tranches(sites: pd.DataFrame, tranches: list[str], phases: list[str]) -> pd.DataFrame:
    """Limite la Phase 3 aux tranches choisies. Les autres phases ne restent que si elles sont choisies elles aussi."""
    if not tranches:
        return sites
    autre = sites["Phase"].isin(phases) & (sites["Tranche"] == "")
    return sites[sites["Tranche"].isin(tranches) | autre]
