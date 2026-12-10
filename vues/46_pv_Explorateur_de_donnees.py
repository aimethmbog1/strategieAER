"""Analyse de performance — explorateur libre : séries, comparaisons de périodes, corrélations."""
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Explorateur de données — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Explorateur de données", "Construisez vos propres graphiques à partir de tous les signaux de l'export.", "🔎")
if ctx is None:
    st.stop()
H, exp = ctx.H, ctx.exp
X = ctx.classes
base = H.copy()
base["potentiel_estime"] = X["potentiel_cc"] * ctx.site.indice_ciel
base["pv_non_valorise"] = X["non_valorise"]
lib = dict(P.LIBELLES, potentiel_estime="Potentiel PV estimé", pv_non_valorise="PV non valorisé (estimé)")
brut = P.filtrer(exp.Hdev, ctx.debut, ctx.fin)

t1, t2, t3, t4 = st.tabs(["📈 Séries", "🆚 Comparer deux périodes", "🔗 Corrélations", "🧾 Données"])

with t1:
    c1, c2, c3 = st.columns([3, 1, 1])
    source = c1.radio("Signaux", ["Grandeurs consolidées", "Signaux bruts par appareil"], horizontal=True, key="pvp_ex_src")
    df = base if source.startswith("Grandeurs") else brut
    noms = (lambda c: lib.get(c, c)) if source.startswith("Grandeurs") else (lambda c: c)
    defaut = [c for c in ("pv", "conso") if c in df.columns] if source.startswith("Grandeurs") else list(df.columns[:2])
    cols = st.multiselect("Séries", list(df.columns), default=defaut, format_func=noms, key=f"pvp_ex_cols_{source[:4]}")
    pas = c2.selectbox("Pas de temps", ["Heure", "Jour", "Semaine", "Mois"], index=1, key="pvp_ex_pas")
    typ = c3.selectbox("Graphique", ["Lignes", "Barres", "Aires empilées"], key="pvp_ex_typ")
    if cols:
        freq = {"Heure": None, "Jour": "D", "Semaine": "W-MON", "Mois": "MS"}[pas]
        s = df[cols] if freq is None else df[cols].resample(freq).sum(min_count=1)
        f = go.Figure()
        for c in cols:
            kw = dict(x=s.index, y=s[c], name=noms(c))
            if typ == "Barres":
                f.add_bar(**kw)
            else:
                f.add_scatter(**kw, mode="lines", stackgroup="a" if typ == "Aires empilées" else None,
                              line=dict(color=U.COULEURS.get(c)) if c in U.COULEURS else None)
        f.update_layout(yaxis_title="kWh" if freq else "kW (moyenne horaire)", barmode="group")
        st.plotly_chart(U.fig(f, 460), width="stretch")
        st.caption("Les sommes par jour, semaine ou mois ignorent les heures sans donnée (elles ne sont pas complétées).")

