"""Simulateur des besoins en personnel : effectif nécessaire, écart, plan de recrutement et coût (calculs purs).

Le coût vient du moteur de paie de l'application (utils/paie.py, Statut du personnel) : aucune règle de salaire n'est
recopiée ici. Les effectifs présents viennent du registre RH effectif (classeur + mouvements)."""
from __future__ import annotations

import math

import numpy as np
import pandas as pd

from .paie import simuler_recrutement
from .paie_moteur import Agent, calculer_paie

MANQUANT = "— MANQUANT —"
PROFILS_TERRAIN = ["Ingénieur", "Technicien", "Chauffeur"]
COL_NORMES = ["Profil", "Compter", "Par équipe", "Par antenne", "1 agent pour N sites", "1 agent pour N abonnés", "Déjà présents",
              "Catégorie", "Palier"]


def normes_defaut() -> pd.DataFrame:
    """Règles du classeur de l'AER : équipe de terrain 1 + 2 + 1 ; encadrement d'antenne proposé mais non validé (non compté)."""
    v = np.nan
    return pd.DataFrame([
        ("Ingénieur", True, 1, 0, v, v, v, 10, "Aucun"),
        ("Technicien", True, 2, 0, v, v, v, 7, "Aucun"),
        ("Chauffeur", True, 1, 0, v, v, v, 3, "Aucun"),
        ("Chef d'antenne", False, 0, 1, v, v, 0, 10, "P2"),
        ("Assistant administratif et financier", False, 0, 1, v, v, 0, 7, "Aucun"),
        ("Agent de développement communautaire", False, 0, 0, 30, v, 0, 6, "Aucun"),
        ("Agent commercial", False, 0, 0, v, 2000, 0, 6, "Aucun"),
    ], columns=COL_NORMES)


def _n(x, defaut=0.0) -> float:
    v = pd.to_numeric(x, errors="coerce")
    return float(defaut if pd.isna(v) else v)


def _profil(role) -> str | None:
    r = str(role or "").strip()
    return next((p for p in PROFILS_TERRAIN if r.startswith(p)), None)


