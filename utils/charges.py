"""Charges d'exploitation : personnel, missions, carburant, marchés et bons de commande, autres charges (calculs purs, sauf `lire`/`sauver`).

Une charge est rattachée à une année. Un marché peut être étalé sur plusieurs années et compté pour une partie seulement.
Le coût du personnel vient du moteur de paie de l'application (utils/paie_moteur.py) : aucune règle de salaire n'est recopiée ici."""
from __future__ import annotations

import io

import pandas as pd

from . import organisation as O
from .paie_moteur import Agent, calculer_paie
from .storage import mettre_a_jour, session_ou_stockage

PERSONNEL, MISSIONS, CARBURANT, MARCHES, AUTRES = "Personnel", "Missions", "Carburant", "Marchés et bons de commande", "Autres charges"
NATURES = [PERSONNEL, MISSIONS, CARBURANT, MARCHES, AUTRES]
PREVU, ENGAGE, PAYE, ANNULE = "Prévu", "Engagé", "Payé", "Annulé"
STATUTS = [PREVU, ENGAGE, PAYE, ANNULE]
REEL, FUTUR = "Réel", "Prévision"
SANS_ACTIVITE = "Non précisée"
TYPES_MARCHE = ["Marché", "Lettre-commande", "Bon de commande", "Contrat", "Autre"]
ACTIVITES_DEPART = ["Maintenance des centrales", "Gestion des compteurs et des abonnés", "Supervision et Data Center", "Approvisionnement des sites",
                    "Contrôle et suivi de terrain", "Administration et support"]
# Hypothèses du simulateur des besoins en personnel (catégorie, palier) : à confirmer avec la DRH.
HYPOTHESES = {"Ingénieur": (10, "Aucun"), "Technicien": (7, "Aucun"), "Chauffeur": (3, "Aucun"), O.CHEF: (10, "P2")}

REGISTRES = {PERSONNEL: "charges_personnel", MISSIONS: "charges_missions", CARBURANT: "charges_carburant", MARCHES: "charges_marches", AUTRES: "charges_autres"}
COLS = {
    PERSONNEL: ["Nom", "Fonction", "Nombre", "Année d'accès", "Mois d'accès", "Année de sortie", "Temps consacré (%)", "Activité", "Antenne",
                "Catégorie", "Échelon", "Palier", "Coût mensuel saisi (FCFA)"],
    MISSIONS: ["Année", "Objet", "Activité", "Antenne", "Agents", "Jours", "Taux par agent et par jour (FCFA)", "Transport et autres frais (FCFA)",
               "Montant total saisi (FCFA)", "Statut", "Origine"],
    CARBURANT: ["Année", "Objet", "Activité", "Antenne", "Litres", "Prix du litre (FCFA)", "Montant total saisi (FCFA)", "Statut", "Origine"],
    MARCHES: ["Année", "Type", "Référence", "Objet", "Titulaire", "Activité", "Montant TTC (FCFA)", "Part exploitation (%)", "Durée (années)", "Statut", "Origine"],
    AUTRES: ["Année", "Objet", "Activité", "Montant total saisi (FCFA)", "Statut", "Origine"],
}
DEFAUTS = {"Nombre": 1, "Mois d'accès": 1, "Temps consacré (%)": 100, "Échelon": "A", "Palier": "Aucun", "Part exploitation (%)": 100, "Durée (années)": 1,
           "Statut": PAYE, "Type": "Marché"}
TEXTES = {"Nom", "Fonction", "Activité", "Antenne", "Échelon", "Palier", "Objet", "Type", "Référence", "Titulaire", "Statut", "Origine"}
COL_LIGNES = ["Année", "Nature", "Activité", "Antenne", "Libellé", "Statut", "Montant"]


