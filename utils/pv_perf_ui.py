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
@st.cache_data(show_spinner=False)
def referentiel_sites() -> pd.DataFrame:
    try:
        p = pd.read_csv(RACINE / "data" / "puissances_sites_aer.csv")
        s = pd.read_csv(RACINE / "data" / "sites_officiels_aer.csv")
        r = s.merge(p, on="nom", how="outer")
        return r.sort_values("nom").reset_index(drop=True)
    except Exception:  # noqa: BLE001
        return pd.DataFrame(columns=["nom", "region", "departement", "antenne", "puissance_kwc"])


def _normaliser(nom: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(nom)).encode("ascii", "ignore").decode().lower()
    return " ".join(t.replace("-", " ").replace("'", " ").split())


# ----------------------------------------------------------------------------------------- bibliothèque d'archives
def _bibliotheque() -> dict[str, bytes]:
    if "pvp_lib" not in st.session_state:
        lib = {}
        try:
            from .storage import charger_fichiers
            lib = {f["fichier"]: f["contenu"] for f in charger_fichiers(CLE_ARCHIVES)}
        except Exception:  # noqa: BLE001
            pass
        st.session_state["pvp_lib"] = lib
    return st.session_state["pvp_lib"]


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


def _enregistrer_bibliotheque() -> bool:
    try:
        from .storage import enregistrer, enregistrer_fichiers
        ok = enregistrer_fichiers(CLE_ARCHIVES, [{"fichier": k, "contenu": v} for k, v in sorted(_bibliotheque().items())],
                                  f"{len(_bibliotheque())} export(s) SmartLogger")
        ok2 = enregistrer(CLE_SITES, _parametres_sites().astype(str), "paramètres des centrales analysées")
        return bool(ok and ok2)
    except Exception:  # noqa: BLE001
        return False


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
        return self.memo("constats", P.diagnostic, self.exp, self.H, self.site)


def _depot(zone, cle: str = "pvp_depot"):
    """Zone de dépôt d'un nouvel export : la localité est saisie par l'utilisateur, puis rapprochée du référentiel AER."""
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
    if nom_libre:
        cible = _normaliser(nom_libre)
        exact = ref[ref["nom"].map(_normaliser) == cible]
        if len(exact):
            ligne = exact.head(1)
            nom_libre = str(ligne["nom"].iloc[0])  # orthographe officielle du référentiel
            zone.caption(f"Trouvée dans le référentiel AER : {fr(ligne['puissance_kwc'].iloc[0], 1, 'kWc')} · "
                         f"région {ligne['region'].iloc[0]} · {ligne['antenne'].iloc[0]}. Valeurs modifiables ensuite.")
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
            else:
                zone.caption("Localité hors référentiel : indiquez sa puissance crête et sa région.")
    pc_saisie, region_saisie = 0.0, None
    if nom_libre and ligne.empty:
        c1, c2 = zone.columns(2)
        pc_saisie = c1.number_input("Puissance crête (kWc)", 0.0, 5000.0, 0.0, 0.1, key=f"{cle}_pc")
        regions = list(P.COORD_REGIONS)
        region_saisie = c2.selectbox("Région", regions, index=None, placeholder="Choisir", key=f"{cle}_region")
    if zone.button("Ajouter à la bibliothèque et analyser", type="primary", key=f"{cle}_ok", width="stretch"):
        if not nom_libre:
            zone.warning("Saisissez la localité de la centrale.")
            return
        if ligne.empty and region_saisie is None:
            zone.warning("Choisissez la région de la localité (elle sert au calcul de l'ensoleillement théorique).")
            return
        cle_f = f"{nom_libre} — {f.name}"
        _bibliotheque()[cle_f] = contenu
        pc_ref = float(ligne["puissance_kwc"].iloc[0]) if len(ligne) and pd.notna(ligne["puissance_kwc"].iloc[0]) else pc_saisie
        params = {"fichier": cle_f, "site": nom_libre, "pc_kwc": pc_ref,
                  "region": (ligne["region"].iloc[0] if len(ligne) and pd.notna(ligne["region"].iloc[0]) else region_saisie)}
        sp = _parametres_sites()
        sp = pd.concat([sp[sp["fichier"] != cle_f], pd.DataFrame([params])], ignore_index=True)
        st.session_state["pvp_sites"] = sp
        st.session_state["pvp_fichier"] = cle_f
        for k in [k for k in st.session_state if k.startswith("pvp_p_")]:
            del st.session_state[k]
        if _enregistrer_bibliotheque():
            st.toast("Export enregistré dans la base : il reste disponible pour toute l'équipe.", icon="✅")
        else:
            st.toast("Export chargé pour cette session (enregistrement en base indisponible ou non autorisé).", icon="ℹ️")
        st.rerun()


