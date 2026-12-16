"""Tableau de bord des compteurs AER (export Holley rattaché aux 499 centrales).

Lecture du classeur « tableau_de_bord_compteurs_AER_complet.xlsx » et recalcul en Python de tout ce
que le classeur calcule par formules (onglets Tableau de bord, Par localité, Priorités, Hypothèses,
Fiche antenne, Plan d'action, Liste du filtre). Seules les données brutes du classeur sont lues :
les valeurs des formules ne sont jamais reprises telles quelles, pour que les filtres et le ratio
choisis dans l'application donnent les mêmes résultats que le classeur Excel.
"""
from __future__ import annotations

import io
import re
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

STATUTS = ["Rattaché", "Proposé (à valider)", "Non rattaché"]
STATUTS_ACTION = ["À faire", "En cours", "Résolu", "Sans objet"]
TYPES_ECART = ["Localité sans compteur", "Préfixe incohérent", "Adresse proposée à valider",
               "Homonymes non départagés", "Plusieurs sites possibles", "Aucun site correspondant",
               "Adresse vide ou inexploitable", "Validation à confirmer", "Contrôle qualité"]
RATIOS_SENSIBILITE = [(0.3, "hypothèse haute (petits ménages)"), (0.4, "hypothèse par défaut du classeur"),
                      (0.5, "hypothèse intermédiaire"), (0.6, "hypothèse basse (usages plus importants)")]
COLONNES_PLAN_EDITABLES = ["Responsable", "Échéance", "Statut", "Date de résolution", "Commentaire"]
NON_RATTACHE = "(non rattaché)"


@dataclass
class Classeur:
    compteurs: pd.DataFrame                 # onglet « Compteurs » (une ligne par compteur)
    sites: pd.DataFrame                     # onglet « Par localité », colonnes de référence A:H (499 sites)
    ratio_defaut: float                     # Hypothèses!C4
    plan: pd.DataFrame                      # onglet « Plan d'action », lignes PA-xxxx
    adresses: pd.DataFrame                  # onglet « Adresses à valider »
    controles: pd.DataFrame                 # synthèse de « Contrôles qualité »
    controles_detail: pd.DataFrame          # détail des compteurs au numéro douteux
    journal: list[tuple[str, list[str], pd.DataFrame]] = field(default_factory=list)  # (titre, notes, tableau)
    methode: list[str] = field(default_factory=list)
    titre: str = ""
    sous_titre: str = ""


# ----------------------------------------------------------------------------- lecture
def _lignes(ws) -> list[tuple]:
    return [tuple(r) for r in ws.iter_rows(values_only=True)]


def _tableau(lignes: list[tuple], i_entete: int, fin: int | None = None, arret_vide: bool = True) -> pd.DataFrame:
    entete = [c for c in lignes[i_entete] if c is not None]
    n = len(entete)
    data = []
    for r in lignes[i_entete + 1: fin]:
        v = list(r[:n]) + [None] * max(0, n - len(r))
        if all(c is None for c in v):
            if arret_vide:
                break
            continue
        data.append(v)
    return pd.DataFrame(data, columns=entete)


def _homogene(df: pd.DataFrame) -> pd.DataFrame:
    """Colonnes mêlant nombres et texte converties en texte (sinon l'affichage Streamlit/Arrow échoue)."""
    for c in df.columns:
        if df[c].dtype == object:
            types = {type(v) for v in df[c].dropna()}
            if len(types) > 1 and str in types:
                df[c] = df[c].map(lambda v: "" if v is None or (isinstance(v, float) and pd.isna(v)) else
                                  (str(int(v)) if isinstance(v, float) and v.is_integer() else str(v)))
    return df


def _sections(lignes: list[tuple]) -> list[tuple[str, list[str], pd.DataFrame]]:
    """Découpe un onglet en sections « A. Titre » → notes → tableau."""
    titres = [i for i, r in enumerate(lignes) if r and isinstance(r[0], str) and re.match(r"^[A-Z]\.\s", r[0])
              and sum(c is not None for c in r) == 1]
    out = []
    for k, i in enumerate(titres):
        fin = titres[k + 1] if k + 1 < len(titres) else len(lignes)
        notes, j = [], i + 1
        while j < fin and sum(c is not None for c in lignes[j]) <= 1:
            if lignes[j][0] is not None:
                notes.append(str(lignes[j][0]))
            j += 1
        tab = _homogene(_tableau(lignes, j, fin)) if j < fin else pd.DataFrame()
        out.append((lignes[i][0], notes, tab))
    return out