# ----------------------------------------------------------------------------- registres
def normaliser(nature: str, d: pd.DataFrame | None) -> pd.DataFrame:
    """Colonnes et types attendus ; les lignes entièrement vides sont retirées, les valeurs usuelles complétées."""
    d = pd.DataFrame() if d is None else d
    d = d.reindex(columns=COLS[nature]).copy().reset_index(drop=True)
    for c in d.columns:
        if c in TEXTES:
            d[c] = d[c].map(lambda v: "" if pd.isna(v) else str(v).strip()).astype(object)
        else:
            d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    saisies = [c for c in d.columns if c not in DEFAUTS]
    d = d[d[saisies].apply(lambda s: s.ne("") & s.notna()).any(axis=1)].reset_index(drop=True) if len(d) else d
    for c, v in DEFAUTS.items():
        if c in d.columns:
            d[c] = d[c].where(d[c].notna() & d[c].ne(""), v)
    return d


def lire(nature: str) -> pd.DataFrame:
    return normaliser(nature, session_ou_stockage(REGISTRES[nature], lambda: normaliser(nature, None)))


def sauver(nature: str, d: pd.DataFrame, detail: str = "") -> bool:
    d = normaliser(nature, d)
    return mettre_a_jour(REGISTRES[nature], d, detail or f"{len(d)} ligne(s)")


# ----------------------------------------------------------------------------- personnel
def cout_annuel(cat: int, echelon: str, palier: str, P: dict, mois: int = 12, treizieme: bool = True) -> float:
    """Coût employeur pour `mois` mois de présence dans l'année ; 13e mois au prorata, calculé par le moteur de paie."""
    a = dict(categorie=int(cat), echelon=str(echelon), poste=str(palier))
    u = calculer_paie(Agent(**a), P)["cout_employeur"]
    t = calculer_paie(Agent(**a, treizieme_ce_mois="Oui", mois_presence=mois), P)["cout_employeur"] - u if treizieme else 0.0
    return mois * u + t


def chiffrer_personnel(pers: pd.DataFrame, P: dict, paie: pd.DataFrame | None = None, hypotheses: bool = True) -> pd.DataFrame:
    """Ajoute la base de calcul de chaque ligne. Ordre : coût saisi, catégorie saisie, registre de paie (même nom), hypothèse par fonction."""
    connus = {}
    if paie is not None and len(paie):
        for _, r in paie[paie["Catégorie"].notna()].iterrows():
            connus.setdefault(O.k(r["Nom"]), (int(r["Catégorie"]), str(r["Échelon"]), str(r["Palier"])))
    d, bases = pers.copy(), []
    for _, r in d.iterrows():
        b = None
        if pd.notna(r["Coût mensuel saisi (FCFA)"]):
            b = ("Coût saisi", None, None, None)
        elif pd.notna(r["Catégorie"]):
            b = ("Catégorie saisie", int(r["Catégorie"]), r["Échelon"] or "A", r["Palier"] or "Aucun")
        elif r["Nom"] and O.k(r["Nom"]) in connus:
            b = ("Registre de paie", *connus[O.k(r["Nom"])])
        elif hypotheses and r["Fonction"] in HYPOTHESES:
            b = ("Hypothèse par fonction", HYPOTHESES[r["Fonction"]][0], "A", HYPOTHESES[r["Fonction"]][1])
        if b and b[1] is not None and not (1 <= b[1] <= 12 and b[2] in P["ECHELONS"] and b[3] in P["PALIERS"]):
            b = None
        bases.append(b or ("Non chiffré", None, None, None))
    d[["Base du coût", "_cat", "_ech", "_pal"]] = pd.DataFrame(bases, index=d.index, columns=["a", "b", "c", "e"], dtype=object)
    return d


def mois_presents(r, annee: int) -> int:
    """Mois passés au projet dans l'année ; l'année de sortie est comptée en entier."""
    acces = r["Année d'accès"]
    if pd.isna(acces) or annee < acces or (pd.notna(r["Année de sortie"]) and annee > r["Année de sortie"]):
        return 0
    return 13 - int(min(max(r["Mois d'accès"], 1), 12)) if annee == acces else 12


