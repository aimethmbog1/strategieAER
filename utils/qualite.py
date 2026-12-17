"""Statut et date de chaque chiffre important, audits enregistrés, et contrôles automatiques de cohérence.

Statut = comment le chiffre est obtenu :
  Mesuré   relevé, compté ou enregistré par un système ou un inventaire ;
  Estimé   calculé avec au moins une hypothèse ;
  Simulé   projection de ce qui pourrait arriver.
« Audité » ne remplace pas le statut : c'est une validation signée, rattachée à une version précise des données. Si les données changent ensuite,
l'audit est affiché « à refaire »."""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd
import streamlit as st

from . import organisation as O
from .storage import charger, mettre_a_jour, session_ou_stockage, versions

RACINE = Path(__file__).resolve().parent.parent
MESURE, ESTIME, SIMULE = "Mesuré", "Estimé", "Simulé"
COULEURS = {MESURE: "green", ESTIME: "orange", SIMULE: "violet"}
REGISTRE = "qualite_audits"
COLS_AUDIT = ["indicateur", "par", "le", "reference", "etat_source"]

CLASSEUR = ("classeur_principal", "data.xlsx")
RECHARGES = ("recharges_datacenter", "data/recharges_datacenter.xlsx")
COMPTEURS = ("tableau_compteurs_classeur", "data/tableau_de_bord_compteurs_AER.xlsx")
JOURNAUX = ("gmao_defauts", "data/gmao_journaux.xlsx")
# clé : (indicateur, statut, préfixe de page, sources [(registre, fichier de départ)], méthode, limites)
CATALOGUE = {
    "sites": ("Sites et puissance installée", MESURE, "2_", [CLASSEUR], "Inventaire des sites du classeur de l'AER.",
              "Puissance prévue à l'installation. L'application ne vérifie pas la puissance réellement disponible."),
    "distances": ("Distance des sites à leur antenne", ESTIME, "1_", [CLASSEUR, ("rh_organisation", "")], "Distance à vol d'oiseau jusqu'au centre des sites de l'antenne.",
                  "Ce n'est ni la distance par la route, ni la distance jusqu'au siège réel de l'antenne."),
    "equipes": ("Équipes et postes pourvus", MESURE, "3_", [("rh_organisation", ""), CLASSEUR], "Affectations enregistrées dans l'application.",
                "Dépend de la mise à jour des affectations par les utilisateurs."),
    "effectif": ("Effectif recommandé par antenne", ESTIME, "2_", [CLASSEUR, ("rh_organisation", "")], "Règle de dimensionnement : agents par équipe et par antenne.",
                 "Règle de gestion, sans mesure de la charge de travail réelle."),
    "recettes_dc": ("Recettes mensuelles du Data Center", MESURE, "21_", [RECHARGES], "Recharges prépayées relevées dans le Meter Data System, par mois.",
                    "Montant encaissé, non rapproché de la comptabilité. Les mois mal saisis sont signalés par les contrôles."),
    "abonnes": ("Compteurs par phase, site et antenne", ESTIME, "27_", [COMPTEURS], "Export Holley, rattaché aux sites par l'adresse saisie.",
                "Le nombre de compteurs est compté ; leur site est déduit de l'adresse. Un compteur enregistré n'est pas forcément actif."),
    "realisation": ("Taux d'activité et de réalisation des recettes", ESTIME, "18_", [("ventes_register", ""), ("parametres_pages", "")],
                    "Compteurs ayant acheté ÷ parc de référence ou potentiel, saisis à la main.", "Le résultat dépend directement des deux références saisies."),
    "recettes_sim": ("Recettes simulées par phase", SIMULE, "28_", [RECHARGES, COMPTEURS, ("parametres_pages", "")], "Abonnés × prix moyen de recharge, par mois.",
                     "Le prix moyen est le même pour toutes les phases : les recettes réelles par phase ne sont pas connues."),
    "besoins_rh": ("Besoins futurs en personnel", SIMULE, "29_", [CLASSEUR, ("rh_organisation", ""), ("parametres_pages", "")], "Règles par équipe, antenne, site ou nombre d'abonnés.",
                   "Les règles viennent des réglages de la page ; plusieurs n'ont pas été validées."),
    "paie": ("Masse salariale", ESTIME, "13_", [("paie_registre", "")], "Barème de paie appliqué à la catégorie et à l'échelon de chaque agent.",
             "Calcul théorique, à rapprocher des bulletins réels."),
    "budget": ("Budget et exécution", MESURE, "16_", [("budget_register", "data/budget_sdmse_2027.csv")], "Montants saisis dans le suivi budgétaire.",
               "Saisie interne, non rapprochée des engagements officiels."),
    "charges": ("Charges d'exploitation", ESTIME, "55_", [("charges_personnel", ""), ("charges_missions", ""), ("charges_carburant", ""), ("charges_marches", ""), ("charges_autres", "")],
                "Dépenses saisies par année ; personnel chiffré par le barème de paie. Les années futures sont une projection.",
                "Ne contient que ce qui est saisi, non rapproché de la comptabilité. Le barème de paie actuel est appliqué aussi aux années passées."),
    "maintenance": ("Défauts et état des centrales", MESURE, "23_", [JOURNAUX, ("gmao_statuts", "data/gmao_journaux.xlsx"), ("gmao_bi", "")],
                    "Journaux de maintenance et bons d'intervention.", "Ne compte que ce qui est déclaré : un site sans déclaration peut être en panne."),
}


