"""Interface commune aux pages « Analyse de performance des centrales » (exports SmartLogger HistoryData).

Chaque page appelle `contexte()` : chargement ou choix de l'archive, paramètres de la centrale, période d'analyse.
Ces réglages sont partagés par toutes les pages de la section (st.session_state, préfixe « pvp_ »).
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import streamlit as st

from . import pv_logs as PL
from . import pv_perf as P
from .data import AMBER, BLUE, GOLD, GREEN, GREY, NAVY, RED  # noqa: F401 (réexportés pour les pages : U.GREEN…)
from .ui import plotly_base_layout

CLE_ARCHIVES = "pv_perf_archives"   # registre de fichiers : archives déposées
CLE_SITES = "pv_perf_sites"         # registre : paramètres de centrale par archive
RACINE = Path(__file__).resolve().parent.parent

COULEURS = {
    "pv": "#F2A900", "pcs_in": "#2E7D32", "pcs_out": "#C0504D", "ess_ch": "#5B9A5F", "ess_dis": "#E07B53",
    "conso": NAVY, "pv_direct": "#FFD45C", "sl_yield": GREY, "sl_grid": "#7A5C61", "potentiel": "#9BB7D4",
    "non_valorise": "#E6B0AA",
}
COULEUR_GRAVITE = {"Critique": RED, "Majeure": AMBER, "Modérée": GOLD, "Information": BLUE}
COULEUR_NATURE = {"mesuré": ("#E6F2E7", "#1B4D1E"), "calculé": ("#E3ECF8", "#1F3864"),
                  "estimé": ("#FBEEDD", "#8A5400"), "non disponible": ("#ECECEC", "#555555")}


# ----------------------------------------------------------------------------------------- formats
def fr(x, d: int = 1, unite: str = "") -> str:
    if x is None or (isinstance(x, float) and (np.isnan(x) or np.isinf(x))) or (not isinstance(x, (int, float, np.number))):
        return "—"
    s = f"{x:,.{d}f}".replace(",", " ").replace(".", ",")
    return f"{s} {unite}".strip()


def pct(x, d: int = 1) -> str:
    return "—" if x is None or pd.isna(x) or np.isinf(x) else f"{x * 100:.{d}f} %".replace(".", ",")


def energie(x, d: int = 1) -> str:
    if x is None or pd.isna(x):
        return "—"
    return fr(x / 1000, 2, "MWh") if abs(x) >= 10000 else fr(x, d, "kWh")


def date_fr(t, heure: bool = False) -> str:
    if t is None or pd.isna(t):
        return "—"
    return pd.Timestamp(t).strftime("%d/%m/%Y %H:%M" if heure else "%d/%m/%Y")


MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def mois_fr(p, court: bool = False) -> str:
    p = pd.Period(p, freq="M") if not isinstance(p, pd.Period) else p
    m = MOIS[p.month - 1]
    return f"{m[:4] + '.' if court and len(m) > 4 else m} {p.year}"


def badge(nature: str) -> str:
    bg, fg = COULEUR_NATURE.get(nature, ("#ECECEC", "#555"))
    return (f'<span style="background:{bg};color:{fg};border-radius:999px;padding:1px 8px;font-size:.72rem;'
            f'font-weight:700">{nature}</span>')


def fig(f, hauteur: int = 380, legende: bool = True):
    f = plotly_base_layout(f, height=hauteur, legend=legende)
    return f


def carte(titre: str, valeur: str, detail: str = "", couleur: str = NAVY, nature: str | None = None) -> str:
    b = f"<div style='margin-top:4px'>{badge(nature)}</div>" if nature else ""
    return f"""<div style="background:#fff;border:1px solid #E3E6EA;border-left:4px solid {couleur};border-radius:12px;
padding:.7rem .9rem;height:100%;box-shadow:0 1px 4px rgba(5,46,22,.06)">
<div style="font-size:.70rem;letter-spacing:.05em;text-transform:uppercase;color:#5A6270;font-weight:700">{titre}</div>
<div style="font-size:1.45rem;font-weight:800;color:#0F1F33;font-family:Outfit,sans-serif;line-height:1.25">{valeur}</div>
<div style="font-size:.78rem;color:#5A6270">{detail}</div>{b}</div>"""


def rangee(cartes: list[str], n: int | None = None):
    n = n or len(cartes)
    for i in range(0, len(cartes), n):
        cols = st.columns(n)
        for c, h in zip(cols, cartes[i:i + n]):
            c.markdown(h, unsafe_allow_html=True)
        st.write("")


def note(texte: str):
    st.markdown(f"<div style='background:#F4F7FB;border:1px solid #DCE4EE;border-radius:10px;padding:.55rem .8rem;"
                f"font-size:.86rem;color:#33415C'>{texte}</div>", unsafe_allow_html=True)


def csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(sep=";", decimal=",").encode("utf-8-sig")


# ----------------------------------------------------------------------------------------- référentiel des sites
COLS_REF = ["nom", "phase", "numero", "region", "departement", "arrondissement", "puissance_kwc", "lat", "lon", "antenne",
            "distance_km", "site_id", "libelle"]


def _octets_classeur() -> bytes | None:
    """Le même classeur que la page « Parc solaire » : celui de la session, sinon celui de la base, sinon le classeur
    par défaut de l'application."""
    if st.session_state.get("file_bytes"):
        return st.session_state["file_bytes"]
    try:
        from .storage import charger_fichiers
        f = charger_fichiers("classeur_principal")
        if f:
            return f[0]["contenu"]
    except Exception:  # noqa: BLE001
        pass
    p = RACINE / "data.xlsx"
    return p.read_bytes() if p.exists() else None


@st.cache_data(show_spinner=False, max_entries=4)
def _sites_du_classeur(octets: bytes) -> pd.DataFrame:
    from .data import load_workbook_data
    from .maintenance import referentiel_sites as _ref
    d = load_workbook_data(octets)
    if d.sites is None or d.sites.empty:
        return pd.DataFrame(columns=COLS_REF)
    x = _ref(d.sites)
    x = x.rename(columns={"Phase": "phase", "N°": "numero", "Nom du site": "nom", "Région": "region", "Département": "departement",
                          "Arrondissement": "arrondissement", "Puissance (kWc)": "puissance_kwc", "Latitude (N)": "lat",
                          "Longitude (E)": "lon", "Antenne proposée": "antenne", "Distance au centre antenne (km)": "distance_km"})
    for c in COLS_REF:
        if c not in x.columns:
            x[c] = None
    x["lat"] = pd.to_numeric(x["lat"], errors="coerce")
    x["lon"] = pd.to_numeric(x["lon"], errors="coerce")
    return x[COLS_REF].dropna(subset=["nom"]).reset_index(drop=True)


