"""Journaux 5 minutes des appareils Huawei (export SmartLogger « journaux d'appareil », un .tar.gz par appareil).

Chaque archive contient un CSV dont l'en-tête indique l'appareil :
  « #SmartLogger SN » seul          → totaux du site (SOC, puissances PV / batterie / AC)
  « #PCS SN »                        → onduleur de la batterie (tensions et courants par phase, cos φ, Q, état)
  « #INV SN »                        → onduleur PV (tension et courant de chaque entrée, MPPT, Pdc, rendement)
  « #Cmu SN »                        → armoire batterie (SOC, énergies, capacités, températures, humidité, ventilateurs)
  « #DCDC SN »                       → convertisseur continu batterie ↔ bus DC (tension et courant batterie, isolement)

Ces mesures complètent l'export horaire « HistoryData » : elles en confirment ou en remplacent les estimations (état de
charge, capacité, autonomie), et révèlent ce que l'heure masque (coupures de quelques minutes). Aucune dépendance à
Streamlit.
"""
from __future__ import annotations

import io
import re
import tarfile
import zipfile
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

TYPES = {"logger": "SmartLogger (site)", "pcs": "PCS (onduleur batterie)", "onduleur": "Onduleur PV",
         "cmu": "Armoire batterie (CMU)", "dcdc": "Convertisseur DC-DC batterie"}
STATUT_PCS_NORMAL = 515


# --------------------------------------------------------------------------------------------- lecture
def _type_depuis_entete(lignes: list[str]) -> tuple[str, str]:
    sn = {}
    for l in lignes:
        m = re.match(r'^"?#\s*([A-Za-z]+)\s+SN:\s*([^"]*)"?', l.strip())
        if m:
            sn[m.group(1).lower()] = m.group(2).strip().strip("\t").strip()
    for cle, typ in (("pcs", "pcs"), ("inv", "onduleur"), ("cmu", "cmu"), ("dcdc", "dcdc")):
        if cle in sn:
            return typ, sn[cle] or "—"
    if "smartlogger" in sn:
        return "logger", sn["smartlogger"] or "—"
    return "inconnu", "—"


def _nettoyer_nom(c: str) -> str:
    return re.sub(r"\s+", " ", str(c).replace("\t", " ").replace('"', "")).strip()


def lire_journal_csv(contenu: bytes, nom: str = "") -> tuple[str, str, pd.DataFrame]:
    texte = contenu.decode("utf-8-sig", errors="replace")
    lignes = texte.splitlines()
    i = next((k for k, l in enumerate(lignes[:20]) if l.lstrip('"').startswith("#Time")), None)
    if i is None:
        raise ValueError(f"{nom} : ligne d'en-tête « #Time » introuvable")
    typ, sn = _type_depuis_entete(lignes[:i])
    if typ == "inconnu" and "dcdc" in nom.lower():
        typ = "dcdc"
    tete = [_nettoyer_nom(c) for c in next(iter(pd.read_csv(io.StringIO(lignes[i].lstrip('"#')), header=None).values))]
    df = pd.read_csv(io.StringIO("\n".join(lignes[i + 1:])), header=None, na_values=["--", "N/A", ""], low_memory=False)
    df = df.iloc[:, :len(tete)]
    df.columns = tete[:df.shape[1]]
    df["Time"] = pd.to_datetime(df["Time"], errors="coerce")
    df = df.dropna(subset=["Time"]).drop_duplicates("Time", keep="last").set_index("Time").sort_index()
    for c in df.columns:
        if df[c].dtype == object:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    return typ, sn, df


def extraire(contenu: bytes, nom: str) -> list[tuple[str, bytes]]:
    """Fichiers CSV contenus dans un .tar.gz, un .zip ou un .csv."""
    n = nom.lower()
    if n.endswith((".tar.gz", ".tgz", ".tar")):
        with tarfile.open(fileobj=io.BytesIO(contenu), mode="r:*") as t:
            return [(m.name, t.extractfile(m).read()) for m in t.getmembers() if m.isfile() and m.name.lower().endswith(".csv")]
    if n.endswith(".zip"):
        with zipfile.ZipFile(io.BytesIO(contenu)) as z:
            out = []
            for i in z.infolist():
                if i.filename.lower().endswith(".csv"):
                    out.append((i.filename, z.read(i)))
                elif i.filename.lower().endswith((".tar.gz", ".tgz")):
                    out += extraire(z.read(i), i.filename)
            return out
    if n.endswith(".csv"):
        return [(nom, contenu)]
    raise ValueError(f"{nom} : format non reconnu (attendu .tar.gz, .zip ou .csv)")


@dataclass
class Journaux:
    appareils: dict[str, pd.DataFrame] = field(default_factory=dict)   # type → données 5 min
    numeros: dict[str, str] = field(default_factory=dict)              # type → n° de série
    fichiers: pd.DataFrame = field(default_factory=pd.DataFrame)
    avertissements: list[str] = field(default_factory=list)

    def a(self, typ: str) -> bool:
        return typ in self.appareils and not self.appareils[typ].empty

    @property
    def debut(self):
        return min((d.index.min() for d in self.appareils.values() if len(d)), default=None)

    @property
    def fin(self):
        return max((d.index.max() for d in self.appareils.values() if len(d)), default=None)


def charger_journaux(fichiers: list[tuple[str, bytes]]) -> Journaux:
    """Lit plusieurs archives d'appareil ; les relevés d'un même appareil sont fusionnés (le plus récent l'emporte)."""
    J, lignes = Journaux(), []
    for nom, contenu in fichiers:
        try:
            csvs = extraire(contenu, nom)
        except Exception as exc:  # noqa: BLE001
            J.avertissements.append(f"{nom} : {exc}")
            continue
        for nom_csv, data in csvs:
            try:
                typ, sn, df = lire_journal_csv(data, nom_csv)
            except Exception as exc:  # noqa: BLE001
                J.avertissements.append(f"{nom_csv} : {exc}")
                continue
            if typ == "inconnu":
                J.avertissements.append(f"{nom_csv} : appareil non reconnu, ignoré.")
                continue
            if typ in J.appareils:
                J.appareils[typ] = pd.concat([J.appareils[typ], df]).groupby(level=0).last().sort_index()
            else:
                J.appareils[typ] = df
            J.numeros[typ] = sn
            lignes.append({"archive": nom, "fichier": nom_csv.split("/")[-1], "appareil": TYPES[typ], "type": typ,
                           "numero_serie": sn, "debut": df.index.min(), "fin": df.index.max(), "releves": len(df),
                           "pas_min": float(df.index.to_series().diff().dt.total_seconds().median() / 60) if len(df) > 1 else np.nan})
    J.fichiers = pd.DataFrame(lignes)
    return J