def lignes_personnel(chiffre: pd.DataFrame, annees: list[int], P: dict, *, treizieme: bool = True, derniere: int | None = None, hausse: float = 0.0) -> pd.DataFrame:
    """Une ligne par agent et par année de présence. `hausse` s'applique aux années après `derniere`."""
    out, memo = [], {}
    for _, r in chiffre.iterrows():
        for a in annees:
            m = mois_presents(r, a)
            if not m:
                continue
            if r["Base du coût"] == "Coût saisi":
                c = m * r["Coût mensuel saisi (FCFA)"]
            elif r["Base du coût"] == "Non chiffré":
                c = float("nan")
            else:
                cle = (r["_cat"], r["_ech"], r["_pal"], m)
                if cle not in memo:
                    memo[cle] = cout_annuel(*cle[:3], P, m, treizieme)
                c = memo[cle]
            part = r["Nombre"] * r["Temps consacré (%)"] / 100
            futur = derniere is not None and a > derniere
            out.append((a, PERSONNEL, r["Activité"] or SANS_ACTIVITE, r["Antenne"], r["Nom"] or r["Fonction"], FUTUR if futur else REEL,
                        c * part * ((1 + hausse) ** (a - derniere) if futur else 1), r["Nombre"], part * m / 12, r["Fonction"], r["Base du coût"]))
    return pd.DataFrame(out, columns=COL_LIGNES + ["Agents", "Équivalent temps plein", "Fonction", "Base du coût"])


# ----------------------------------------------------------------------------- dépenses
def montant(nature: str, d: pd.DataFrame) -> pd.Series:
    """Montant retenu par ligne : le total saisi s'il existe, sinon le calcul ; vide si rien ne permet de chiffrer."""
    if nature == MARCHES:
        return d["Montant TTC (FCFA)"] * d["Part exploitation (%)"] / 100
    saisi = d["Montant total saisi (FCFA)"]
    if nature == MISSIONS:
        sejour = d["Agents"] * d["Jours"] * d["Taux par agent et par jour (FCFA)"]
        frais = d["Transport et autres frais (FCFA)"]
        partiel = d[["Agents", "Jours", "Taux par agent et par jour (FCFA)"]].notna().any(axis=1) & sejour.isna()  # séjour à moitié saisi : non chiffré
        calcul = sejour.fillna(0).add(frais.fillna(0)).where((sejour.notna() | frais.notna()) & ~partiel)
    elif nature == CARBURANT:
        calcul = d["Litres"] * d["Prix du litre (FCFA)"]
    else:
        calcul = saisi
    return saisi.where(saisi.notna(), calcul)


def lignes_depenses(nature: str, d: pd.DataFrame) -> pd.DataFrame:
    """Une ligne par année. Un marché de plusieurs années est réparti à parts égales à partir de son année. Les lignes annulées ou sans année sont exclues."""
    if d.empty:
        return pd.DataFrame(columns=COL_LIGNES)
    d = d.assign(_m=montant(nature, d))
    d = d[(d["Statut"] != ANNULE) & d["Année"].notna()]
    out = []
    for _, r in d.iterrows():
        n = max(int(r["Durée (années)"]), 1) if nature == MARCHES else 1
        lib = " — ".join(x for x in (r.get("Référence", ""), r["Objet"]) if x) or nature
        out += [(int(r["Année"]) + i, nature, r["Activité"] or SANS_ACTIVITE, r.get("Antenne", ""), lib, r["Statut"], r["_m"] / n) for i in range(n)]
    return pd.DataFrame(out, columns=COL_LIGNES)


