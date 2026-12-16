"""Référentiel unique des antennes et des équipes, daté.

Deux organisations coexistent : celle du classeur (9 antennes, 16 équipes) et celle composée dans la page « Personnel, antennes et équipes ».
Publier la seconde crée une **version** avec une date d'effet : la version en vigueur s'applique alors à toutes les pages, parce que les données
du classeur sont réécrites à leur point de chargement (`utils/loader.py`). Aucune version n'est jamais modifiée ni effacée ; la précédente est
seulement close. On peut donc retrouver l'antenne d'un site à une date donnée et revenir à l'organisation du classeur.

Une version fige les antennes et leurs zones. Les équipes et les agents, eux, sont lus en direct : une affectation n'attend pas une publication."""
from __future__ import annotations

import copy
import dataclasses

import pandas as pd

from . import organisation as O

CLASSEUR, COMPOSEE = "classeur", "composée"
LIBELLES = {CLASSEUR: "Organisation du classeur", COMPOSEE: "Organisation composée dans l'application"}


# ============================================================================= versions
def _jour(v=None) -> pd.Timestamp:
    return (pd.Timestamp.now(tz="Africa/Douala").tz_localize(None) if v is None else pd.Timestamp(v)).normalize()


def version_a(e: dict, date=None) -> dict | None:
    """Version en vigueur à cette date (aujourd'hui par défaut) ; None tant que rien n'a été publié pour cette date."""
    j = _jour(date)
    eligibles = [(v["du"], i, v) for i, v in e.get("versions", {}).items() if _jour(v["du"]) <= j]
    return {**max(eligibles, key=lambda x: (x[0], x[1]))[2], "id": max(eligibles, key=lambda x: (x[0], x[1]))[1]} if eligibles else None


def obstacles(e: dict, sites: pd.DataFrame) -> list[str]:
    """Ce qui empêche de publier l'organisation composée."""
    out = []
    if not e["meta"].get("zones_validees"):
        out.append("La répartition des zones n'est pas confirmée.")
    sans = [q["nom"] for q in e["equipes"].values() if not q["antenne"]]
    if sans:
        out.append(f"{len(sans)} équipe(s) ne sont placées dans aucune antenne.")
    if not e["equipes"]:
        out.append("Aucune équipe n'est créée.")
    return out


def publier(e: dict, source: str, du, note: str, par: str, sites: pd.DataFrame) -> tuple[dict, str, list[str]]:
    """Ajoute une version. La date d'effet ne peut pas précéder celle de la dernière version : l'historique ne se réécrit pas."""
    err = obstacles(e, sites) if source == COMPOSEE else []
    derniere = max((v["du"] for v in e.get("versions", {}).values()), default=None)
    if derniere and _jour(du) < _jour(derniere):
        err.append(f"La date d'effet doit être au plus tôt le {_jour(derniere):%d/%m/%Y}, date de la dernière version.")
    if not str(note or "").strip():
        err.append("Indiquez le motif ou la référence de la décision.")
    if err:
        return e, "", err
    n = copy.deepcopy(e)
    i = O.nouvel_id(n.setdefault("versions", {}), "V", 2)
    n["versions"][i] = {"source": source, "du": f"{_jour(du):%Y-%m-%d}", "note": " ".join(str(note).split()), "par": par,
                        "publie_le": f"{pd.Timestamp.now(tz='Africa/Douala'):%Y-%m-%d %H:%M}",
                        "antennes": copy.deepcopy(e["antennes"]) if source == COMPOSEE else {}, "zones": dict(e["zones"]) if source == COMPOSEE else {}}
    return n, i, []