# --------------------------------------------------------------------------------------------- utilitaires
def _col(df: pd.DataFrame, *motifs: str) -> str | None:
    for m in motifs:
        for c in df.columns:
            if c.lower().replace(" ", "") == m.lower().replace(" ", ""):
                return c
    for m in motifs:
        for c in df.columns:
            if m.lower() in c.lower():
                return c
    return None


def tableau_commun(J: Journaux) -> pd.DataFrame:
    """Une table 5 minutes avec les grandeurs clés de tous les appareils, sous des noms stables."""
    S = {}
    if J.a("logger"):
        d = J.appareils["logger"]
        for nom, cands in {"soc": ("SOC(%)",), "p_charge_site": ("P(kW)",), "p_pv_site": ("Ppv_out(kW)",),
                           "p_bat_site": ("Pbat(kW)",), "q_site": ("Q(kVar)",), "pf_site": ("PF",)}.items():
            c = _col(d, *cands)
            if c:
                S[nom] = d[c]
    if J.a("cmu"):
        d = J.appareils["cmu"]
        for nom, cands in {"soc_cmu": ("soc(%)",), "t_batt": ("batCompTmp1(degC)",), "hr_batt": ("batCompHumi1(%)",),
                           "t_rosee": ("dewPTemp(degC)",), "e_chargeable": ("ailChrgCap(kWh)",),
                           "e_dechargeable": ("ailDischrgCap(kWh)",), "e_ch_cumul": ("accumCharge(kWh)",),
                           "e_dch_cumul": ("accumDischarge(kWh)",), "p_bat_cmu": ("chrgDischrgPwr(kW)",)}.items():
            c = _col(d, *cands)
            if c:
                S[nom] = d[c]
        fans = [c for c in d.columns if "fanspeed" in c.lower() and d[c].notna().any()]
        if fans:
            S["ventil_rpm"] = d[fans].max(axis=1)
    if J.a("pcs"):
        d = J.appareils["pcs"]
        for nom, cands in {"pcs_u1": ("Uac1(V)",), "pcs_u2": ("Uac2(V)",), "pcs_u3": ("Uac3(V)",), "pcs_i1": ("Iac1(A)",),
                           "pcs_i2": ("Iac2(A)",), "pcs_i3": ("Iac3(A)",), "pcs_statut": ("Status",), "pcs_t": ("Temp(degC)",),
                           "pcs_cosphi": ("cos(phi)",), "pcs_p": ("Pac(kW)",), "pcs_q": ("Qac(kVar)",), "pcs_f": ("fac(Hz)",),
                           "pcs_udc": ("inputVoltage(V)",), "pcs_idc": ("inputCurrent(A)",)}.items():
            c = _col(d, *cands)
            if c:
                S[nom] = d[c]
    if J.a("onduleur"):
        d = J.appareils["onduleur"]
        for nom, cands in {"pv_pac": ("Pac(kW)",), "pv_pdc": ("Pdc(kW)",), "pv_t": ("Temp(degC)",),
                           "pv_eff": ("InvEfficient(%)",), "pv_statut": ("Status",)}.items():
            c = _col(d, *cands)
            if c:
                S[nom] = d[c]
        u = [c for c in d.columns if re.match(r"Upv\d+", c)]
        if u:
            S["pv_upv_max"] = d[u].max(axis=1)
    if J.a("dcdc"):
        d = J.appareils["dcdc"]
        for nom, cands in {"bat_u": ("Battery voltage(V)",), "bat_i": ("Battery current(A)",), "bus_u": ("Bus voltage(V)",),
                           "dcdc_t": ("Internal temperature(degC)",), "iso_mohm": ("ISO IR(megohm)",)}.items():
            c = _col(d, *cands)
            if c:
                S[nom] = d[c]
    if not S:
        return pd.DataFrame()
    T = pd.DataFrame(S).sort_index()
    if "soc" not in T and "soc_cmu" in T:
        T["soc"] = T["soc_cmu"]
    if {"pcs_i1", "pcs_i2", "pcs_i3"} <= set(T.columns):
        I = T[["pcs_i1", "pcs_i2", "pcs_i3"]]
        T["desequilibre_i"] = ((I.max(axis=1) - I.min(axis=1)) / I.mean(axis=1)).where(I.mean(axis=1) > 0.5)
    if {"pcs_u1", "pcs_u2", "pcs_u3"} <= set(T.columns):
        U = T[["pcs_u1", "pcs_u2", "pcs_u3"]]
        T["desequilibre_u"] = ((U.max(axis=1) - U.min(axis=1)) / U.mean(axis=1)).where(U.mean(axis=1) > 300)
    return T