# ============================================================================= sources et dates
@st.cache_data(show_spinner=False)
def _empreinte_fichier(chemin: str, _mtime: float) -> str:
    return hashlib.sha1(Path(chemin).read_bytes()).hexdigest()[:12]


def sources(cle: str) -> pd.DataFrame:
    """Sources d'un indicateur : où elles sont lues, depuis quand, et leur version."""
    from .storage import REGISTRES
    v, lignes = versions(), []
    for nom, fichier in CATALOGUE[cle][3]:
        f = RACINE / fichier if fichier else None
        if nom in v:
            lignes.append((REGISTRES[nom], "Base de données", pd.Timestamp(v[nom][0]), v[nom][1], v[nom][0]))
        elif f is not None and f.exists():
            lignes.append((REGISTRES[nom], "Fichier de départ livré avec l'application", pd.NaT, "", _empreinte_fichier(str(f), f.stat().st_mtime)))
        else:
            lignes.append((REGISTRES[nom], "Aucune donnée", pd.NaT, "", ""))
    return pd.DataFrame(lignes, columns=["Source", "Lue dans", "Mise à jour", "Par", "Version"])


def etat_source(cle: str) -> str:
    return "|".join(sources(cle)["Version"])


def _vide() -> pd.DataFrame:
    return pd.DataFrame(columns=COLS_AUDIT)


def audits() -> pd.DataFrame:
    return session_ou_stockage(REGISTRE, _vide)


def audit(cle: str) -> dict | None:
    a = audits()
    a = a[a["indicateur"] == cle]
    return None if a.empty else {**a.iloc[-1].to_dict(), "a_jour": a.iloc[-1]["etat_source"] == etat_source(cle)}


def signer(cle: str, par: str, reference: str) -> str:
    """Enregistre un audit sur la version actuelle des données ; renvoie un message d'erreur ou une chaîne vide."""
    if not str(reference or "").strip():
        return "Indiquez la référence du document d'audit (rapport, procès-verbal, date)."
    if not str(par or "").strip():
        return "Indiquez le nom de la personne qui a fait l'audit."
    n = pd.DataFrame([[cle, " ".join(par.split()), f"{pd.Timestamp.now(tz='Africa/Douala'):%Y-%m-%d %H:%M}", " ".join(reference.split()), etat_source(cle)]], columns=COLS_AUDIT)
    a = audits()
    ok = mettre_a_jour(REGISTRE, n if a.empty else pd.concat([a, n], ignore_index=True), f"audit : {CATALOGUE[cle][0]}")
    return "" if ok else "L'audit n'a pas été enregistré."