def _etats_fonctionnement(ref: pd.DataFrame) -> pd.Series:
    """État de fonctionnement affiché dans « Parc solaire » (journal de maintenance + suivi de la maintenance)."""
    if "pvp_etats" not in st.session_state:
        try:
            from .gmao_ui import classes_sites
            r = ref.rename(columns={"nom": "Nom du site"})
            c = classes_sites(r)
            st.session_state["pvp_etats"] = c if c is not None else pd.Series(dtype=object)
        except Exception:  # noqa: BLE001
            st.session_state["pvp_etats"] = pd.Series(dtype=object)
    return st.session_state["pvp_etats"]


def referentiel_sites() -> pd.DataFrame:
    """Référentiel des centrales tel qu'affiché dans la page « Parc solaire » (classeur principal), complété par les
    fichiers CSV du dossier data/ pour les centrales absentes du classeur."""
    octets = _octets_classeur()
    x = _sites_du_classeur(octets) if octets else pd.DataFrame(columns=COLS_REF)
    from .loader import antennes_publiees, sites_en_vigueur
    x, sv = antennes_publiees(x, "antenne", phase="phase", numero="numero"), sites_en_vigueur()
    if sv is not None and len(x):
        d = dict(zip(sv["Phase"].astype(str) + "|" + sv["N°"].map("{:g}".format), sv["Distance au centre antenne (km)"]))
        x["distance_km"] = (x["phase"].astype(str) + "|" + pd.to_numeric(x["numero"], errors="coerce").map("{:g}".format)).map(d)
    try:
        p = pd.read_csv(RACINE / "data" / "puissances_sites_aer.csv")
        s_ = pd.read_csv(RACINE / "data" / "sites_officiels_aer.csv")
        c = s_.merge(p, on="nom", how="outer")
        c = c[~c["nom"].isin(x["nom"])]
        if len(c):
            c["site_id"] = c["nom"]
            c["libelle"] = c["nom"] + " (" + c["region"].fillna("—").astype(str) + ")"
            x = pd.concat([x, c], ignore_index=True)
    except Exception:  # noqa: BLE001
        pass
    for c in COLS_REF:
        if c not in x.columns:
            x[c] = None
    x = x[COLS_REF].copy()
    et = _etats_fonctionnement(x)
    x["etat"] = x["site_id"].map(et) if len(et) else None
    return x.sort_values("nom").reset_index(drop=True)


def carte_parc_solaire(ligne: pd.DataFrame, zone=st) -> None:
    """Affiche les informations de la centrale issues de la page « Parc solaire »."""
    if ligne is None or ligne.empty:
        return
    r = ligne.iloc[0]
    v = lambda c: (r.get(c) if r.get(c) is not None and not (isinstance(r.get(c), float) and np.isnan(r.get(c))) and str(r.get(c)) not in ("", "nan", "None") else None)  # noqa: E731
    num = v("numero")
    num = (str(int(float(num))) if num is not None and str(num).replace(".0", "").isdigit() else num)
    items = [("Phase", v("phase")), ("N°", num), ("Région", v("region")), ("Département", v("departement")),
             ("Arrondissement", v("arrondissement")),
             ("Puissance", fr(float(v("puissance_kwc")), 1, "kWc") if v("puissance_kwc") is not None else None),
             ("Coordonnées", f"{fr(v('lat'), 4)} °N · {fr(v('lon'), 4)} °E" if v("lat") is not None else None),
             ("Antenne", v("antenne")),
             ("Distance à l'antenne", fr(float(v("distance_km")), 0, "km") if v("distance_km") is not None else None),
             ("État de fonctionnement", v("etat") or "non renseigné")]
    cellules = "".join(f"<div><div style='font-size:.68rem;color:#5A6270;text-transform:uppercase;font-weight:700'>{a}</div>"
                       f"<div style='font-weight:700;color:#0F1F33'>{b or '—'}</div></div>" for a, b in items)
    zone.markdown(f"<div style='border:1px solid #CFE3D6;background:#F0FDF4;border-radius:12px;padding:.7rem .9rem;margin:.3rem 0 .6rem 0'>"
                  f"<div style='font-weight:800;color:#14532D;margin-bottom:.4rem'>🛰️ Informations de la page « Parc solaire »</div>"
                  f"<div style='display:grid;grid-template-columns:repeat(5,minmax(0,1fr));gap:.5rem .9rem'>{cellules}</div></div>",
                  unsafe_allow_html=True)


def _normaliser(nom: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(nom)).encode("ascii", "ignore").decode().lower()
    return " ".join(t.replace("-", " ").replace("'", " ").split())


# ----------------------------------------------------------------------------------------- bibliothèque des centrales
# Une centrale = une archive (registre « pv_perf_zip_<centrale> », une ligne de fichier) + une ligne dans le registre
# « pv_perf_sites » (fiche, nom du fichier déposé, date et auteur du dépôt, résumé des indicateurs).
# Les archives ne sont lues en base qu'à la consultation de la centrale. L'ancien registre commun « pv_perf_archives »
# (versions précédentes) est relu puis migré au premier enregistrement.
PREFIXE_ZIP = "pv_perf_zip_"


def _registre_zip(cle: str) -> str:
    import hashlib as _h
    base = "".join(ch if ch.isalnum() else "_" for ch in _normaliser(cle))[:40].strip("_")
    return f"{PREFIXE_ZIP}{base}_{_h.sha1(cle.encode()).hexdigest()[:6]}"


def _cache_archives() -> dict[str, bytes]:
    """Archives déjà lues pendant la session (et, au premier appel, celles de l'ancien registre commun)."""
    if "pvp_lib" not in st.session_state:
        lib = {}
        try:
            from .storage import charger_fichiers
            lib = {f["fichier"]: f["contenu"] for f in charger_fichiers(CLE_ARCHIVES)}
        except Exception:  # noqa: BLE001
            pass
        st.session_state["pvp_lib"] = lib
        st.session_state["pvp_legacy"] = set(lib)
    return st.session_state["pvp_lib"]


def _bibliotheque() -> dict[str, bytes]:  # compatibilité
    return _cache_archives()


def _parametres_sites() -> pd.DataFrame:
    if "pvp_sites" not in st.session_state:
        df = None
        try:
            from .storage import charger
            df = charger(CLE_SITES)
        except Exception:  # noqa: BLE001
            df = None
        st.session_state["pvp_sites"] = df if df is not None else pd.DataFrame(columns=["fichier"])
    return st.session_state["pvp_sites"]