def table_versions(e: dict, sites: pd.DataFrame) -> pd.DataFrame:
    """Historique, de la plus récente à la plus ancienne, avec la période de validité de chaque version."""
    cols = ["Version", "Organisation", "Du", "Au", "État", "Antennes", "Sites rattachés", "Motif", "Publiée par", "Publiée le"]
    ordre = sorted(e.get("versions", {}).items(), key=lambda x: (x[1]["du"], x[0]))
    active, lignes = (version_a(e) or {}).get("id"), []
    for k, (i, v) in enumerate(ordre):
        suivante = ordre[k + 1][1]["du"] if k + 1 < len(ordre) else None
        lignes.append({
            "Version": i, "Organisation": LIBELLES[v["source"]], "Du": pd.Timestamp(v["du"]),
            "Au": pd.Timestamp(suivante) - pd.Timedelta(days=1) if suivante and suivante != v["du"] else pd.NaT if not suivante else pd.Timestamp(v["du"]),
            "État": "En vigueur" if i == active else "À venir" if _jour(v["du"]) > _jour() else "Close",
            "Antennes": len(v["antennes"]) if v["source"] == COMPOSEE else int(sites["Antenne proposée"].nunique()),
            "Sites rattachés": int((O.rattacher(sites, v["zones"]) != "").sum()) if v["source"] == COMPOSEE else len(sites),
            "Motif": v["note"], "Publiée par": v["par"], "Publiée le": v["publie_le"]})
    return pd.DataFrame(lignes[::-1], columns=cols)


def antennes_des_sites(sites: pd.DataFrame, version: dict | None) -> pd.Series:
    """Nom de l'antenne de chaque site selon une version (celle du classeur si None)."""
    if not version or version["source"] == CLASSEUR:
        return sites["Antenne proposée"]
    noms = {i: a["nom"] for i, a in version["antennes"].items()}
    return O.rattacher(sites, version["zones"]).map(noms).fillna(O.NON_RATTACHE)


def comparer(sites: pd.DataFrame, avant: dict | None, apres: dict | None) -> pd.DataFrame:
    """Réconciliation : nombre de sites et puissance pour chaque passage « ancienne antenne → nouvelle antenne »."""
    t = pd.DataFrame({"Avant": antennes_des_sites(sites, avant).values, "Après": antennes_des_sites(sites, apres).values,
                      "kWc": pd.to_numeric(sites["Puissance (kWc)"], errors="coerce").fillna(0).values})
    g = t.groupby(["Avant", "Après"])["kWc"].agg(["size", "sum"]).reset_index()
    return g.rename(columns={"size": "Sites", "sum": "Puissance (kWc)"}).round(1).sort_values(["Avant", "Sites"], ascending=[True, False], ignore_index=True)


# ============================================================================= tables équivalentes à celles du classeur
def _lignes_equipes(e: dict, noms: dict) -> pd.DataFrame:
    lignes, rang = [], {}
    for i, q in sorted(e["equipes"].items(), key=lambda x: (noms.get(x[1]["antenne"], "~"), x[0])):
        ant = noms.get(q["antenne"], "Sans antenne")
        rang[ant] = rang.get(ant, 0) + 1
        for poste in O.POSTES:
            t = O.titulaire(e, i, poste)
            p = e["personnel"].get(t, {})
            lignes.append({"Antenne": ant, "Zone": rang[ant], "Rôle": poste, "Nom": O.nom_complet(p) if t else O.MANQUANT,
                           "Poste (fichier RH)": (p.get("fonction") or p.get("profil")) if t else "—", "Statut": "OK" if t else "MANQUE"})
    return pd.DataFrame(lignes, columns=["Antenne", "Zone", "Rôle", "Nom", "Poste (fichier RH)", "Statut"])


def _non_affectes(e: dict) -> pd.DataFrame:
    """Agents actifs sans poste d'équipe ni direction d'antenne. Comme dans le classeur, la coordination y figure avec le profil « Autre »."""
    return pd.DataFrame([{"Nom": O.nom_complet(p), "Poste (fichier RH)": p["fonction"] or p["profil"], "Profil": p["profil"] if p["profil"] in O.TERRAIN else "Autre"}
                         for i, p in e["personnel"].items() if p["statut"] == "Actif" and i not in e["affectations"]],
                        columns=["Nom", "Poste (fichier RH)", "Profil"])


def _statut(manques: int) -> str:
    return "Complète" if manques == 0 else "Critique" if manques >= 3 else "Partielle"