def lire_classeur(contenu: bytes) -> Classeur:
    """Lit les données brutes du classeur (valeurs, jamais les formules)."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(contenu), data_only=True, read_only=True)
    noms = set(wb.sheetnames)
    manquants = {"Compteurs", "Par localité"} - noms
    if manquants:
        raise ValueError(f"onglet(s) introuvable(s) : {', '.join(sorted(manquants))}")

    # Compteurs
    lc = _lignes(wb["Compteurs"])
    cpt = pd.DataFrame(lc[1:], columns=[str(c) for c in lc[0]])
    cpt = cpt.dropna(how="all")
    for c in cpt.columns:
        if c not in ("kWc du site", "N° site"):
            cpt[c] = cpt[c].map(lambda v: None if v is None else (str(int(v)) if isinstance(v, float) and v.is_integer()
                                                                   else str(v)))
    cpt["kWc du site"] = pd.to_numeric(cpt["kWc du site"], errors="coerce")
    cpt["N° site"] = pd.to_numeric(cpt["N° site"], errors="coerce")
    for c in ["Localité", "Région", "Phase", "Antenne", "Statut", "Type client"]:
        cpt[c] = cpt[c].fillna("").astype(str)

    # Sites (colonnes de référence uniquement)
    lp = _lignes(wb["Par localité"])
    sites = pd.DataFrame([r[:8] for r in lp[1:] if r and r[0] is not None],
                         columns=["Localité", "Site", "Phase", "N°", "Région", "Antenne", "Département", "kWc"])
    sites["kWc"] = pd.to_numeric(sites["kWc"], errors="coerce").fillna(0.0)
    sites["N°"] = pd.to_numeric(sites["N°"], errors="coerce")

    # Hypothèses
    ratio = 0.4
    if "Hypothèses" in noms:
        for r in wb["Hypothèses"].iter_rows(min_row=1, max_row=8, values_only=True):
            if r and isinstance(r[1], str) and r[1].startswith("Puissance moyenne par compteur"):
                try:
                    ratio = float(r[2])
                except (TypeError, ValueError):
                    pass
    # Plan d'action
    plan = pd.DataFrame()
    if "Plan d'action" in noms:
        la = _lignes(wb["Plan d'action"])
        i = next((k for k, r in enumerate(la) if r and r[0] == "ID"), None)
        if i is not None:
            plan = _tableau(la, i, arret_vide=False)
            plan = plan[plan["ID"].notna()].reset_index(drop=True)
            plan = plan.drop(columns=[c for c in ["Priorité terrain"] if c in plan.columns])
            plan["Compteurs concernés"] = pd.to_numeric(plan["Compteurs concernés"], errors="coerce").fillna(0).astype(int)
            plan["Statut"] = plan["Statut"].fillna("À faire")
            for c in ["Échéance", "Date de résolution"]:
                plan[c] = pd.to_datetime(plan[c], errors="coerce").map(lambda d: None if pd.isna(d) else d.date())
            for c in ["Responsable", "Commentaire"]:
                plan[c] = plan[c].fillna("").astype(str)
    # Adresses à valider
    adresses = pd.DataFrame()
    if "Adresses à valider" in noms:
        lv = _lignes(wb["Adresses à valider"])
        adresses = _homogene(_tableau(lv, 0, arret_vide=False))
        adresses["Compteurs"] = pd.to_numeric(adresses["Compteurs"], errors="coerce").fillna(0).astype(int)
        adresses["Adresse saisie"] = adresses["Adresse saisie"].astype(str)
        adresses["Décision AER"] = adresses["Décision AER"].fillna("").astype(str)
    # Contrôles qualité
    controles, detail = pd.DataFrame(), pd.DataFrame()
    if "Contrôles qualité" in noms:
        lq = _lignes(wb["Contrôles qualité"])
        i = next((k for k, r in enumerate(lq) if r and r[0] == "Contrôle"), None)
        if i is not None:
            controles = _homogene(_tableau(lq, i))
        j = next((k for k, r in enumerate(lq) if r and r[0] == "N° compteur"), None)
        if j is not None:
            detail = _tableau(lq, j, arret_vide=False).astype(str).replace({"None": ""})
    journal = _sections(_lignes(wb["Journal"])) if "Journal" in noms else []
    methode = [str(r[0]) for r in wb["Méthode"].iter_rows(values_only=True) if r and r[0]] if "Méthode" in noms else []
    titre = sous_titre = ""
    if "Tableau de bord" in noms:
        tete = list(wb["Tableau de bord"].iter_rows(min_row=1, max_row=2, values_only=True))
        titre = next((c for c in tete[0] if c), "") if tete else ""
        sous_titre = next((c for c in tete[1] if c), "") if len(tete) > 1 else ""
    wb.close()
    return Classeur(cpt, sites, ratio, plan, adresses, controles, detail, journal, methode, titre, sous_titre)


def lire_onglet_brut(contenu: bytes, onglet: str) -> pd.DataFrame:
    """Onglet tabulaire lu tel quel (pour « Export Holley corrigé » et « Contrôle des adresses »)."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(contenu), data_only=True, read_only=True)
    lignes = _lignes(wb[onglet])
    wb.close()
    return pd.DataFrame(lignes[1:], columns=[str(c) for c in lignes[0]]).dropna(how="all")