def liste_centrales() -> list[str]:
    """Clés des centrales enregistrées (fiche en base ou archive chargée pendant la session)."""
    sp = _parametres_sites()
    cles_ = list(sp["fichier"].dropna().astype(str)) if "fichier" in sp else []
    for k in _cache_archives():
        if k not in cles_:
            cles_.append(k)
    return sorted(set(cles_), key=lambda k: _libelle_centrale(k).lower())


def _libelle_centrale(cle: str) -> str:
    if "(" in cle and " — " not in cle:  # homonyme : « Nom (Phase, Région) »
        return cle
    d = fiche_courante(cle)
    return str(_v(d, "site", cle.split(" — ")[0]))


def contenu_archive(cle: str) -> bytes | None:
    lib = _cache_archives()
    if cle in lib:
        return lib[cle]
    try:
        from .storage import charger_fichiers
        f = charger_fichiers(_registre_zip(cle))
        if f:
            lib[cle] = f[0]["contenu"]
            return lib[cle]
    except Exception:  # noqa: BLE001
        pass
    return None


def centrale_existante(nom: str) -> str | None:
    """Clé de la centrale déjà enregistrée sous ce nom (accents, casse et tirets ignorés), sinon None."""
    cible = _normaliser(nom)
    for k in liste_centrales():
        if _normaliser(k) == cible:
            return k
    if "(" in nom:  # homonyme : seule la clé complète (nom + phase + région) fait foi
        return None
    for k in liste_centrales():
        if "(" not in k and (_normaliser(_libelle_centrale(k)) == cible or _normaliser(k.split(" — ")[0]) == cible):
            return k
    return None


def _resume(contenu: bytes, nom_fichier: str, d: dict) -> dict:
    """Résumé enregistré avec la centrale (affiché dans la liste sans relire l'archive)."""
    try:
        exp = _lire(empreinte(contenu), contenu, nom_fichier)
    except ValueError:
        return {}
    site = _site_depuis(d, d.get("fichier", ""))
    H = exp.H
    H30 = H[H.index >= H.index.max().normalize() - pd.Timedelta(days=29)]
    k = P.indicateurs(H30, site)
    au = P.autonomie(H, site) if "conso" in H.columns else {}
    return {"res_debut": f"{exp.debut:%Y-%m-%d}", "res_fin": f"{exp.fin:%Y-%m-%d %H:%M}",
            "res_couverture": round(P.qualite(H)["couverture"], 4), "res_pv_j": round(k.get("pv_jour", np.nan), 1),
            "res_conso_j": round(k.get("conso_jour", np.nan), 1),
            "res_productible": round(k.get("productible", np.nan), 3) if site.pc_connue else "",
            "res_extinction": (au.get("heure_extinction") or "> 72 h") + (f" J+{au['jour_extinction']}" if au.get("jour_extinction") else "")
            if au else "", "res_alarmes": len(exp.alarmes)}


def _migrer_ancien_registre() -> None:
    """Réécrit chaque archive de l'ancien registre commun dans son propre registre, puis vide l'ancien."""
    anciens = st.session_state.get("pvp_legacy") or set()
    if not anciens:
        return
    from .storage import enregistrer_fichiers
    lib = _cache_archives()
    for k in list(anciens):
        if k in lib and enregistrer_fichiers(_registre_zip(k), [{"fichier": k, "contenu": lib[k]}], "migration"):
            anciens.discard(k)
    if not anciens:
        enregistrer_fichiers(CLE_ARCHIVES, [], "archives migrées vers un registre par centrale")
    st.session_state["pvp_legacy"] = anciens


def enregistrer_centrale(cle: str, contenu: bytes | None, champs: dict, nom_fichier: str | None = None) -> bool:
    """Enregistre (ou écrase) la centrale `cle` : archive (si fournie) + fiche + résumé. Renvoie True si la base est à jour ;
    sinon les données restent disponibles pour la session."""
    from .auth import utilisateur
    sp = _parametres_sites()
    ancien = fiche_courante(cle)
    ligne = {**ancien, **{k: v for k, v in champs.items()}, "fichier": cle}
    if contenu is not None:
        _cache_archives()[cle] = contenu
        u = utilisateur() or {}
        ligne.update({"nom_fichier": nom_fichier or "", "date_depot": pd.Timestamp.now().strftime("%Y-%m-%d %H:%M"),
                      "auteur_depot": u.get("nom") or u.get("login") or ""})
        if ancien.get("date_depot"):
            ligne["remplacements"] = int(float(_v(ancien, "remplacements", 0))) + 1
    arch = contenu if contenu is not None else contenu_archive(cle)
    if arch is not None:
        ligne.update(_resume(arch, ligne.get("nom_fichier") or cle.split(" — ")[-1], ligne))
    st.session_state["pvp_sites"] = pd.concat([sp[sp["fichier"] != cle], pd.DataFrame([ligne]).astype(str)], ignore_index=True)
    st.session_state.pop("pvp_memo", None)
    try:
        from .storage import enregistrer, enregistrer_fichiers
        ok = True
        if contenu is not None:
            ok = enregistrer_fichiers(_registre_zip(cle), [{"fichier": cle, "contenu": contenu}],
                                      f"export SmartLogger — {ligne.get('site', cle)}")
        ok2 = enregistrer(CLE_SITES, st.session_state["pvp_sites"].astype(str), f"centrale {ligne.get('site', cle)}")
        if ok and ok2:
            _migrer_ancien_registre()
        return bool(ok and ok2)
    except Exception:  # noqa: BLE001
        return False


# ----------------------------------------------------------------------------------------- journaux 5 minutes
PREFIXE_LOGS = "pv_perf_logs_"


def _registre_logs(cle: str) -> str:
    return _registre_zip(cle).replace(PREFIXE_ZIP, PREFIXE_LOGS, 1)


def journaux_fichiers(cle: str) -> list[tuple[str, bytes]]:
    cache = st.session_state.setdefault("pvp_logs", {})
    if cle not in cache:
        try:
            from .storage import charger_fichiers
            cache[cle] = [(f["fichier"], f["contenu"]) for f in charger_fichiers(_registre_logs(cle))]
        except Exception:  # noqa: BLE001
            cache[cle] = []
    return cache[cle]


def enregistrer_journaux(cle: str, nouveaux: list[tuple[str, bytes]], remplacer: bool = False) -> bool:
    """Ajoute des journaux d'appareil à la centrale (un fichier de même nom est remplacé), ou remplace tout le jeu."""
    actuels = [] if remplacer else [f for f in journaux_fichiers(cle) if f[0] not in {n for n, _ in nouveaux}]
    tous = actuels + list(nouveaux)
    st.session_state.setdefault("pvp_logs", {})[cle] = tous
    st.session_state.pop("pvp_memo", None)
    J = _lire_journaux(_empreinte_logs(tous), tuple(tous))
    enregistrer_centrale(cle, None, {"logs_fichiers": len(tous), "logs_debut": f"{J.debut:%Y-%m-%d}" if J.debut is not None else "",
                                     "logs_fin": f"{J.fin:%Y-%m-%d %H:%M}" if J.fin is not None else ""})
    try:
        from .storage import enregistrer_fichiers
        return bool(enregistrer_fichiers(_registre_logs(cle), [{"fichier": n, "contenu": c} for n, c in tous],
                                         f"journaux 5 min — {_libelle_centrale(cle)}"))
    except Exception:  # noqa: BLE001
        return False