def effectif_present(equipes: pd.DataFrame, pool: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """(présents par profil de terrain : en équipe / non affectés, nombre d'équipes existantes). Aucun nom n'est rendu."""
    e = equipes.copy()
    e["_p"] = e["Rôle"].map(_profil)
    e = e[e["_p"].notna()]
    occupe = e[e["Nom"].notna() & (e["Nom"].astype(str).str.strip() != MANQUANT) & (e["Statut"] == "OK")]
    libres = pool["Profil"].map(_profil).value_counts() if pool is not None and "Profil" in getattr(pool, "columns", []) else pd.Series(dtype=int)
    t = pd.DataFrame({"Profil": PROFILS_TERRAIN})
    t["En équipe"] = t["Profil"].map(occupe["_p"].value_counts()).fillna(0).astype(int)
    t["Non affectés"] = t["Profil"].map(libres).fillna(0).astype(int)
    return t, int(len(e[["Antenne", "Zone"]].drop_duplicates()))


# ----------------------------------------------------------------------------- besoin
def equipes_selon_sites(sites: pd.Series, sites_par_equipe: float) -> pd.Series:
    """Équipes par antenne : une équipe entière par tranche de sites, au moins une par antenne qui a des sites."""
    return sites.map(lambda s: math.ceil(round(s / sites_par_equipe, 6)) if s > 0 and sites_par_equipe > 0 else 0).astype(int)


def besoin(normes: pd.DataFrame, equipes: int, sites: pd.Series, abonnes: float) -> pd.Series:
    """Effectif nécessaire par profil. Les règles « par site » s'arrondissent à l'agent supérieur dans chaque antenne."""
    out = {}
    antennes = int((sites > 0).sum())
    for _, r in normes.iterrows():
        if not bool(r["Compter"]) or not str(r["Profil"] or "").strip():
            continue
        b = _n(r["Par équipe"]) * equipes + _n(r["Par antenne"]) * antennes
        if _n(r["1 agent pour N sites"]) > 0:
            b += int(equipes_selon_sites(sites, _n(r["1 agent pour N sites"])).sum())
        if _n(r["1 agent pour N abonnés"]) > 0:
            b += math.ceil(round(abonnes / _n(r["1 agent pour N abonnés"]), 6))
        out[str(r["Profil"]).strip()] = math.ceil(round(b, 6))
    return pd.Series(out, dtype=int)


# ----------------------------------------------------------------------------- plan de recrutement
def planifier(besoins: dict[int, pd.Series], presents: pd.Series, *, etalement: int = 3, departs: float = 0.0,
              saisi: pd.DataFrame | None = None) -> pd.DataFrame:
    """Une ligne par année et par profil : début, départs, recrutements, fin, besoin, manque, surplus.

    Sans plan saisi, le manque restant est partagé entre les années d'étalement restantes (arrondi à l'agent supérieur) ;
    au-delà, tout nouveau manque est comblé dans l'année. Les départs ont lieu en début d'année, avant les recrutements ;
    leurs fractions se cumulent d'une année à l'autre (3 % de 10 agents = 1 départ la 4e année environ)."""
    annees = sorted(besoins)
    profils = list(dict.fromkeys(p for b in besoins.values() for p in b.index))
    lignes = []
    for p in profils:
        effectif, cumul = int(round(_n(presents.get(p, 0)))), 0.0
        for i, an in enumerate(annees):
            b = int(besoins[an].get(p, 0))
            debut = effectif
            cumul += debut * departs
            parti = min(int(math.floor(cumul + 1e-9)), debut)
            cumul -= parti
            manque = max(b - (debut - parti), 0)
            if saisi is not None:
                m = saisi.loc[saisi["Profil"] == p, str(an)] if str(an) in saisi.columns else pd.Series(dtype=float)
                recrues = int(_n(m.iloc[0])) if len(m) else 0
            else:
                recrues = math.ceil(manque / max(etalement - i, 1))
            effectif = debut - parti + recrues
            lignes.append((an, p, debut, parti, recrues, effectif, b, max(b - effectif, 0), max(effectif - b, 0)))
    return pd.DataFrame(lignes, columns=["Année", "Profil", "Début d'année", "Départs", "Recrutements", "Fin d'année", "Besoin",
                                         "Manque", "Au-dessus du besoin"])


# ----------------------------------------------------------------------------- coût
def _treizieme(cat: int, palier: str, echelon: str, presence: int, P: dict) -> float:
    """Surcoût employeur du 13e mois, versé en décembre au prorata de la présence (règle du moteur de paie)."""
    a = dict(categorie=cat, echelon=echelon, poste=palier)
    return (calculer_paie(Agent(**a, treizieme_ce_mois="Oui", mois_presence=presence), P)["cout_employeur"]
            - calculer_paie(Agent(**a), P)["cout_employeur"])


def cout_agent(cat, palier, P: dict, treizieme: bool = True) -> dict:
    """Coût employeur d'un agent à l'échelon A, après la période d'essai."""
    r = calculer_paie(Agent(categorie=int(cat), echelon="A", poste=str(palier)), P)
    an = 12 * r["cout_employeur"] + (_treizieme(int(cat), str(palier), "A", 12, P) if treizieme else 0.0)
    return {"net": r["net_a_payer"], "mois": r["cout_employeur"], "an": an}


def cout_plan(plan: pd.DataFrame, normes: pd.DataFrame, P: dict, *, mois_embauche: int = 1, avancement: bool = True,
              treizieme: bool = True, cout_entree: float = 0.0) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Coût annuel des recrues, par profil. Renvoie (coût, profils non chiffrés avec motif).

    Colonnes : salaires et charges (essai compris), 13e mois, entrée (équipement, formation), salaires économisés par les départs."""
    n = normes.drop_duplicates("Profil").set_index("Profil")
    annees = sorted(plan["Année"].unique())
    fin = f"{annees[-1]}-12-01"
    lignes, exclus = [], []
    for p, g in plan.groupby("Profil", sort=False):
        cat, palier = n.at[p, "Catégorie"], str(n.at[p, "Palier"] or "Aucun")
        sorties = {a: 0.0 for a in annees}
        brut, t13 = dict(sorties), dict(sorties)
        rec = g[g["Recrutements"] > 0]
        profils = pd.DataFrame([{"Profil / poste": p, "Nombre": int(r["Recrutements"]), "Antenne": "", "Statut": "Recruté AER",
                                 "Catégorie": cat, "Échelon": "A", "Palier": palier, "Enfants mineurs": 0,
                                 "Date d'embauche": pd.Timestamp(int(r["Année"]), mois_embauche, 1), "Durée d'essai (mois)": None,
                                 "Essai renouvelé": "Non"} for _, r in rec.iterrows()])
        try:
            unit = cout_agent(cat, palier, P, treizieme)
        except Exception:  # noqa: BLE001
            exclus.append({"Profil": p, "Motif": "catégorie (1 à 12) ou palier invalide"})
            continue
        if len(profils):
            det, ex = simuler_recrutement(profils, f"{annees[0]}-01-01", fin, P, avancement=avancement)
            if len(ex):
                exclus.append({"Profil": p, "Motif": ex["Motif"].iloc[0]})
                continue
            for a, v in det.groupby(det["Mois"].dt.year)["Coût employeur"].sum().items():
                brut[a] = float(v)
            if treizieme:
                for _, r in rec.iterrows():
                    for a in annees:
                        if a < r["Année"]:
                            continue
                        presence = 13 - mois_embauche if a == r["Année"] else 12
                        k = (a - int(r["Année"])) * 12 + 12 - mois_embauche
                        ech = P["ECHELONS"][min(k // 24, len(P["ECHELONS"]) - 1)] if avancement else "A"
                        t13[a] += int(r["Recrutements"]) * _treizieme(int(cat), palier, ech, presence, P)
        partis = 0
        for _, r in g.sort_values("Année").iterrows():
            partis += int(r["Départs"])
            a = int(r["Année"])
            entree = int(r["Recrutements"]) * cout_entree
            eco = partis * unit["an"]
            lignes.append((a, p, int(r["Recrutements"]), brut[a], t13[a], entree, -eco, brut[a] + t13[a] + entree - eco))
    return (pd.DataFrame(lignes, columns=["Année", "Profil", "Recrutements", "Salaires et charges", "13e mois", "Entrée (équipement, formation)",
                                          "Économie des départs", "Coût net"]),
            pd.DataFrame(exclus, columns=["Profil", "Motif"]))


def sensibilite(normes: pd.DataFrame, sites: pd.Series, abonnes: float, presents: pd.Series, P: dict, tranches: list[int],
                treizieme: bool = True) -> pd.DataFrame:
    """Effet du nombre de sites confiés à une équipe sur l'effectif et sur le coût annuel des postes à pourvoir."""
    n = normes.drop_duplicates("Profil").set_index("Profil")
    out = []
    for t in tranches:
        eq = int(equipes_selon_sites(sites, t).sum())
        b = besoin(normes, eq, sites, abonnes)
        manque = {p: max(int(v) - int(round(_n(presents.get(p, 0)))), 0) for p, v in b.items()}
        cout = sum(v * cout_agent(n.at[p, "Catégorie"], n.at[p, "Palier"], P, treizieme)["an"] for p, v in manque.items() if v)
        out.append({"Sites par équipe": t, "Équipes": eq, "Effectif nécessaire": int(b.sum()), "À recruter": sum(manque.values()),
                    "Coût annuel des postes à pourvoir": cout})
    return pd.DataFrame(out)