def tableau_indicateurs() -> pd.DataFrame:
    lignes = []
    for cle, (lib, statut, _page, _s, methode, limites) in CATALOGUE.items():
        s, a = sources(cle), audit(cle)
        base = s[s["Lue dans"] == "Base de données"]
        lignes.append({"Indicateur": lib, "Statut": statut, "Audit": "Non audité" if a is None else "Audité" if a["a_jour"] else "À refaire",
                       "Dernière mise à jour": base["Mise à jour"].max() if len(base) else pd.NaT, "Méthode": methode, "Limites": limites,
                       "Sources": " ; ".join(f"{x} ({y.lower()})" for x, y in zip(s["Source"], s["Lue dans"]))})
    return pd.DataFrame(lignes)


def bandeau(*cles: str) -> None:
    """Une ligne sous le titre de la page : statut, date et audit des chiffres affichés. Ne bloque jamais la page."""
    for cle in cles:
        try:
            lib, statut, _p, _s, methode, limites = CATALOGUE[cle]
            s, a = sources(cle), audit(cle)
            d = s.loc[s["Lue dans"] == "Base de données", "Mise à jour"].max()
            quand = f"données enregistrées le {d:%d/%m/%Y}" if pd.notna(d) else "données livrées avec l'application, jamais remplacées" if s["Version"].ne("").any() else "aucune donnée enregistrée"
            aud = "" if a is None else f" · :blue-badge[Audité le {pd.Timestamp(a['le']):%d/%m/%Y}]" if a["a_jour"] else " · :red-badge[Audit à refaire : données modifiées depuis]"
            st.markdown(f":{COULEURS[statut]}-badge[{statut}] **{lib}** · {quand}{aud}", help=f"{methode} {limites}")
        except Exception:  # noqa: BLE001
            continue


# ============================================================================= contrôles automatiques
OK, ALERTE, INFO = "✅ Conforme", "⚠️ À vérifier", "ℹ️ À savoir"


def _n(x, d=0) -> str:
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def variantes(sites: pd.DataFrame) -> pd.DataFrame:
    """Orthographes différentes d'un même nom dans la même région. Rien n'est fusionné : la liste est à valider."""
    lignes = []
    for col in ("Département", "Arrondissement"):
        g = sites.assign(_k=sites[col].map(O.k)).groupby(["Région", "_k"])[col]
        for (region, _), x in g:
            c = x.value_counts()
            if len(c) > 1:
                lignes.append({"Niveau": col, "Région": region, "Orthographes trouvées": ", ".join(f"{a} ({b})" for a, b in c.items()), "La plus fréquente": c.index[0], "Sites": int(c.sum())})
    return pd.DataFrame(lignes, columns=["Niveau", "Région", "Orthographes trouvées", "La plus fréquente", "Sites"])