def supprimer_journaux(cle: str) -> bool:
    st.session_state.setdefault("pvp_logs", {})[cle] = []
    st.session_state.pop("pvp_memo", None)
    enregistrer_centrale(cle, None, {"logs_fichiers": 0, "logs_debut": "", "logs_fin": ""})
    try:
        from .storage import enregistrer_fichiers
        return bool(enregistrer_fichiers(_registre_logs(cle), [], "journaux supprimés"))
    except Exception:  # noqa: BLE001
        return False


def _empreinte_logs(fichiers) -> str:
    h = hashlib.sha1()
    for n, c in fichiers:
        h.update(n.encode()); h.update(hashlib.sha1(c).digest())
    return h.hexdigest()[:16]


@st.cache_data(show_spinner=False, max_entries=6)
def _lire_journaux(empr: str, _fichiers: tuple) -> PL.Journaux:  # noqa: ARG001
    return PL.charger_journaux(list(_fichiers))


def supprimer_centrale(cle: str) -> bool:
    sp = _parametres_sites()
    st.session_state["pvp_sites"] = sp[sp["fichier"] != cle].reset_index(drop=True)
    _cache_archives().pop(cle, None)
    (st.session_state.get("pvp_legacy") or set()).discard(cle)
    if st.session_state.get("pvp_fichier") == cle:
        st.session_state.pop("pvp_fichier", None)
    try:
        from .storage import enregistrer, enregistrer_fichiers
        ok = enregistrer_fichiers(_registre_zip(cle), [], "centrale supprimée")
        enregistrer_fichiers(_registre_logs(cle), [], "centrale supprimée")
        st.session_state.get("pvp_logs", {}).pop(cle, None)
        ok2 = enregistrer(CLE_SITES, st.session_state["pvp_sites"].astype(str), "centrale supprimée")
        if st.session_state.get("pvp_legacy") is not None:
            enregistrer_fichiers(CLE_ARCHIVES, [{"fichier": k, "contenu": _cache_archives()[k]}
                                                for k in st.session_state["pvp_legacy"] if k in _cache_archives()], "mise à jour")
        return bool(ok and ok2)
    except Exception:  # noqa: BLE001
        return False


def _enregistrer_bibliotheque() -> bool:  # compatibilité : enregistre la fiche de la centrale courante
    cle = st.session_state.get("pvp_fichier")
    return enregistrer_centrale(cle, None, fiche_courante(cle)) if cle else False


@st.cache_data(show_spinner=False, max_entries=6)
def _lire(empreinte: str, contenu: bytes, nom: str) -> P.Export:  # noqa: ARG001 (empreinte : clé de cache lisible)
    return P.charger_archive(contenu, nom)


def empreinte(contenu: bytes) -> str:
    return hashlib.sha1(contenu).hexdigest()[:16]


# ----------------------------------------------------------------------------------------- contexte
@dataclass
class Contexte:
    exp: P.Export
    site: P.Site
    H: pd.DataFrame            # période choisie
    Htout: pd.DataFrame        # tout l'historique
    debut: date
    fin: date
    fichier: str
    cle: str                   # clé de cache des calculs (archive + période + paramètres)

    def memo(self, nom: str, fn, *args):
        """Mémoïse un calcul coûteux pour ce contexte (évite de recalculer à chaque interaction)."""
        cache = st.session_state.setdefault("pvp_memo", {})
        k = (self.cle, nom)
        if k not in cache:
            if len(cache) > 60:
                cache.clear()
            cache[k] = fn(*args)
        return cache[k]

    @property
    def journaux(self) -> PL.Journaux | None:
        f = journaux_fichiers(self.fichier)
        if not f:
            return None
        return _lire_journaux(_empreinte_logs(f), tuple(f))

    @property
    def T(self) -> pd.DataFrame:
        """Table 5 minutes commune (tous les journaux), ou vide."""
        J = self.journaux
        return self.memo("T5", PL.tableau_commun, J) if J is not None else pd.DataFrame()

    @property
    def mesures(self) -> dict | None:
        T = self.T
        if T.empty:
            return None
        choix = st.session_state.get("pvp_choix_capacite", "auto")
        fx = self.memo("pertes_fixes_tout", P.ajuster_pertes_fixes, self.Htout) or {}
        return self.memo(f"mesures_{choix}", PL.mesures_pour_autonomie, T, choix, fx.get("perte_fixe_kw", 0.0),
                         min(fx.get("rendement_marginal", 0.95), 1.0) if fx else 0.92, self.site.soc_min * 100)

    @property
    def classes(self) -> pd.DataFrame:
        return self.memo("classes", P.classer_heures, self.H, self.site)

    @property
    def jours(self) -> pd.DataFrame:
        return self.memo("jours", P.journalier, self.H)

    @property
    def mois(self) -> pd.DataFrame:
        return self.memo("mois", P.mensuel, self.H)

    @property
    def kpi(self) -> dict:
        return self.memo("kpi", P.indicateurs, self.H, self.site)

    @property
    def constats(self) -> list[dict]:
        def calc():
            base = P.diagnostic(self.exp, self.H, self.site, self.mesures)
            J = self.journaux
            if J is None:
                return base
            # constats confirmés ou remplacés par les mesures 5 minutes
            remplaces = {"Onduleur PV à l'arrêt en plein jour"}
            base = [c for c in base if c["titre"] not in remplaces]
            for c in base:
                if c["titre"] == "Alarmes répétitives à heure fixe":
                    c["action"] += " Voir aussi le constat « Coupures courtes du réseau » : les journaux 5 minutes l'expliquent."
            ordre = {g: i for i, g in enumerate(P.GRAVITES)}
            return sorted(base + PL.diagnostic_journaux(J, self.T, self.site, self.exp.alarmes),
                          key=lambda r: ordre.get(r["gravite"], 9))
        return self.memo("constats", calc)


PHASES = ["", "Phase 1", "Phase 2", "Phase 3", "Phase 4", "Autre"]


def _v(d: dict, c: str, defaut):
    v = d.get(c, defaut)
    if v is None or (isinstance(v, float) and np.isnan(v)) or str(v) in ("", "nan", "None", "NaT"):
        return defaut
    return v