# ----------------------------------------------------------------------------- calculs
def arrondi_excel(x):
    """ROUND d'Excel (demi-valeur arrondie en s'éloignant de zéro), contrairement à round() de Python."""
    x = np.asarray(x, dtype=float)
    return np.sign(x) * np.floor(np.abs(x) + 0.5)


@dataclass
class Filtres:
    region: str = ""
    phase: str = ""
    antenne: str = ""
    localite: str = ""      # texte contenu (insensible à la casse), comme le joker *texte* d'Excel
    statut: str = ""
    type_client: str = ""


def filtrer_compteurs(cpt: pd.DataFrame, f: Filtres) -> pd.DataFrame:
    m = pd.Series(True, index=cpt.index)
    for col, val in [("Région", f.region), ("Phase", f.phase), ("Antenne", f.antenne), ("Statut", f.statut),
                     ("Type client", f.type_client)]:
        if val:
            m &= cpt[col] == val
    if f.localite:
        m &= cpt["Localité"].str.contains(f.localite, case=False, regex=False)
    return cpt[m]


def par_localite(cl: Classeur, f: Filtres, ratio: float) -> pd.DataFrame:
    """Recalcul de l'onglet « Par localité » (colonnes I à R)."""
    s = cl.sites.copy()
    cpt = cl.compteurs
    dans = pd.Series(True, index=s.index)
    if f.region:
        dans &= s["Région"] == f.region
    if f.phase:
        dans &= s["Phase"] == f.phase
    if f.antenne:
        dans &= s["Antenne"] == f.antenne
    if f.localite:
        dans &= s["Localité"].str.contains(f.localite, case=False, regex=False)
    s["Dans le filtre"] = dans.astype(int)

    sel = cpt
    if f.statut:
        sel = sel[sel["Statut"] == f.statut]
    if f.type_client:
        sel = sel[sel["Type client"] == f.type_client]
    n_filtre = sel.groupby("Localité").size()
    n_ratt = sel[sel["Statut"] == "Rattaché"].groupby("Localité").size()
    n_tous = cpt.groupby("Localité").size()
    n_incoh = cpt[cpt["Préfixe cohérent"] == "Non"].groupby("Localité").size()

    s["Compteurs (filtre)"] = np.where(dans, s["Localité"].map(n_filtre).fillna(0), 0).astype(int)
    s["Dont rattachés"] = np.where(dans, s["Localité"].map(n_ratt).fillna(0), 0).astype(int)
    s["Compteurs par kWc"] = np.where(s["kWc"] > 0, (s["Compteurs (filtre)"] / s["kWc"].where(s["kWc"] > 0)).round(2),
                                      np.nan)
    s["Compteurs prévus"] = arrondi_excel(s["kWc"] / ratio).astype(int)
    s["Réalisation / prévu"] = np.where(dans & (s["Compteurs prévus"] > 0),
                                        s["Compteurs (filtre)"] / s["Compteurs prévus"].where(s["Compteurs prévus"] > 0),
                                        np.nan)
    s["Restant à poser (filtre)"] = np.where(dans, np.maximum(0, s["Compteurs prévus"] - s["Compteurs (filtre)"]),
                                             np.nan)
    s["Compteurs (tous statuts)"] = s["Localité"].map(n_tous).fillna(0).astype(int)
    s["Restant à poser (tous)"] = np.maximum(0, s["Compteurs prévus"] - s["Compteurs (tous statuts)"]).astype(int)
    s["Préfixes incohérents"] = s["Localité"].map(n_incoh).fillna(0).astype(int)
    return s