def anomalies(registres: dict[str, pd.DataFrame], chiffre: pd.DataFrame) -> pd.DataFrame:
    """Lignes qui ne comptent pas, ou pas comme attendu, dans le total."""
    out = []
    for i, r in chiffre.iterrows():
        nom = r["Nom"] or r["Fonction"] or f"ligne {i + 1}"
        if pd.isna(r["Année d'accès"]):
            out.append((PERSONNEL, nom, "année d'accès manquante : agent non compté"))
        elif pd.notna(r["Année de sortie"]) and r["Année de sortie"] < r["Année d'accès"]:
            out.append((PERSONNEL, nom, "sortie avant l'accès : agent non compté"))
        if r["Base du coût"] == "Non chiffré":
            out.append((PERSONNEL, nom, "ni coût, ni catégorie : compté dans l'effectif mais à 0 F"))
    noms = chiffre["Nom"].map(O.k)
    for nom in sorted(chiffre.loc[noms.ne("") & noms.duplicated(keep=False), "Nom"].unique()):
        out.append((PERSONNEL, nom, "présent plusieurs fois : à vérifier"))
    for nat, d in registres.items():
        if nat == PERSONNEL or d.empty:
            continue
        m = montant(nat, d)
        for i, r in d.iterrows():
            lib = r["Objet"] or r.get("Référence", "") or f"ligne {i + 1}"
            if pd.isna(r["Année"]):
                out.append((nat, lib, "année manquante : ligne non comptée"))
            if pd.isna(m[i]) and r["Statut"] != ANNULE:
                out.append((nat, lib, "montant manquant ou incomplet : ligne comptée à 0 F"))
        if nat == MARCHES:
            ref = d["Référence"].map(O.k)
            for x in d.loc[ref.ne("") & ref.duplicated(keep=False), "Référence"].unique():
                out.append((nat, x, "référence utilisée plusieurs fois : risque de double compte"))
    return pd.DataFrame(out, columns=["Rubrique", "Ligne", "À corriger"])


# ----------------------------------------------------------------------------- simulation
METHODES = ["Le plus élevé des deux", "Tendance", "Lignes saisies"]
MOTEURS = ["Rien", "Effectif", "Nombre de sites"]


def depenses_reelles(lignes: pd.DataFrame, derniere: int) -> pd.DataFrame:
    """Dépenses engagées ou payées jusqu'à la dernière année connue ; les lignes seulement prévues n'y comptent pas."""
    return lignes[(lignes["Année"] <= derniere) & lignes["Statut"].isin([ENGAGE, PAYE])]


def reference(lignes: pd.DataFrame, nature: str, derniere: int, n: int) -> float:
    """Moyenne annuelle des dépenses réelles sur les `n` dernières années, sans remonter avant la première année saisie."""
    r = depenses_reelles(lignes[lignes["Nature"] == nature], derniere)
    if r.empty:
        return 0.0
    debut = max(derniere - n + 1, int(r["Année"].min()))
    return float(r.loc[r["Année"] >= debut, "Montant"].sum() / (derniere - debut + 1))


def simuler(pers: pd.DataFrame, lignes: pd.DataFrame, annees: list[int], derniere: int, regles: dict[str, dict], sites: dict[int, float]) -> pd.DataFrame:
    """Charge par année et par nature. Après `derniere` : tendance = base × (1 + hausse)^n × évolution du volume (effectif ou sites)."""
    etp = pers.groupby("Année")["Équivalent temps plein"].sum() if len(pers) else pd.Series(dtype=float)
    out = []
    for a in annees:
        reel = a <= derniere
        p = pers[pers["Année"] == a] if len(pers) else pers
        out.append((a, PERSONNEL, float(p["Montant"].sum()) if len(p) else 0.0, REEL if reel else FUTUR))
        for nat in NATURES[1:]:
            L = lignes[(lignes["Nature"] == nat) & (lignes["Année"] == a)]
            if reel:
                v = depenses_reelles(L, derniere)["Montant"].sum()
            else:
                g = regles.get(nat, {})
                volume = 1.0
                if g.get("moteur") == MOTEURS[1] and etp.get(derniere, 0) > 0:
                    volume = etp.get(a, 0) / etp[derniere]
                elif g.get("moteur") == MOTEURS[2] and sites.get(derniere, 0) > 0:
                    volume = sites[a] / sites[derniere]
                tendance = g.get("base", 0.0) * (1 + g.get("hausse", 0.0)) ** (a - derniere) * volume
                saisi = L["Montant"].sum()
                v = {"Tendance": tendance, "Lignes saisies": saisi}.get(g.get("methode"), max(tendance, saisi))
            out.append((a, nat, float(v), REEL if reel else FUTUR))
    return pd.DataFrame(out, columns=["Année", "Nature", "Montant", "Type"])