# --------------------------------------------------------------------------------------------- 1. bridage confirmé
def bridage_confirme(T: pd.DataFrame, seuil_soc: float = 90, heures=(9, 16)) -> dict:
    """Relevés de jour où l'onduleur PV ne produit pas : avec la batterie pleine (bridage confirmé) ou non (autre cause)."""
    if not {"pv_pac", "soc"} <= set(T.columns):
        return {}
    j = T[(T.index.hour >= heures[0]) & (T.index.hour < heures[1])][["pv_pac", "soc"] + [c for c in ("pv_upv_max",) if c in T]].dropna(subset=["pv_pac", "soc"])
    if j.empty:
        return {}
    arret = j["pv_pac"] < 0.05
    plein = j["soc"] >= seuil_soc
    jours = j.groupby(j.index.date).apply(lambda g: pd.Series({
        "releves_jour": len(g), "arret_batterie_pleine": int(((g["pv_pac"] < 0.05) & (g["soc"] >= seuil_soc)).sum()),
        "arret_autre": int(((g["pv_pac"] < 0.05) & (g["soc"] < seuil_soc)).sum()),
        "soc_max": g["soc"].max(), "heure_pleine": (g.index[g["soc"] >= seuil_soc][0].strftime("%H:%M") if (g["soc"] >= seuil_soc).any() else "")}))
    return {"releves": len(j), "arret_plein": int((arret & plein).sum()), "arret_autre": int((arret & ~plein).sum()),
            "part_arret_plein": float((arret & plein).mean()), "part_arret_autre": float((arret & ~plein).mean()),
            "soc_median_arret": float(j.loc[arret, "soc"].median()) if arret.any() else np.nan,
            "upv_median_arret": float(j.loc[arret & plein, "pv_upv_max"].median()) if "pv_upv_max" in j and (arret & plein).any() else np.nan,
            "upv_median_production": float(j.loc[~arret, "pv_upv_max"].median()) if "pv_upv_max" in j and (~arret).any() else np.nan,
            "jours": jours, "seuil": seuil_soc}


# --------------------------------------------------------------------------------------------- 2. capacité réelle
def capacite_reelle(T: pd.DataFrame) -> dict:
    """Deux mesures indépendantes de la capacité (kWh pour 100 % de SOC) :
    - BMS : énergie encore chargeable + encore déchargeable, déclarée par la CMU ;
    - bilan : énergie DC déchargée rapportée à la baisse du SOC, sur chaque soirée sans charge (17 h – minuit)."""
    out = {}
    if {"e_chargeable", "e_dechargeable"} <= set(T.columns):
        cap = (T["e_chargeable"] + T["e_dechargeable"]).dropna()
        if len(cap):
            out.update({"cap_bms_kwh": float(cap.median()), "cap_bms_min": float(cap.min()), "cap_bms_max": float(cap.max()),
                        "cap_bms_serie": cap.resample("D").median()})
    if {"soc", "e_ch_cumul", "e_dch_cumul"} <= set(T.columns):
        x = T[["soc", "e_ch_cumul", "e_dch_cumul"]].dropna()
        x = x.assign(net=x["e_ch_cumul"] - x["e_dch_cumul"])
        lignes = []
        for d, g in x.groupby(x.index.date):
            a = g.between_time("17:00", "23:55")
            if len(a) < 40:
                continue
            dsoc = a["soc"].iloc[0] - a["soc"].iloc[-1]
            if dsoc >= 15 and (a["e_ch_cumul"].iloc[-1] - a["e_ch_cumul"].iloc[0]) < 0.5:
                e = a["net"].iloc[0] - a["net"].iloc[-1]
                lignes.append({"jour": pd.Timestamp(d), "baisse_soc": dsoc, "energie_kwh": e, "cap_kwh": e / dsoc * 100})
        S = pd.DataFrame(lignes)
        if len(S):
            out.update({"cap_bilan_kwh": float(S["cap_kwh"].median()), "cap_bilan_p10": float(S["cap_kwh"].quantile(0.1)),
                        "cap_bilan_p90": float(S["cap_kwh"].quantile(0.9)), "soirees": S})
    return out


# --------------------------------------------------------------------------------------------- 3. nuits mesurées
def nuits(T: pd.DataFrame, heure_soir: int = 17, heure_matin: int = 7, soc_coupure: float = 10) -> pd.DataFrame:
    """Une ligne par nuit : SOC à 17 h, SOC au matin, minimum (valeur et heure), énergie déchargée, consommation du
    site, coupures du bus AC pendant la nuit."""
    if "soc" not in T.columns:
        return pd.DataFrame()
    lignes = []
    jours = pd.date_range(T.index.min().normalize(), T.index.max().normalize() - pd.Timedelta(days=1), freq="D")
    for d in jours:
        a, b = d + pd.Timedelta(hours=heure_soir), d + pd.Timedelta(days=1, hours=heure_matin)
        g = T.loc[a:b]
        if len(g) < 0.8 * (b - a).total_seconds() / 300:
            continue
        s = g["soc"].dropna()
        if s.empty:
            continue
        lig = {"nuit": d, "soc_soir": float(s.iloc[0]), "soc_matin": float(s.iloc[-1]), "soc_min": float(s.min()),
               "heure_soc_min": s.idxmin(), "baisse_soc": float(s.iloc[0] - s.iloc[-1])}
        if {"e_dch_cumul", "e_ch_cumul"} <= set(g.columns):
            lig["energie_dc_kwh"] = float((g["e_dch_cumul"].iloc[-1] - g["e_dch_cumul"].iloc[0]) - (g["e_ch_cumul"].iloc[-1] - g["e_ch_cumul"].iloc[0]))
        if "p_charge_site" in g:
            lig["conso_site_kwh"] = float(g["p_charge_site"].clip(lower=0).sum() * 5 / 60)
        if "pcs_u1" in g:
            lig["releves_sans_tension"] = int((g[["pcs_u1", "pcs_u2", "pcs_u3"]].max(axis=1) < 50).sum())
        if "t_batt" in g:
            lig["t_batt_moy"] = float(g["t_batt"].mean())
        lig["marge_coupure_pts"] = lig["soc_min"] - soc_coupure
        lignes.append(lig)
    N = pd.DataFrame(lignes)
    if len(N):
        N["etat"] = np.select([N["soc_min"] <= soc_coupure + 1, N["soc_min"] <= soc_coupure + 15],
                              ["coupure par batterie vide probable", "marge faible"], "marge suffisante")
    return N


def prevoir_ce_soir(T: pd.DataFrame, cap100: float, soc_coupure: float, profil_kw: pd.Series, perte_fixe: float,
                    rendement: float, heure_soir: int = 17) -> dict:
    """Prévision pour le dernier soir mesuré : énergie réelle à 17 h (SOC mesuré × capacité) puis décharge simulée."""
    from .pv_perf import simuler_nuit
    if "soc" not in T or not cap100:
        return {}
    s17 = T["soc"].dropna()
    s17 = s17[s17.index.hour == heure_soir]
    if s17.empty:
        return {}
    t = s17.index[-1].normalize()
    soc = float(s17[s17.index.normalize() == t].iloc[0])
    e = max(cap100 * (soc - soc_coupure) / 100, 0)
    r = simuler_nuit(profil_kw, e, perte_fixe, rendement, heure_soir)
    return {"jour": t, "soc_17h": soc, "energie_kwh": e, **r}