def _detail_antennes(e: dict, sites: pd.DataFrame, version: dict) -> pd.DataFrame:
    """Effectif recommandé : un chef par antenne et quatre agents par équipe."""
    lib = O.territoires(sites).set_index("cle")["libelle"].to_dict()
    ant = O.rattacher(sites, version["zones"])
    p = pd.to_numeric(sites["Puissance (kWc)"], errors="coerce").fillna(0.0)
    lignes = []
    for i, a in version["antennes"].items():
        nb, kwc, eq = int((ant == i).sum()), float(p[ant == i].sum()), sum(q["antenne"] == i for q in e["equipes"].values())
        effectif = 1 + 4 * eq
        lignes.append({"Antenne": a["nom"], "Type": "Annexe" if a["type"] == "Annexe" else "Principale", "Rattachée à": "—",
                       "Régions / départements couverts": ", ".join(sorted((lib.get(c, c) for c, x in version["zones"].items() if x == i), key=O.cle_alpha)),
                       "Nb sites": nb, "Puissance totale (kWc)": round(kwc, 1), "Chef + admin": 1.0, "Ingénieurs techniques": float(eq), "Techniciens": 2.0 * eq,
                       "Chauffeurs": float(eq), "Effectif total": float(effectif), "Sites par agent": nb / effectif, "% du total sites": nb / max(len(sites), 1),
                       "% de la puissance totale": kwc / (float(p.sum()) or 1.0)})
    return pd.DataFrame(lignes)


def copie(data):
    return dataclasses.replace(data, **{c.name: v.copy() for c in dataclasses.fields(data) if isinstance(v := getattr(data, c.name), pd.DataFrame)})


def nb_equipes(data) -> int:
    return len(data.grid) if data.grid is not None else 0


def est_publiee(equipes_rows) -> bool:
    """Vrai si ces équipes viennent de l'organisation publiée et non du classeur."""
    return bool(equipes_rows is not None and equipes_rows.attrs.get("referentiel"))