def _champs_fiche(zone, k: str, d: dict, complet: bool = True) -> dict:
    """Champs de la fiche de la centrale (dépôt et paramètres). `d` : valeurs initiales."""
    out = {}
    zone.markdown("**📍 Localisation**")
    c1, c2, c3 = zone.columns(3)
    regions = list(P.COORD_REGIONS)
    r0 = _v(d, "region", None)
    out["region"] = c1.selectbox("Région", regions, index=regions.index(r0) if r0 in regions else None, placeholder="Choisir",
                                 key=f"{k}_region")
    out["departement"] = c2.text_input("Département", str(_v(d, "departement", "")), key=f"{k}_dep")
    out["arrondissement"] = c3.text_input("Arrondissement", str(_v(d, "arrondissement", "")), key=f"{k}_arr")
    if complet:
        c1, c2 = zone.columns(2)
        lat0, lon0 = P.COORD_REGIONS.get(out["region"] or "Centre", (4.0, 11.5))
        out["lat"] = c1.number_input("Latitude (°N)", -5.0, 15.0, float(_v(d, "lat", lat0)), 0.0001, format="%.4f", key=f"{k}_lat")
        out["lon"] = c2.number_input("Longitude (°E)", 5.0, 20.0, float(_v(d, "lon", lon0)), 0.0001, format="%.4f", key=f"{k}_lon")
    zone.markdown("**🏗️ Programme**")
    c1, c2, c3 = zone.columns(3)
    ph0 = str(_v(d, "phase", ""))
    out["phase"] = c1.selectbox("Phase", PHASES, index=PHASES.index(ph0) if ph0 in PHASES else 0, key=f"{k}_phase")
    out["tranche"] = c2.text_input("Tranche", str(_v(d, "tranche", "")), key=f"{k}_tranche")
    dm = _v(d, "date_mes", None)
    try:
        dm = pd.Timestamp(dm).date() if dm else None
    except (ValueError, TypeError):
        dm = None
    v = c3.date_input("Date de mise en service", value=dm, format="DD/MM/YYYY", key=f"{k}_mes",
                      help="Date du procès-verbal de réception. Laissez vide si inconnue : l'application en propose une "
                           "estimation tirée de l'export (page « Fiche de la centrale »).")
    out["date_mes"] = v.isoformat() if v else ""
    zone.markdown("**🏠 Abonnés**")
    c1, c2, c3 = zone.columns(3)
    out["menages"] = int(c1.number_input("Ménages raccordés", 0, 100000, int(float(_v(d, "menages", 0))), 1, key=f"{k}_men",
                                         help="Un compteur par ménage."))
    out["puissance_compteur_w"] = c2.number_input("Puissance par compteur (W)", 50.0, 10000.0,
                                                  float(_v(d, "puissance_compteur_w", 400.0)), 50.0, key=f"{k}_pw")
    out["tarif_fcfa"] = c3.number_input("Prix moyen du kWh (FCFA)", 0.0, 1000.0, float(_v(d, "tarif_fcfa", 0.0)), 1.0,
                                        key=f"{k}_tarif", help="0 = non renseigné : les montants ne sont pas calculés.")
    zone.markdown("**⚡ Équipements**")
    c1, c2, c3, c4 = zone.columns(4)
    out["pc_kwc"] = c1.number_input("Puissance crête (kWc)", 0.0, 5000.0, float(_v(d, "pc_kwc", 0.0)), 0.1, key=f"{k}_pc")
    out["pac_kw"] = c2.number_input("Onduleurs PV (kW AC)", 0.0, 5000.0, float(_v(d, "pac_kw", 0.0)), 1.0, key=f"{k}_pac")
    out["pcs_kw"] = c3.number_input("PCS (kW)", 0.0, 5000.0, float(_v(d, "pcs_kw", 0.0)), 1.0, key=f"{k}_pcs")
    out["batterie_kwh"] = c4.number_input("Batterie (kWh nominaux)", 0.0, 50000.0, float(_v(d, "batterie_kwh", 0.0)), 1.0,
                                          key=f"{k}_bat", help="0 = inconnue : l'autonomie utilise alors une borne basse observée.")
    if complet:
        c1, c2 = zone.columns(2)
        out["soc_min"] = c1.slider("SOC de fin de décharge (coupure)", 0.0, 0.5, float(_v(d, "soc_min", 0.10)), 0.01, key=f"{k}_socmin")
        out["soc_max"] = c2.slider("SOC de fin de charge", 0.5, 1.0, float(_v(d, "soc_max", 0.92)), 0.01, key=f"{k}_socmax")
        zone.markdown("**🧮 Hypothèses de calcul**")
        c1, c2, c3 = zone.columns(3)
        out["productible_ref"] = c1.number_input("Productible de référence (kWh/kWc/j)", 0.0, 8.0, float(_v(d, "productible_ref", 0.0)),
                                                 0.05, key=f"{k}_prod", help="PVGIS ou étude. 0 = non renseigné.")
        out["indice_ciel"] = c2.slider("Indice de ciel (réel / ciel clair)", 0.30, 0.95, float(_v(d, "indice_ciel", 0.60)), 0.05, key=f"{k}_ind")
        out["pr_ref"] = c3.slider("Ratio de performance de référence", 0.60, 0.90, float(_v(d, "pr_ref", 0.80)), 0.01, key=f"{k}_pr")
    return out


def _valeurs_referentiel(ligne: pd.DataFrame) -> dict:
    if ligne is None or ligne.empty:
        return {}
    r = ligne.iloc[0]
    return {"region": r.get("region"), "departement": r.get("departement"), "arrondissement": r.get("arrondissement"),
            "phase": r.get("phase"), "pc_kwc": r.get("puissance_kwc"), "lat": r.get("lat"), "lon": r.get("lon")}