def controler(data, classeur_compteurs=None, recharges=None, parc_reference: float | None = None, organisation: dict | None = None) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    """(un contrôle par ligne, détails à corriger). Fonction pure : les sources absentes sont signalées, pas devinées."""
    L, D = [], {}

    def add(domaine, controle, ok, constat, detail=None, info=False):
        L.append({"Domaine": domaine, "Contrôle": controle, "Résultat": OK if ok else INFO if info else ALERTE, "Constat": constat})
        if detail is not None and len(detail) and not ok:
            D[controle] = detail.reset_index(drop=True)

    s = data.sites
    p = pd.to_numeric(s["Puissance (kWc)"], errors="coerce")
    ecart = [f"{nom} : {n}" for nom, n in (("tableau de bord", data.kpis_solar.get("SITES INSTALLÉS")), ("répartition", None if data.repartition is None else len(data.repartition)),
                                           ("compteurs", None if classeur_compteurs is None else len(classeur_compteurs.sites))) if n is not None and int(n) != len(s)]
    add("Parc solaire", "Même nombre de sites partout", not ecart, f"{len(s)} sites dans toutes les sources." if not ecart else f"{len(s)} sites dans la liste, mais " + ", ".join(ecart) + ".")
    total = data.kpis_solar.get("PUISSANCE TOTALE (kWc)")
    ok = total is not None and abs(float(total) - p.sum()) < 0.5
    add("Parc solaire", "La puissance totale est la somme des sites", ok, f"Somme des sites : {_n(p.sum(), 1)} kWc ; total affiché : {'—' if total is None else _n(float(total), 1)} kWc.")
    dbl = s[s.duplicated(["Phase", "N°"], keep=False) | s.assign(a=s["Nom du site"].map(O.k), b=s["Arrondissement"].map(O.k)).duplicated(["Phase", "a", "b"], keep=False)]
    add("Parc solaire", "Aucun site en double", dbl.empty, "Aucun doublon de numéro, ni de nom dans le même arrondissement et la même phase." if dbl.empty else
        f"{len(dbl)} lignes se ressemblent (même numéro, ou même nom dans le même arrondissement et la même phase).",
        dbl[["Phase", "N°", "Nom du site", "Région", "Arrondissement", "Puissance (kWc)"]])
    memes = s[s["Nom du site"].map(O.k).duplicated(keep=False)].sort_values("Nom du site")
    add("Parc solaire", "Noms de sites uniques", memes.empty, "Chaque nom est unique." if memes.empty else f"{memes['Nom du site'].map(O.k).nunique()} nom(s) portés par plusieurs sites distincts : toujours préciser la phase et le numéro.",
        memes[["Phase", "N°", "Nom du site", "Région", "Arrondissement", "Puissance (kWc)"]], info=True)
    lat, lon = pd.to_numeric(s["Latitude (N)"], errors="coerce"), pd.to_numeric(s["Longitude (E)"], errors="coerce")
    hors = s[~(lat.between(1.6, 13.1) & lon.between(8.4, 16.3)) | p.isna() | (p <= 0)]
    add("Parc solaire", "Coordonnées et puissance plausibles", hors.empty, "Tous les points sont dans les limites du Cameroun et toutes les puissances sont positives." if hors.empty else f"{len(hors)} site(s) à corriger.",
        hors[["Phase", "N°", "Nom du site", "Région", "Puissance (kWc)", "Latitude (N)", "Longitude (E)"]])
    from .tranches import NON_PRECISEE, tranche_des_sites
    t = tranche_des_sites(s)
    sans = s[(s["Phase"] == "Phase 3") & (t == NON_PRECISEE)]
    add("Parc solaire", "Chaque site de la Phase 3 a sa tranche", sans.empty, " ; ".join(f"{k} : {n}" for k, n in t[t != ""].value_counts().sort_index().items()) + "." +
        (f" {len(sans)} site(s) sans tranche." if len(sans) else ""), sans[["Phase", "N°", "Nom du site", "Région"]])
    var = variantes(s)
    add("Parc solaire", "Une seule orthographe par département et arrondissement", var.empty, "Aucune variante." if var.empty else f"{len(var)} nom(s) écrits de plusieurs façons. À valider avant toute correction.", var)

    if classeur_compteurs is None:
        add("Compteurs", "Classeur des compteurs", False, "Aucun classeur disponible : les contrôles des compteurs n'ont pas été faits.")
    else:
        c = classeur_compteurs.compteurs
        sans_n = ~c["N° compteur"].astype(str).str.contains(r"\d")
        add("Compteurs", "Chaque compteur a un numéro", not sans_n.any(), "Tous les numéros sont renseignés." if not sans_n.any() else f"{int(sans_n.sum())} compteur(s) sans numéro valable.",
            c.loc[sans_n, ["Localité", "Phase", "Région", "Adresse saisie", "Statut"]])
        d = c[~sans_n & c["N° compteur"].duplicated(keep=False)]
        add("Compteurs", "Aucun numéro de compteur en double", d.empty, f"{_n(len(c))} compteurs." if d.empty else f"{len(d)} lignes partagent un numéro avec une autre, sur {_n(len(c))}.",
            d[["N° compteur", "Localité", "Phase", "Région", "Statut"]].sort_values("N° compteur"))
        libres = int(c["N° site"].isna().sum())
        add("Compteurs", "Compteurs rattachés à un site", libres == 0, f"{_n(libres)} compteurs sur {_n(len(c))} ({_n(100 * libres / max(len(c), 1), 1)} %) n'ont pas de site.")
        vides = classeur_compteurs.sites.merge(c.groupby(["Phase", "N° site"]).size().rename("n").reset_index(), left_on=["Phase", "N°"], right_on=["Phase", "N° site"], how="left")
        vides = vides[vides["n"].isna()]
        add("Compteurs", "Sites sans aucun compteur", vides.empty, f"{len(vides)} site(s) sans compteur rattaché : pas encore posé, ou adresse mal saisie.", vides[["Phase", "N°", "Site", "Région", "kWc"]], info=True)
        if parc_reference:
            e = abs(parc_reference - len(c)) / max(len(c), 1)
            add("Compteurs", "Parc de référence des recettes cohérent", e < 0.05, f"La page « Recettes et abonnés » utilise {_n(parc_reference)} compteurs ; l'export Holley en compte {_n(len(c))}."
                + ("" if e < 0.05 else " Précisez ce que mesure chaque chiffre (installés, enregistrés, actifs) : les taux en dépendent."))
    if recharges is None or recharges.empty:
        add("Recettes", "Recharges mensuelles", False, "Aucune recharge disponible : les contrôles des recettes n'ont pas été faits.")
    else:
        from .simulateur_recettes import mois_fiables
        r = recharges[recharges["recettes"].fillna(0) > 0]
        _f, ec = mois_fiables(r)
        ec = ec[ec["motif"] != "mois en cours"]
        add("Recettes", "Mois correctement saisis", ec.empty, "Aucun mois douteux." if ec.empty else f"{len(ec)} mois douteux, écarté(s) des moyennes du simulateur mais compté(s) dans les totaux.",
            ec.rename(columns={"libelle": "Mois", "recettes": "Recettes (FCFA)", "motif": "Motif"})[["Mois", "Recettes (FCFA)", "Motif"]])
        m = r["mois"].dt.to_period("M")
        trous = [str(x) for x in pd.period_range(m.min(), m.max(), freq="M") if x not in set(m)]
        add("Recettes", "Aucun mois manquant", not trous, f"De {m.min()} à {m.max()}, tous les mois sont présents." if not trous else "Mois absents : " + ", ".join(trous) + ".")
    if organisation:
        from . import referentiel as R
        flou = [O.nom_complet(x) for x in organisation["personnel"].values() if x["profil"] == O.A_PRECISER and x["statut"] == "Actif"]
        add("Personnel", "Chaque agent a un profil", not flou, "Tous les profils sont renseignés." if not flou else f"{len(flou)} agent(s) au profil à préciser.", pd.DataFrame({"Agent": flou}))
        vus, paires = set(), []
        for i, x in organisation["personnel"].items():
            for k in (k for liste in O.homonymes(organisation, x["nom"], x["prenom"], i) for k in liste if frozenset((i, k)) not in vus):
                vus.add(frozenset((i, k)))
                paires.append({"Agent": O.nom_complet(x), "Ressemble à": O.nom_complet(organisation["personnel"][k])})
        add("Personnel", "Aucun agent en double", not paires, "Aucun nom proche." if not paires else f"{len(paires)} paire(s) de noms très proches : est-ce la même personne ?", pd.DataFrame(paires))
        add("Antennes", "Un seul découpage en antennes", R.version_a(organisation) is not None and R.version_a(organisation)["source"] == R.COMPOSEE,
            "La nouvelle organisation est appliquée à toutes les pages." if (R.version_a(organisation) or {}).get("source") == R.COMPOSEE else
            "Les pages utilisent encore le classeur, dont les équipes et les sites n'ont pas les mêmes antennes. Publiez la nouvelle organisation pour y mettre fin.")
    return pd.DataFrame(L), D