with t2:
    d0, d1 = exp.debut.date(), exp.fin.date()
    c1, c2 = st.columns(2)
    p1 = c1.date_input("Période A", value=(d1 - pd.Timedelta(days=59).to_pytimedelta(), d1 - pd.Timedelta(days=30).to_pytimedelta()),
                       min_value=d0, max_value=d1, key="pvp_cmp_a", format="DD/MM/YYYY")
    p2 = c2.date_input("Période B", value=(d1 - pd.Timedelta(days=29).to_pytimedelta(), d1), min_value=d0, max_value=d1,
                       key="pvp_cmp_b", format="DD/MM/YYYY")
    sig = st.selectbox("Grandeur", [c for c in exp.H.columns if c in P.LIBELLES], format_func=lambda c: lib[c], key="pvp_cmp_sig")
    if isinstance(p1, tuple) and len(p1) == 2 and isinstance(p2, tuple) and len(p2) == 2:
        A = P.filtrer(exp.H, *p1)
        B = P.filtrer(exp.H, *p2)
        prof = lambda Z: Z.groupby(Z.index.hour)[sig].mean() if sig in Z else pd.Series(dtype=float)  # noqa: E731
        f = go.Figure()
        f.add_scatter(x=list(range(24)), y=prof(A), name=f"A : {p1[0]:%d/%m/%Y} – {p1[1]:%d/%m/%Y}", line=dict(color=U.GREY, width=3))
        f.add_scatter(x=list(range(24)), y=prof(B), name=f"B : {p2[0]:%d/%m/%Y} – {p2[1]:%d/%m/%Y}", line=dict(color=U.NAVY, width=3))
        f.update_layout(xaxis_title="Heure", yaxis_title="kW moyen")
        st.plotly_chart(U.fig(f, 380), width="stretch")
        ka, kb = P.indicateurs(A, ctx.site), P.indicateurs(B, ctx.site)
        lignes = [("Production PV (kWh/j)", "pv_jour"), ("Consommation (kWh/j)", "conso_jour"), ("Productible (kWh/kWc/j)", "productible"),
                  ("Part via batterie", "part_batterie"), ("Rendement AC → AC", "rendement_ac_ac"), ("Rendement DC", "rendement_dc"),
                  ("Pointe de consommation (kW)", "conso_pointe_h"), ("Jours complets", "jours_complets"), ("Couverture", "couverture")]
        t = pd.DataFrame([{"Indicateur": n, "A": ka.get(c), "B": kb.get(c)} for n, c in lignes])
        t["Écart B / A"] = (t["B"] / t["A"] - 1).where(t["A"].astype(float).abs() > 1e-9)
        st.dataframe(t, hide_index=True, width="stretch", column_config={
            "A": st.column_config.NumberColumn(format="%.3f"), "B": st.column_config.NumberColumn(format="%.3f"),
            "Écart B / A": st.column_config.NumberColumn(format="percent")})
        st.caption("Moyennes journalières calculées sur les jours complets de chaque période.")

with t3:
    c1, c2, c3 = st.columns(3)
    num = [c for c in base.columns if c in lib]
    xv = c1.selectbox("Axe horizontal", num, index=num.index("pcs_out") if "pcs_out" in num else 0, format_func=lambda c: lib[c], key="pvp_cor_x")
    yv = c2.selectbox("Axe vertical", num, index=num.index("ess_dis") if "ess_dis" in num else 1, format_func=lambda c: lib[c], key="pvp_cor_y")
    coul = c3.selectbox("Couleur", ["Heure", "Mois", "Situation du PV"], key="pvp_cor_c")
    d = base[[xv, yv]].dropna().copy()
    d["Heure"] = d.index.hour
    d["Mois"] = d.index.to_period("M").astype(str)
    d["Situation du PV"] = X.loc[d.index, "classe"].map(P.CLASSES)
    if len(d) > 8000:
        d = d.sample(8000, random_state=1)
    f = px.scatter(d, x=xv, y=yv, color=coul, opacity=.55, labels={xv: lib[xv], yv: lib[yv]},
                   color_continuous_scale="Twilight" if coul == "Heure" else None)
    st.plotly_chart(U.fig(f, 440), width="stretch")
    if len(d) > 10:
        r = d[[xv, yv]].corr().iloc[0, 1]
        b, a = np.polyfit(d[xv], d[yv], 1)
        st.caption(f"Corrélation de Pearson r = {U.fr(r, 3)} · droite : {lib[yv]} ≈ {U.fr(a, 3)} + {U.fr(b, 3)} × {lib[xv]} "
                   f"({len(d)} heures{', échantillon' if len(base) > 8000 else ''}).")
    section_title("Matrice de corrélation (horaire)")
    cm = base[num].corr()
    f = go.Figure(go.Heatmap(z=cm.values, x=[lib[c] for c in cm.columns], y=[lib[c] for c in cm.index], colorscale="RdBu", zmid=0,
                             zmin=-1, zmax=1, text=np.round(cm.values, 2), texttemplate="%{text}"))
    st.plotly_chart(U.fig(f, 520, False), width="stretch")

with t4:
    pas = st.radio("Pas", ["Heure", "Jour", "Mois"], horizontal=True, key="pvp_tab_pas")
    tab = base if pas == "Heure" else (ctx.jours if pas == "Jour" else ctx.mois)
    st.dataframe(tab.rename(columns=lib), width="stretch", height=480)
    st.download_button(f"Télécharger ({pas.lower()}, CSV)", U.csv(tab.rename(columns=lib)), f"donnees_{pas.lower()}.csv", "text/csv")
    st.download_button("Télécharger tous les signaux bruts horaires (CSV)", U.csv(brut), "signaux_bruts_horaires.csv", "text/csv")