def _depot(zone, cle: str = "pvp_depot"):
    """Zone de dépôt d'un nouvel export : la localité et la fiche sont saisies par l'utilisateur, avec préremplissage
    depuis le référentiel AER quand la localité y figure."""
    ref = referentiel_sites()
    f = zone.file_uploader("Export SmartLogger (archive HistoryData .zip)", type=["zip"], key=cle,
                           help="SmartLogger › Maintenance › Exporter les données : l'archive contient perfmg_hour.csv, "
                                "perfmg_day.csv, les alarmes et les journaux. Taille maximale 50 Mo.")
    if f is None:
        return
    contenu = f.getvalue()
    try:
        exp = _lire(empreinte(contenu), contenu, f.name)
    except ValueError as exc:
        zone.error(f"Archive non exploitable : {exc}")
        return
    zone.success(f"{f.name} lu : {len(exp.H):,} heures du {date_fr(exp.debut)} au {date_fr(exp.fin)}.".replace(",", " "))
    zone.markdown("**Localité de la centrale**")
    nom_libre = zone.text_input("Localité", key=f"{cle}_nom", placeholder="ex. Meyo Biboulou",
                                help="Saisissez le nom de la localité. L'export ne l'indique pas : rien n'est deviné.").strip()
    ligne = pd.DataFrame()
    nom_cle = None
    if nom_libre:
        cible = _normaliser(nom_libre)
        exact = ref[ref["nom"].map(_normaliser) == cible]
        if len(exact) > 1:  # homonymes dans le parc (même nom, phases ou régions différentes)
            lib_ = zone.radio("Plusieurs centrales portent ce nom dans le parc : laquelle ?", exact["libelle"].tolist(),
                              key=f"{cle}_homonyme")
            exact = exact[exact["libelle"] == lib_]
            nom_cle = lib_  # la clé d'enregistrement distingue les homonymes
        if len(exact):
            ligne = exact.head(1)
            nom_libre = str(ligne["nom"].iloc[0])  # orthographe officielle du référentiel
            carte_parc_solaire(ligne, zone)
            zone.caption("La fiche ci-dessous est préremplie avec ces informations : vérifiez et complétez-la.")
        else:
            import difflib
            proches = difflib.get_close_matches(cible, ref["nom"].dropna().map(_normaliser).tolist(), n=5, cutoff=0.75)
            noms_proches = [n for n in ref["nom"].dropna() if _normaliser(n) in proches]
            choix = "Garder la saisie telle quelle"
            if noms_proches:
                choix = zone.radio("Localités proches dans le référentiel", ["Garder la saisie telle quelle"] + noms_proches,
                                   key=f"{cle}_proche")
            if choix != "Garder la saisie telle quelle":
                ligne = ref[ref["nom"] == choix].head(1)
                nom_libre = choix
                carte_parc_solaire(ligne, zone)
            else:
                zone.caption("Localité hors référentiel : complétez la fiche.")
    if not nom_libre:
        return
    existante = centrale_existante(nom_cle or nom_libre)
    cons = P.consignes_batterie(exp.journal)
    if existante:
        d0 = fiche_courante(existante)
        nom_libre = str(_v(d0, "site", nom_libre))
        with zone.container(border=True):
            zone.warning(f"**{nom_libre}** est déjà enregistrée : export « {_v(d0, 'nom_fichier', '—')} » déposé le "
                         f"{_v(d0, 'date_depot', '—')}, données du {_v(d0, 'res_debut', '—')} au {_v(d0, 'res_fin', '—')}.")
            nv_fin = f"{exp.fin:%Y-%m-%d %H:%M}"
            ancien_fin = str(_v(d0, "res_fin", ""))
            zone.markdown(f"Nouvel export : données du **{exp.debut:%Y-%m-%d}** au **{nv_fin}**.")
            if ancien_fin and nv_fin < ancien_fin:
                zone.error("Le nouvel export s'arrête **avant** l'export enregistré : il est plus ancien. Vérifiez le fichier "
                           "avant d'écraser.")
            elif str(_v(d0, "res_debut", "")) and f"{exp.debut:%Y-%m-%d}" > str(_v(d0, "res_debut", ""))[:10]:
                zone.info("Le nouvel export commence plus tard que l'export enregistré : l'historique antérieur sera perdu "
                          "si vous écrasez (le SmartLogger ne conserve qu'un historique limité).")
            confirme = zone.checkbox(f"Écraser les données de performances de {nom_libre} par ce nouvel export "
                                     "(la fiche de la centrale est conservée)", key=f"{cle}_ecraser")
    else:
        confirme = True
        d0 = _valeurs_referentiel(ligne)
        if cons.get("fin_de_charge"):
            d0["soc_max"] = cons["fin_de_charge"]
        if cons.get("seuil_bas_probable"):
            d0["soc_min"] = cons["seuil_bas_probable"]
    with zone.container(border=True):
        fiche = _champs_fiche(st, f"{cle}_{_normaliser(nom_libre)}", d0, complet=False)
    libelle = "Écraser les données et analyser" if existante else "Enregistrer la centrale et analyser"
    if zone.button(libelle, type="primary", key=f"{cle}_ok", width="stretch", disabled=not confirme):
        if not fiche["region"]:
            zone.warning("Choisissez la région (elle sert aussi au calcul de l'ensoleillement théorique).")
            return
        cle_f = existante or nom_cle or nom_libre
        champs = {"site": nom_libre, **fiche}
        if not existante:
            champs.update({
                "lat": d0.get("lat") if d0.get("lat") is not None and not pd.isna(d0.get("lat")) else P.COORD_REGIONS[fiche["region"]][0],
                "lon": d0.get("lon") if d0.get("lon") is not None and not pd.isna(d0.get("lon")) else P.COORD_REGIONS[fiche["region"]][1],
                "soc_min": d0.get("soc_min", 0.10), "soc_max": d0.get("soc_max", 0.92)})
        with st.spinner("Enregistrement…"):
            ok = enregistrer_centrale(cle_f, contenu, champs, f.name)
        st.session_state["pvp_fichier"] = cle_f
        for k in [k for k in st.session_state if k.startswith("pvp_p_")]:
            del st.session_state[k]
        verbe = "remplacées" if existante else "enregistrées"
        st.toast(f"Données de {nom_libre} {verbe} dans la base : disponibles pour toute l'équipe." if ok else
                 f"Données de {nom_libre} chargées pour cette session (enregistrement en base indisponible ou non autorisé).",
                 icon="✅" if ok else "ℹ️")
        st.rerun()


def fiche_courante(fichier: str) -> dict:
    sp = _parametres_sites()
    ligne = sp[sp["fichier"] == fichier]
    return {c: ligne[c].iloc[0] for c in ligne.columns} if len(ligne) else {}


def _site_depuis(d: dict, fichier: str) -> P.Site:
    reg = str(_v(d, "region", "Centre"))
    lat0, lon0 = P.COORD_REGIONS.get(reg, (4.0, 11.5))
    f = lambda c, x: float(_v(d, c, x))  # noqa: E731
    return P.Site(nom=str(_v(d, "site", fichier.split(" — ")[0])), pc_kwc=f("pc_kwc", 0), pac_kw=f("pac_kw", 0),
                  pcs_kw=f("pcs_kw", 0), batterie_kwh=f("batterie_kwh", 0), lat=f("lat", lat0), lon=f("lon", lon0),
                  productible_ref=f("productible_ref", 0), indice_ciel=f("indice_ciel", 0.6), pr_ref=f("pr_ref", 0.8),
                  region=reg, departement=str(_v(d, "departement", "")), arrondissement=str(_v(d, "arrondissement", "")),
                  phase=str(_v(d, "phase", "")), tranche=str(_v(d, "tranche", "")), menages=int(f("menages", 0)),
                  puissance_compteur_w=f("puissance_compteur_w", 400), date_mes=str(_v(d, "date_mes", "")),
                  soc_min=f("soc_min", 0.10), soc_max=f("soc_max", 0.92), tarif_fcfa=f("tarif_fcfa", 0))