def _parametres_site(fichier: str, exp: P.Export) -> P.Site:
    sp = _parametres_sites()
    ligne = sp[sp["fichier"] == fichier]
    g = (lambda c, d: (ligne[c].iloc[0] if len(ligne) and c in ligne and pd.notna(ligne[c].iloc[0]) and str(ligne[c].iloc[0]) not in ("", "nan") else d))
    region0 = str(g("region", "Centre"))
    with st.sidebar.expander("⚙️ Paramètres de la centrale", expanded=False):
        nom = st.text_input("Nom", value=str(g("site", fichier.split(" — ")[0])), key="pvp_p_nom")
        pc = st.number_input("Puissance crête Pc (kWc)", 0.0, 5000.0, float(g("pc_kwc", 0.0)), 0.1, key="pvp_p_pc",
                             help="Référentiel AER par défaut. 0 = inconnue : les indicateurs ramenés au kWc sont alors masqués.")
        pac = st.number_input("Puissance AC des onduleurs PV (kW)", 0.0, 5000.0, float(g("pac_kw", 0.0)), 1.0, key="pvp_p_pac",
                              help="Plaque signalétique (ex. SUN2000-50KTL = 50 kW). 0 = inconnue.")
        pcs = st.number_input("Puissance du PCS (kW)", 0.0, 5000.0, float(g("pcs_kw", 0.0)), 1.0, key="pvp_p_pcs")
        bat = st.number_input("Capacité du stockage (kWh)", 0.0, 50000.0, float(g("batterie_kwh", 0.0)), 1.0, key="pvp_p_bat",
                              help="Capacité nominale. 0 = inconnue : cycles et autonomie ne sont pas calculés.")
        regions = list(P.COORD_REGIONS)
        region = st.selectbox("Région (latitude du modèle ciel clair)", regions,
                              index=regions.index(region0) if region0 in regions else 1, key="pvp_p_region")
        prod = st.number_input("Productible de référence (kWh/kWc/j)", 0.0, 8.0, float(g("productible_ref", 0.0)), 0.05,
                               key="pvp_p_prod", help="Valeur PVGIS ou étude du site. 0 = non renseigné (aucune valeur n'est inventée).")
        ind = st.slider("Indice de ciel (réel / ciel clair)", 0.30, 0.95, float(g("indice_ciel", 0.60)), 0.05, key="pvp_p_ind",
                        help="Hypothèse pour estimer l'énergie PV non valorisée. 0,60 : valeur prudente pour le sud forestier.")
        pr = st.slider("Ratio de performance de référence", 0.60, 0.90, float(g("pr_ref", 0.80)), 0.01, key="pvp_p_pr")
        if st.button("Enregistrer ces paramètres", key="pvp_p_save", width="stretch"):
            sp = _parametres_sites()
            row = {"fichier": fichier, "site": nom, "pc_kwc": pc, "pac_kw": pac, "pcs_kw": pcs, "batterie_kwh": bat,
                   "region": region, "productible_ref": prod, "indice_ciel": ind, "pr_ref": pr}
            st.session_state["pvp_sites"] = pd.concat([sp[sp["fichier"] != fichier], pd.DataFrame([row])], ignore_index=True)
            st.toast("Paramètres enregistrés." if _enregistrer_bibliotheque() else "Paramètres gardés pour cette session.")
    lat, lon = P.COORD_REGIONS.get(region, (4.0, 11.5))
    return P.Site(nom=nom, pc_kwc=pc, pac_kw=pac, pcs_kw=pcs, batterie_kwh=bat, lat=lat, lon=lon,
                  productible_ref=prod, indice_ciel=ind, pr_ref=pr)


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
    lib = _bibliotheque()
    with st.sidebar:
        st.markdown("**📦 Export analysé**")
        if lib:
            noms = sorted(lib)
            cur = st.session_state.get("pvp_fichier")
            fichier = st.selectbox("Archive", noms, index=noms.index(cur) if cur in noms else 0, key="pvp_sel",
                                   label_visibility="collapsed")
            if fichier != cur:
                st.session_state["pvp_fichier"] = fichier
                for k in [k for k in st.session_state if k.startswith("pvp_p_")]:
                    del st.session_state[k]
        with st.expander("➕ Ajouter un export", expanded=not lib):
            _depot(st, "pvp_depot_side")
    if not lib:
        st.info("Aucun export n'est encore chargé. Déposez l'archive **HistoryData** exportée du SmartLogger "
                "(menu Maintenance › Exporter les données), dans le menu latéral ou ci-dessous.")
        _depot(st, "pvp_depot_main")
        with st.expander("Que contient l'analyse ?"):
            st.markdown(AIDE)
        return None
    fichier = st.session_state.get("pvp_fichier") or sorted(lib)[0]
    st.session_state["pvp_fichier"] = fichier
    contenu = lib[fichier]
    try:
        with st.spinner("Lecture de l'export…"):
            exp = _lire(empreinte(contenu), contenu, fichier.split(" — ")[-1])
    except ValueError as exc:
        st.error(f"L'archive « {fichier} » n'est pas exploitable : {exc}")
        return None
    site = _parametres_site(fichier, exp)
    a, b = _periode(exp)
    H = P.filtrer(exp.H, a, b)
    cle = f"{empreinte(contenu)}|{a}|{b}|{site.pc_kwc}|{site.pac_kw}|{site.pcs_kw}|{site.batterie_kwh}|{site.lat}|" \
          f"{site.productible_ref}|{site.indice_ciel}|{site.pr_ref}"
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
    puces = [f"<b>{s.nom or '—'}</b>", f"Pc {fr(s.pc_kwc, 1, 'kWc')}" if s.pc_connue else "Pc non renseignée",
             f"Période {date_fr(ctx.debut)} → {date_fr(ctx.fin)}",
             f"{k.get('jours_complets', 0)} jour(s) complet(s) / {k.get('jours', 0)}",
             f"Couverture {pct(k.get('couverture'), 0)}", f"Dernière donnée {date_fr(der, True)}"]
    st.markdown(
        "<div style='background:linear-gradient(90deg,#0B2545,#13315C);border-radius:12px;padding:.55rem .9rem;"
        "margin:.2rem 0 .8rem 0;display:flex;flex-wrap:wrap;gap:.4rem'>"
        + "".join(f"<span style='background:rgba(255,255,255,.10);color:#fff;border-radius:999px;padding:.18rem .7rem;"
                  f"font-size:.82rem'>{p}</span>" for p in puces) + "</div>", unsafe_allow_html=True)
    if not s.pc_connue:
        st.warning("Puissance crête non renseignée : ouvrez « Paramètres de la centrale » dans le menu latéral.")


AIDE = """
- **Import et qualité** : inventaire des fichiers et appareils, couverture heure par heure, trous, contrôles de
  cohérence entre fichiers horaire/journalier/mensuel/annuel et bilans physiques.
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
