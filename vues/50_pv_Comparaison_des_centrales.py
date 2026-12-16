"""Analyse de performance — comparaison de toutes les centrales dont un export a été chargé."""
import numpy as np
import pandas as pd
import plotly.express as px
import streamlit as st

from utils.tableau import tableau
from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Comparaison des centrales — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Comparaison des centrales", "Les mêmes indicateurs, calculés de la même façon, pour chaque export chargé.", "🏁")
if ctx is None:
    st.stop()

cles_centrales = U.liste_centrales()
fen = st.radio("Fenêtre de comparaison", ["30 derniers jours de chaque export", "90 derniers jours", "Tout l'historique"],
               horizontal=True, key="pvp_cmp_fen")
n_j = {"30 derniers jours de chaque export": 30, "90 derniers jours": 90, "Tout l'historique": None}[fen]


@st.cache_data(show_spinner=False, max_entries=64)
def _ligne(empr: str, fichier: str, fiche: tuple, n_jours, _contenu: bytes) -> dict:  # noqa: ARG001
    exp = U._lire(empr, _contenu, "archive.zip")
    site = U._site_depuis(dict(fiche), fichier)
    H = exp.H if n_jours is None else exp.H[exp.H.index >= exp.H.index.max().normalize() - pd.Timedelta(days=n_jours - 1)]
    k = P.indicateurs(H, site)
    au = P.autonomie(exp.H, site)
    km = P.indicateurs_menages(exp.H, site)
    X = P.classer_heures(H, site)
    jourh = X["classe"] != "nuit"
    al = exp.alarmes
    al = al[al["debut"] >= H.index.min()] if len(al) else al
    return {"Centrale": site.nom, "Région": site.region, "Phase": site.phase, "Tranche": site.tranche,
            "Pc (kWc)": site.pc_kwc or np.nan, "Ménages": site.menages or np.nan,
            "Du": H.index.min(), "Au": H.index.max(), "Couverture": k.get("couverture"),
            "PV (kWh/j)": k.get("pv_jour"), "Productible (kWh/kWc/j)": k.get("productible"),
            "Heures de jour bridées": X.loc[jourh, "classe"].isin(["arret_jour", "suivi_charge"]).mean(),
            "Consommation (kWh/j)": k.get("conso_jour"), "kWh/j par ménage": km.get("conso_menage_j"),
            "Part via batterie": k.get("part_batterie"), "Rendement AC→AC": k.get("rendement_ac_ac"),
            "Consommation propre stockage (kW)": au.get("perte_fixe_kw"),
            "Extinction si PV arrêté à 17 h": (au.get("heure_extinction") or "> 72 h") + (f" J+{au['jour_extinction']}" if au.get("jour_extinction") else ""),
            "Tient la nuit": au.get("tient_la_nuit"), "Autonomie batterie pleine (h)": au.get("autonomie_pleine_h"),
            "Alarmes": len(al), "Capacité batterie saisie": site.batterie_kwh > 0}


lignes = []
barre = st.progress(0.0, text="Calcul des indicateurs…")
for i, f in enumerate(cles_centrales):
    fiche = U.fiche_courante(f)
    contenu = U.contenu_archive(f)
    if contenu is None:
        st.warning(f"{U._libelle_centrale(f)} : archive introuvable en base.")
        continue
    try:
        lignes.append(_ligne(U.empreinte(contenu), f, tuple(sorted((k_, str(v)) for k_, v in fiche.items())), n_j, contenu))
    except Exception as exc:  # noqa: BLE001
        st.warning(f"{f} : calcul impossible ({exc}).")
    barre.progress((i + 1) / len(cles_centrales), text=f"Calcul des indicateurs… {U._libelle_centrale(f)}")
barre.empty()
T = pd.DataFrame(lignes)
if T.empty:
    st.info("Aucun export exploitable.")
    st.stop()

st.caption(f"{len(T)} centrale(s). Ajoutez d'autres exports (menu latéral) pour les comparer.")
tableau(T, "pvp_cmp", "Comparaison des centrales", "AER_comparaison_centrales", recherche=True, hauteur=None, unite="centrale(s)", config={
    "Du": st.column_config.DateColumn(format="DD/MM/YYYY"), "Au": st.column_config.DateColumn(format="DD/MM/YYYY"),
    "Couverture": st.column_config.ProgressColumn(format="percent", min_value=0, max_value=1),
    "PV (kWh/j)": st.column_config.NumberColumn(format="%.1f"), "Productible (kWh/kWc/j)": st.column_config.NumberColumn(format="%.2f"),
    "Heures de jour bridées": st.column_config.NumberColumn(format="percent"),
    "Consommation (kWh/j)": st.column_config.NumberColumn(format="%.1f"), "kWh/j par ménage": st.column_config.NumberColumn(format="%.2f"),
    "Part via batterie": st.column_config.NumberColumn(format="percent"), "Rendement AC→AC": st.column_config.NumberColumn(format="percent"),
    "Consommation propre stockage (kW)": st.column_config.NumberColumn(format="%.2f"),
    "Autonomie batterie pleine (h)": st.column_config.NumberColumn(format="%.1f"),
    "Tient la nuit": st.column_config.CheckboxColumn(), "Capacité batterie saisie": st.column_config.CheckboxColumn()})

if len(T) > 1:
    c1, c2 = st.columns(2)
    with c1:
        section_title("Productible et part du PV bridé")
        f = px.scatter(T, x="Heures de jour bridées", y="Productible (kWh/kWc/j)", size="Pc (kWc)", color="Région", text="Centrale")
        f.update_traces(textposition="top center")
        f.update_xaxes(tickformat=".0%")
        st.plotly_chart(U.fig(f, 380), width="stretch")
    with c2:
        section_title("Autonomie batterie pleine")
        f = px.bar(T.sort_values("Autonomie batterie pleine (h)"), x="Autonomie batterie pleine (h)", y="Centrale", orientation="h",
                   color="Tient la nuit", color_discrete_map={True: U.GREEN, False: U.RED})
        st.plotly_chart(U.fig(f, 380), width="stretch")
U.note("Toutes les centrales sont calculées avec les mêmes règles (jours complets, mêmes seuils de bridage, même modèle "
       "d'autonomie). Une autonomie calculée sans capacité de batterie saisie est une borne basse : comparez de préférence des "
       "centrales dont la fiche est complète.")