def _parametres_site(fichier: str, exp: P.Export) -> P.Site:  # noqa: ARG001
    return _site_depuis(fiche_courante(fichier), fichier)


def editeur_fiche(ctx) -> None:
    """Formulaire complet de la fiche (page « Fiche de la centrale »). Enregistre puis relance la page."""
    d = fiche_courante(ctx.fichier)
    if not d.get("soc_max") or str(d.get("soc_max")) in ("", "nan"):
        cons = P.consignes_batterie(ctx.exp.journal)
        if cons.get("fin_de_charge"):
            d["soc_max"] = cons["fin_de_charge"]
        if cons.get("seuil_bas_probable"):
            d["soc_min"] = cons["seuil_bas_probable"]
    with st.form("pvp_fiche_form", border=True):
        nom = st.text_input("Localité", str(_v(d, "site", ctx.fichier.split(" — ")[0])), key="pvp_p_nom")
        fiche = _champs_fiche(st, "pvp_p", d, complet=True)
        ok = st.form_submit_button("💾 Enregistrer la fiche", type="primary", width="stretch")
    if ok:
        bon = enregistrer_centrale(ctx.fichier, None, {"site": nom, **fiche})
        st.toast("Fiche enregistrée dans la base." if bon else "Fiche gardée pour cette session.", icon="✅")
        st.rerun()


def _periode(exp: P.Export) -> tuple[date, date]:
    d0, d1 = exp.debut.date(), exp.fin.date()
    choix = ["Tout l'historique", "12 derniers mois", "90 derniers jours", "30 derniers jours", "7 derniers jours",
             "Mois civil", "Période personnalisée"]
    with st.sidebar:
        st.markdown("**📅 Période d'analyse**")
        c = st.selectbox("Période", choix, key="pvp_periode", label_visibility="collapsed")
        if c == "Tout l'historique":
            a, b = d0, d1
        elif c == "Mois civil":
            mois = pd.period_range(d0, d1, freq="M")[::-1]
            m = st.selectbox("Mois", [str(x) for x in mois], key="pvp_mois",
                             format_func=mois_fr)
            p = pd.Period(m)
            a, b = max(p.start_time.date(), d0), min(p.end_time.date(), d1)
        elif c == "Période personnalisée":
            v = st.date_input("Du … au …", value=(max(d0, d1 - pd.Timedelta(days=30).to_pytimedelta()), d1),
                              min_value=d0, max_value=d1, key="pvp_dates", format="DD/MM/YYYY")
            a, b = (v if isinstance(v, tuple) and len(v) == 2 else (d0, d1))
        else:
            n = {"12 derniers mois": 365, "90 derniers jours": 90, "30 derniers jours": 30, "7 derniers jours": 7}[c]
            a, b = max(d0, d1 - pd.Timedelta(days=n - 1).to_pytimedelta()), d1
    return a, b


def contexte(titre: str, sous_titre: str = "", icone: str = "☀️") -> Contexte | None:
    st.title(f"{icone} {titre}")
    if sous_titre:
        st.caption(sous_titre)
    cles_ = liste_centrales()
    with st.sidebar:
        st.markdown("**🏭 Centrale analysée**")
        if cles_:
            cur = st.session_state.get("pvp_fichier")
            fichier = st.selectbox("Centrale", cles_, index=cles_.index(cur) if cur in cles_ else 0, key="pvp_sel",
                                   format_func=_libelle_centrale, label_visibility="collapsed")
            if fichier != cur:
                st.session_state["pvp_fichier"] = fichier
                for k in [k for k in st.session_state if k.startswith("pvp_p_")]:
                    del st.session_state[k]
            st.caption(f"{len(cles_)} centrale(s) enregistrée(s) · liste complète : page « Centrales enregistrées ».")
        with st.expander("➕ Charger une autre centrale / mettre à jour", expanded=not cles_):
            st.caption("Si la centrale existe déjà, vous pourrez écraser ses données par le nouvel export.")
            _depot(st, "pvp_depot_side")
    if not cles_:
        st.info("Aucune centrale n'est encore enregistrée. Déposez l'archive **HistoryData** exportée du SmartLogger "
                "(menu Maintenance › Exporter les données), dans le menu latéral ou ci-dessous.")
        _depot(st, "pvp_depot_main")
        with st.expander("Que contient l'analyse ?"):
            st.markdown(AIDE)
        return None
    fichier = st.session_state.get("pvp_fichier")
    if fichier not in cles_:
        fichier = cles_[0]
    st.session_state["pvp_fichier"] = fichier
    with st.spinner("Chargement de l'export…"):
        contenu = contenu_archive(fichier)
    if contenu is None:
        st.error(f"L'archive de « {_libelle_centrale(fichier)} » est introuvable en base. Déposez de nouveau son export "
                 "(menu latéral) : la fiche sera conservée.")
        return None
    nom_f = str(_v(fiche_courante(fichier), "nom_fichier", "")) or fichier.split(" — ")[-1]
    try:
        with st.spinner("Lecture de l'export…"):
            exp = _lire(empreinte(contenu), contenu, nom_f if nom_f.lower().endswith(".zip") else "archive.zip")
    except ValueError as exc:
        st.error(f"L'archive de « {_libelle_centrale(fichier)} » n'est pas exploitable : {exc}")
        return None
    site = _parametres_site(fichier, exp)
    a, b = _periode(exp)
    H = P.filtrer(exp.H, a, b)
    cle = f"{empreinte(contenu)}|{a}|{b}|" + "|".join(str(v) for v in site.__dict__.values())
    ctx = Contexte(exp=exp, site=site, H=H, Htout=exp.H, debut=a, fin=b, fichier=fichier, cle=cle)
    bandeau(ctx)
    if H.empty:
        st.warning("Aucune donnée sur la période choisie.")
        return None
    return ctx