def verifier_modele(T: pd.DataFrame, N: pd.DataFrame, cap100: float, soc_coupure: float, perte_fixe: float,
                    rendement: float, heure_matin: int = 7) -> pd.DataFrame:
    """Pour chaque nuit : SOC du matin prévu par le modèle d'autonomie (avec la consommation réelle de la nuit) comparé
    au SOC mesuré. L'écart valide (ou non) le modèle utilisé pour prédire l'heure d'extinction."""
    if N.empty or not cap100 or "p_charge_site" not in T:
        return pd.DataFrame()
    out = []
    for r in N.itertuples():
        a, b = r.nuit + pd.Timedelta(hours=17), r.nuit + pd.Timedelta(days=1, hours=heure_matin)
        g = T.loc[a:b, "p_charge_site"].clip(lower=0)
        h = g.resample("h").mean().fillna(0)
        besoin = float((perte_fixe + h / max(rendement, 0.5)).sum())
        soc_prevu = r.soc_soir - besoin / cap100 * 100
        out.append({"nuit": r.nuit, "soc_matin_mesure": r.soc_matin, "soc_matin_prevu": soc_prevu,
                    "ecart_pts": soc_prevu - r.soc_matin, "besoin_modele_kwh": besoin})
    return pd.DataFrame(out)


# --------------------------------------------------------------------------------------------- 4. coupures courtes
def coupures(T: pd.DataFrame, alarmes: pd.DataFrame | None = None) -> dict:
    """Coupures du bus AC (tension des trois phases < 50 V ou fréquence nulle), même de quelques minutes."""
    if "pcs_u1" not in T.columns:
        return {}
    U = T[["pcs_u1", "pcs_u2", "pcs_u3"]].max(axis=1)
    off = (U < 50) | (T.get("pcs_f", pd.Series(50, index=T.index)) < 1)
    redem = T.get("pcs_statut", pd.Series(STATUT_PCS_NORMAL, index=T.index))
    if not off.any():
        return {"evenements": pd.DataFrame(), "nombre": 0}
    grp = (off != off.shift()).cumsum()
    ev = []
    for _, g in T[off].groupby(grp[off]):
        deb, fin = g.index.min(), g.index.max()
        apres = T.loc[fin:fin + pd.Timedelta(minutes=30)]
        normal = apres.index[(redem.loc[apres.index] == STATUT_PCS_NORMAL) & (U.loc[apres.index] > 350)]
        retour = normal[0] if len(normal) else fin + pd.Timedelta(minutes=5)
        avant = T.loc[:deb - pd.Timedelta(minutes=1)].tail(1)
        ev.append({"debut": deb, "retour_normal": retour, "duree_min_max": (retour - deb).total_seconds() / 60 + 5,
                   "duree_min_min": max(len(g) * 5 - 5, 0) + 1, "releves": len(g),
                   "soc_avant": float(avant["soc"].iloc[0]) if "soc" in avant and len(avant) else np.nan,
                   "charge_avant_kw": float(avant["p_charge_site"].iloc[0]) if "p_charge_site" in avant and len(avant) else np.nan,
                   "heure": deb.strftime("%H:%M")})
    E = pd.DataFrame(ev)
    E["cause_probable"] = np.where(E["soc_avant"] <= 15, "batterie vide", np.where(E["soc_avant"] > 30, "arrêt du PCS avec batterie disponible", "à vérifier"))
    if alarmes is not None and len(alarmes):
        E["alarmes_associees"] = [", ".join(sorted(set(alarmes.loc[(alarmes["debut"] >= d - pd.Timedelta(minutes=10)) &
                                                                  (alarmes["debut"] <= d + pd.Timedelta(minutes=20)), "nom"])))
                                  for d in E["debut"]]
    minutes = E["debut"].dt.hour * 60 + E["debut"].dt.minute
    mode = int(minutes.mode().iloc[0]) if len(minutes) else 0
    pres = (np.minimum(np.abs(minutes - mode), 1440 - np.abs(minutes - mode)) <= 15)
    jours_obs = max(T.loc[U.notna()].index.normalize().nunique(), 1)
    return {"evenements": E, "nombre": len(E), "heure_modale": f"{mode // 60:02d}:{mode % 60:02d}",
            "part_heure_fixe": float(pres.mean()), "nuits_touchees": int(E["debut"].dt.normalize().nunique()),
            "jours_observes": jours_obs, "recurrente": bool(pres.mean() >= 0.6 and len(E) >= 5),
            "minutes_coupees_max": float(E["duree_min_max"].sum())}


# --------------------------------------------------------------------------------------------- 5. thermique de l'armoire
def thermique(T: pd.DataFrame) -> dict:
    if "t_batt" not in T.columns:
        return {}
    t = T["t_batt"].dropna()
    out = {"t_moy": float(t.mean()), "t_max": float(t.max()), "t_min": float(t.min()), "t_max_t": t.idxmax(),
           "part_sup_30": float((t > 30).mean()), "part_sup_35": float((t > 35).mean()),
           "par_heure": t.groupby(t.index.hour).mean(), "par_jour": t.resample("D").agg(["min", "mean", "max"])}
    if "hr_batt" in T:
        out["hr_moy"] = float(T["hr_batt"].mean())
        out["hr_max"] = float(T["hr_batt"].max())
    if "t_rosee" in T:
        ecart = (T["t_batt"] - T["t_rosee"]).dropna()
        out["ecart_rosee_min"] = float(ecart.min()) if len(ecart) else np.nan
    if "ventil_rpm" in T:
        v = T["ventil_rpm"].fillna(0)
        out["part_ventil"] = float((v > 0).mean())
        out["ventil_quand_chaud"] = float((v[t.reindex(v.index) > 32] > 0).mean()) if (t > 32).any() else np.nan
    # chaleur et activité de la batterie
    p = T.get("p_bat_cmu", T.get("p_bat_site"))
    if p is not None:
        x = pd.concat([t, p.abs().rename("p")], axis=1).dropna()
        if len(x) > 50:
            out["corr_t_puissance"] = float(x.corr().iloc[0, 1])
    return out


