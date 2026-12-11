"""Moteur d'analyse des exports « HistoryData » du SmartLogger Huawei (centrales solaires hybrides AER).

Aucune dépendance à Streamlit : tout est testable hors de l'application (tests/test_pv_perf.py).

Contenu de l'archive (SmartLogger V300, menu Maintenance › Exporter les données) :
  perfmg_hour/day/month/year.csv  énergies par appareil et par signal (format long)
  alarmg_major/minor/warning.csv  alarmes (début, fin, appareil, ID Huawei)
  grid_adjust_run_log.csv         redémarrages et consignes de puissance active/réactive
  usrmg_user_log.csv              opérations des utilisateurs (mises sous tension, black start, mises à jour…)
  BlackBox_*.zip                  enregistrements binaires propriétaires (seulement inventoriés)

Bilan physique d'un site hors réseau (vérifié sur les exports AER : écarts nuls à 1e-14 kWh) :
  SmartLogger « Rendement Énergie »                  = onduleurs PV + sortie du PCS
  SmartLogger « Alimentation fournie par le réseau » = entrée du PCS (charge de la batterie depuis le bus AC)
  ⇒ consommation du bus AC (calculée) = PV + sortie PCS − entrée PCS
Le libellé « Alimentation fournie par le réseau » est trompeur sur un site isolé : ce n'est ni un réseau public,
ni la consommation des ménages, mais l'énergie que le PCS prélève sur le bus AC pour charger la batterie.

Conventions (pour ne jamais diviser par un nombre de jours faux) :
  - l'heure « h » couvre [h:00, h+1:00[ ; une énergie horaire en kWh est aussi la puissance moyenne de l'heure en kW ;
  - un jour est « complet » s'il compte au moins `HEURES_JOUR_COMPLET` heures renseignées pour les signaux clés ;
  - toutes les moyennes journalières portent sur les jours complets seulement, et le nombre de jours est affiché.
"""
from __future__ import annotations

import io
import math
import re
import zipfile
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

HEURES_JOUR_COMPLET = 22
VALEURS_VIDES = {"Aucune donnée", "No data", "N/A", "NA", "--", "-", "", "nan", "None"}

# --------------------------------------------------------------------------------------------- signaux
# Synonymes des noms de signaux (exports en français et en anglais)
_SIG = {
    "rendement": ["rendement énergie", "rendement energie", "energy yield", "yield", "rendement"],
    "reseau": ["alimentation fournie par le réseau", "alimentation fournie par le reseau", "supply from grid",
               "energy from grid", "grid supply", "power supply from grid"],
    "charge": ["énergie chargée", "energie chargee", "charge energy", "charged energy", "charging energy"],
    "decharge": ["énergie déchargée", "energie dechargee", "discharge energy", "discharged energy",
                 "discharging energy"],
    "injection": ["énergie injectée", "energie injectee", "feed-in energy", "exported energy", "feed-in to grid"],
    "consommation": ["consommation", "consumption", "énergie consommée", "energie consommee", "consumed energy"],
}

LIBELLES = {
    "pv": "Production PV (sortie onduleurs)",
    "pcs_in": "Entrée PCS — charge depuis le bus AC",
    "pcs_out": "Sortie PCS — décharge vers le bus AC",
    "ess_ch": "Énergie chargée (batterie, côté DC)",
    "ess_dis": "Énergie déchargée (batterie, côté DC)",
    "sl_yield": "SmartLogger — « Rendement Énergie »",
    "sl_grid": "SmartLogger — « Alimentation fournie par le réseau »",
    "inv_grid": "Onduleur — « Alimentation fournie par le réseau »",
    "conso": "Consommation du bus AC (calculée)",
    "pv_direct": "PV consommé directement",
    "conso_mesuree": "Consommation mesurée (compteur)",
}
NATURE = {  # mesuré / calculé / estimé
    "pv": "mesuré", "pcs_in": "mesuré", "pcs_out": "mesuré", "ess_ch": "mesuré", "ess_dis": "mesuré",
    "sl_yield": "mesuré", "sl_grid": "mesuré", "inv_grid": "mesuré", "conso_mesuree": "mesuré",
    "conso": "calculé", "pv_direct": "calculé",
}


def type_appareil(nom: str) -> str:
    n = nom.lower()
    if n.startswith("smartlogger") or n.startswith("logger"):
        return "logger"
    if n.startswith("pcs"):
        return "pcs"
    if n.startswith("ess") or "/esu" in n or "/cmu" in n:
        return "ess"
    if n.startswith("inverter") or n.startswith("sun2000") or "onduleur" in n:
        return "onduleur"
    if "meter" in n or "compteur" in n or n.startswith("dtsu"):
        return "compteur"
    return "autre"


def famille_signal(signal: str) -> str | None:
    s = signal.strip().lower()
    for fam, syns in _SIG.items():
        if s in syns:
            return fam
    for fam, syns in _SIG.items():
        if any(x in s for x in syns):
            return fam
    return None


# --------------------------------------------------------------------------------------------- lecture
def _lire_csv(contenu: bytes) -> pd.DataFrame:
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            texte = contenu.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover
        texte = contenu.decode("utf-8", errors="replace")
    sep = ";" if texte[:500].count(";") > texte[:500].count(",") else ","
    df = pd.read_csv(io.StringIO(texte), sep=sep, dtype=str, skipinitialspace=True, keep_default_na=False)
    df.columns = [str(c).strip().lstrip("﻿") for c in df.columns]
    df = df[[c for c in df.columns if c and not c.startswith("Unnamed")]]
    for c in df.columns:
        df[c] = df[c].astype(str).str.replace("\t", "", regex=False).str.strip()
    return df


def _col(df: pd.DataFrame, *cands: str) -> str | None:
    low = {c.lower(): c for c in df.columns}
    for c in cands:
        if c.lower() in low:
            return low[c.lower()]
    for c in cands:
        for k, v in low.items():
            if c.lower() in k:
                return v
    return None


def _num(s: pd.Series) -> pd.Series:
    s = s.astype(str).str.strip()
    s = s.where(~s.isin(VALEURS_VIDES))
    return pd.to_numeric(s.str.replace(",", ".", regex=False).str.replace(" ", "", regex=False), errors="coerce")


def _dates(s: pd.Series) -> pd.Series:
    return pd.to_datetime(s.astype(str).str.strip(), errors="coerce", format="mixed")


def lire_perf(df: pd.DataFrame, granularite: str) -> tuple[pd.DataFrame, dict]:
    """Fichier perfmg_* → format long (t, appareil, type, signal, famille, unite, valeur) + statistiques."""
    c_app, c_t = _col(df, "Appareil", "Device"), _col(df, "Heure début statistique", "Start time", "Statistical")
    c_sig, c_val = _col(df, "Nom du signal", "Signal name", "Signal"), _col(df, "Valeur", "Value")
    c_u = _col(df, "Unité", "Unit")
    if not all([c_app, c_t, c_sig, c_val]):
        raise ValueError(f"colonnes attendues absentes ({list(df.columns)})")
    out = pd.DataFrame({
        "t": _dates(df[c_t]), "appareil": df[c_app].str.strip(), "signal": df[c_sig].str.strip(),
        "unite": df[c_u].str.strip() if c_u else "", "brut": df[c_val], "valeur": _num(df[c_val]),
    })
    stats = {"lignes": len(out), "sans_donnee": int(out["valeur"].isna().sum()), "dates_invalides": int(out["t"].isna().sum())}
    out = out.dropna(subset=["t"])
    # Doublons : le SmartLogger écrit parfois deux lignes pour la même heure (une valeur + « Aucune donnée ») ;
    # on garde la valeur numérique (le maximum si deux valeurs diffèrent, écart signalé).
    num = out.dropna(subset=["valeur"])
    cle = ["t", "appareil", "signal"]
    g = num.groupby(cle, as_index=False).agg(valeur=("valeur", "max"), vmin=("valeur", "min"), n=("valeur", "size"),
                                             unite=("unite", "first"))
    stats["doublons"] = int(out.duplicated(cle).sum())
    stats["doublons_divergents"] = int(((g["n"] > 1) & ((g["valeur"] - g["vmin"]).abs() > 1e-6)).sum())
    g["type"] = g["appareil"].map(type_appareil)
    g["famille"] = g["signal"].map(famille_signal)
    g["granularite"] = granularite
    # kWh → MWh éventuels : tout ramener en kWh
    mwh = g["unite"].str.lower().eq("mwh")
    g.loc[mwh, "valeur"] *= 1000
    g.loc[mwh, "unite"] = "kWh"
    return g.drop(columns=["vmin", "n"]), stats


def lire_alarmes(df: pd.DataFrame, fichier: str) -> pd.DataFrame:
    c = {k: _col(df, *v) for k, v in {
        "gravite": ("Gravité", "Severity"), "appareil": ("Appareil", "Device"), "nom": ("Nom d'alarme", "Alarm name"),
        "id": ("ID alarme", "Alarm ID"), "debut": ("Date déb. alarme", "Generated", "Start"),
        "fin": ("Heure de fin", "Cleared", "End"), "motif": ("ID motif", "Cause ID", "Reason ID"),
        "armoire": ("Armoire", "Cabinet")}.items()}
    if df.empty or not c["nom"]:
        return pd.DataFrame(columns=["gravite", "appareil", "nom", "id", "debut", "fin", "motif", "armoire", "fichier"])
    a = pd.DataFrame({k: (df[v] if v else "") for k, v in c.items()})
    a["debut"], a["fin"] = _dates(a["debut"]), _dates(a["fin"])
    a["id"] = pd.to_numeric(a["id"], errors="coerce").astype("Int64")
    a["fichier"] = fichier
    if (a["gravite"] == "").all():
        a["gravite"] = {"major": "Majeur", "minor": "Mineur", "warning": "Avertissement", "critical": "Critique"}.get(
            next((k for k in ("major", "minor", "warning", "critical") if k in fichier), ""), "?")
    return a


def lire_run_log(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=["t", "type", "mode", "source", "contenu"])
    return pd.DataFrame({
        "t": _dates(df[_col(df, "Heure", "Time")]), "type": df[_col(df, "Type de planification", "Type")] if _col(df, "Type de planification", "Type") else "",
        "mode": df[_col(df, "Mode de planification", "Mode")] if _col(df, "Mode de planification", "Mode") else "",
        "source": df[_col(df, "Source", "Trigger")] if _col(df, "Source", "Trigger") else "",
        "contenu": df[_col(df, "Contenu", "Content")]}).dropna(subset=["t"]).sort_values("t")


_CATEGORIES_OPS = [
    ("Black start", r"black start|black startup"),
    ("Mise hors tension", r"power off|mise hors tension"),
    ("Mise sous tension", r"power on|mise sous tension"),
    ("Réinitialisation d'alarme", r"reset alarm"),
    ("Mise à jour logicielle", r"upgrade|upload file|package"),
    ("Export de données", r"export"),
    ("Paramétrage", r"set |setting|->|country|meter|add |delete|modify|wiring|link setting|sun2000|percent"),
    ("Connexion / session", r"login|logout|recertification"),
]


def categorie_operation(texte: str) -> str:
    t = str(texte).lower()
    for cat, motif in _CATEGORIES_OPS:
        if re.search(motif, t):
            return cat
    return "Autre"