def appliquer(data, e: dict, version: dict | None):
    """Copie des données du classeur où antennes, équipes et tableaux de synthèse suivent la version ; `data` n'est jamais modifié."""
    if not version or version["source"] == CLASSEUR or data is None or data.sites is None or data.sites.empty:
        return data
    from .geo import attach_site_distances, compute_antenna_centroids
    noms = {i: a["nom"] for i, a in version["antennes"].items()}
    sites = data.sites.reset_index(drop=True).copy()
    detail = _detail_antennes(e, sites, version)
    sites["Antenne proposée"] = antennes_des_sites(sites, version).values
    centres = compute_antenna_centroids(sites, detail)
    sites = attach_site_distances(sites.drop(columns=["Distance au centre antenne (km)"], errors="ignore"), centres)[list(data.sites.columns)]
    rep = data.repartition
    if rep is not None and not rep.empty:
        ordre = [c for c in rep.columns]
        rep = sites.sort_values(["Antenne proposée", "Région", "Département", "Nom du site"], kind="stable", ignore_index=True)[ordre]

    eq, libres = _lignes_equipes(e, noms), _non_affectes(e)
    eq.attrs["referentiel"] = version["id"]
    profil = eq["Rôle"].map(O.POSTES)
    manque, n_eq = eq["Statut"] == "MANQUE", len(e["equipes"])
    dispo = {p: int((libres["Profil"] == p).sum()) for p in O.TERRAIN}
    besoin = pd.DataFrame([{"Profil": p, f"Besoin ({n_eq} équipes)": q * n_eq, "Présent": int((~manque & (profil == p)).sum()),
                            "Manque": int((manque & (profil == p)).sum()), "Disponible (non affecté)": dispo[p]} for p, q in O.PAR_EQUIPE.items()])
    besoin.loc[len(besoin)] = ["TOTAL", *besoin.iloc[:, 1:].sum().tolist()]

    grille, plan, reste = [], [], dict(dispo)
    for (ant, z), g in eq.groupby(["Antenne", "Zone"], sort=False):
        nb = int((g["Statut"] == "MANQUE").sum())
        grille.append({"Équipe (antenne — zone)": f"{ant} — Z{z}", **{r: "OK" if s == "OK" else "—" for r, s in zip(g["Rôle"], g["Statut"])}, "Statut équipe": _statut(nb)})
        plan.append((nb, f"{ant} — Z{z}", sorted(g.loc[g["Statut"] == "MANQUE", "Rôle"].map(O.POSTES))))
    lignes = []
    for rang, (nb, nom, manques) in enumerate(sorted(plan, key=lambda x: -x[0]), 1):
        textes = []
        for p in dict.fromkeys(manques):
            n = manques.count(p)
            pris = min(n, reste[p])
            reste[p] -= pris
            textes += ([f"affecter {pris} {p.lower()}(s) disponible(s)"] if pris else []) + ([f"recruter {n - pris} {p.lower()}(s), aucun n'étant disponible"] if n > pris else [])
        lignes.append({"Rang": rang, "Équipe (antenne — zone)": nom, "Postes manquants": nb, "Profils manquants": ", ".join(dict.fromkeys(manques)) or "—",
                       "Recommandation": (" ; ".join(textes) + ".").capitalize() if textes else "Équipe complète — aucune action requise."})
    rh = []
    for ant, g in eq.assign(p=profil).groupby("Antenne", sort=False):
        m = {p: int(((g["p"] == p) & (g["Statut"] == "MANQUE")).sum()) for p in O.TERRAIN}
        couvre = detail.loc[detail["Antenne"] == ant, "Régions / départements couverts"]
        rh.append({"Antenne (nomenclature RH)": ant, "Région (hypothèse)": couvre.iloc[0] if len(couvre) else "—", **{f"{p} manquant": v for p, v in m.items()},
                   "Total manques": sum(m.values()), "Postes pourvus": f"{len(g) - sum(m.values())}/{len(g)}"})
    rh = pd.DataFrame(rh)
    rh.loc[len(rh)] = [f"TOTAL ({len(noms)} antennes / {n_eq} équipes)", None, *rh.iloc[:, 2:6].sum().tolist(), None]

    b = besoin.set_index("Profil")
    col = f"Besoin ({n_eq} équipes)"
    effectif = float(detail["Effectif total"].sum())
    return dataclasses.replace(
        data, sites=sites, repartition=rep, antennes_detail=detail, antenna_centroids=centres, equipes_rows=eq, unassigned=libres, visites_mensuelles=None,
        grid=pd.DataFrame(grille), action_plan=pd.DataFrame(lignes), profil_table=besoin, rh_table=rh, solar_table=None,
        kpis_solar={**data.kpis_solar, "ANTENNES RÉSEAU SOLAIRE": len(noms), "EFFECTIF RECOMMANDÉ (total)": int(effectif), "SITES / AGENT (moy.)": len(sites) / max(effectif, 1)},
        kpis_rh={"ÉQUIPES CONSTITUÉES": n_eq, "POSTES POURVUS / REQUIS": f"{int((~manque).sum())} / {len(eq)}", "TOTAL MANQUES": int(manque.sum()),
                 "PERSONNEL DISPONIBLE (non affecté)": len(libres), "MANQUE INGÉNIEURS": f"{b.at['Ingénieur', 'Manque']} / {b.at['Ingénieur', col]}",
                 "MANQUE TECH. / CHAUFF.": f"{b.at['Technicien', 'Manque']} / {b.at['Technicien', col]}   —   {b.at['Chauffeur', 'Manque']} / {b.at['Chauffeur', col]}"})


# ============================================================================= pages qui ont leur propre liste de sites
def remplacer_antennes(d: pd.DataFrame, cible: str, sites: pd.DataFrame, *, phase: str = "", numero: str = "", nom: str = "", region: str = "", departement: str = "") -> pd.DataFrame:
    """Réécrit la colonne d'antenne d'une autre liste : par (phase, n°) si elle les porte, sinon par (nom, région, département).
    Une ligne sans correspondance garde sa valeur."""
    if phase:
        cle_s = sites["Phase"].astype(str) + "|" + pd.to_numeric(sites["N°"], errors="coerce").map("{:g}".format)
        cle_d = d[phase].astype(str) + "|" + pd.to_numeric(d[numero], errors="coerce").map("{:g}".format)
    else:
        cle_s = sites["Nom du site"].map(O.k) + "|" + sites["Région"].map(O.k) + "|" + sites["Département"].map(O.k)
        cle_d = d[nom].map(O.k) + "|" + d[region].map(O.k) + "|" + d[departement].map(O.k)
    table = dict(zip(cle_s, sites["Antenne proposée"]))
    return d.assign(**{cible: cle_d.map(table).fillna(d[cible])})
