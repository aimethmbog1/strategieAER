"""Classement alphabétique à la française : sans tenir compte des accents ni des majuscules, « Mbang 2 » avant « Mbang 10 »."""
from __future__ import annotations

import re
import unicodedata

import pandas as pd


def cle_alpha(v) -> str:
    """Clé de tri : minuscules sans accents, ponctuation ignorée, nombres complétés par des zéros."""
    t = unicodedata.normalize("NFKD", "" if v is None or pd.isna(v) else str(v))
    t = "".join(c for c in t if not unicodedata.combining(c)).lower()
    t = re.sub(r"[^a-z0-9]+", " ", t).strip()
    return re.sub(r"\d+", lambda m: m.group().zfill(8), t)


def classer(df: pd.DataFrame, colonne: str, puis: str | None = None, decroissant: bool = False) -> pd.DataFrame:
    """Trie `df` sur `colonne`, puis sur `puis` (toujours de A à Z) ; les cases vides restent à la fin dans les deux sens."""
    k = pd.DataFrame({"a": df[colonne].map(cle_alpha)}, index=df.index)
    k["vide"] = k["a"] == ""
    k["b"] = df[puis].map(cle_alpha) if puis and puis != colonne else ""
    k["pos"] = range(len(df))
    pos = k.sort_values(["vide", "a", "b"], ascending=[True, not decroissant, True], kind="stable")["pos"]
    return df.iloc[pos.to_numpy()]