def indicateurs(cl: Classeur, f: Filtres, pl: pd.DataFrame) -> dict:
    """Bloc « Indicateur / Valeur » du Tableau de bord."""
    sel = filtrer_compteurs(cl.compteurs, f)
    retenues = pl[pl["Dans le filtre"] == 1]
    n = len(sel)
    ratt = int((sel["Statut"] == "Rattaché").sum())
    equipees = int((retenues["Compteurs (filtre)"] > 0).sum())
    somme_j = int(pl["Compteurs (filtre)"].sum())
    kwc = float(retenues["kWc"].sum())
    prevus = int(retenues["Compteurs prévus"].sum())
    return {
        "Compteurs retenus": n,
        "Rattachés de façon sûre": ratt,
        "Part rattachée de façon sûre": ratt / n if n else None,
        "Proposés (à valider)": int((sel["Statut"] == "Proposé (à valider)").sum()),
        "Non rattachés": int((sel["Statut"] == "Non rattaché").sum()),
        "Localités retenues": int(len(retenues)),
        "Localités équipées": equipees,
        "Localités sans compteur": int(len(retenues)) - equipees,
        "Compteurs par localité équipée": somme_j / equipees if equipees else None,
        "Puissance des localités retenues (kWc)": kwc,
        "Compteurs par kWc": somme_j / kwc if kwc else None,
        "Préfixe incohérent": int((sel["Préfixe cohérent"] == "Non").sum()),
        "Compteurs prévus": prevus,
        "Réalisation / prévu": somme_j / prevus if prevus else None,
    }


def region_x_phase(sel: pd.DataFrame) -> pd.DataFrame:
    regions = sorted(r for r in sel["Région"].unique() if r and r != NON_RATTACHE)
    t = (sel[sel["Région"].isin(regions)].pivot_table(index="Région", columns="Phase", values="Statut",
                                                       aggfunc="size", fill_value=0)
         .reindex(index=regions, columns=["Phase 1", "Phase 2", "Phase 3"], fill_value=0))
    t["Total"] = t.sum(axis=1)
    t.loc["Total"] = t.sum()
    return t.astype(int)


def repartition(sel: pd.DataFrame, col: str, ordre: list[str] | None = None) -> pd.DataFrame:
    n = len(sel)
    v = sel[col].value_counts()
    if ordre:
        v = v.reindex(ordre, fill_value=0)
    out = v.rename("Compteurs").rename_axis(col).reset_index()
    out["Part"] = out["Compteurs"] / n if n else np.nan
    return out


def par_antenne(sel: pd.DataFrame, pl: pd.DataFrame) -> pd.DataFrame:
    antennes = sorted(pl["Antenne"].dropna().unique())
    c = sel.groupby("Antenne").size().reindex(antennes, fill_value=0)
    loc = pl[pl["Dans le filtre"] == 1].groupby("Antenne").size().reindex(antennes, fill_value=0)
    return pd.DataFrame({"Antenne": antennes, "Compteurs": c.values, "Localités retenues": loc.values})


def top_localites(pl: pd.DataFrame, n: int = 15) -> pd.DataFrame:
    """Top des localités équipées ; à égalité, la dernière ligne du classeur passe devant (clé J + ROW()/1e5)."""
    t = pl[pl["Compteurs (filtre)"] > 0].assign(_ordre=lambda d: -np.arange(len(d)))
    t = t.sort_values(["Compteurs (filtre)", "_ordre"], ascending=False).head(n)
    return t[["Localité", "Compteurs (filtre)"]].rename(columns={"Compteurs (filtre)": "Compteurs"})