# ----------------------------------------------------------------------------- reprise de données déjà dans l'application
def agents_de_l_organisation(e: dict, deja: pd.DataFrame) -> pd.DataFrame:
    """Agents actifs absents de la liste. L'année d'accès reste vide : l'application ne la connaît pas."""
    pris, out = set(deja["Nom"].map(O.k)), []
    for i, p in e["personnel"].items():
        if p["statut"] != "Actif" or O.k(O.nom_complet(p)) in pris:
            continue
        a = e["affectations"].get(i, {})
        ant = a.get("antenne") or e["equipes"].get(a.get("equipe"), {}).get("antenne", "")
        out.append({"Nom": O.nom_complet(p), "Fonction": p["profil"], "Antenne": e["antennes"].get(ant, {}).get("nom", "")})
    return normaliser(PERSONNEL, pd.DataFrame(out))


def depuis_vehicules(journal: pd.DataFrame | None) -> dict[str, pd.DataFrame]:
    """Pleins, puis entretien et pannes du parc automobile : un total par véhicule et par année."""
    if journal is None or journal.empty:
        return {}
    j = journal.assign(Année=pd.to_datetime(journal["Date"], errors="coerce").dt.year, m=pd.to_numeric(journal["Coût (FCFA)"], errors="coerce"),
                       litres=pd.to_numeric(journal["Quantité carburant (L)"], errors="coerce")).dropna(subset=["Année"])
    plein, res = j["Type d'événement"] == "Plein de carburant", {}
    for nat, g in ((CARBURANT, j[plein]), (AUTRES, j[~plein & j["m"].notna()])):
        if len(g):
            t = g.groupby(["Année", "ID véhicule"], as_index=False).agg(m=("m", lambda s: s.sum(min_count=1)), litres=("litres", lambda s: s.sum(min_count=1)))
            res[nat] = normaliser(nat, pd.DataFrame({"Année": t["Année"], "Objet": ("Carburant " if nat == CARBURANT else "Entretien ") + t["ID véhicule"].astype(str),
                                                     "Litres": t["litres"], "Montant total saisi (FCFA)": t["m"], "Statut": PAYE, "Origine": "Parc automobile"}))
    return res


def depuis_gmao(achats: pd.DataFrame | None, bi: pd.DataFrame | None) -> dict[str, pd.DataFrame]:
    """Commandes de pièces et prestataires des bons d'intervention. La main-d'œuvre interne est exclue : elle est déjà dans le personnel."""
    out = []
    if achats is not None and len(achats):
        a = achats[achats["statut"].isin(["Commandée", "Reçue"])]
        out += [{"Année": d.year, "Type": "Bon de commande", "Référence": str(i), "Objet": o, "Titulaire": f, "Montant TTC (FCFA)": m}
                for d, i, o, f, m in zip(pd.to_datetime(a["date"]), a["id"], a["designation"], a["fournisseur"], a["montant"]) if pd.notna(d)]
    if bi is not None and len(bi):
        b = bi[(pd.to_numeric(bi["cout_presta"], errors="coerce") > 0) & (bi["statut"] != "Annulé")]
        dates = pd.to_datetime(b["date_fin"]).fillna(pd.to_datetime(b["date_creation"]))
        out += [{"Année": d.year, "Type": "Autre", "Référence": str(i), "Objet": f"Prestataire — {s}", "Titulaire": f, "Montant TTC (FCFA)": m}
                for d, i, s, f, m in zip(dates, b["id"], b["site"], b["prestataire"], b["cout_presta"]) if pd.notna(d)]
    return {MARCHES: normaliser(MARCHES, pd.DataFrame(out).assign(Statut=ENGAGE, Origine="GMAO", Activité=ACTIVITES_DEPART[0]))} if out else {}