def bandeau(ctx: Contexte):
    k = ctx.kpi if not ctx.H.empty else {}
    s = ctx.site
    der = ctx.exp.H[P.cles(ctx.exp.H)].dropna(how="all").index.max() if P.cles(ctx.exp.H) else None
    loc = " · ".join(x for x in (s.arrondissement, s.departement, s.region) if x)
    prog = " · ".join(x for x in (s.phase, f"tranche {s.tranche}" if s.tranche else "") if x)
    puces = [f"<b>{s.nom or '—'}</b>"] + ([loc] if loc else []) + ([prog] if prog else []) + [
             f"Pc {fr(s.pc_kwc, 1, 'kWc')}" if s.pc_connue else "Pc non renseignée",
             f"{s.menages} ménages" if s.menages else "ménages non renseignés",
             f"Période {date_fr(ctx.debut)} → {date_fr(ctx.fin)}",
             f"{k.get('jours_complets', 0)} jour(s) complet(s) / {k.get('jours', 0)}",
             f"Couverture {pct(k.get('couverture'), 0)}", f"Dernière donnée {date_fr(der, True)}"]
    fl = journaux_fichiers(ctx.fichier)
    if fl:
        J = ctx.journaux
        puces.append(f"Journaux 5 min {date_fr(J.debut)} → {date_fr(J.fin)} ({len(J.appareils)} appareils)" if J is not None and J.debut is not None
                     else "Journaux 5 min")
    st.markdown(
        "<div style='background:linear-gradient(90deg,#0B2545,#13315C);border-radius:12px;padding:.55rem .9rem;"
        "margin:.2rem 0 .8rem 0;display:flex;flex-wrap:wrap;gap:.4rem'>"
        + "".join(f"<span style='background:rgba(255,255,255,.10);color:#fff;border-radius:999px;padding:.18rem .7rem;"
                  f"font-size:.82rem'>{p}</span>" for p in puces) + "</div>", unsafe_allow_html=True)
    if not s.pc_connue:
        st.warning("Puissance crête non renseignée : complétez la page « Fiche de la centrale ».")


AIDE = """
- **Import et qualité** : inventaire des fichiers et appareils, couverture heure par heure, trous, contrôles de
  cohérence entre fichiers horaire/journalier/mensuel/annuel et bilans physiques.
- **Fiche de la centrale** : localisation, phase et tranche, ménages raccordés, date de mise en service (saisie et
  indices tirés de l'export), dates probables de nouveaux branchements, capacité d'accueil, gains et pertes.
- **Autonomie et extinction** : énergie disponible à 17 h, heure d'extinction si le PV s'arrête, scénarios
  (nouveaux ménages, croissance), nuits à risque.
- **Comparaison des centrales** : indicateurs côte à côte de tous les exports chargés.
- **Synthèse et diagnostic** : indicateurs clés et constats automatiques, chacun avec ses preuves, son niveau de
  confiance et l'action recommandée.
- **Production PV** : productible, facteur de charge, pointes, profils, cartes de chaleur, détection des heures où le
  PV est bridé (batterie pleine) et estimation de l'énergie non valorisée, anomalies et ruptures.
- **Stockage et conversion** : rendements DC et PCS, courbe de rendement selon la charge, consommation propre du
  stockage, amplitude des cycles, pertes en cascade.
- **Bilan et consommation** : synoptique mesuré/calculé, diagramme de flux, consommation reconstituée, profils,
  croissance, projection et ruptures (nouveaux raccordements).
- **Alarmes et exploitation** : alarmes, récurrences à heure fixe, épisodes, redémarrages, opérations des utilisateurs.
- **Explorateur** et **Rapport** : graphiques libres, comparaisons, exports Excel/Word.
"""


# ----------------------------------------------------------------------------------------- graphiques partagés
def sankey(H: pd.DataFrame, hauteur: int = 420):
    """Flux d'énergie de la période : chaque lien est mesuré ou calculé à partir de mesures (aucune valeur inventée)."""
    import plotly.graph_objects as go
    need = {"pv", "pcs_in", "pcs_out", "ess_ch", "ess_dis"}
    if not need <= set(H.columns):
        return None
    s = {c: float(H[c].sum()) for c in need}
    direct = float(H["pv_direct"].sum()) if "pv_direct" in H else max(s["pv"] - s["pcs_in"], 0)
    conso = float(H["conso"].sum()) if "conso" in H else direct + s["pcs_out"]
    p_ch, p_bat, p_dch = max(s["pcs_in"] - s["ess_ch"], 0), max(s["ess_ch"] - s["ess_dis"], 0), max(s["ess_dis"] - s["pcs_out"], 0)
    noeuds = ["Production PV", "Entrée PCS (charge)", "Batterie (DC)", "Sortie PCS (décharge)", "Consommation des usagers",
              "Pertes de conversion à la charge", "Pertes batterie et auxiliaires (± variation de charge)",
              "Pertes de conversion à la décharge"]
    coul = [COULEURS["pv"], COULEURS["pcs_in"], "#5B9A5F", COULEURS["pcs_out"], NAVY, "#C9CED6", "#C9CED6", "#C9CED6"]
    G = "rgba(160,160,160,.25)"
    liens = [(0, 4, direct, "PV consommé directement", "rgba(242,169,0,.35)"),
             (0, 1, s["pcs_in"], "PV envoyé à la batterie", "rgba(46,125,50,.30)"),
             (1, 2, s["ess_ch"], "Charge DC", "rgba(91,154,95,.30)"), (1, 5, p_ch, "Perte", G),
             (2, 3, s["ess_dis"], "Décharge DC", "rgba(224,123,83,.30)"), (2, 6, p_bat, "Perte", G),
             (3, 4, s["pcs_out"], "Décharge AC", "rgba(192,80,77,.30)"), (3, 7, p_dch, "Perte", G)]
    liens = [l for l in liens if l[2] > 0.01]
    f = go.Figure(go.Sankey(
        arrangement="snap",
        node=dict(label=[f"{n}<br>{energie(v)}" for n, v in zip(noeuds, [s['pv'], s['pcs_in'], s['ess_ch'], s['pcs_out'], conso, p_ch, p_bat, p_dch])],
                  color=coul, pad=18, thickness=16, line=dict(color="white", width=0.5)),
        link=dict(source=[l[0] for l in liens], target=[l[1] for l in liens], value=[l[2] for l in liens],
                  label=[l[3] for l in liens], color=[l[4] for l in liens],
                  hovertemplate="%{label} : %{value:,.0f} kWh<extra></extra>")))
    f.update_layout(height=hauteur, margin=dict(l=10, r=10, t=20, b=10), font=dict(size=12),
                    paper_bgcolor="rgba(0,0,0,0)", separators=", ")
    return f


def etat_domaines(constats: list[dict]) -> dict[str, str]:
    ordre = {g: i for i, g in enumerate(P.GRAVITES)}
    etat = {}
    for d in ["Données", "Production PV", "Stockage", "Consommation", "Alarmes", "Exploitation"]:
        g = [c["gravite"] for c in constats if c["domaine"] == d]
        etat[d] = min(g, key=lambda x: ordre.get(x, 9)) if g else "RAS"
    return etat