def priorites(pl: pd.DataFrame, n: int | None = 60) -> pd.DataFrame:
    """Onglet « Priorités » : localités du filtre classées par compteurs restant à poser."""
    t = pl[pl["Dans le filtre"] == 1].copy()
    t["_ordre"] = np.arange(len(t))
    t = t.sort_values(["Restant à poser (filtre)", "_ordre"], ascending=[False, False])
    if n:
        t = t.head(n)
    t.insert(0, "Rang", range(1, len(t) + 1))
    return t[["Rang", "Site", "Phase", "Région", "Antenne", "kWc", "Compteurs (filtre)", "Compteurs prévus",
              "Restant à poser (filtre)", "Réalisation / prévu", "Préfixes incohérents"]].rename(columns={
        "Site": "Localité", "Compteurs (filtre)": "Compteurs", "Compteurs prévus": "Prévus",
        "Restant à poser (filtre)": "Restant à poser", "Réalisation / prévu": "Réalisation"})


def sensibilite(cl: Classeur, ratio_actuel: float) -> pd.DataFrame:
    """Onglet « Hypothèses » : sensibilité du nombre de compteurs prévus au ratio, sans filtre."""
    kwc = cl.sites["kWc"]
    poses = cl.sites["Localité"].map(cl.compteurs.groupby("Localité").size()).fillna(0)
    lignes = list(RATIOS_SENSIBILITE)
    if not any(abs(r - ratio_actuel) < 1e-9 for r, _ in lignes):
        lignes.append((ratio_actuel, "ratio choisi dans l'application"))
    if poses.sum():
        lignes.append((kwc.sum() / poses.sum(), "ratio observé (kWc installés ÷ compteurs posés)"))
    out = []
    for r, lecture in lignes:
        prevus = arrondi_excel(kwc / r)
        out.append({"Ratio (kW / compteur)": r, "Compteurs prévus": int(prevus.sum()),
                    "Compteurs reliés à un site": int(poses.sum()),
                    "Réalisation": poses.sum() / prevus.sum() if prevus.sum() else np.nan,
                    "Restant à poser": int(np.maximum(0, prevus - poses).sum()), "Lecture": lecture})
    return pd.DataFrame(out)


def plan_avec_retard(plan: pd.DataFrame, aujourd_hui) -> pd.DataFrame:
    p = plan.copy()
    ech = pd.to_datetime(p["Échéance"], errors="coerce")
    p["En retard"] = (ech.notna() & (ech < pd.Timestamp(aujourd_hui)) & ~p["Statut"].isin(["Résolu", "Sans objet"]))
    return p


def synthese_plan(plan: pd.DataFrame) -> pd.DataFrame:
    rows = []
    types = TYPES_ECART + [t for t in plan["Type d’écart"].dropna().unique() if t not in TYPES_ECART]
    for t in types:
        p = plan[plan["Type d’écart"] == t]
        traites = p["Statut"].isin(["Résolu", "Sans objet"])
        rows.append({"Type d’écart": t, "Actions": len(p),
                     **{s: int((p["Statut"] == s).sum()) for s in STATUTS_ACTION},
                     "% traité": traites.mean() if len(p) else np.nan,
                     "Compteurs concernés": int(p["Compteurs concernés"].sum()),
                     "Compteurs traités": int(p.loc[traites, "Compteurs concernés"].sum())})
    out = pd.DataFrame(rows)
    tot = out.drop(columns=["Type d’écart", "% traité"]).sum()
    tot["Type d’écart"] = "Total"
    tot["% traité"] = (tot["Résolu"] + tot["Sans objet"]) / tot["Actions"] if tot["Actions"] else np.nan
    return pd.concat([out, pd.DataFrame([tot])], ignore_index=True)