def lire_journal_utilisateurs(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame(columns=["t", "utilisateur", "source", "operation", "categorie"])
    j = pd.DataFrame({
        "t": _dates(df[_col(df, "Heure fonct.", "Operation time", "Heure")]),
        "utilisateur": df[_col(df, "Nom d'utilisateur", "User")], "source": df[_col(df, "Source opération", "Source")],
        "operation": df[_col(df, "Paramètres", "Parameters", "Details")]})
    j["categorie"] = j["operation"].map(categorie_operation)
    return j.dropna(subset=["t"]).sort_values("t")


def inventaire_boite_noire(contenu: bytes, nom: str) -> pd.DataFrame:
    lignes = []
    try:
        with zipfile.ZipFile(io.BytesIO(contenu)) as z:
            for i in z.infolist():
                if i.is_dir():
                    continue
                m = re.search(r"Xdr_(?:([A-Z0-9]{8,})_)?(\d{14})", i.filename)
                lignes.append({"archive": nom, "fichier": i.filename, "taille_ko": round(i.file_size / 1024, 1),
                               "numero_serie": (m.group(1) if m and m.group(1) else "—"),
                               "horodatage": pd.to_datetime(m.group(2), format="%Y%m%d%H%M%S", errors="coerce") if m else pd.NaT})
    except zipfile.BadZipFile:
        lignes.append({"archive": nom, "fichier": "(archive illisible)", "taille_ko": len(contenu) / 1024,
                       "numero_serie": "—", "horodatage": pd.NaT})
    return pd.DataFrame(lignes)


# --------------------------------------------------------------------------------------------- export
@dataclass
class Export:
    fichiers: pd.DataFrame
    longs: dict[str, pd.DataFrame]            # granularité → format long
    H: pd.DataFrame                           # horaire, grille complète, colonnes canoniques
    Hdev: pd.DataFrame                        # horaire, une colonne par appareil|signal
    alarmes: pd.DataFrame
    run_log: pd.DataFrame
    journal: pd.DataFrame
    boite_noire: pd.DataFrame
    stats_lecture: dict = field(default_factory=dict)
    avertissements: list[str] = field(default_factory=list)
    disponibles: dict[str, bool] = field(default_factory=dict)
    appareils: pd.DataFrame = field(default_factory=pd.DataFrame)

    @property
    def debut(self):
        return self.H.index.min() if len(self.H) else None

    @property
    def fin(self):
        return self.H.index.max() if len(self.H) else None


def _somme_appareils(long: pd.DataFrame, typ: str, fam: str, prefere: str | None = None) -> pd.Series | None:
    x = long[(long["type"] == typ) & (long["famille"] == fam)]
    if x.empty:
        return None
    if prefere:  # ex. ESS : agrégat CMU plutôt que la somme des ESU (même énergie, éviter le double compte)
        pref = x[x["appareil"].str.contains(prefere, case=False, regex=False)]
        if not pref.empty:
            x = pref
        else:
            pref2 = x[~x["appareil"].str.contains(prefere, case=False, regex=False)]
            x = pref2
    return x.groupby("t")["valeur"].sum(min_count=1)


def _canonique(long: pd.DataFrame) -> pd.DataFrame:
    cols = {
        "pv": _somme_appareils(long, "onduleur", "rendement"),
        "inv_grid": _somme_appareils(long, "onduleur", "reseau"),
        "pcs_out": _somme_appareils(long, "pcs", "rendement"),
        "pcs_in": _somme_appareils(long, "pcs", "reseau"),
        "ess_ch": _somme_appareils(long, "ess", "charge", prefere="/CMU"),
        "ess_dis": _somme_appareils(long, "ess", "decharge", prefere="/CMU"),
        "sl_yield": _somme_appareils(long, "logger", "rendement"),
        "sl_grid": _somme_appareils(long, "logger", "reseau"),
        "conso_mesuree": _somme_appareils(long, "compteur", "consommation"),
    }
    return pd.DataFrame({k: v for k, v in cols.items() if v is not None})


def ajouter_derives(H: pd.DataFrame) -> pd.DataFrame:
    H = H.copy()
    if {"pv", "pcs_in", "pcs_out"} <= set(H.columns):
        H["conso"] = (H["pv"] + H["pcs_out"] - H["pcs_in"]).clip(lower=0)
        H["pv_direct"] = (H["pv"] - H["pcs_in"]).clip(lower=0)
    elif "pv" in H.columns and "sl_yield" in H.columns and "sl_grid" in H.columns:
        H["conso"] = (H["sl_yield"] - H["sl_grid"]).clip(lower=0)
    return H


def charger_archive(contenu: bytes, nom: str = "archive.zip") -> Export:
    """Lit une archive HistoryData (ou un CSV isolé) et construit l'objet Export."""
    fichiers, perf, alarmes, stats, avert = [], {}, [], {}, []
    run_log = journal = None
    boite = []

    def traiter(nom_f: str, data: bytes):
        nonlocal run_log, journal
        base = nom_f.split("/")[-1]
        b = base.lower()
        ligne = {"fichier": nom_f, "taille_ko": round(len(data) / 1024, 1), "contenu": "", "lignes": None}
        try:
            if b.endswith(".zip"):
                if "blackbox" in b:
                    boite.append(inventaire_boite_noire(data, base))
                    ligne["contenu"] = "Boîte noire (binaire Huawei, inventoriée)"
                else:
                    with zipfile.ZipFile(io.BytesIO(data)) as z:
                        for i in z.infolist():
                            if not i.is_dir():
                                traiter(f"{nom_f}/{i.filename}", z.read(i))
                    ligne["contenu"] = "Archive imbriquée"
            elif b.endswith(".csv"):
                df = _lire_csv(data)
                ligne["lignes"] = len(df)
                m = re.match(r"perfmg_(hour|day|month|year|5min|min5|minute)", b)
                if m:
                    gran = {"hour": "heure", "day": "jour", "month": "mois", "year": "annee"}.get(m.group(1), "5min")
                    lg, st_ = lire_perf(df, gran)
                    perf[gran] = pd.concat([perf[gran], lg]) if gran in perf else lg
                    stats[gran] = st_
                    ligne["contenu"] = f"Performances — {gran}"
                elif b.startswith("alarmg"):
                    alarmes.append(lire_alarmes(df, b))
                    ligne["contenu"] = "Alarmes"
                elif "run_log" in b or "grid_adjust" in b:
                    run_log = lire_run_log(df)
                    ligne["contenu"] = "Journal de fonctionnement (redémarrages, consignes)"
                elif "user_log" in b or "usrmg" in b:
                    journal = lire_journal_utilisateurs(df)
                    ligne["contenu"] = "Journal des opérations utilisateurs"
                else:
                    ligne["contenu"] = "CSV non reconnu (ignoré)"
            else:
                ligne["contenu"] = "Fichier non analysé"
        except Exception as exc:  # noqa: BLE001
            ligne["contenu"] = f"Erreur de lecture : {exc}"
            avert.append(f"{nom_f} : lecture impossible ({exc}).")
        fichiers.append(ligne)

    if nom.lower().endswith(".csv"):
        traiter(nom, contenu)
    else:
        try:
            with zipfile.ZipFile(io.BytesIO(contenu)) as z:
                for i in z.infolist():
                    if not i.is_dir():
                        traiter(i.filename, z.read(i))
        except zipfile.BadZipFile as exc:
            raise ValueError("Le fichier n'est pas une archive ZIP lisible.") from exc

    if "heure" not in perf:
        if "jour" in perf:
            avert.append("Pas de données horaires : les analyses horaires (profils, bridage, rendements PCS) sont indisponibles.")
        else:
            raise ValueError("Aucun fichier de performances (perfmg_hour.csv / perfmg_day.csv) dans l'archive.")

    lh = perf.get("heure", pd.DataFrame(columns=["t", "appareil", "signal", "valeur", "unite", "type", "famille"]))
    if len(lh):
        H = _canonique(lh)
        grille = pd.date_range(lh["t"].min().floor("h"), lh["t"].max().floor("h"), freq="h")
        H = H.reindex(grille)
        Hdev = lh.assign(k=lh["appareil"] + " | " + lh["signal"]).pivot_table(index="t", columns="k", values="valeur",
                                                                               aggfunc="max").reindex(grille)
    else:  # repli : journalier seulement
        lj = perf["jour"]
        H = _canonique(lj)
        H = H.reindex(pd.date_range(lj["t"].min(), lj["t"].max(), freq="D"))
        Hdev = lj.assign(k=lj["appareil"] + " | " + lj["signal"]).pivot_table(index="t", columns="k", values="valeur", aggfunc="max")
    H.index.name = "t"
    H = ajouter_derives(H)

    alarmes = [a for a in alarmes if len(a)]
    al = pd.concat(alarmes, ignore_index=True) if alarmes else lire_alarmes(pd.DataFrame(), "")
    for c in ("debut", "fin"):
        al[c] = pd.to_datetime(al[c], errors="coerce")
    if len(al):
        al["duree_min"] = (al["fin"] - al["debut"]).dt.total_seconds() / 60
        al.loc[al["duree_min"] < 0, "duree_min"] = np.nan
        al["en_cours"] = al["fin"].isna()
        al = al.sort_values("debut").reset_index(drop=True)
    else:
        al["duree_min"] = pd.Series(dtype=float)
        al["en_cours"] = pd.Series(dtype=bool)

    toutes = pd.concat(perf.values(), ignore_index=True) if perf else pd.DataFrame()
    app = (toutes.groupby(["appareil", "type"]).agg(signaux=("signal", lambda s: ", ".join(sorted(set(s)))),
                                                    premiere=("t", "min"), derniere=("t", "max")).reset_index()
           if len(toutes) else pd.DataFrame())

    dispo = {k: (k in H.columns and H[k].notna().any()) for k in LIBELLES}
    if "ess_ch" in H.columns and lh is not None and len(lh):
        esu = lh[(lh["type"] == "ess") & ~lh["appareil"].str.contains("/CMU", case=False, regex=False)]
        if len(esu) and lh["appareil"].str.contains("/CMU", case=False, regex=False).any():
            avert.append("Énergies batterie : l'agrégat CMU est retenu ; les modules ESU (mêmes énergies) ne sont pas ajoutés, "
                         "pour éviter un double compte.")
    for k in ("pv", "pcs_in", "pcs_out"):
        if not dispo.get(k):
            avert.append(f"Signal absent : {LIBELLES[k]} — certains bilans sont incomplets.")

    return Export(
        fichiers=pd.DataFrame(fichiers), longs=perf, H=H, Hdev=Hdev, alarmes=al,
        run_log=run_log if run_log is not None else lire_run_log(pd.DataFrame()),
        journal=journal if journal is not None else lire_journal_utilisateurs(pd.DataFrame()),
        boite_noire=pd.concat(boite, ignore_index=True) if boite else pd.DataFrame(
            columns=["archive", "fichier", "taille_ko", "numero_serie", "horodatage"]),
        stats_lecture=stats, avertissements=avert, disponibles=dispo, appareils=app,
    )


# --------------------------------------------------------------------------------------------- paramètres du site
@dataclass
class Site:
    nom: str = ""
    pc_kwc: float = 0.0            # puissance crête DC (référentiel AER)
    pac_kw: float = 0.0            # puissance nominale AC des onduleurs PV (0 = inconnue)
    pcs_kw: float = 0.0            # puissance nominale du PCS (0 = inconnue)
    batterie_kwh: float = 0.0      # capacité nominale du stockage (0 = inconnue)
    lat: float = 4.0
    lon: float = 11.5
    fuseau_h: float = 1.0          # heure locale du SmartLogger (Cameroun : UTC+1)
    pr_ref: float = 0.80           # ratio de performance de référence pour le modèle ciel clair
    productible_ref: float = 0.0   # kWh/kWc/j de référence (PVGIS…) saisi par l'utilisateur (0 = non renseigné)
    indice_ciel: float = 0.60      # rapport moyen irradiation réelle / ciel clair (hypothèse, réglable)
    # Fiche administrative et commerciale
    region: str = ""
    departement: str = ""
    arrondissement: str = ""
    phase: str = ""
    tranche: str = ""
    menages: int = 0               # ménages raccordés (un compteur par ménage)
    puissance_compteur_w: float = 400.0
    date_mes: str = ""             # date de mise en service saisie (AAAA-MM-JJ), vide si inconnue
    soc_min: float = 0.10          # état de charge de fin de décharge (coupure)
    soc_max: float = 0.92          # état de charge de fin de charge (hors réseau)
    tarif_fcfa: float = 0.0        # prix moyen du kWh vendu (0 = non renseigné)

    @property
    def pc_connue(self) -> bool:
        return self.pc_kwc > 0

    @property
    def puissance_souscrite_kw(self) -> float:
        return self.menages * self.puissance_compteur_w / 1000


# Latitude/longitude approximatives des chefs-lieux de région (modèle ciel clair seulement — précision suffisante :
# 1° de latitude change l'irradiation ciel clair de moins de 1 % sous ces latitudes)
COORD_REGIONS = {
    "Adamaoua": (7.32, 13.58), "Centre": (3.87, 11.52), "Est": (4.58, 13.68), "Extrême-Nord": (10.59, 14.32),
    "Littoral": (4.05, 9.70), "Nord": (9.30, 13.40), "Nord-Ouest": (5.96, 10.15), "Ouest": (5.48, 10.42),
    "Sud": (2.92, 11.15), "Sud-Ouest": (4.15, 9.24),
}


# --------------------------------------------------------------------------------------------- période
def filtrer(H: pd.DataFrame, debut=None, fin=None) -> pd.DataFrame:
    x = H
    if debut is not None:
        x = x[x.index >= pd.Timestamp(debut)]
    if fin is not None:
        x = x[x.index < pd.Timestamp(fin) + pd.Timedelta(days=1)]
    return x


def cles(H: pd.DataFrame) -> list[str]:
    return [c for c in ("pv", "pcs_in", "pcs_out", "ess_ch", "ess_dis") if c in H.columns]


def journalier(H: pd.DataFrame) -> pd.DataFrame:
    """Sommes journalières + nombre d'heures renseignées + indicateur de jour complet."""
    if H.empty:
        return pd.DataFrame()
    D = H.resample("D").sum(min_count=1)
    k = cles(H) or list(H.columns[:1])
    n = H[k].notna().resample("D").sum().min(axis=1)
    D["heures"] = n.astype(int)
    D["complet"] = D["heures"] >= HEURES_JOUR_COMPLET
    return D


def mensuel(H: pd.DataFrame) -> pd.DataFrame:
    D = journalier(H)
    if D.empty:
        return D
    num = [c for c in D.columns if c not in ("heures", "complet")]
    M = D[num].resample("MS").sum(min_count=1)
    M["jours_complets"] = D["complet"].resample("MS").sum()
    M["jours_calendaires"] = M.index.days_in_month
    M["heures"] = D["heures"].resample("MS").sum()
    M["couverture"] = M["heures"] / (M["jours_calendaires"] * 24)
    for c in num:  # moyenne journalière sur jours complets seulement
        M[f"{c}_j"] = D.loc[D["complet"], c].resample("MS").mean()
    return M


# --------------------------------------------------------------------------------------------- qualité
def qualite(H: pd.DataFrame) -> dict:
    k = cles(H)
    if H.empty or not k:
        return {"heures_attendues": 0, "heures_presentes": 0, "couverture": 0.0, "trous": pd.DataFrame()}
    present = H[k].notna().any(axis=1)
    trous, en_trou, deb = [], False, None
    for t, p in present.items():
        if not p and not en_trou:
            en_trou, deb = True, t
        elif p and en_trou:
            trous.append((deb, t)); en_trou = False
    if en_trou:
        trous.append((deb, present.index[-1] + pd.Timedelta(hours=1)))
    tr = pd.DataFrame(trous, columns=["debut", "fin"])
    if len(tr):
        tr["duree_h"] = (tr["fin"] - tr["debut"]).dt.total_seconds() / 3600
        tr = tr.sort_values("duree_h", ascending=False).reset_index(drop=True)
    par_signal = pd.DataFrame({
        "signal": [LIBELLES.get(c, c) for c in H.columns if c in LIBELLES],
        "code": [c for c in H.columns if c in LIBELLES],
        "heures_renseignées": [int(H[c].notna().sum()) for c in H.columns if c in LIBELLES],
    })
    par_signal["couverture"] = par_signal["heures_renseignées"] / len(H)
    par_signal["nature"] = par_signal["code"].map(NATURE)
    return {"heures_attendues": len(H), "heures_presentes": int(present.sum()),
            "couverture": float(present.mean()), "trous": tr, "par_signal": par_signal}


def coherence_agregats(exp: Export) -> pd.DataFrame:
    """Compare les fichiers jour/mois/année aux sommes recalculées depuis l'horaire (même appareil, même signal)."""
    lignes = []
    lh = exp.longs.get("heure")
    if lh is None or lh.empty:
        return pd.DataFrame()
    h = lh.assign(k=lh["appareil"] + " | " + lh["signal"])
    for gran, freq in (("jour", "D"), ("mois", "MS"), ("annee", "YS")):
        lg = exp.longs.get(gran)
        if lg is None or lg.empty:
            continue
        ref = lg.assign(k=lg["appareil"] + " | " + lg["signal"]).groupby(["k", "t"])["valeur"].max()
        calc = h.groupby(["k", pd.Grouper(key="t", freq=freq)])["valeur"].sum()
        c = pd.concat({"fichier": ref, "horaire": calc}, axis=1).dropna()
        c = c[(c["fichier"] != 0) | (c["horaire"] != 0)]
        if c.empty:
            continue
        c["ecart"] = c["fichier"] - c["horaire"]
        ok = c["ecart"].abs() <= np.maximum(0.05, 0.005 * c["fichier"].abs())
        lignes.append({"granularité": gran, "comparaisons": len(c), "concordantes": int(ok.sum()),
                       "taux": ok.mean(), "écart absolu max (kWh)": float(c["ecart"].abs().max()),
                       "exemples": "; ".join(f"{k} {t:%Y-%m-%d} : {e:+.2f}" for (k, t), e in
                                             c.loc[~ok, "ecart"].head(3).items())})
    return pd.DataFrame(lignes)


def controles_bilan(H: pd.DataFrame) -> pd.DataFrame:
    """Relations physiques attendues entre signaux (doivent être nulles ou faibles)."""
    out = []

    def ajout(nom, a, b, attendu):
        m = pd.concat([a, b], axis=1).dropna()
        if m.empty:
            return
        e = (m.iloc[:, 0] - m.iloc[:, 1]).abs()
        out.append({"contrôle": nom, "heures comparées": len(m), "écart moyen (kWh/h)": e.mean(),
                    "écart max (kWh/h)": e.max(), "verdict": "conforme" if e.max() < 0.05 else "écarts", "attendu": attendu})
    if {"sl_yield", "pv", "pcs_out"} <= set(H.columns):
        ajout("SmartLogger Rendement = PV + sortie PCS", H["sl_yield"], H["pv"] + H["pcs_out"], "écart nul")
    if {"sl_grid", "pcs_in"} <= set(H.columns):
        ajout("SmartLogger « réseau » = entrée PCS", H["sl_grid"], H["pcs_in"], "écart nul (confirme que ce signal est la charge batterie)")
    if "conso" in H.columns and {"pv", "pcs_in", "pcs_out"} <= set(H.columns):
        brut = H["pv"] + H["pcs_out"] - H["pcs_in"]
        out.append({"contrôle": "Consommation calculée ≥ 0", "heures comparées": int(brut.notna().sum()),
                    "écart moyen (kWh/h)": float((-brut.clip(upper=0)).mean()), "écart max (kWh/h)": float((-brut.clip(upper=0)).max()),
                    "verdict": "conforme" if (brut < -0.05).sum() == 0 else f"{int((brut < -0.05).sum())} h négatives",
                    "attendu": "aucune heure négative"})
    if {"pcs_in", "ess_ch"} <= set(H.columns):
        m = H[["pcs_in", "ess_ch"]].dropna()
        out.append({"contrôle": "Charge DC ≤ entrée PCS (pas de création d'énergie)", "heures comparées": len(m),
                    "écart moyen (kWh/h)": float((m["ess_ch"] - m["pcs_in"]).clip(lower=0).mean()),
                    "écart max (kWh/h)": float((m["ess_ch"] - m["pcs_in"]).clip(lower=0).max()),
                    "verdict": "conforme" if ((m["ess_ch"] - m["pcs_in"]) > 0.1).sum() == 0 else
                    f"{int(((m['ess_ch'] - m['pcs_in']) > 0.1).sum())} h où la charge DC dépasse l'entrée AC",
                    "attendu": "aucune heure"})
    if {"pcs_out", "ess_dis"} <= set(H.columns):
        m = H[["pcs_out", "ess_dis"]].dropna()
        out.append({"contrôle": "Sortie PCS ≤ décharge DC", "heures comparées": len(m),
                    "écart moyen (kWh/h)": float((m["pcs_out"] - m["ess_dis"]).clip(lower=0).mean()),
                    "écart max (kWh/h)": float((m["pcs_out"] - m["ess_dis"]).clip(lower=0).max()),
                    "verdict": "conforme" if ((m["pcs_out"] - m["ess_dis"]) > 0.1).sum() == 0 else (
                        f"conforme aux arrondis près ({int(((m['pcs_out'] - m['ess_dis']) > 0.1).sum())} h, écart ≤ 0,2 kWh)"
                        if (m["pcs_out"] - m["ess_dis"]).max() <= 0.2 else
                        f"{int(((m['pcs_out'] - m['ess_dis']) > 0.1).sum())} h anormales"), "attendu": "aucune heure"})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------------------------- modèle ciel clair
def ciel_clair_kwh_par_kwc(index: pd.DatetimeIndex, lat: float, lon: float, fuseau_h: float = 1.0) -> pd.Series:
    """Énergie horaire théorique par ciel clair, en kWh par kWc (≡ kWh/m² d'irradiation globale horizontale).

    Modèle de Haurwitz (GHI = 1098·cosZ·exp(−0,057/cosZ)), intégré sur l'heure par 6 sous-pas. Plan horizontal :
    sous 2–13° N avec des modules peu inclinés, l'écart au plan des modules reste de quelques %. C'est une enveloppe
    haute (ciel parfaitement clair), pas une prévision : elle sert à repérer les heures où le soleil était
    disponible alors que l'onduleur ne produisait pas.
    """
    if len(index) == 0:
        return pd.Series(dtype=float)
    pas = np.arange(6) / 6 + 1 / 12
    t = np.asarray(index.dayofyear, dtype=float)[:, None]
    h_loc = (np.asarray(index.hour, dtype=float))[:, None] + pas[None, :]
    g = 2 * np.pi / 365 * (t - 1 + (h_loc - 12) / 24)
    decl = (0.006918 - 0.399912 * np.cos(g) + 0.070257 * np.sin(g) - 0.006758 * np.cos(2 * g)
            + 0.000907 * np.sin(2 * g) - 0.002697 * np.cos(3 * g) + 0.00148 * np.sin(3 * g))
    eqt = 229.18 * (0.000075 + 0.001868 * np.cos(g) - 0.032077 * np.sin(g) - 0.014615 * np.cos(2 * g) - 0.040849 * np.sin(2 * g))
    h_sol = h_loc + (eqt + 4 * lon - 60 * fuseau_h) / 60
    w = np.radians(15 * (h_sol - 12))
    phi = math.radians(lat)
    cosz = np.sin(phi) * np.sin(decl) + np.cos(phi) * np.cos(decl) * np.cos(w)
    cosz = np.clip(cosz, 0, None)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        ghi = np.where(cosz > 0.01, 1098 * cosz * np.exp(-0.057 / np.where(cosz > 0.01, cosz, 1)), 0.0)
    return pd.Series(ghi.mean(axis=1) / 1000, index=index)


# --------------------------------------------------------------------------------------------- classification horaire
CLASSES = {
    "nuit": "Nuit",
    "normal": "PV en charge de la batterie",
    "limite_charge": "Limitée par la puissance de charge",
    "suivi_charge": "PV réduit à la consommation (batterie pleine probable)",
    "arret_jour": "Onduleur PV arrêté en journée (batterie pleine probable)",
    "faible": "Production réduite (nuages ou redémarrage partiel)",
    "sans_donnee": "Sans donnée",
}
COULEURS_CLASSES = {
    "nuit": "#1F2A44", "normal": "#2E7D32", "limite_charge": "#2E5C99", "suivi_charge": "#C77800",
    "arret_jour": "#C00000", "faible": "#8A8A8A", "sans_donnee": "#E0E0E0",
}


def classer_heures(H: pd.DataFrame, site: Site) -> pd.DataFrame:
    """Classe chaque heure selon ce qui limite la production PV, et estime l'énergie PV non valorisée.

    Principe : sur un site isolé, le PV ne peut produire que ce que la batterie accepte + ce que les usagers
    consomment. Quand la batterie est pleine, l'onduleur réduit (« suivi de charge ») ou s'arrête. Sans SOC dans
    l'export, ces situations sont *probables* et présentées comme telles. Un arrêt qui se concentre entre 11 h et
    16 h (et pas au hasard des nuages) en est la signature.

    Énergie non valorisée (heures bridées seulement) = ciel clair × Pc × PR × indice de ciel − production.
    L'indice de ciel (irradiation réelle / ciel clair) n'est pas mesuré par le SmartLogger : c'est une hypothèse
    réglable (0,60 par défaut pour le sud forestier du Cameroun) ; la borne haute suppose un ciel parfaitement clair.
    L'« indice observé » (médiane production / ciel clair des heures où la batterie se charge) est donné pour
    information : il est biaisé vers le bas, car même en charge le PV peut être limité par l'acceptation de la batterie.
    """
    X = pd.DataFrame(index=H.index)
    cs = ciel_clair_kwh_par_kwc(H.index, site.lat, site.lon, site.fuseau_h)
    X["ciel_clair_kwc"] = cs
    pc = site.pc_kwc if site.pc_connue else float(np.nanmax([H.get("pv", pd.Series([0])).max() / 0.8, 1]))
    X["potentiel_cc"] = cs * pc * site.pr_ref
    pv = H.get("pv")
    pin = H.get("pcs_in", pd.Series(0.0, index=H.index))
    pout = H.get("pcs_out", pd.Series(0.0, index=H.index))
    if pv is None:
        X["classe"] = "sans_donnee"
        return X
    jour = cs > 0.12
    p99 = pin[pin > 0].quantile(0.99) if (pin > 0).any() else np.inf
    cl = pd.Series("normal", index=H.index, dtype=object)
    cl[~jour] = "nuit"
    seuil_arret = 0.005 * pc
    arret = jour & (cs > 0.2) & (pv <= seuil_arret) & (pout > 0.05) & (pin < 0.05)
    suivi = jour & (pv > seuil_arret) & (pin < 0.05) & (pout < 0.05)
    limite = jour & (pin >= 0.95 * p99)
    faible = jour & (pv > seuil_arret) & (pv < 0.10 * X["potentiel_cc"]) & ~suivi & ~limite
    cl[limite] = "limite_charge"
    cl[faible] = "faible"
    cl[suivi] = "suivi_charge"
    cl[arret] = "arret_jour"
    cl[pv.isna()] = "sans_donnee"
    X["classe"] = cl
    X["pv"] = pv
    libre = (cl == "normal") & (X["potentiel_cc"] > 0.2 * pc * site.pr_ref * 0.3)
    ratio = (pv / X["potentiel_cc"]).where(libre)
    kt = ratio.groupby(H.index.to_period("M")).median().clip(0.05, 1.0)
    kt_glob = float(ratio.median()) if ratio.notna().any() else 0.6
    X["indice_observe"] = H.index.to_period("M").map(kt).astype(float)
    X["indice_observe"] = X["indice_observe"].fillna(kt_glob)
    bride = cl.isin(["suivi_charge", "arret_jour"])
    X["non_valorise"] = ((X["potentiel_cc"] * site.indice_ciel) - pv).clip(lower=0).where(bride, 0.0)
    X["non_valorise_bas"] = ((X["potentiel_cc"] * X["indice_observe"]) - pv).clip(lower=0).where(bride, 0.0)
    X["non_valorise_max"] = (X["potentiel_cc"] - pv).clip(lower=0).where(bride, 0.0)
    return X


# --------------------------------------------------------------------------------------------- indicateurs
def _div(a, b):
    try:
        return float(a) / float(b) if b and not pd.isna(b) and float(b) != 0 else np.nan
    except (TypeError, ValueError):
        return np.nan


def indicateurs(H: pd.DataFrame, site: Site) -> dict:
    """Indicateurs clés d'une période (H déjà filtrée)."""
    k = {}
    if H.empty:
        return k
    D = journalier(H)
    comp = D[D["complet"]] if "complet" in D else D
    k["heures"] = len(H)
    k["heures_renseignees"] = int(H[cles(H)].notna().any(axis=1).sum()) if cles(H) else 0
    k["couverture"] = _div(k["heures_renseignees"], k["heures"])
    k["jours"] = len(D)
    k["jours_complets"] = int(D["complet"].sum()) if "complet" in D else 0
    k["debut"], k["fin"] = H.index.min(), H.index.max()
    for c in ("pv", "pcs_in", "pcs_out", "ess_ch", "ess_dis", "conso", "pv_direct", "sl_yield"):
        if c in H.columns:
            k[f"{c}_total"] = float(H[c].sum())
            k[f"{c}_jour"] = float(comp[c].mean()) if len(comp) else np.nan
            k[f"{c}_max_h"] = float(H[c].max())
    if "pv" in H.columns:
        k["pv_max_h_t"] = H["pv"].idxmax() if H["pv"].notna().any() else None
        k["pv_jour_max"] = float(comp["pv"].max()) if len(comp) else np.nan
        k["pv_jour_min"] = float(comp["pv"].min()) if len(comp) else np.nan
        k["jours_pv_nul"] = int((comp["pv"] < 0.5).sum()) if len(comp) else 0
        prod = H["pv"][H["pv"] > 0.05]
        k["pv_p50_prod"] = float(prod.median()) if len(prod) else np.nan
        k["pv_p95_prod"] = float(prod.quantile(0.95)) if len(prod) else np.nan
        k["heures_production"] = int(len(prod))
        if site.pc_connue:
            k["productible"] = k["pv_jour"] / site.pc_kwc
            k["facteur_charge"] = k["pv_jour"] / (site.pc_kwc * 24)
            k["mobilisation_max"] = k["pv_max_h"] / site.pc_kwc
            if site.productible_ref > 0:
                k["ratio_productible"] = k["productible"] / site.productible_ref
        if site.pac_kw > 0:
            k["mobilisation_ac_max"] = k["pv_max_h"] / site.pac_kw
    if "conso" in H.columns:
        c = H["conso"]
        nuit = c[(H.index.hour >= 19) | (H.index.hour < 6)]
        jour = c[(H.index.hour >= 6) & (H.index.hour < 19)]
        k["conso_pointe_h"] = float(c.max())
        k["conso_pointe_t"] = c.idxmax() if c.notna().any() else None
        k["conso_nuit_part"] = _div(nuit.sum(), c.sum())
        k["conso_nuit_moy_kw"] = float(nuit.mean()) if len(nuit) else np.nan
        k["conso_jour_moy_kw"] = float(jour.mean()) if len(jour) else np.nan
        k["conso_base_kw"] = float(c.quantile(0.05)) if c.notna().any() else np.nan
        if {"pv_direct", "pcs_out"} <= set(H.columns):
            k["part_pv_direct"] = _div(H["pv_direct"].sum(), c.sum())
            k["part_batterie"] = _div(H["pcs_out"].sum(), c.sum())
        k["taux_couverture_solaire"] = 1.0  # aucune source autre que le PV dans l'export (pas de groupe électrogène)
        if "pv" in H.columns:
            k["taux_valorisation_pv"] = _div(c.sum(), H["pv"].sum())
    if {"ess_ch", "ess_dis"} <= set(H.columns):
        k["rendement_dc"] = _div(H["ess_dis"].sum(), H["ess_ch"].sum())
        if site.batterie_kwh > 0:
            k["cycles_equivalents"] = H["ess_dis"].sum() / site.batterie_kwh
            k["cycles_par_jour"] = _div(k["cycles_equivalents"], max(k["jours_complets"], 1))
    if {"pcs_in", "ess_ch"} <= set(H.columns):
        k["rendement_pcs_charge"] = _div(H["ess_ch"].sum(), H["pcs_in"].sum())
    if {"pcs_out", "ess_dis"} <= set(H.columns):
        k["rendement_pcs_decharge"] = _div(H["pcs_out"].sum(), H["ess_dis"].sum())
    if {"pcs_in", "pcs_out"} <= set(H.columns):
        k["rendement_ac_ac"] = _div(H["pcs_out"].sum(), H["pcs_in"].sum())
    p = pertes(H)
    k.update({f"perte_{a}": b for a, b in p.items()})
    return k


def pertes(H: pd.DataFrame) -> dict:
    """Décomposition des pertes du stockage (kWh) sur la période. La variation d'état de charge entre le début et la
    fin n'est pas connue : elle est incluse dans « batterie et auxiliaires » (négligeable sur des mois, pas sur un jour)."""
    out = {}
    if {"pcs_in", "ess_ch"} <= set(H.columns):
        m = H[["pcs_in", "ess_ch"]].dropna()
        out["conversion_charge"] = float((m["pcs_in"] - m["ess_ch"]).sum())
    if {"ess_ch", "ess_dis"} <= set(H.columns):
        m = H[["ess_ch", "ess_dis"]].dropna()
        out["batterie_aux"] = float((m["ess_ch"] - m["ess_dis"]).sum())
    if {"ess_dis", "pcs_out"} <= set(H.columns):
        m = H[["ess_dis", "pcs_out"]].dropna()
        out["conversion_decharge"] = float((m["ess_dis"] - m["pcs_out"]).sum())
    return out


def veille_stockage(H: pd.DataFrame) -> pd.DataFrame:
    """Consommation propre du stockage la nuit (BMS, climatisation, PCS à vide) : décharge DC − sortie AC, par mois.
    Heures retenues : 0 h–5 h, sans charge, décharge > 0."""
    if not {"ess_dis", "pcs_out"} <= set(H.columns):
        return pd.DataFrame()
    m = H[(H.index.hour < 5) & (H.get("ess_ch", 0) < 0.05) & (H["ess_dis"] > 0.05)][["ess_dis", "pcs_out"]].dropna()
    if m.empty:
        return pd.DataFrame()
    m["veille"] = m["ess_dis"] - m["pcs_out"]
    m["rendement"] = m["pcs_out"] / m["ess_dis"]
    g = m.resample("MS").agg({"veille": "median", "pcs_out": "median", "rendement": "median"})
    g.columns = ["veille_kw", "charge_nuit_kw", "rendement_decharge"]
    g["veille_kwh_j"] = g["veille_kw"] * 24
    return g.dropna(how="all")


def courbe_rendement_pcs(H: pd.DataFrame, n_classes: int = 12) -> pd.DataFrame:
    """Rendement de décharge du PCS en fonction de la puissance délivrée (heures de décharge pure)."""
    if not {"ess_dis", "pcs_out"} <= set(H.columns):
        return pd.DataFrame()
    m = H[(H.get("ess_ch", 0) < 0.02) & (H.get("pcs_in", 0) < 0.02) & (H["ess_dis"] > 0.1)][["ess_dis", "pcs_out"]].dropna()
    if len(m) < 20:
        return pd.DataFrame()
    m["eta"] = (m["pcs_out"] / m["ess_dis"]).clip(0, 1.2)
    m["classe"] = pd.qcut(m["pcs_out"], q=min(n_classes, m["pcs_out"].nunique()), duplicates="drop")
    g = m.groupby("classe", observed=True).agg(puissance_kw=("pcs_out", "median"), rendement=("eta", "median"),
                                              p25=("eta", lambda s: s.quantile(0.25)), p75=("eta", lambda s: s.quantile(0.75)),
                                              heures=("eta", "size")).reset_index(drop=True)
    return g


def ajuster_pertes_fixes(H: pd.DataFrame) -> dict:
    """Ajuste décharge DC = a + b × sortie AC (heures de décharge pure) : a = perte fixe (kW), 1/b = rendement marginal."""
    if not {"ess_dis", "pcs_out"} <= set(H.columns):
        return {}
    m = H[(H.get("ess_ch", 0) < 0.02) & (H.get("pcs_in", 0) < 0.02) & (H["ess_dis"] > 0.1)][["ess_dis", "pcs_out"]].dropna()
    if len(m) < 30:
        return {}
    b, a = np.polyfit(m["pcs_out"], m["ess_dis"], 1)
    pred = a + b * m["pcs_out"]
    r2 = 1 - ((m["ess_dis"] - pred) ** 2).sum() / ((m["ess_dis"] - m["ess_dis"].mean()) ** 2).sum()
    return {"perte_fixe_kw": float(a), "rendement_marginal": float(1 / b) if b else np.nan, "r2": float(r2), "heures": len(m)}


def etat_charge_relatif(H: pd.DataFrame) -> pd.DataFrame:
    """Sans SOC dans l'export : énergie nette stockée depuis minuit (charge DC − décharge DC, cumul horaire).
    L'amplitude journalière (max − min) est une borne basse de l'énergie réellement cyclée dans la journée."""
    if not {"ess_ch", "ess_dis"} <= set(H.columns):
        return pd.DataFrame()
    net = (H["ess_ch"].fillna(0) - H["ess_dis"].fillna(0))
    cum = net.groupby(H.index.normalize()).cumsum()
    D = pd.DataFrame({"amplitude_kwh": cum.groupby(H.index.normalize()).max() - cum.groupby(H.index.normalize()).min().clip(upper=0),
                      "net_kwh": net.groupby(H.index.normalize()).sum()})
    D.index.name = "jour"
    return D


def profil_type(H: pd.DataFrame, colonnes: list[str], par: str = "mois") -> pd.DataFrame:
    """Moyenne par heure de la journée (kW), éventuellement par mois. Les heures sans donnée sont exclues."""
    cols = [c for c in colonnes if c in H.columns]
    if not cols:
        return pd.DataFrame()
    X = H[cols].copy()
    X["heure"] = X.index.hour
    if par == "mois":
        X["groupe"] = X.index.to_period("M").astype(str)
    elif par == "jour_semaine":
        X["groupe"] = X.index.dayofweek
    else:
        X["groupe"] = "Période"
    return X.groupby(["groupe", "heure"])[cols].mean().reset_index()


def carte_chaleur(H: pd.DataFrame, col: str) -> pd.DataFrame:
    if col not in H.columns:
        return pd.DataFrame()
    x = H[[col]].copy()
    x["date"] = x.index.date
    x["heure"] = x.index.hour
    return x.pivot_table(index="heure", columns="date", values=col, aggfunc="mean")


# --------------------------------------------------------------------------------------------- statistiques avancées
def tendance(s: pd.Series) -> dict:
    """Régression linéaire sur une série mensuelle : pente par mois, évolution relative annuelle, R²."""
    s = s.dropna()
    if len(s) < 3:
        return {}
    x = np.arange(len(s), dtype=float)
    b, a = np.polyfit(x, s.values, 1)
    pred = a + b * x
    ss = ((s.values - s.values.mean()) ** 2).sum()
    r2 = 1 - ((s.values - pred) ** 2).sum() / ss if ss > 0 else np.nan
    return {"pente_par_mois": float(b), "r2": float(r2), "moyenne": float(s.mean()),
            "evolution_annuelle": float(12 * b / s.mean()) if s.mean() else np.nan, "derniere": float(s.iloc[-1])}


def projection(s: pd.Series, mois: int = 12, derniers: int = 6) -> pd.DataFrame:
    """Projection linéaire des `derniers` mois complets, avec intervalle à ±2 écarts-types des résidus."""
    s = s.dropna().iloc[-derniers:]
    if len(s) < 3:
        return pd.DataFrame()
    x = np.arange(len(s), dtype=float)
    b, a = np.polyfit(x, s.values, 1)
    res = s.values - (a + b * x)
    sd = float(np.std(res, ddof=1)) if len(s) > 2 else 0.0
    xf = np.arange(len(s), len(s) + mois, dtype=float)
    idx = pd.date_range(s.index[-1] + pd.offsets.MonthBegin(1), periods=mois, freq="MS")
    y = a + b * xf
    return pd.DataFrame({"prevision": y, "bas": y - 2 * sd, "haut": y + 2 * sd}, index=idx)


def ruptures(s: pd.Series, n_max: int = 4, taille_min: int = 14) -> list[pd.Timestamp]:
    """Détection de ruptures de niveau (segmentation binaire, coût quadratique, pénalité BIC)."""
    y = s.dropna()
    if len(y) < 2 * taille_min:
        return []
    v = y.values.astype(float)
    sig2 = np.var(np.diff(v)) / 2 if len(v) > 2 else np.var(v)
    pen = 2 * max(sig2, 1e-9) * np.log(len(v)) * 2

    def cout(a, b):
        seg = v[a:b]
        return ((seg - seg.mean()) ** 2).sum()

    segs, coupes = [(0, len(v))], []
    for _ in range(n_max):
        meilleur = None
        for (a, b) in segs:
            if b - a < 2 * taille_min:
                continue
            base = cout(a, b)
            cs = np.cumsum(v[a:b]); cs2 = np.cumsum(v[a:b] ** 2); n = b - a
            k = np.arange(taille_min, n - taille_min)
            if len(k) == 0:
                continue
            g1 = cs2[k - 1] - cs[k - 1] ** 2 / k
            g2 = (cs2[-1] - cs2[k - 1]) - (cs[-1] - cs[k - 1]) ** 2 / (n - k)
            gain = base - (g1 + g2)
            i = int(np.argmax(gain))
            if meilleur is None or gain[i] > meilleur[0]:
                meilleur = (gain[i], a, b, a + k[i])
        if meilleur is None or meilleur[0] < pen:
            break
        _, a, b, c = meilleur
        segs.remove((a, b)); segs += [(a, c), (c, b)]
        coupes.append(y.index[c])
    return sorted(coupes)


def anomalies_journalieres(D: pd.Series, fenetre: int = 15, seuil: float = 3.5) -> pd.DataFrame:
    """Jours anormaux : écart robuste (z de la médiane glissante / MAD) au-delà du seuil."""
    s = D.dropna()
    if len(s) < fenetre:
        return pd.DataFrame()
    med = s.rolling(fenetre, center=True, min_periods=fenetre // 2).median()
    mad = (s - med).abs().rolling(fenetre, center=True, min_periods=fenetre // 2).median()
    z = 0.6745 * (s - med) / mad.replace(0, np.nan)
    out = pd.DataFrame({"valeur": s, "reference": med, "z": z})
    out = out[out["z"].abs() >= seuil].copy()
    out["sens"] = np.where(out["z"] > 0, "au-dessus", "en dessous")
    return out


# --------------------------------------------------------------------------------------------- alarmes
BASE_ALARMES = {  # ID Huawei → (explication, action recommandée). Indicatif : à confirmer avec la documentation de l'équipement.
    2032: ("Perte de la tension AC vue par l'onduleur PV (bus AC hors tension : PCS arrêté, black-out, disjoncteur).",
           "Vérifier l'état du PCS au même horodatage, les protections AC et le journal des black starts."),
    2033: ("Tension AC sous le seuil de l'onduleur (bus AC faible : surcharge du PCS, démarrage, câble).",
           "Contrôler la tension du bus AC et la charge au moment de l'alarme ; vérifier les serrages."),
    2031: ("Surtension du bus AC.", "Contrôler la régulation de tension du PCS et les réglages de l'onduleur."),
    3830: ("Défaillance du contrôle de température et d'humidité de l'armoire batterie.",
           "Inspecter la climatisation/TCU, les filtres et les capteurs ; vérifier la température des modules."),
    3849: ("Défaillance de l'évacuation d'air (ventilation d'extraction) de l'armoire batterie.",
           "Contrôler le ventilateur d'extraction, son alimentation et les grilles ; risque thermique pour les cellules."),
    3851: ("Ventilateur d'évacuation signalé défectueux.", "Tester et remplacer le ventilateur si nécessaire."),
    3839: ("Perte de communication avec le climatiseur de l'armoire.", "Vérifier le câble RS485/CAN et l'alimentation du climatiseur."),
    3843: ("Perte de communication avec le TCU (unité de contrôle thermique).", "Vérifier l'alimentation auxiliaire et la liaison du TCU."),
    3844: ("Perte de communication avec le SMU (unité de surveillance).", "Vérifier l'alimentation et la liaison du SMU."),
}


def analyse_alarmes(al: pd.DataFrame) -> dict:
    if al is None or al.empty:
        return {}
    a = al.copy()
    a["heure"] = a["debut"].dt.hour + a["debut"].dt.minute / 60
    a["jour"] = a["debut"].dt.normalize()
    top = (a.groupby(["gravite", "appareil", "nom", "id"], dropna=False)
           .agg(occurrences=("debut", "size"), premiere=("debut", "min"), derniere=("debut", "max"),
                duree_totale_h=("duree_min", lambda s: s.sum() / 60), duree_mediane_min=("duree_min", "median"),
                jours_touches=("jour", "nunique"), en_cours=("en_cours", "sum"))
           .reset_index().sort_values("occurrences", ascending=False))
    # Récurrence horaire : part des occurrences à ±20 min de l'heure modale
    rec = []
    for (nom, app), g in a.groupby(["nom", "appareil"]):
        if len(g) < 5:
            continue
        minutes = (g["debut"].dt.hour * 60 + g["debut"].dt.minute).values
        hist = np.bincount(minutes // 10, minlength=144)
        mode = int(np.argmax(np.convolve(np.r_[hist, hist[:3]], np.ones(4), "valid")[:144])) * 10 + 20
        d = np.minimum(np.abs(minutes - mode), 1440 - np.abs(minutes - mode))
        part = float((d <= 20).mean())
        rec.append({"nom": nom, "appareil": app, "occurrences": len(g), "heure_modale": f"{mode // 60:02d}:{mode % 60:02d}",
                    "part_a_heure_fixe": part, "jours": g["jour"].nunique(),
                    "recurrent": part >= 0.6 and g["jour"].nunique() >= 5})
    rec = pd.DataFrame(rec).sort_values("part_a_heure_fixe", ascending=False) if rec else pd.DataFrame()
    # Épisodes : alarmes qui démarrent à moins de 10 min les unes des autres
    a = a.sort_values("debut")
    ep = (a["debut"].diff() > pd.Timedelta(minutes=10)).cumsum()
    episodes = a.groupby(ep).agg(debut=("debut", "min"), fin=("fin", "max"), alarmes=("nom", "size"),
                                 types=("nom", lambda s: ", ".join(sorted(set(s)))),
                                 appareils=("appareil", lambda s: ", ".join(sorted(set(s))))).reset_index(drop=True)
    episodes["duree_min"] = (episodes["fin"] - episodes["debut"]).dt.total_seconds() / 60
    return {"top": top, "recurrence": rec, "episodes": episodes, "par_jour": a.groupby(["jour", "gravite"]).size().unstack(fill_value=0),
            "par_heure": a.groupby([a["debut"].dt.hour, "nom"]).size().unstack(fill_value=0)}


def redemarrages(run_log: pd.DataFrame) -> pd.DataFrame:
    if run_log is None or run_log.empty:
        return pd.DataFrame()
    r = run_log[run_log["contenu"].str.contains("reboot|redémarr", case=False, na=False)].copy()
    r["jour"] = r["t"].dt.normalize()
    return r


# --------------------------------------------------------------------------------------------- diagnostic
GRAVITES = ["Critique", "Majeure", "Modérée", "Information"]


def _fr_texte(t: str) -> str:
    """Virgule décimale française dans un texte, sans toucher aux noms d'appareils (« Net.8.128 »)."""
    t = re.sub(r"(?<=\d)\.(?=\d)", ",", t)
    return re.sub(r"Net\.(\d+),(\d+)", r"Net.\1.\2", t)


def diagnostic(exp: Export, H: pd.DataFrame, site: Site, mesures: dict | None = None) -> list[dict]:
    """Règles expertes : chaque constat porte ses preuves chiffrées, un niveau de confiance et une action."""
    R: list[dict] = []
    if H.empty:
        return R
    k = indicateurs(H, site)
    q = qualite(H)
    M = mensuel(H)
    Mc = M[M["jours_complets"] >= 20] if len(M) else M

    def ajout(domaine, gravite, titre, constat, preuves, confiance, action):
        constat, preuves = _fr_texte(constat), _fr_texte(preuves)
        R.append({"domaine": domaine, "gravite": gravite, "titre": titre, "constat": constat, "preuves": preuves,
                  "confiance": confiance, "action": action})

    # 1. Données
    if q["couverture"] < 0.98:
        tr = q["trous"]
        long_ = tr[tr["duree_h"] >= 24] if len(tr) else tr
        ajout("Données", "Majeure" if q["couverture"] < 0.9 else "Modérée", "Trous dans l'historique",
              f"{(1 - q['couverture']):.1%} des heures de la période n'ont aucune donnée.",
              f"{q['heures_attendues'] - q['heures_presentes']} h manquantes sur {q['heures_attendues']} ; "
              f"{len(long_)} interruption(s) de 24 h ou plus"
              + (f", la plus longue : {tr.iloc[0]['duree_h']:.0f} h à partir du {tr.iloc[0]['debut']:%d/%m/%Y %H:%M}" if len(tr) else "") + ".",
              "Élevée", "Rapprocher les interruptions du journal des redémarrages et des opérations ; vérifier l'alimentation "
              "et la liaison du SmartLogger. Les énergies de ces heures ne sont pas comptées.")
    if {"sl_grid", "pcs_in"} <= set(H.columns) and (H["sl_grid"] - H["pcs_in"]).abs().max() < 0.05:
        ajout("Données", "Information", "« Alimentation fournie par le réseau » = charge de la batterie",
              "Sur ce site isolé, ce signal du SmartLogger est exactement l'énergie prélevée par le PCS pour charger la batterie. "
              "Ce n'est ni un réseau public ni la consommation des ménages.",
              "Écart horaire nul entre le signal SmartLogger et l'entrée du PCS sur toute la période.", "Élevée",
              "Ne jamais présenter ce signal comme une consommation dans un rapport ; utiliser la consommation calculée.")

    # 2. Production PV et bridage
    if "pv" in H.columns and site.pc_connue and not np.isnan(k.get("productible", np.nan)):
        X = classer_heures(H, site)
        jourh = X["classe"] != "nuit"
        part_bride = X.loc[jourh, "classe"].isin(["suivi_charge", "arret_jour"]).mean()
        nv = X["non_valorise"].sum()
        if part_bride > 0.15:
            ajout("Production PV", "Majeure", "Champ PV sous-utilisé : la production est bridée par la demande",
                  f"Le PV ne produit que {k['productible']:.2f} kWh/kWc/j ; {part_bride:.0%} des heures de jour sont bridées "
                  "(batterie pleine probable : onduleur réduit ou arrêté).",
                  f"Pointe horaire {k['pv_max_h']:.1f} kWh = {k.get('mobilisation_max', np.nan):.0%} de Pc ; énergie non valorisée estimée "
                  f"≈ {nv:,.0f} kWh sur la période ({_div(nv, k['pv_total']):.0%} de la production réelle).".replace(",", " "),
                  "Moyenne (pas de SOC dans l'export)",
                  "Ce n'est pas une panne : il y a trop de PV pour la demande actuelle. Développer les usages diurnes "
                  "(moulins, pompage, froid, recharge, nouveaux abonnés), ou affecter l'excédent ; confirmer avec la courbe de SOC "
                  "(export 5 min) avant tout diagnostic matériel.")
        if site.productible_ref > 0 and k["productible"] < 0.6 * site.productible_ref and part_bride <= 0.15:
            ajout("Production PV", "Critique", "Productible très inférieur à la référence sans bridage apparent",
                  f"{k['productible']:.2f} kWh/kWc/j contre {site.productible_ref:.2f} de référence.",
                  f"Heures bridées : {part_bride:.0%} seulement.", "Moyenne",
                  "Inspection du champ (encrassement, ombrage, chaînes déconnectées, fusibles), mesures Isc/Voc par chaîne.")
        arrets = X[X["classe"] == "arret_jour"]
        if len(arrets) > 0:
            jours_a = arrets.index.normalize().nunique()
            midi = float(((arrets.index.hour >= 11) & (arrets.index.hour <= 16)).mean())
            n_jours = max(int(X.index.normalize().nunique()), 1)
            ajout("Production PV", "Majeure" if jours_a > 0.3 * n_jours else "Modérée", "Onduleur PV à l'arrêt en plein jour",
                  f"{len(arrets)} heure(s) de jour, sur {jours_a} jour(s) ({jours_a / n_jours:.0%} des jours) : PV quasi nul "
                  "alors que le soleil est disponible et que la batterie alimente le site.",
                  f"{midi:.0%} de ces heures tombent entre 11 h et 16 h, après la charge du matin : signature d'un arrêt commandé "
                  "quand la batterie est pleine (des nuages frapperaient au hasard de la journée).",
                  "Élevée" if midi > 0.7 else "Moyenne",
                  "Ce n'est pas une panne du champ. Faire vérifier la stratégie de limitation PV (SmartLogger/PCS) : un suivi "
                  "de charge progressif évite l'arrêt complet, qui fait cycler la batterie en plein jour. Confirmer avec le SOC (export 5 min).")
    if k.get("jours_pv_nul", 0) > 0:
        Dj = journalier(H)
        nuls = Dj[Dj["complet"] & (Dj["pv"] < 0.5)].index
        ajout("Production PV", "Majeure", "Jours complets sans production",
              f"{k['jours_pv_nul']} jour(s) complet(s) avec moins de 0,5 kWh de PV.",
              "Jour(s) : " + ", ".join(f"{d:%d/%m/%Y}" for d in nuls[:10]) + (" …" if len(nuls) > 10 else "") + ".",
              "Élevée", "Rapprocher des alarmes onduleur et des mises hors tension du journal des opérations.")
    if "pv" in H.columns:
        D = journalier(H)
        an = anomalies_journalieres(D.loc[D["complet"], "pv"]) if "complet" in D else pd.DataFrame()
        if len(an[an["sens"] == "en dessous"]) >= 3 if len(an) else False:
            ajout("Production PV", "Information", "Journées de production anormalement basses",
                  f"{(an['sens'] == 'en dessous').sum()} jour(s) nettement sous la médiane glissante de 15 jours.",
                  "Écart robuste |z| ≥ 3,5.", "Moyenne", "Vérifier météo locale et alarmes de ces jours (liste dans la page Production).")

    # 3. Consommation
    if "conso" in H.columns and len(Mc) >= 4:
        t = tendance(Mc["conso_j"]) if "conso_j" in Mc else {}
        if t and t.get("evolution_annuelle", 0) > 0.2 and t.get("r2", 0) > 0.5:
            ajout("Consommation", "Information", "Forte croissance de la consommation",
                  f"La consommation journalière progresse d'environ {t['pente_par_mois']:.1f} kWh/j chaque mois "
                  f"({t['evolution_annuelle']:+.0%} par an au rythme actuel).",
                  f"Régression sur {len(Mc)} mois complets, R² = {t['r2']:.2f} ; dernier mois : {t['derniere']:.1f} kWh/j.",
                  "Élevée" if t["r2"] > 0.8 else "Moyenne",
                  "Bonne nouvelle pour la valorisation du PV. Anticiper la saturation du stockage la nuit (voir projection) "
                  "et le dimensionnement du PCS en pointe.")
        if site.pcs_kw > 0 and k.get("conso_pointe_h", 0) > 0.8 * site.pcs_kw:
            ajout("Consommation", "Majeure", "Pointe de consommation proche de la puissance du PCS",
                  f"Pointe horaire {k['conso_pointe_h']:.1f} kW pour un PCS de {site.pcs_kw:.0f} kW.",
                  "Moyenne horaire : la pointe instantanée est plus élevée.", "Moyenne",
                  "Surveiller les déclenchements ; envisager délestage ou renforcement.")
    # 4. Stockage
    fx = ajuster_pertes_fixes(H)
    if fx and fx.get("perte_fixe_kw", 0) > 0.2 and "conso" in H.columns:
        veille_j = fx["perte_fixe_kw"] * 24
        part = _div(veille_j, k.get("conso_jour", np.nan))
        ajout("Stockage", "Modérée" if part < 0.25 else "Majeure", "Consommation propre du stockage élevée",
              f"Le stockage consomme environ {fx['perte_fixe_kw']:.2f} kW en permanence (≈ {veille_j:.1f} kWh/j), "
              f"soit {part:.0%} de la consommation moyenne des usagers.",
              f"Ajustement décharge DC = a + b × sortie AC sur {fx['heures']} h de décharge pure (R² = {fx['r2']:.2f}) ; "
              f"au-delà de cette perte fixe, le PCS restitue ≈ {min(fx['rendement_marginal'], 1):.0%} de l'énergie : les pertes sont "
              "presque entièrement fixes.", "Élevée" if fx["r2"] > 0.8 else "Moyenne",
              "Vérifier la consigne et le fonctionnement de la climatisation de l'armoire (alarmes CMU), "
              "le mode veille du PCS, et les auxiliaires raccordés côté DC.")
    if "rendement_dc" in k and not np.isnan(k["rendement_dc"]) and k["rendement_dc"] < 0.85:
        ajout("Stockage", "Modérée", "Rendement batterie (DC/DC) bas",
              f"Décharge/charge = {k['rendement_dc']:.1%} sur la période.",
              "Inclut la consommation des auxiliaires prélevée sur la batterie et la variation d'état de charge.", "Moyenne",
              "Comparer mois par mois (page Stockage) ; une baisse continue peut signaler un vieillissement ou un déséquilibre.")
    if {"ess_ch", "ess_dis"} <= set(H.columns) and len(Mc) >= 4:
        r = (Mc["ess_dis"] / Mc["ess_ch"]).dropna()
        t = tendance(r)
        if t and t["pente_par_mois"] < -0.005 and t["r2"] > 0.5:
            ajout("Stockage", "Modérée", "Rendement batterie en baisse régulière",
                  f"Baisse de {abs(t['pente_par_mois']):.1%} par mois.", f"R² = {t['r2']:.2f} sur {len(r)} mois.", "Moyenne",
                  "Demander l'export de l'état de santé (SOH) des modules et l'historique des températures.")
    # 5. Alarmes
    A = analyse_alarmes(exp.alarmes)
    if A:
        rec = A["recurrence"]
        if len(rec) and rec["recurrent"].any():
            r0 = rec[rec["recurrent"]]
            ajout("Alarmes", "Majeure", "Alarmes répétitives à heure fixe",
                  f"{len(r0)} type(s) d'alarme reviennent chaque nuit à la même heure : "
                  + "; ".join(f"« {r.nom} » ({r.appareil}) vers {r.heure_modale} sur {r.jours} jours" for r in r0.head(4).itertuples()) + ".",
                  "Une alarme qui revient à heure fixe pointe une cause programmée (tâche planifiée, coupure d'auxiliaire, "
                  "autotest) plutôt qu'une panne aléatoire.", "Élevée",
                  "Chercher l'événement programmé à cette heure (horloge, autotest, délestage auxiliaire) ; inspecter la ventilation "
                  "et la climatisation de l'armoire batterie : un défaut thermique accélère le vieillissement des cellules.")
        ouv = exp.alarmes["en_cours"].sum()
        if ouv:
            ajout("Alarmes", "Majeure", "Alarmes encore actives",
                  f"{int(ouv)} alarme(s) sans heure de fin à la date de l'export.", "Fichiers alarmg_*.csv.", "Élevée",
                  "Traiter ou acquitter sur site ; vérifier qu'elles ne masquent pas un défaut réel.")
    rb = redemarrages(exp.run_log)
    if len(rb):
        rbp = rb[(rb["t"] >= H.index.min()) & (rb["t"] <= H.index.max() + pd.Timedelta(hours=1))]
        par_j = rbp.groupby("jour").size()
        if (par_j >= 3).any():
            ajout("Exploitation", "Modérée", "Redémarrages en série du SmartLogger",
                  f"{int((par_j >= 3).sum())} jour(s) avec 3 redémarrages ou plus (max {int(par_j.max())} le {par_j.idxmax():%d/%m/%Y}).",
                  "Journal grid_adjust_run_log.csv.", "Élevée",
                  "Rapprocher des interventions (mises à jour, paramétrages) ; si aucune intervention, vérifier l'alimentation du logger.")
    # 6. Autonomie et raccordements
    au = autonomie(H, site, mesures=mesures)
    if au and not np.isnan(au.get("capacite_utile_kwh", np.nan)):
        borne = site.batterie_kwh <= 0 and not (mesures and mesures.get("cap100_kwh"))
        if not au["tient_la_nuit"]:
            ajout("Autonomie", "Critique", "La batterie ne tient pas la nuit",
                  f"Avec la consommation des 14 derniers jours, la batterie s'épuiserait vers {au['heure_extinction']} "
                  f"si le PV s'arrête à 17 h, avant la reprise du PV vers {au['heure_reprise_pv']} h.",
                  f"Énergie à 17 h ≈ {au['energie_depart_kwh']:.0f} kWh ; besoin de la nuit ≈ {au['besoin_nuit_dc_kwh']:.0f} kWh "
                  "(consommation + consommation propre du stockage).", "Faible" if borne else "Moyenne",
                  "Vérifier la capacité réelle et l'état de santé de la batterie ; délester les usages de nuit ; "
                  "geler les nouveaux branchements tant que la nuit n'est pas couverte.")
        elif au["autonomie_sans_soleil_j"] < 1.0:
            ajout("Autonomie", "Majeure", "Moins d'une journée d'autonomie sans soleil",
                  f"Batterie pleine, la centrale tiendrait environ {au['autonomie_pleine_h']:.0f} h sans production PV.",
                  f"Capacité utile {au['capacite_utile_kwh']:.0f} kWh ({au['source_capacite']}) ; besoin journalier "
                  f"{au['besoin_journalier_dc_kwh']:.0f} kWh.", "Faible" if borne else "Moyenne",
                  "Une journée très couverte suffit à provoquer une coupure le soir suivant : surveiller les jours de pluie, "
                  "envisager une extension du stockage si la demande continue de croître.")
        else:
            ajout("Autonomie", "Information", "Autonomie de la centrale",
                  f"Batterie pleine, environ {au['autonomie_sans_soleil_j']:.1f} jour(s) sans soleil ; si le PV s'arrête à 17 h, "
                  f"extinction prévue vers {au['heure_extinction'] or 'après 72 h'}"
                  + (f" (J+{au['jour_extinction']})" if au.get("jour_extinction") else "") + ".",
                  f"Capacité utile {au['capacite_utile_kwh']:.0f} kWh ({au['source_capacite']}) ; marge au lever du jour "
                  f"{au['marge_au_matin_kwh']:.0f} kWh.", "Faible" if borne else "Moyenne",
                  "Suivre l'évolution avec la croissance de la consommation (page Autonomie et extinction).")
        if au.get("jours_analyses") and au["jours_batterie_pleine"] < 0.6 * au["jours_analyses"]:
            ajout("Autonomie", "Modérée", "Batterie souvent pas pleine en fin de journée",
                  f"La batterie n'a atteint la pleine charge que {au['jours_batterie_pleine']} jour(s) sur {au['jours_analyses']}.",
                  "Jours sans arrêt ni réduction du PV en journée.", "Moyenne",
                  "Ces soirs-là, l'autonomie est inférieure à l'estimation « batterie pleine » : les nuits suivant un jour "
                  "couvert sont les plus exposées aux coupures.")
    if site.menages > 0:
        ca = capacite_accueil(H, site, mesures)
        if ca:
            lib = {"stockage": "le stockage de nuit", "energie_pv": "l'énergie PV", "pcs": "la puissance du PCS"}
            n_sup = ca["menages_supplementaires"]
            ajout("Consommation", "Majeure" if n_sup < 0.1 * site.menages else "Information", "Capacité d'accueil de nouveaux ménages",
                  f"Au rythme de consommation actuel, la centrale pourrait desservir environ {n_sup} ménage(s) de plus ; "
                  f"la contrainte limitante est {lib.get(ca['contrainte'], ca['contrainte'])}.",
                  "Limites : " + " ; ".join(f"{lib.get(a, a)} {b:+d}" for a, b in ca["limites"].items())
                  + f" (consommation actuelle ≈ {ca['conso_menage_j']:.2f} kWh/j par ménage).",
                  "Faible" if site.batterie_kwh <= 0 else "Moyenne",
                  "Ordre de grandeur pour planifier les extensions de réseau ; à confirmer par une étude de dimensionnement.")
    rc = raccordements(H, site)
    if len(rc) > 1:
        hausses = rc[rc["variation_pct"] > 0.08]
        if len(hausses):
            ajout("Consommation", "Information", "Dates probables de nouveaux branchements",
                  f"{len(hausses)} hausse(s) nette(s) de la consommation : "
                  + ", ".join(f"{d:%d/%m/%Y} ({v:+.0%})" for d, v in zip(hausses["debut"], hausses["variation_pct"])) + ".",
                  "Ruptures de niveau de la consommation journalière et de la pointe du soir.", "Moyenne",
                  "Rapprocher ces dates des registres de branchements et de ventes de compteurs.")
    if site.date_mes:
        ms = mise_en_service(exp)
        pp = ms.get("premiere_production")
        try:
            dm = pd.Timestamp(site.date_mes)
        except (ValueError, TypeError):
            dm = None
        if pp is not None and dm is not None and abs((pp - dm).days) > 30:
            ajout("Données", "Modérée", "Date de mise en service et données divergent",
                  f"Date saisie : {dm:%d/%m/%Y} ; première production enregistrée : {pp:%d/%m/%Y}.",
                  "Premier jour avec plus de 1 kWh de PV dans l'export.", "Moyenne",
                  "Vérifier le procès-verbal de réception, ou une réinitialisation de l'historique du SmartLogger.")
    ordre = {g: i for i, g in enumerate(GRAVITES)}
    return sorted(R, key=lambda r: ordre.get(r["gravite"], 9))


# --------------------------------------------------------------------------------------------- export Excel
def classeur_excel(exp: Export, H: pd.DataFrame, site: Site, constats: list[dict]) -> bytes:
    k = indicateurs(H, site)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as xw:
        pd.DataFrame([{"indicateur": a, "valeur": (b if not isinstance(b, pd.Timestamp) else b.strftime("%Y-%m-%d %H:%M"))}
                      for a, b in k.items()]).to_excel(xw, sheet_name="Indicateurs", index=False)
        pd.DataFrame(constats).to_excel(xw, sheet_name="Diagnostic", index=False)
        hh = H.rename(columns=LIBELLES)
        hh.index = hh.index.tz_localize(None) if hh.index.tz is not None else hh.index
        hh.to_excel(xw, sheet_name="Horaire")
        journalier(H).rename(columns=LIBELLES).to_excel(xw, sheet_name="Journalier")
        mensuel(H).rename(columns=LIBELLES).to_excel(xw, sheet_name="Mensuel")
        if len(exp.alarmes):
            exp.alarmes.to_excel(xw, sheet_name="Alarmes", index=False)
        if len(exp.journal):
            exp.journal.to_excel(xw, sheet_name="Opérations", index=False)
        if len(exp.run_log):
            exp.run_log.to_excel(xw, sheet_name="Redémarrages", index=False)
        q = qualite(H)
        if len(q["trous"]):
            q["trous"].to_excel(xw, sheet_name="Trous de données", index=False)
        pd.DataFrame([site.__dict__]).to_excel(xw, sheet_name="Fiche centrale", index=False)
        rc = raccordements(H, site)
        if len(rc):
            rc.to_excel(xw, sheet_name="Paliers de consommation", index=False)
        au = autonomie(H, site)
        if au:
            au["trajectoire"].to_excel(xw, sheet_name="Autonomie (décharge)", index=False)
            pd.DataFrame([{k_: v for k_, v in au.items() if not isinstance(v, (pd.DataFrame, pd.Series))}]).T.rename(
                columns={0: "valeur"}).astype(str).to_excel(xw, sheet_name="Autonomie (synthèse)")
    return buf.getvalue()


# --------------------------------------------------------------------------------------------- rapport Word
METHODE = [
    ("Source", "Export « HistoryData » du SmartLogger Huawei : énergies horaires par appareil (perfmg_hour.csv), "
               "alarmes, journal de fonctionnement et journal des opérations."),
    ("Production PV", "Somme des « Rendement Énergie » des onduleurs PV (sortie AC). Le côté DC du champ n'est pas mesuré."),
    ("Entrée / sortie du PCS", "« Alimentation fournie par le réseau » / « Rendement Énergie » du PCS. Sur un site isolé, "
                               "l'entrée du PCS est la charge de la batterie depuis le bus AC, pas un réseau public."),
    ("Consommation des usagers", "Calculée : PV + sortie PCS − entrée PCS (aucun compteur de consommation dans l'export)."),
    ("Moyennes journalières", "Calculées sur les jours complets (au moins 22 heures renseignées) ; le nombre de jours est indiqué. "
                              "Aucune heure manquante n'est complétée."),
    ("Puissances horaires", "Énergie de l'heure en kWh = puissance moyenne de l'heure en kW (pas un pic instantané)."),
    ("Productible", "Production moyenne journalière / Pc (kWh/kWc/j) ; facteur de charge = production / (Pc × 24 h)."),
    ("Rendements", "Batterie DC = décharge / charge ; PCS charge = charge DC / entrée AC ; PCS décharge = sortie AC / décharge DC ; "
                   "global = sortie PCS / entrée PCS. La variation d'état de charge n'est pas connue (négligeable sur des mois)."),
    ("Consommation propre du stockage", "Ajustement linéaire décharge DC = a + b × sortie AC sur les heures de décharge pure : "
                                        "a = perte permanente (kW)."),
    ("PV bridé", "Heures de jour (modèle ciel clair de Haurwitz) où le PV est quasi nul pendant que la batterie alimente le site "
                 "(arrêt) ou où rien n'entre ni ne sort du PCS (réduction à la consommation). Cause « batterie pleine » probable, "
                 "à confirmer par le SOC (export 5 minutes)."),
    ("PV non valorisé", "Heures bridées : ciel clair × Pc × PR × indice de ciel − production. L'indice de ciel est une hypothèse "
                        "réglable ; une fourchette est donnée."),
    ("Autonomie et extinction", "Capacité utile = capacité nominale × fenêtre de SOC (consignes lues dans le journal quand elles "
                                "existent) ; énergie à 17 h estimée les jours où la batterie a été pleine ; décharge simulée heure par "
                                "heure avec le profil de consommation récent, la consommation propre du stockage et le rendement du PCS."),
    ("Nouveaux branchements", "Paliers (ruptures) de la consommation journalière et de la pointe du soir ; nombre de ménages par palier "
                              "estimé à consommation par ménage constante (ordre de grandeur)."),
    ("Ruptures et anomalies", "Segmentation binaire (coût quadratique, pénalité BIC) ; anomalies : écart robuste à la médiane "
                              "glissante de 15 jours (|z| ≥ 3,5)."),
]


def rapport_word(exp: Export, H: pd.DataFrame, site: Site, constats: list[dict], titre: str = "") -> bytes:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.shared import Pt, RGBColor

    k = indicateurs(H, site)
    doc = Document()
    st_ = doc.styles["Normal"]; st_.font.name = "Calibri"; st_.font.size = Pt(10.5)

    def f(x, d=1, u=""):
        if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))):
            return "—"
        return (f"{x:,.{d}f}".replace(",", " ").replace(".", ",") + (f" {u}" if u else ""))

    def p_(x):
        return "—" if x is None or pd.isna(x) else f"{x * 100:.1f} %".replace(".", ",")

    h = doc.add_heading(titre or f"Analyse de performance — {site.nom or 'centrale'}", 0)
    h.alignment = WD_ALIGN_PARAGRAPH.LEFT
    doc.add_paragraph(f"Période : {H.index.min():%d/%m/%Y} – {H.index.max():%d/%m/%Y} · {k.get('jours_complets', 0)} jours complets "
                      f"sur {k.get('jours', 0)} · couverture {p_(k.get('couverture'))} · Pc {f(site.pc_kwc, 1, 'kWc') if site.pc_connue else 'non renseignée'}. "
                      f"Rapport généré le {pd.Timestamp.now():%d/%m/%Y à %H:%M} à partir de l'export SmartLogger.")
    doc.add_heading("Fiche de la centrale", 1)
    fiche = [("Localité", site.nom), ("Région / département / arrondissement",
              " / ".join(x or "—" for x in (site.region, site.departement, site.arrondissement))),
             ("Phase / tranche", f"{site.phase or '—'} / {site.tranche or '—'}"),
             ("Mise en service", pd.Timestamp(site.date_mes).strftime("%d/%m/%Y") if site.date_mes else "non renseignée"),
             ("Ménages raccordés", f"{site.menages} (puissance souscrite {f(site.puissance_souscrite_kw, 1, 'kW')})" if site.menages else "non renseigné"),
             ("Puissance crête / batterie", f"{f(site.pc_kwc, 1, 'kWc')} / {f(site.batterie_kwh, 0, 'kWh') if site.batterie_kwh else 'capacité non renseignée'}")]
    t = doc.add_table(rows=0, cols=2); t.style = "Light Grid Accent 1"
    for a_, b_ in fiche:
        r = t.add_row().cells; r[0].text = a_; r[1].text = str(b_)
    doc.add_heading("1. Indicateurs clés", 1)
    lignes = [
        ("Production PV", f(k.get("pv_total"), 0, "kWh"), f"{f(k.get('pv_jour'))} kWh/j", "mesuré"),
        ("Productible", f(k.get("productible"), 2, "kWh/kWc/j"), f"facteur de charge {p_(k.get('facteur_charge'))}", "calculé"),
        ("Pointe horaire PV", f(k.get("pv_max_h"), 2, "kW"), f"{p_(k.get('mobilisation_max'))} de Pc", "mesuré"),
        ("Consommation des usagers", f(k.get("conso_total"), 0, "kWh"), f"{f(k.get('conso_jour'))} kWh/j", "calculé"),
        ("Pointe de consommation", f(k.get("conso_pointe_h"), 2, "kW"), f"part de nuit {p_(k.get('conso_nuit_part'))}", "calculé"),
        ("Part servie par la batterie", p_(k.get("part_batterie")), f"PV direct {p_(k.get('part_pv_direct'))}", "calculé"),
        ("Rendement batterie (DC)", p_(k.get("rendement_dc")), "", "calculé"),
        ("Rendement PCS charge / décharge", f"{p_(k.get('rendement_pcs_charge'))} / {p_(k.get('rendement_pcs_decharge'))}", "", "calculé"),
        ("Rendement global AC → AC", p_(k.get("rendement_ac_ac")), "", "calculé"),
    ]
    t = doc.add_table(rows=1, cols=4); t.style = "Light Grid Accent 1"
    for i, x in enumerate(["Indicateur", "Valeur", "Détail", "Nature"]):
        t.rows[0].cells[i].text = x
    for l in lignes:
        r = t.add_row().cells
        for i, x in enumerate(l):
            r[i].text = str(x)
    doc.add_heading("2. Diagnostic", 1)
    if not constats:
        doc.add_paragraph("Aucun constat sur la période.")
    for c in constats:
        para = doc.add_paragraph()
        run = para.add_run(f"[{c['gravite']}] {c['domaine']} — {c['titre']}")
        run.bold = True
        run.font.color.rgb = RGBColor(0xC0, 0x00, 0x00) if c["gravite"] in ("Critique", "Majeure") else RGBColor(0x1F, 0x38, 0x64)
        doc.add_paragraph(f"Constat : {c['constat']}")
        doc.add_paragraph(f"Preuves : {c['preuves']}")
        doc.add_paragraph(f"Confiance : {c['confiance']}. Action recommandée : {c['action']}")
    doc.add_heading("3. Bilan mensuel", 1)
    M = mensuel(H)
    cols = [c for c in ("pv", "conso", "pcs_in", "pcs_out", "ess_ch", "ess_dis") if c in M.columns]
    t = doc.add_table(rows=1, cols=len(cols) + 2); t.style = "Light Grid Accent 1"
    entetes = ["Mois", "Jours complets"] + [LIBELLES[c].split(" (")[0].split(" —")[0] + " (kWh)" for c in cols]
    for i, x in enumerate(entetes):
        t.rows[0].cells[i].text = x
    for idx, r_ in M.iterrows():
        r = t.add_row().cells
        r[0].text = f"{idx:%m/%Y}"; r[1].text = str(int(r_["jours_complets"]))
        for i, c in enumerate(cols):
            r[i + 2].text = f(r_[c], 0)
    doc.add_heading("4. Autonomie et nouveaux branchements", 1)
    au = autonomie(H, site)
    if au:
        doc.add_paragraph(
            f"Capacité utile retenue : {f(au['capacite_utile_kwh'], 1, 'kWh')} ({au['source_capacite']}). Énergie estimée à 17 h : "
            f"{f(au['energie_depart_kwh'], 1, 'kWh')}. Besoin de la nuit (17 h – {au['heure_reprise_pv']} h) : {f(au['besoin_nuit_dc_kwh'], 1, 'kWh')}. "
            f"Si le PV cesse de produire à 17 h, extinction prévue vers {au['heure_extinction'] or 'au-delà de 72 h'}"
            + (f" (J+{au['jour_extinction']})" if au.get("jour_extinction") else "") + f" ; la nuit est {'couverte' if au['tient_la_nuit'] else 'NON couverte'}. "
            f"Autonomie batterie pleine : {f(au['autonomie_pleine_h'], 1, 'h')} ({f(au['autonomie_sans_soleil_j'], 2)} jour sans soleil).")
    rc = raccordements(H, site)
    if len(rc) > 1:
        t = doc.add_table(rows=1, cols=5); t.style = "Light Grid Accent 1"
        for i, x in enumerate(["Du", "Au", "kWh/j", "Variation", "Lecture"]):
            t.rows[0].cells[i].text = x
        for r_ in rc.itertuples():
            c = t.add_row().cells
            c[0].text = f"{r_.debut:%d/%m/%Y}"; c[1].text = f"{r_.fin:%d/%m/%Y}"; c[2].text = f(r_.conso_j, 1)
            c[3].text = p_(r_.variation_pct) if pd.notna(r_.variation_pct) else "—"; c[4].text = str(r_.evenement)
    doc.add_heading("5. Méthode et limites", 1)
    for a, b in METHODE:
        para = doc.add_paragraph(style="List Bullet")
        para.add_run(f"{a} : ").bold = True
        para.add_run(b)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


# =============================================================================================== fiche et exploitation
def consignes_batterie(journal: pd.DataFrame) -> dict:
    """Consignes de l'état de charge (SOC) relevées dans le journal des opérations du SmartLogger.

    « End-of-charge SOC (off-grid): 92 » est explicite (fin de charge hors réseau). Les lignes « n SOC->x ChargePercent->y »
    sont des points d'une table de consignes dont la signification exacte dépend du paramétrage Huawei : le plus petit
    SOC de la table est retenu comme seuil bas *probable*, à confirmer.
    """
    out = {"fin_de_charge": None, "fin_de_charge_date": None, "seuil_bas_probable": None, "points": []}
    if journal is None or journal.empty:
        return out
    for t, op in journal.sort_values("t")[["t", "operation"]].itertuples(index=False):
        m = re.search(r"End-of-charge SOC[^:]*:\s*(\d+)", str(op), re.I)
        if m:
            out["fin_de_charge"], out["fin_de_charge_date"] = int(m.group(1)) / 100, t
        m2 = re.search(r"(\d+)\s*SOC->(\d+)\s*ChargePercent->(\d+)", str(op), re.I)
        if m2:
            out["points"].append({"date": t, "point": int(m2.group(1)), "soc": int(m2.group(2)), "charge_pct": int(m2.group(3))})
    if out["points"]:
        dern = max(p["date"] for p in out["points"])
        derniers = [p for p in out["points"] if abs((p["date"] - dern).total_seconds()) < 60]
        out["seuil_bas_probable"] = min(p["soc"] for p in derniers) / 100
    return out


def mise_en_service(exp: Export) -> dict:
    """Indices de la date de mise en service tirés de l'export (à rapprocher du procès-verbal de réception)."""
    H, out = exp.H, {}
    if "pv" in H.columns and H["pv"].notna().any():
        D = H["pv"].resample("D").sum(min_count=1)
        prod = D[D > 1.0]
        out["premiere_production"] = prod.index.min() if len(prod) else None
        reg = D[(D > 1.0)].rolling(7, min_periods=7).count()
        out["production_reguliere"] = reg[reg >= 7].index.min() - pd.Timedelta(days=6) if (reg >= 7).any() else None
    k = cles(H)
    out["premiere_donnee"] = H[k].dropna(how="all").index.min() if k else None
    lg = pd.concat(exp.longs.values()) if exp.longs else pd.DataFrame()
    if len(lg):
        out["premiere_annee_compteurs"] = lg["t"].min()
    if len(exp.journal):
        bs = exp.journal[exp.journal["categorie"] == "Black start"]
        out["premier_black_start"] = bs["t"].min() if len(bs) else None
        out["premiere_operation"] = exp.journal["t"].min()
    if len(exp.run_log):
        out["premier_demarrage_logger"] = exp.run_log["t"].min()
    if len(exp.boite_noire):
        out["premiere_boite_noire"] = exp.boite_noire["horodatage"].min()
    return out


def raccordements(H: pd.DataFrame, site: Site, n_max: int = 6) -> pd.DataFrame:
    """Paliers de consommation (ruptures) : dates probables de nouveaux branchements ou de nouveaux usages.

    Deux signaux sont segmentés : la consommation journalière et la pointe du soir (19 h–22 h), plus directement liée au
    nombre de foyers éclairés. Si le nombre actuel de ménages est connu, le nombre de ménages de chaque palier est estimé
    en supposant une consommation par ménage constante (hypothèse : pas de changement d'usages) — c'est un ordre de
    grandeur, pas un comptage.
    """
    if "conso" not in H.columns:
        return pd.DataFrame()
    D = journalier(H)
    Dc = D[D["complet"]]
    if len(Dc) < 30:
        return pd.DataFrame()
    soir = H["conso"].where((H.index.hour >= 19) & (H.index.hour <= 22)).resample("D").mean()
    soir = soir.reindex(Dc.index)
    coupes = sorted(set(ruptures(Dc["conso"], n_max=n_max, taille_min=10)) | set(ruptures(soir, n_max=n_max, taille_min=10)))
    # fusion des coupures distantes de moins de 7 jours
    fusion = []
    for c in coupes:
        if not fusion or (c - fusion[-1]).days > 7:
            fusion.append(c)
    bornes = [Dc.index.min()] + fusion + [Dc.index.max() + pd.Timedelta(days=1)]
    lignes = []
    for a, b in zip(bornes[:-1], bornes[1:]):
        seg = Dc.loc[(Dc.index >= a) & (Dc.index < b)]
        if len(seg) == 0:
            continue
        lignes.append({"debut": a, "fin": b - pd.Timedelta(days=1), "jours": len(seg), "conso_j": seg["conso"].mean(),
                       "pointe_soir_kw": soir.loc[seg.index].mean(), "pointe_h_kw": H["conso"].loc[a:b].max()})
    T = pd.DataFrame(lignes)
    if T.empty:
        return T
    T["variation_conso"] = T["conso_j"].diff()
    T["variation_pct"] = T["conso_j"].pct_change()
    if site.menages > 0:
        ref_c, ref_s = T["conso_j"].iloc[-1], T["pointe_soir_kw"].iloc[-1]
        T["menages_estimes"] = (site.menages * (0.5 * T["conso_j"] / ref_c + 0.5 * T["pointe_soir_kw"] / ref_s)).round()
        T["nouveaux_menages_estimes"] = T["menages_estimes"].diff()
    T["evenement"] = np.where(T["variation_pct"] > 0.08, "hausse : nouveaux branchements ou usages probables",
                              np.where(T["variation_pct"] < -0.08, "baisse : coupures, impayés ou départs probables", ""))
    T.loc[T.index[0], "evenement"] = "situation initiale"
    return T


def indicateurs_menages(H: pd.DataFrame, site: Site) -> dict:
    k = {}
    if site.menages <= 0 or "conso" not in H.columns:
        return k
    D = journalier(H)
    Dc = D[D["complet"]]
    recent = Dc.tail(30)
    n = site.menages
    c = H["conso"]
    k["puissance_souscrite_kw"] = site.puissance_souscrite_kw
    k["conso_menage_j"] = recent["conso"].mean() / n if len(recent) else np.nan
    k["conso_menage_mois"] = k["conso_menage_j"] * 30.4
    k["pointe_kw"] = float(c.loc[recent.index.min():].max()) if len(recent) else float(c.max())
    k["pointe_par_menage_w"] = k["pointe_kw"] / n * 1000
    k["foisonnement"] = k["pointe_kw"] / site.puissance_souscrite_kw if site.puissance_souscrite_kw else np.nan
    k["taux_utilisation_souscrite"] = (recent["conso"].mean() / 24) / site.puissance_souscrite_kw if site.puissance_souscrite_kw else np.nan
    nuit = c.where((c.index.hour >= 18) | (c.index.hour < 7)).loc[recent.index.min():]
    k["conso_nuit_menage_j"] = nuit.resample("D").sum(min_count=10).mean() / n
    if site.pc_connue:
        k["kwc_par_menage"] = site.pc_kwc / n
    if site.batterie_kwh:
        k["kwh_stockage_par_menage"] = site.batterie_kwh / n
    return k


# --------------------------------------------------------------------------------------------- autonomie
def capacite_utile(H: pd.DataFrame, site: Site, mesures: dict | None = None) -> tuple[float, str]:
    """Énergie utile de la batterie (kWh, côté DC) entre la fin de charge et le seuil bas. Ordre de priorité :
    1. capacité mesurée dans les journaux 5 minutes (BMS ou bilan énergie / SOC) × fenêtre de SOC ;
    2. capacité nominale saisie dans la fiche × fenêtre de SOC ;
    3. borne basse : plus grande énergie nette stockée en un jour dans l'export horaire."""
    fen = max(site.soc_max - site.soc_min, 0.05)
    if mesures and mesures.get("cap100_kwh"):
        return mesures["cap100_kwh"] * fen, mesures.get("source", "mesurée (journaux 5 min)") + " × fenêtre de SOC"
    if site.batterie_kwh > 0:
        return site.batterie_kwh * fen, "capacité nominale × fenêtre de SOC"
    soc = etat_charge_relatif(H)
    if len(soc):
        return float(soc["amplitude_kwh"].max()), "borne basse : plus grande énergie stockée en un jour (capacité non saisie)"
    return np.nan, "inconnue"


def profil_recent(H: pd.DataFrame, jours: int = 14) -> pd.Series:
    """Consommation moyenne par heure (kW) sur les derniers jours complets."""
    D = journalier(H)
    dj = D[D["complet"]].tail(jours).index
    X = H[H.index.normalize().isin(dj)]
    return X.groupby(X.index.hour)["conso"].mean().reindex(range(24)).interpolate().bfill().ffill()


def heure_reprise_pv(H: pd.DataFrame, jours: int = 30) -> int:
    """Heure à partir de laquelle, en médiane, le PV couvre la consommation (la batterie cesse de se décharger)."""
    if not {"pv", "conso"} <= set(H.columns):
        return 7
    X = H.tail(jours * 24)
    g = X.groupby(X.index.hour)[["pv", "conso"]].median()
    ok = [h for h in range(4, 12) if g.loc[h, "pv"] >= g.loc[h, "conso"]] if len(g) else []
    return int(ok[0]) if ok else 7


def soc_a_heure(H: pd.DataFrame, site: Site, heure: int = 17, jours: int = 30) -> pd.DataFrame:
    """Énergie restante estimée dans la batterie à `heure`, pour les jours où la batterie a été pleine.

    Un jour est réputé « batterie pleine » si le PV a été arrêté ou réduit en journée (classification). L'énergie au moment
    du premier arrêt vaut la capacité utile ; on lui retire la décharge nette jusqu'à `heure`.
    """
    if not {"ess_ch", "ess_dis"} <= set(H.columns):
        return pd.DataFrame()
    E, _ = capacite_utile(H, site)
    X = classer_heures(H, site)
    lignes = []
    jours_idx = H.index.normalize().unique()[-jours:]
    for d in jours_idx:
        x = H.loc[d: d + pd.Timedelta(hours=23)]
        c = X.loc[x.index, "classe"]
        net = (x["ess_ch"].fillna(0) - x["ess_dis"].fillna(0)).cumsum()
        pleins = c[c.isin(["arret_jour", "suivi_charge"]) & (c.index.hour < heure)]
        t_h = d + pd.Timedelta(hours=heure - 1)
        if len(pleins) == 0 or t_h not in net.index:
            lignes.append({"jour": d, "pleine": False, "energie_kwh": np.nan, "soc_fenetre": np.nan})
            continue
        t_full = pleins.index[0] - pd.Timedelta(hours=1)
        e_full = net.loc[t_full] if t_full in net.index else net.loc[pleins.index[0]]
        e = E - max(e_full - net.loc[t_h], 0)
        lignes.append({"jour": d, "pleine": True, "energie_kwh": e, "soc_fenetre": e / E if E else np.nan})
    return pd.DataFrame(lignes)


def simuler_nuit(profil_kw: pd.Series, energie_depart: float, perte_fixe: float, rendement: float,
                 heure_depart: int = 17, heure_reprise: int = 7, heures_max: int = 72) -> dict:
    """Décharge heure par heure à partir de `heure_depart`, PV supposé nul ensuite.

    Prélèvement DC de l'heure = perte fixe du stockage + consommation / rendement marginal du PCS.
    Renvoie l'heure d'extinction (si l'énergie s'épuise) et la trajectoire. `heure_reprise` : heure où le PV reprendrait
    le lendemain matin dans un fonctionnement normal (sert à dire si la nuit est tenue).
    """
    e, traj, eteint = float(energie_depart), [], None
    duree_nuit = (24 - heure_depart) + heure_reprise
    for i in range(heures_max):
        h = (heure_depart + i) % 24
        besoin = perte_fixe + float(profil_kw.iloc[h]) / max(rendement, 0.5)
        traj.append({"heure_rel": i, "heure": h, "energie_debut": e, "besoin": besoin})
        if e - besoin <= 0:
            eteint = i + max(e, 0) / besoin
            traj[-1]["energie_fin"] = 0.0
            break
        e -= besoin
        traj[-1]["energie_fin"] = e
    T = pd.DataFrame(traj)
    res = {"trajectoire": T, "autonomie_h": eteint if eteint is not None else float(heures_max),
           "tient_la_nuit": eteint is None or eteint >= duree_nuit, "duree_nuit_h": duree_nuit}
    if eteint is not None:
        hh = heure_depart + eteint
        res["heure_extinction"] = f"{int(hh % 24):02d}:{int(round((hh % 1) * 60)) % 60:02d}"
        res["jour_extinction"] = int(hh // 24)        # 0 = le soir même, 1 = le lendemain…
    else:
        res["heure_extinction"] = None
        res["jour_extinction"] = None
    nuit = T[T["heure_rel"] < duree_nuit]
    res["marge_au_matin_kwh"] = float(nuit["energie_fin"].iloc[-1]) if len(nuit) == duree_nuit and res["tient_la_nuit"] else 0.0
    return res


def autonomie(H: pd.DataFrame, site: Site, jours_profil: int = 14, soc_depart: float | None = None,
              menages_en_plus: int = 0, facteur_charge: float = 1.0, heure_arret_pv: int = 17,
              abonnes: int | None = None, mesures: dict | None = None) -> dict:
    """Autonomie de la centrale et heure d'extinction prévue si le PV cesse de produire à `heure_arret_pv`.

    Deux sources : les données de l'export (profil de consommation, consommation propre du stockage, rendement du PCS,
    énergie stockée) et le nombre d'abonnés. La consommation mesurée correspond aux `site.menages` abonnés raccordés
    pendant la période ; pour `abonnes` abonnés, elle est mise à l'échelle par abonné (consommation par abonné
    constante). La consommation propre du stockage, elle, ne dépend pas du nombre d'abonnés.
    """
    out = {}
    if "conso" not in H.columns or not {"ess_ch", "ess_dis"} <= set(H.columns):
        return out
    E, src = capacite_utile(H, site, mesures)
    fx = ajuster_pertes_fixes(H)
    a = fx.get("perte_fixe_kw", 0.0) if fx else 0.0
    rm = min(fx.get("rendement_marginal", 0.95), 1.0) if fx else 0.92
    prof = profil_recent(H, jours_profil) * facteur_charge
    if abonnes is not None and site.menages > 0:
        prof = prof * (abonnes / site.menages)
    if menages_en_plus and site.menages > 0:
        prof = prof * (1 + menages_en_plus / site.menages)
    s17 = soc_a_heure(H, site, heure_arret_pv)
    soc_obs = float(s17["soc_fenetre"].median()) if len(s17) and s17["pleine"].any() else np.nan
    soc_mesure = None
    if mesures and mesures.get("soc17_mesures") is not None and len(mesures["soc17_mesures"]) and heure_arret_pv == 17:
        fen_pts = max((site.soc_max - site.soc_min) * 100, 5)
        soc_mesure = float(mesures["soc17_median"])
        soc_obs = float(np.clip((soc_mesure - site.soc_min * 100) / fen_pts, 0, 1.05))
    depart = soc_depart if soc_depart is not None else (soc_obs if not np.isnan(soc_obs) else 1.0)
    reprise = heure_reprise_pv(H)
    sim = simuler_nuit(prof, E * depart, a, rm, heure_arret_pv, reprise)
    besoin_j = a * 24 + prof.sum() / rm
    besoin_nuit = sum(a + prof.iloc[h % 24] / rm for h in range(heure_arret_pv, 24 + reprise))
    n_ab = abonnes if (abonnes is not None and site.menages > 0) else (site.menages or None)
    if n_ab is not None and menages_en_plus:
        n_ab += menages_en_plus
    out.update({"abonnes": n_ab, "conso_par_abonne_j": (prof.sum() / n_ab) if n_ab else np.nan,
                "capacite_utile_kwh": E, "source_capacite": src, "perte_fixe_kw": a, "rendement_pcs": rm,
                "soc_depart": depart, "soc_observe": soc_obs, "soc17_mesure_pct": soc_mesure,
                "source_soc17": "mesuré (journaux 5 min, médiane)" if soc_mesure is not None else "estimé (jours où la batterie a été pleine)", "jours_batterie_pleine": int(s17["pleine"].sum()) if len(s17) else 0,
                "jours_analyses": len(s17), "energie_depart_kwh": E * depart, "heure_reprise_pv": reprise,
                "besoin_journalier_dc_kwh": besoin_j, "besoin_nuit_dc_kwh": besoin_nuit,
                "autonomie_sans_soleil_j": E / besoin_j if besoin_j else np.nan,
                "autonomie_pleine_h": E / (besoin_j / 24) if besoin_j else np.nan,
                "profil": prof, "soc_17h": s17, **sim})
    return out


def autonomie_selon_abonnes(H: pd.DataFrame, site: Site, valeurs: list[int], jours_profil: int = 14,
                            soc_depart: float = 1.0, heure_arret_pv: int = 17, mesures: dict | None = None) -> pd.DataFrame:
    """Autonomie et heure d'extinction pour une série de nombres d'abonnés (mêmes données, simulation directe)."""
    base = autonomie(H, site, jours_profil=jours_profil, soc_depart=soc_depart, heure_arret_pv=heure_arret_pv, mesures=mesures)
    if not base or site.menages <= 0:
        return pd.DataFrame()
    lignes = []
    for n in valeurs:
        r = simuler_nuit(base["profil"] * (n / site.menages), base["capacite_utile_kwh"] * soc_depart, base["perte_fixe_kw"],
                         base["rendement_pcs"], heure_arret_pv, base["heure_reprise_pv"])
        lignes.append({"abonnes": n, "autonomie_h": r["autonomie_h"], "heure_extinction": r["heure_extinction"],
                       "jour_extinction": r["jour_extinction"], "tient_la_nuit": r["tient_la_nuit"],
                       "marge_au_matin_kwh": r["marge_au_matin_kwh"]})
    return pd.DataFrame(lignes)


def capacite_accueil(H: pd.DataFrame, site: Site, mesures: dict | None = None) -> dict:
    """Nombre de ménages supplémentaires que la centrale pourrait desservir, par contrainte (ordre de grandeur).

    - Stockage (la nuit) : l'énergie utile doit couvrir la nuit (17 h → reprise du PV) avec une marge de 10 %.
    - Énergie PV : le potentiel journalier estimé (ciel clair × indice de ciel) doit couvrir la demande + les pertes.
    - PCS : la pointe horaire doit rester sous 80 % de la puissance du PCS (si elle est connue).
    Hypothèse : les nouveaux ménages consomment comme les ménages actuels.
    """
    if site.menages <= 0:
        return {}
    km = indicateurs_menages(H, site)
    au = autonomie(H, site, mesures=mesures)
    if not au:
        return {}
    a, rm, E = au["perte_fixe_kw"], au["rendement_pcs"], au["capacite_utile_kwh"]
    prof = au["profil"]
    n = site.menages
    nuit_menage = sum(prof.iloc[h % 24] for h in range(17, 24 + au["heure_reprise_pv"])) / rm / n
    fixe_nuit = a * (24 - 17 + au["heure_reprise_pv"])
    lim = {}
    if nuit_menage > 0 and not np.isnan(E):
        lim["stockage"] = int((0.9 * E - fixe_nuit) / nuit_menage) - n
    X = classer_heures(H.tail(30 * 24), site)
    pot_j = float((X["potentiel_cc"] * site.indice_ciel).resample("D").sum().mean()) if site.pc_connue else np.nan
    if not np.isnan(pot_j):
        part_batt = au.get("profil").pipe(lambda p: sum(p.iloc[h % 24] for h in range(17, 24 + au["heure_reprise_pv"])) / p.sum())
        eta_global = 1 - part_batt * (1 - 0.75)       # l'énergie qui passe par la batterie perd ≈ 25 % (rendement aller-retour)
        conso_menage = prof.sum() / n
        lim["energie_pv"] = int((pot_j * eta_global - a * 24) / conso_menage) - n if conso_menage else None
    if site.pcs_kw > 0:
        pointe_menage = km.get("pointe_kw", np.nan) / n
        lim["pcs"] = int(0.8 * site.pcs_kw / pointe_menage) - n if pointe_menage else None
    lim = {k_: v for k_, v in lim.items() if v is not None}
    if not lim:
        return {}
    contrainte = min(lim, key=lim.get)
    return {"limites": lim, "contrainte": contrainte, "menages_supplementaires": max(lim[contrainte], 0),
            "potentiel_pv_j": pot_j, "conso_menage_j": prof.sum() / n, "nuit_menage_kwh": nuit_menage}


# --------------------------------------------------------------------------------------------- économie et environnement
GAZOLE_L_PAR_KWH = 0.30     # consommation spécifique typique d'un petit groupe électrogène (hypothèse)
CO2_KG_PAR_L = 2.68         # facteur d'émission du gazole (combustion)


def economie(H: pd.DataFrame, site: Site) -> dict:
    k = {}
    if "conso" not in H.columns:
        return k
    c = float(H["conso"].sum())
    k["energie_servie_kwh"] = c
    k["gazole_evite_l"] = c * GAZOLE_L_PAR_KWH
    k["co2_evite_t"] = c * GAZOLE_L_PAR_KWH * CO2_KG_PAR_L / 1000
    nv = float(classer_heures(H, site)["non_valorise"].sum()) if "pv" in H.columns else np.nan
    k["pv_non_valorise_kwh"] = nv
    if site.tarif_fcfa > 0:
        k["recettes_theoriques_fcfa"] = c * site.tarif_fcfa
        k["valeur_non_valorisee_fcfa"] = nv * site.tarif_fcfa
        p = pertes(H)
        k["valeur_pertes_stockage_fcfa"] = sum(p.values()) * site.tarif_fcfa
    return k