# --------------------------------------------------------------------------------------------- 6. chaînes PV
def chaines(J: Journaux) -> dict:
    if not J.a("onduleur"):
        return {}
    d = J.appareils["onduleur"]
    entrees = sorted({int(m.group(1)) for c in d.columns if (m := re.match(r"[UI]pv(\d+)", c))})
    lignes = []
    prod = d[d[_col(d, "Pac(kW)")] > 0.3 * d[_col(d, "Pac(kW)")].max()] if _col(d, "Pac(kW)") else d
    for k in entrees:
        u, i = _col(d, f"Upv{k}(V)"), _col(d, f"Ipv{k}(A)")
        if not u or not i:
            continue
        lignes.append({"entree": f"PV{k}", "mppt": (k + 1) // 2, "u_moy_prod": float(prod[u].mean()), "i_moy_prod": float(prod[i].mean()),
                       "i_max": float(d[i].max()), "u_max": float(d[u].max()),
                       "etat": "inactive (ni tension ni courant)" if d[u].max() < 50 else
                       ("tension sans courant (entrée jumelée ou chaîne ouverte)" if d[i].max() < 0.5 else "active")})
    E = pd.DataFrame(lignes)
    act = E[E["etat"] == "active"]
    if len(act) >= 2:
        moy = act["i_moy_prod"].mean()
        E["ecart_courant"] = np.where(E["etat"] == "active", E["i_moy_prod"] / moy - 1, np.nan)
    mppt = {c.split(" ")[0]: float(d[c].dropna().iloc[-1]) for c in d.columns if re.match(r"MPPT\d+ Edc Total", c) and d[c].notna().any()}
    actifs = {k: v for k, v in mppt.items() if v > 0}
    ecart_mppt = (max(actifs.values()) / min(actifs.values()) - 1) if len(actifs) >= 2 else np.nan
    # évolution : courant de chaque entrée active rapporté à la moyenne des entrées actives, par semaine
    evol = pd.DataFrame()
    if len(act) >= 2:
        cols = [_col(d, f"Ipv{e[2:]}(A)") for e in act["entree"]]
        p = prod[cols]
        r = p.div(p.mean(axis=1), axis=0)
        evol = r.resample("W").median()
        evol.columns = list(act["entree"])
    pac, pdc = _col(d, "Pac(kW)"), _col(d, "Pdc(kW)")
    eff = float((prod[pac] / prod[pdc]).median()) if pac and pdc and len(prod) else np.nan
    return {"entrees": E, "mppt": mppt, "ecart_mppt": ecart_mppt, "evolution": evol, "rendement": eff,
            "pdc_max": float(d[pdc].max()) if pdc else np.nan, "pac_max": float(d[pac].max()) if pac else np.nan,
            "t_max": float(d[_col(d, "Temp(degC)")].max()) if _col(d, "Temp(degC)") else np.nan,
            "mppt_inactifs": [k for k, v in mppt.items() if v == 0]}


# --------------------------------------------------------------------------------------------- 7. phases
def phases(T: pd.DataFrame) -> dict:
    if "desequilibre_i" not in T.columns:
        return {}
    ok = T[T[["pcs_u1", "pcs_u2", "pcs_u3"]].max(axis=1) > 300]
    I = ok[["pcs_i1", "pcs_i2", "pcs_i3"]]
    out = {"desequilibre_median": float(ok["desequilibre_i"].median()), "desequilibre_p90": float(ok["desequilibre_i"].quantile(0.9)),
           "i_moy": I.mean().to_dict(), "part_phase_max": (I.idxmax(axis=1).value_counts(normalize=True)).to_dict(),
           "par_heure": ok.groupby(ok.index.hour)[["pcs_i1", "pcs_i2", "pcs_i3"]].mean(),
           "u_min": float(ok[["pcs_u1", "pcs_u2", "pcs_u3"]].min().min()), "u_max": float(ok[["pcs_u1", "pcs_u2", "pcs_u3"]].max().max())}
    if "desequilibre_u" in ok:
        out["desequilibre_u_max"] = float(ok["desequilibre_u"].max())
    if "pcs_cosphi" in ok:
        faible = ok[ok["pcs_p"].abs() < 3] if "pcs_p" in ok else ok
        out["cosphi_faible_charge"] = float(faible["pcs_cosphi"].abs().median())
        out["cosphi_median"] = float(ok["pcs_cosphi"].abs().median())
    if "pcs_q" in ok:
        out["q_median"] = float(ok["pcs_q"].median())
    if "pcs_f" in ok:
        out["f_min"], out["f_max"] = float(ok["pcs_f"].min()), float(ok["pcs_f"].max())
    return out


def resistance_batterie(T: pd.DataFrame, soc_min: float = 50, soc_max: float = 85) -> dict:
    """Résistance apparente de la batterie (pente tension / courant à SOC voisin), par semaine : indicateur de vieillissement."""
    if not {"bat_u", "bat_i", "soc"} <= set(T.columns):
        return {}
    z = T[["bat_u", "bat_i", "soc"]].dropna()
    z = z[(z["soc"] >= soc_min) & (z["soc"] <= soc_max) & (z["bat_i"].abs() > 1)]
    if len(z) < 100:
        return {}
    b, a = np.polyfit(z["bat_i"] + 0.0, z["bat_u"] - 0.0 * z["soc"], 1)
    # régression multiple u = a + r·i + k·soc (le SOC change aussi la tension à vide)
    X = np.c_[np.ones(len(z)), z["bat_i"], z["soc"]]
    coef, *_ = np.linalg.lstsq(X, z["bat_u"].values, rcond=None)
    sem = []
    for w, g in z.groupby(pd.Grouper(freq="W")):
        if len(g) > 100 and g["bat_i"].std() > 3:
            Xg = np.c_[np.ones(len(g)), g["bat_i"], g["soc"]]
            cg, *_ = np.linalg.lstsq(Xg, g["bat_u"].values, rcond=None)
            sem.append({"semaine": w, "r_ohm": cg[1]})
    return {"r_ohm": float(coef[1]), "u_par_point_soc": float(coef[2]), "u0": float(coef[0]), "releves": len(z),
            "par_semaine": pd.DataFrame(sem)}