def fiche_antenne(cl: Classeur, pl_sans_filtre: pd.DataFrame, plan: pd.DataFrame, antenne: str) -> tuple[dict, pd.DataFrame]:
    s = pl_sans_filtre[pl_sans_filtre["Antenne"] == antenne].copy()
    c = cl.compteurs[cl.compteurs["Antenne"] == antenne]
    poses = int(s["Compteurs (tous statuts)"].sum())
    prevus = int(s["Compteurs prévus"].sum())
    pa = plan[plan["Responsable"] == antenne] if not plan.empty else plan
    kpi = {
        "Localités": len(s),
        "Localités équipées": int((s["Compteurs (tous statuts)"] > 0).sum()),
        "Localités sans compteur": int((s["Compteurs (tous statuts)"] == 0).sum()),
        "Puissance installée (kWc)": float(s["kWc"].sum()),
        "Compteurs reliés à un site": poses,
        "dont rattachés de façon sûre": int((c["Statut"] == "Rattaché").sum()),
        "dont proposés (à valider)": int((c["Statut"] == "Proposé (à valider)").sum()),
        "Compteurs au préfixe incohérent": int(s["Préfixes incohérents"].sum()),
        "Compteurs prévus (hypothèse)": prevus,
        "Réalisation / prévu": poses / prevus if prevus else None,
        "Compteurs restant à poser": int(s["Restant à poser (tous)"].sum()),
        "Actions ouvertes (plan d’action)": int(pa["Statut"].isin(["À faire", "En cours"]).sum()) if len(pa) else 0,
        "Actions résolues": int((pa["Statut"] == "Résolu").sum()) if len(pa) else 0,
    }
    s["_ordre"] = np.arange(len(s))
    t = s.sort_values(["Restant à poser (tous)", "_ordre"], ascending=False)
    t["Réalisation"] = np.where(t["Compteurs prévus"] > 0, t["Compteurs (tous statuts)"] / t["Compteurs prévus"].where(
        t["Compteurs prévus"] > 0), np.nan)
    t = t[["Site", "Phase", "Région", "kWc", "Compteurs (tous statuts)", "Compteurs prévus", "Restant à poser (tous)",
           "Réalisation", "Préfixes incohérents"]].rename(columns={
        "Site": "Localité", "Compteurs (tous statuts)": "Compteurs", "Compteurs prévus": "Prévus",
        "Restant à poser (tous)": "Restant à poser"})
    return kpi, t


# ----------------------------------------------------------------------------- organisation publiée
def avec_antennes(cl: Classeur, reecrire) -> Classeur:
    """Classeur où les antennes suivent l'organisation publiée. `reecrire(tableau, colonne, **clés)` rend le tableau tel quel si rien n'est publié.
    Le plan d'action et les anomalies n'ont pas le numéro du site : ils le retrouvent par la localité, puis par le nom du site et la région, ou par le compteur."""
    sites = reecrire(cl.sites, "Antenne", phase="Phase", numero="N°")
    if sites is cl.sites:
        return cl
    compteurs = reecrire(cl.compteurs, "Antenne", phase="Phase", numero="N° site")
    par_localite = dict(zip(sites["Localité"], sites["Antenne"]))
    nom_region = sites["Site"].astype(str) + "|" + sites["Région"].astype(str)
    unique = ~nom_region.duplicated(keep=False)
    par_nom = dict(zip(nom_region[unique], sites.loc[unique, "Antenne"]))
    plan, detail = cl.plan.copy(), cl.controles_detail.copy()
    if not plan.empty:
        ancienne = plan["Antenne"].copy()
        neuve = plan["Localité / adresse saisie"].map(par_localite).fillna(
            (plan["Site concerné ou proposé"].astype(str) + "|" + plan["Région"].astype(str)).map(par_nom))
        plan["Antenne"] = neuve.where(ancienne.astype(str).str.strip() != "").fillna(ancienne)
        suit = plan["Responsable"] == ancienne  # responsable par défaut : l'antenne du site
        plan["Responsable"] = plan["Responsable"].where(~suit, plan["Antenne"])
    if not detail.empty:
        neuve = detail["Localité rattachée"].map(par_localite).fillna(detail["N° compteur"].map(dict(zip(compteurs["N° compteur"], compteurs["Antenne"]))))
        detail["Antenne"] = neuve.where(detail["Antenne"].astype(str).str.strip() != "—").fillna(detail["Antenne"])
    return replace(cl, sites=sites, compteurs=compteurs, plan=plan, controles_detail=detail)