def depuis_budget(b: pd.DataFrame | None) -> dict[str, pd.DataFrame]:
    """Lignes de fonctionnement du suivi budgétaire, au statut « Prévu ». L'investissement n'est pas une charge d'exploitation."""
    if b is None or b.empty:
        return {}
    b = b.assign(m=pd.to_numeric(b["Montant prévu (FCFA)"], errors="coerce"))
    b = b[(b["F/I"] == "F") & (b["m"] > 0)]
    ne = b["Nature économique"].astype(str).str.strip()
    nat = ne.map(lambda x: CARBURANT if O.k(x).startswith("carburant") else MISSIONS if O.k(x) == "fraisdemission" else AUTRES)
    act = b["Activité"].astype(str).str.replace(r"^Activité \d+ : ", "", regex=True)
    t = pd.DataFrame({"Année": b["Exercice"], "Objet": ne + " — " + b["Tâche"].astype(str), "Activité": act, "Montant total saisi (FCFA)": b["m"], "Statut": PREVU, "Origine": "Suivi budgétaire"})
    return {n: normaliser(n, t[nat == n]) for n in (MISSIONS, CARBURANT, AUTRES) if (nat == n).any()}


def reprendre(actuel: pd.DataFrame, nature: str, nouvelles: pd.DataFrame) -> pd.DataFrame:
    """Remplace les lignes de la même origine : reprendre deux fois la même source ne double rien."""
    return normaliser(nature, pd.concat([actuel[~actuel["Origine"].isin(set(nouvelles["Origine"]))], nouvelles], ignore_index=True))


# ----------------------------------------------------------------------------- Excel
def classeur(registres: dict[str, pd.DataFrame]) -> bytes:
    """Classeur de saisie, à remplir puis à réimporter (une feuille par rubrique)."""
    b = io.BytesIO()
    with pd.ExcelWriter(b, engine="openpyxl") as xw:
        for nat in NATURES:
            registres[nat].to_excel(xw, sheet_name=nat, index=False)
            f = xw.sheets[nat]
            f.freeze_panes = "A2"
            for cell in f[1]:
                f.column_dimensions[cell.column_letter].width = max(14, min(len(str(cell.value)) + 3, 38))
    return b.getvalue()


def importer(contenu: bytes) -> tuple[dict[str, pd.DataFrame], list[str]]:
    """(lignes par rubrique, remarques). Une feuille absente n'est pas touchée ; une feuille sans colonne reconnue est refusée."""
    x = pd.ExcelFile(io.BytesIO(contenu))
    res, notes = {}, []
    for nat in NATURES:
        if nat not in x.sheet_names:
            notes.append(f"Feuille « {nat} » absente : rubrique inchangée.")
            continue
        d = x.parse(nat, dtype={c: str for c in TEXTES})  # une référence « 007 » reste « 007 »
        d.columns = [str(c).strip() for c in d.columns]
        manque = [c for c in COLS[nat] if c not in d.columns and c != "Origine"]
        if len(manque) >= len(COLS[nat]) - 2:
            notes.append(f"Feuille « {nat} » : colonnes non reconnues, rubrique inchangée.")
            continue
        if manque:
            notes.append(f"Feuille « {nat} » : colonnes absentes, laissées vides : {', '.join(manque)}.")
        for c in set(COLS[nat]) & set(d.columns) - TEXTES:
            mauvais = int((d[c].notna() & pd.to_numeric(d[c], errors="coerce").isna()).sum())
            if mauvais:
                notes.append(f"Feuille « {nat} », colonne « {c} » : {mauvais} valeur(s) non numérique(s) ignorée(s).")
        res[nat] = normaliser(nat, d)
    return res, notes