# --------------------------------------------------------------------------------------------- liaisons entre paramètres
LIB = {
    "soc": "SOC batterie (%)", "p_charge_site": "Consommation du site (kW)", "p_pv_site": "Production PV (kW)",
    "p_bat_site": "Puissance batterie (kW, + décharge)", "t_batt": "Température armoire batterie (°C)",
    "hr_batt": "Humidité armoire (%)", "ventil_rpm": "Ventilateurs armoire (tr/min)", "pcs_t": "Température PCS (°C)",
    "pcs_cosphi": "cos φ du PCS", "pcs_q": "Puissance réactive PCS (kVAr)", "desequilibre_i": "Déséquilibre des courants (phases)",
    "desequilibre_u": "Déséquilibre des tensions", "pcs_f": "Fréquence (Hz)", "pv_upv_max": "Tension PV max (V)",
    "pv_t": "Température onduleur PV (°C)", "bat_u": "Tension batterie (V)",
    "bat_i": "Courant batterie (A)", "dcdc_t": "Température DC-DC (°C)", "pcs_u1": "Tension phase 1 (V)",
}
INTERPRETATION = {  # liaisons physiques attendues : lecture donnée à l'utilisateur
    frozenset({"soc", "bat_u"}): "La tension de la batterie suit l'état de charge (courbe tension–SOC) : liaison normale.",
    frozenset({"bat_i", "bat_u"}): "La tension baisse quand le courant de décharge augmente : la pente est la résistance interne.",
    frozenset({"p_bat_site", "bat_i"}): "Puissance et courant batterie mesurés par deux appareils différents : leur accord valide les mesures.",
    frozenset({"t_batt", "ventil_rpm"}): "Une armoire bien ventilée voit ses ventilateurs tourner quand la température monte ; "
                                         "l'absence de liaison signale une ventilation inopérante.",
    frozenset({"p_pv_site", "pv_upv_max"}): "Quand le PV produit, la tension tombe au point de puissance maximale ; tension haute et "
                                            "production nulle = onduleur arrêté, panneaux à vide.",
    frozenset({"soc", "p_pv_site"}): "Le PV est coupé quand le SOC atteint la fin de charge : liaison du bridage.",
    frozenset({"p_charge_site", "pcs_cosphi"}): "Le cos φ s'améliore quand la charge active augmente (part fixe de réactif).",
    frozenset({"p_charge_site", "desequilibre_i"}): "Le déséquilibre relatif est plus fort à faible charge (peu d'abonnés actifs).",
    frozenset({"t_batt", "p_bat_site"}): "La batterie chauffe quand elle travaille fort (charge ou décharge).",
    frozenset({"pcs_t", "p_charge_site"}): "Le PCS chauffe avec la puissance qu'il délivre.",
    frozenset({"pv_t", "p_pv_site"}): "L'onduleur PV chauffe avec sa production.",
}


def hors_cycle_journalier(T: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Retire à chaque grandeur sa valeur médiane à la même heure de la journée : ce qui reste montre les liaisons qui ne
    s'expliquent pas seulement par l'alternance jour / nuit (le soleil fait varier presque tout en même temps)."""
    X = T[cols]
    cle = X.index.hour * 12 + X.index.minute // 5
    return X - X.groupby(cle).transform("median")


def liaisons(T: pd.DataFrame, min_releves: int = 200, mode: str = "brut") -> tuple[pd.DataFrame, pd.DataFrame]:
    """Matrice de corrélation (Spearman, robuste aux relations non linéaires) et liste des liaisons triées par force.
    mode « brut » : valeurs mesurées ; mode « hors_cycle » : écarts à la médiane de la même heure (voir ci-dessus)."""
    cols = [c for c in LIB if c in T.columns and T[c].notna().sum() >= min_releves and T[c].nunique() > 3]
    if len(cols) < 2:
        return pd.DataFrame(), pd.DataFrame()
    X = T[cols] if mode == "brut" else hors_cycle_journalier(T, cols)
    C = X.corr(method="spearman", min_periods=min_releves)
    lignes = []
    for i, a in enumerate(cols):
        for b in cols[i + 1:]:
            r = C.loc[a, b]
            if pd.isna(r):
                continue
            n = int(X[[a, b]].dropna().shape[0])
            lignes.append({"parametre_1": LIB[a], "parametre_2": LIB[b], "code_1": a, "code_2": b, "r": float(r), "force": abs(float(r)),
                           "releves": n, "sens": "varient ensemble" if r > 0 else "varient en sens opposé",
                           "lecture": INTERPRETATION.get(frozenset({a, b}), "")})
    L = pd.DataFrame(lignes).sort_values("force", ascending=False).reset_index(drop=True)
    L["niveau"] = pd.cut(L["force"], [0, 0.3, 0.5, 0.7, 1.01], labels=["faible", "modérée", "forte", "très forte"], include_lowest=True)
    C.index = [LIB[c] for c in C.index]
    C.columns = [LIB[c] for c in C.columns]
    return C, L


def liaisons_attendues_absentes(L: pd.DataFrame) -> list[str]:
    """Liaisons physiques qui devraient exister et sont faibles : signal d'anomalie."""
    out = []
    if L.empty:
        return out
    def r(a, b):
        x = L[((L["code_1"] == a) & (L["code_2"] == b)) | ((L["code_1"] == b) & (L["code_2"] == a))]
        return float(x["r"].iloc[0]) if len(x) else None
    v = r("t_batt", "ventil_rpm")
    if v is not None and v < 0.2:
        out.append(f"Température de l'armoire et ventilateurs : liaison {v:+.2f} (attendue nettement positive) — ventilation inopérante.")
    v = r("soc", "bat_u")
    if v is not None and v < 0.5:
        out.append(f"SOC et tension batterie : liaison {v:+.2f} seulement — mesure de SOC ou de tension à vérifier.")
    return out


# --------------------------------------------------------------------------------------------- synthèse pour le diagnostic
def comparer_capacites(T: pd.DataFrame, perte_fixe: float, rendement: float, soc_coupure: float = 10) -> pd.DataFrame:
    """Valide chaque capacité mesurée sur les nuits réelles : SOC du matin prévu par le modèle vs mesuré."""
    cap = capacite_reelle(T)
    N = nuits(T, soc_coupure=soc_coupure)
    lignes = []
    for cle, lib in (("cap_bms_kwh", "BMS"), ("cap_bilan_kwh", "bilan énergie / SOC")):
        if cap.get(cle):
            v = verifier_modele(T, N, cap[cle], soc_coupure, perte_fixe, rendement)
            if len(v):
                lignes.append({"source": lib, "code": "bms" if cle == "cap_bms_kwh" else "bilan", "cap100_kwh": cap[cle],
                               "ecart_moyen_pts": float(v["ecart_pts"].mean()), "ecart_abs_median_pts": float(v["ecart_pts"].abs().median()),
                               "nuits": len(v)})
    return pd.DataFrame(lignes)


def mesures_pour_autonomie(T: pd.DataFrame, choix_capacite: str = "auto", perte_fixe: float | None = None,
                           rendement: float | None = None, soc_coupure: float = 10) -> dict:
    """Mesures utilisées par le calcul d'autonomie. Choix « auto » : la capacité (BMS ou bilan) qui reproduit le mieux le
    SOC du matin mesuré sur les nuits réelles."""
    cap = capacite_reelle(T)
    validation = pd.DataFrame()
    if choix_capacite == "auto":
        choix_capacite = "bms"
        if perte_fixe is not None and rendement is not None:
            validation = comparer_capacites(T, perte_fixe, rendement, soc_coupure)
            if len(validation):
                choix_capacite = validation.sort_values("ecart_abs_median_pts")["code"].iloc[0]
    cap100 = cap.get("cap_bms_kwh") if choix_capacite == "bms" else cap.get("cap_bilan_kwh")
    cap100 = cap100 or cap.get("cap_bms_kwh") or cap.get("cap_bilan_kwh")
    out = {"cap100_kwh": cap100, "source": ("mesurée par le BMS (journaux 5 min)" if cap100 == cap.get("cap_bms_kwh")
                                            else "mesurée par bilan énergie / SOC (journaux 5 min)"),
           "choix": choix_capacite, "validation": validation, **cap}
    if "soc" in T:
        s17 = T["soc"][(T.index.hour == 17) & (T.index.minute == 0)].dropna()
        out["soc17_mesures"] = s17
        out["soc17_median"] = float(s17.median()) if len(s17) else np.nan
        out["soc17_min"] = float(s17.min()) if len(s17) else np.nan
    return out


def diagnostic_journaux(J: Journaux, T: pd.DataFrame, site, alarmes: pd.DataFrame | None = None) -> list[dict]:
    from .pv_perf import _fr_texte
    R = []

    def ajout(domaine, gravite, titre, constat, preuves, confiance, action):
        R.append({"domaine": domaine, "gravite": gravite, "titre": titre, "constat": _fr_texte(constat),
                  "preuves": _fr_texte(preuves) + " (journaux 5 minutes)", "confiance": confiance, "action": action})
    seuil = (site.soc_max * 100 - 2) if site.soc_max else 90
    b = bridage_confirme(T, seuil)
    if b and b["arret_plein"] > 0:
        ajout("Production PV", "Majeure", "Bridage du PV confirmé par l'état de charge",
              f"Entre 9 h et 16 h, l'onduleur PV est arrêté sur {b['part_arret_plein']:.0%} des relevés, toujours avec une batterie "
              f"à {b['seuil']:.0f} % ou plus (médiane {b['soc_median_arret']:.0f} %).",
              f"Tension des panneaux pendant ces arrêts : {b['upv_median_arret']:.0f} V (tension à vide) contre "
              f"{b['upv_median_production']:.0f} V en production : les panneaux sont sains, l'onduleur est arrêté volontairement.",
              "Élevée", "Ce n'est pas une panne : valoriser l'énergie disponible en journée (usages productifs, nouveaux abonnés).")
    if b and b["part_arret_autre"] > 0.02:
        ajout("Production PV", "Majeure", "Arrêts du PV en journée sans batterie pleine",
              f"{b['arret_autre']} relevés de jour ({b['part_arret_autre']:.0%}) où l'onduleur PV ne produit pas alors que la batterie "
              "n'est pas pleine.", "Relevés 9 h – 16 h, SOC sous le seuil de fin de charge.", "Moyenne",
              "Rapprocher des alarmes onduleur et de la météo ; vérifier disjoncteurs DC et sectionneurs.")
    c = coupures(T, alarmes)
    if c and c["nombre"]:
        grav = "Critique" if c["recurrente"] else "Majeure"
        ajout("Exploitation", grav, "Coupures courtes du réseau des abonnés" + (" à heure fixe" if c["recurrente"] else ""),
              f"{c['nombre']} coupure(s) du bus AC sur {c['jours_observes']} jours ({c['nuits_touchees']} jour(s) touché(s))"
              + (f", presque toujours vers {c['heure_modale']} ({c['part_heure_fixe']:.0%})" if c["recurrente"] else "") + ".",
              f"Tension des trois phases à 0 V ; SOC juste avant : médiane {c['evenements']['soc_avant'].median():.0f} % "
              f"(la batterie n'était pas vide) ; durée de chaque coupure : entre 1 et {c['evenements']['duree_min_max'].median():.0f} min.",
              "Élevée", "Une coupure quotidienne à heure fixe avec batterie disponible signe une tâche programmée (redémarrage, autotest, "
              "calibration) : la faire désactiver ou déplacer par le fournisseur. Elle explique les alarmes de communication des auxiliaires "
              "de l'armoire à la même heure.")
    th = thermique(T)
    if th:
        if th.get("part_ventil", 1) < 0.05 and th["t_moy"] > 30:
            ajout("Stockage", "Majeure", "Armoire batterie chaude et ventilation presque à l'arrêt",
                  f"Température du compartiment batterie : {th['t_moy']:.1f} °C en moyenne (max {th['t_max']:.1f} °C) ; ventilateurs en marche "
                  f"sur {th['part_ventil']:.1%} des relevés seulement.",
                  f"{th['part_sup_30']:.0%} du temps au-dessus de 30 °C ; humidité moyenne {th.get('hr_moy', np.nan):.0f} %.", "Élevée",
                  "Inspecter ventilateurs, unité thermique (TCU) et climatiseur ; les batteries lithium vieillissent nettement plus vite "
                  "au-dessus de 30 °C.")
        elif th["t_moy"] > 30:
            ajout("Stockage", "Modérée", "Armoire batterie chaude", f"Température moyenne {th['t_moy']:.1f} °C, maximum {th['t_max']:.1f} °C.",
                  f"{th['part_sup_30']:.0%} du temps au-dessus de 30 °C.", "Élevée", "Vérifier la climatisation de l'armoire.")
    ch = chaines(J)
    if ch:
        if ch["mppt_inactifs"]:
            ajout("Production PV", "Modérée", "Entrée(s) MPPT jamais utilisée(s)",
                  f"{', '.join(ch['mppt_inactifs'])} : aucune énergie produite depuis la mise en service.",
                  "Tension et courant nuls sur ces entrées.", "Moyenne",
                  "Vérifier sur les plans si ces entrées sont prévues vides ; sinon, rechercher une chaîne déconnectée.")
        E = ch["entrees"]
        if "ecart_courant" in E and E["ecart_courant"].abs().max() > 0.10:
            pire = E.loc[E["ecart_courant"].abs().idxmax()]
            ajout("Production PV", "Majeure", "Chaîne PV déséquilibrée",
                  f"L'entrée {pire['entree']} débite {pire['ecart_courant']:+.0%} par rapport à la moyenne des entrées actives.",
                  "Courants moyens en forte production.", "Moyenne", "Contrôler la chaîne (ombrage, salissure, connecteurs, module défectueux).")
        elif ch["ecart_mppt"] == ch["ecart_mppt"]:
            ajout("Production PV", "Information", "Chaînes PV équilibrées",
                  f"Écart d'énergie entre MPPT actifs : {ch['ecart_mppt']:.1%} ; rendement de l'onduleur {ch['rendement']:.1%}.",
                  "Énergies DC cumulées par MPPT et courants des entrées.", "Élevée", "Rien à faire.")
    ph = phases(T)
    if ph:
        if ph["desequilibre_median"] > 0.25:
            ajout("Exploitation", "Majeure" if ph["desequilibre_median"] > 0.4 else "Modérée", "Déséquilibre entre les phases du réseau",
                  f"Écart médian entre la phase la plus chargée et la moins chargée : {ph['desequilibre_median']:.0%} du courant moyen "
                  f"(10 % du temps au-delà de {ph['desequilibre_p90']:.0%}).",
                  "Courants Iac1, Iac2, Iac3 du PCS.", "Élevée",
                  "Rééquilibrer les branchements des abonnés entre les phases : cela soulage le PCS et limite les chutes de tension.")
        if ph.get("cosphi_faible_charge", 1) < 0.85:
            ajout("Exploitation", "Modérée", "Facteur de puissance bas à faible charge",
                  f"cos φ médian {ph['cosphi_faible_charge']:.2f} quand la charge est inférieure à 3 kW ; puissance réactive médiane "
                  f"{ph.get('q_median', np.nan):.2f} kVAr.", "Mesures du PCS.", "Moyenne",
                  "Part fixe de réactif (transformateur, lignes, équipements inductifs) : à examiner si elle pèse sur les pertes.")
    N = nuits(T, soc_coupure=site.soc_min * 100)
    if len(N):
        mini = N.loc[N["soc_min"].idxmin()]
        if mini["soc_min"] <= site.soc_min * 100 + 15:
            ajout("Autonomie", "Majeure", "Nuits avec une marge faible avant la coupure",
                  f"{int((N['etat'] != 'marge suffisante').sum())} nuit(s) sur {len(N)} sont descendues à moins de 15 points du seuil "
                  f"de coupure ; minimum {mini['soc_min']:.0f} % le {mini['heure_soc_min']:%d/%m/%Y à %H:%M}.",
                  f"SOC à 17 h : médiane {N['soc_soir'].median():.0f} % ; SOC au matin : médiane {N['soc_matin'].median():.0f} %.",
                  "Élevée", "Ces nuits suivent en général une journée peu ensoleillée : surveiller la croissance de la consommation de nuit.")
    cap = capacite_reelle(T)
    if cap.get("cap_bms_kwh") or cap.get("cap_bilan_kwh"):
        ecart = (cap["cap_bms_kwh"] / cap["cap_bilan_kwh"] - 1) if cap.get("cap_bms_kwh") and cap.get("cap_bilan_kwh") else np.nan
        ajout("Stockage", "Modérée" if ecart == ecart and abs(ecart) > 0.1 else "Information", "Capacité réelle de la batterie mesurée",
              f"Le BMS déclare {cap.get('cap_bms_kwh', np.nan):.1f} kWh pour 100 % de SOC ; le bilan énergie / SOC des soirées donne "
              f"{cap.get('cap_bilan_kwh', np.nan):.1f} kWh"
              + (f" ({ecart:+.0%} d'écart)" if ecart == ecart else "") + ".",
              f"Bilan sur {len(cap.get('soirees', []))} soirées sans charge (10–90 % : {cap.get('cap_bilan_p10', np.nan):.0f}–"
              f"{cap.get('cap_bilan_p90', np.nan):.0f} kWh).", "Élevée",
              "L'application retient la capacité qui reproduit le mieux le SOC du matin mesuré. Un BMS nettement plus optimiste que le "
              "bilan peut signaler un étalonnage du SOC à refaire ou un début de vieillissement : à suivre d'un export à l'autre.")
    L = liaisons(T)[1]
    for a in liaisons_attendues_absentes(L):
        ajout("Données", "Modérée", "Liaison physique attendue absente", a, "Corrélation de Spearman sur les relevés 5 minutes.",
              "Moyenne", "Vérifier l'équipement ou le capteur concerné.")
    return R
