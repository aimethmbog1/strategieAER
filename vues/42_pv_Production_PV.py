"""Analyse de performance — production photovoltaïque."""
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Production PV — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Production photovoltaïque",
                 "Ce que le champ produit, ce qu'il pourrait produire, et ce qui l'en empêche.", "🌞")
if ctx is None:
    st.stop()
k, site, H = ctx.kpi, ctx.site, ctx.H
if "pv" not in H.columns:
    st.error("L'export ne contient pas la production des onduleurs PV.")
    st.stop()
D, X, M = ctx.jours, ctx.classes, ctx.mois
Dc = D[D["complet"]]

U.rangee([
    U.carte("Production totale", U.energie(k["pv_total"]), f"{k['heures_production']} h de production", U.COULEURS["pv"], "mesuré"),
    U.carte("Moyenne journalière", U.fr(k["pv_jour"], 1, "kWh"), f"sur {len(Dc)} jours complets", U.COULEURS["pv"], "calculé"),
    U.carte("Meilleur / plus faible jour", f"{U.fr(k['pv_jour_max'], 1)} / {U.fr(k['pv_jour_min'], 1)}", "kWh, jours complets", U.COULEURS["pv"]),
    U.carte("Productible", U.fr(k.get("productible"), 2, "kWh/kWc/j"),
            f"{U.fr(k['pv_total'] / site.pc_kwc, 0)} kWh/kWc sur la période" if site.pc_connue else "Pc non renseignée", U.COULEURS["pv"], "calculé"),
    U.carte("Facteur de charge", U.pct(k.get("facteur_charge")), "énergie / (Pc × 24 h), jours complets", U.COULEURS["pv"], "calculé"),
    U.carte("Pointe horaire", U.fr(k["pv_max_h"], 2, "kW"),
            f"{U.date_fr(k.get('pv_max_h_t'), True)} · {U.pct(k.get('mobilisation_max'), 0)} de Pc"
            + (f" · {U.pct(k.get('mobilisation_ac_max'), 0)} de Pac" if site.pac_kw else ""), U.COULEURS["pv"], "mesuré"),
], 6)
U.rangee([
    U.carte("Médiane en production", U.fr(k.get("pv_p50_prod"), 2, "kW"), "heures où PV > 0,05 kWh"),
    U.carte("P95 en production", U.fr(k.get("pv_p95_prod"), 2, "kW"), "5 % des heures font mieux"),
    U.carte("Jours sans production", str(k.get("jours_pv_nul", 0)), "jours complets < 0,5 kWh", U.RED if k.get("jours_pv_nul") else U.GREEN),
    U.carte("Heures de jour bridées", U.pct(X.loc[X['classe'] != 'nuit', 'classe'].isin(['arret_jour', 'suivi_charge']).mean(), 0),
            "batterie pleine probable", U.RED, "estimé"),
    U.carte("PV non valorisé", U.energie(X["non_valorise"].sum()),
            f"fourchette {U.energie(X['non_valorise_bas'].sum())} – {U.energie(X['non_valorise_max'].sum())}", U.RED, "estimé"),
    U.carte("Référence", U.fr(site.productible_ref, 2, "kWh/kWc/j") if site.productible_ref else "—",
            f"atteinte {U.pct(k.get('ratio_productible'), 0)}" if site.productible_ref else "à saisir (PVGIS)"),
], 6)
U.note("La puissance horaire est la <b>moyenne de l'heure</b> (énergie de l'heure en kWh = puissance moyenne en kW), "
       "pas un pic instantané : la puissance réelle a pu être plus élevée quelques minutes.")

t1, t2, t3, t4, t5, t6 = st.tabs(["📈 Évolution", "🗓️ Profils et cartes", "🚦 Bridage et potentiel", "🔬 Journée à la loupe",
                                  "📊 Distributions", "⚠️ Anomalies"])

with t1:
    section_title("Production journalière")
    f = go.Figure()
    f.add_bar(x=D.index, y=D["pv"], name="Production du jour", marker_color=np.where(D["complet"], U.COULEURS["pv"], "#E8D9A8"),
              hovertemplate="%{x|%d/%m/%Y} : %{y:,.1f} kWh<extra></extra>")
    med = Dc["pv"].rolling(15, center=True, min_periods=5).median()
    f.add_scatter(x=med.index, y=med, name="Médiane glissante 15 j", line=dict(color="#7A3E00", width=2))
    for r in ctx.memo("ruptures_pv", P.ruptures, Dc["pv"]):
        f.add_vline(x=r, line_dash="dot", line_color=U.BLUE)
    if site.productible_ref and site.pc_connue:
        f.add_hline(y=site.productible_ref * site.pc_kwc, line_dash="dash", line_color=U.GREEN,
                    annotation_text=f"Référence {U.fr(site.productible_ref * site.pc_kwc, 0)} kWh/j")
    f.update_layout(yaxis_title="kWh")
    st.plotly_chart(U.fig(f, 380), width="stretch")
    st.caption("Barres pâles : jours incomplets (moins de 22 h de données), exclus des moyennes. Pointillés bleus : ruptures de "
               "niveau détectées automatiquement (segmentation binaire, critère BIC).")
    section_title("Bilan mensuel")
    Mv = M[["pv", "pv_j", "jours_complets", "jours_calendaires", "couverture"]].copy()
    if site.pc_connue:
        Mv["productible"] = Mv["pv_j"] / site.pc_kwc
        Mv["facteur_charge"] = Mv["pv_j"] / (site.pc_kwc * 24)
    Mv["non_valorise"] = X["non_valorise"].resample("MS").sum()
    Mv.index = [U.mois_fr(i.to_period("M"), True) for i in Mv.index]
    st.dataframe(Mv, width="stretch", column_config={
        "pv": st.column_config.NumberColumn("Production (kWh)", format="%.0f"),
        "pv_j": st.column_config.NumberColumn("kWh/j (jours complets)", format="%.1f"),
        "jours_complets": "Jours complets", "jours_calendaires": "Jours du mois",
        "couverture": st.column_config.ProgressColumn("Couverture", format="percent", min_value=0, max_value=1),
        "productible": st.column_config.NumberColumn("kWh/kWc/j", format="%.2f"),
        "facteur_charge": st.column_config.NumberColumn("Facteur de charge", format="percent"),
        "non_valorise": st.column_config.NumberColumn("Non valorisé estimé (kWh)", format="%.0f")})

with t2:
    c1, c2 = st.columns(2)
    with c1:
        section_title("Carte de chaleur : heure × jour (kW moyen)")
        cc = P.carte_chaleur(H, "pv")
        f = go.Figure(go.Heatmap(z=cc.values, x=[str(c) for c in cc.columns], y=cc.index, colorscale="YlOrRd",
                                 colorbar=dict(title="kW"), hovertemplate="%{x} · %{y} h : %{z:.2f} kW<extra></extra>"))
        f.update_yaxes(autorange="reversed", title="Heure")
        st.plotly_chart(U.fig(f, 380, False), width="stretch")
    with c2:
        section_title("Journée type par mois (kW moyen)")
        pt = P.profil_type(H, ["pv"], "mois")
        pt["mois"] = pt["groupe"].map(lambda s: U.mois_fr(s, True))
        f = px.line(pt, x="heure", y="pv", color="mois", labels={"pv": "kW", "heure": "Heure", "mois": ""},
                    color_discrete_sequence=px.colors.sequential.Plasma_r)
        st.plotly_chart(U.fig(f, 380), width="stretch")
    section_title("Production réelle et potentiel ciel clair — journée moyenne du mois choisi")
    mois_dispo = sorted(set(H.index.to_period("M").astype(str)))
    m = st.select_slider("Mois", mois_dispo, value=mois_dispo[-1], format_func=U.mois_fr, key="pvp_prod_mois")
    sel = X[X.index.to_period("M").astype(str) == m]
    pj = sel.groupby(sel.index.hour).agg(pv=("pv", "mean"), cc=("potentiel_cc", "mean"))
    hj = H[H.index.to_period("M").astype(str) == m].groupby(lambda t: t.hour)[[c for c in ("pcs_in", "conso") if c in H]].mean()
    f = go.Figure()
    f.add_scatter(x=pj.index, y=pj["cc"], name="Potentiel ciel clair × PR", line=dict(color=U.COULEURS["potentiel"], dash="dot"))
    f.add_scatter(x=pj.index, y=pj["cc"] * site.indice_ciel, name=f"Potentiel estimé (indice {U.fr(site.indice_ciel, 2)})",
                  line=dict(color=U.BLUE, dash="dash"), fill=None)
    f.add_scatter(x=pj.index, y=pj["pv"], name="Production réelle", line=dict(color=U.COULEURS["pv"], width=3), fill="tozeroy",
                  fillcolor="rgba(242,169,0,.18)")
    if "pcs_in" in hj:
        f.add_scatter(x=hj.index, y=hj["pcs_in"], name="Dont envoyé à la batterie", line=dict(color=U.COULEURS["pcs_in"]))
    if "conso" in hj:
        f.add_scatter(x=hj.index, y=hj["conso"], name="Consommation", line=dict(color=U.NAVY))
    if site.pc_connue:
        f.add_hline(y=site.pc_kwc, line_dash="dash", line_color=U.RED, annotation_text=f"Pc {U.fr(site.pc_kwc, 1)} kWc")
    if site.pac_kw:
        f.add_hline(y=site.pac_kw, line_dash="dot", line_color="#333", annotation_text=f"Pac {U.fr(site.pac_kw, 0)} kW")
    f.update_layout(xaxis_title="Heure", yaxis_title="kW (moyenne horaire)")
    st.plotly_chart(U.fig(f, 420), width="stretch")
    st.caption("Moyenne des jours du mois, heure par heure (aucune somme de jours). Le potentiel ciel clair est une enveloppe "
               "théorique (modèle de Haurwitz) ; le potentiel estimé applique l'indice de ciel choisi dans les paramètres.")

with t3:
    section_title("Qu'est-ce qui limite le PV, heure par heure ?")
    j = X[X["classe"] != "nuit"].copy()
    j["mois"] = j.index.to_period("M").astype(str)
    rep = j.groupby(["mois", "classe"]).size().reset_index(name="heures")
    rep["Situation"] = rep["classe"].map(P.CLASSES)
    f = px.bar(rep, x="mois", y="heures", color="Situation", labels={"mois": "", "heures": "heures de jour"},
               color_discrete_map={P.CLASSES[c]: v for c, v in P.COULEURS_CLASSES.items()})
    st.plotly_chart(U.fig(f, 380), width="stretch")
    c1, c2 = st.columns(2)
    with c1:
        section_title("Arrêts du PV en journée : heure × mois")
        a = j.assign(arret=(j["classe"] == "arret_jour").astype(float)).pivot_table(index=j.index.hour, columns="mois", values="arret", aggfunc="mean")
        f = go.Figure(go.Heatmap(z=a.values, x=a.columns, y=a.index, colorscale="Reds", zmin=0, zmax=1,
                                 colorbar=dict(title="part", tickformat=".0%"), hovertemplate="%{x} · %{y} h : %{z:.0%}<extra></extra>"))
        f.update_yaxes(autorange="reversed", title="Heure")
        st.plotly_chart(U.fig(f, 360, False), width="stretch")
        st.caption("Une concentration entre 11 h et 16 h, après la charge du matin, signe un arrêt commandé batterie pleine ; "
                   "des nuages frapperaient au hasard de la journée.")
    with c2:
        section_title("Énergie PV non valorisée par mois (estimation)")
        nv = X[["non_valorise_bas", "non_valorise", "non_valorise_max"]].resample("MS").sum()
        f = go.Figure()
        f.add_bar(x=nv.index, y=nv["non_valorise"], name="Estimation centrale", marker_color=U.COULEURS["non_valorise"],
                  error_y=dict(type="data", symmetric=False, array=nv["non_valorise_max"] - nv["non_valorise"],
                               arrayminus=nv["non_valorise"] - nv["non_valorise_bas"], color="#888"))
        f.add_scatter(x=M.index, y=M["pv"], name="Production réelle", line=dict(color=U.COULEURS["pv"], width=3))
        f.update_layout(yaxis_title="kWh")
        st.plotly_chart(U.fig(f, 360), width="stretch")
        st.caption("Barre d'erreur : borne basse = indice de ciel observé dans les heures de charge (biaisé vers le bas) ; "
                   "borne haute = ciel parfaitement clair.")
    section_title("Sensibilité à l'hypothèse d'indice de ciel")
    br = X["classe"].isin(["arret_jour", "suivi_charge"])
    sens = pd.DataFrame({"indice de ciel": np.arange(0.4, 0.95, 0.05)})
    sens["PV non valorisé (kWh)"] = [((X["potentiel_cc"] * i) - X["pv"]).clip(lower=0).where(br, 0).sum() for i in sens["indice de ciel"]]
    sens["en % de la production réelle"] = sens["PV non valorisé (kWh)"] / k["pv_total"]
    st.dataframe(sens, hide_index=True, width="stretch", column_config={
        "indice de ciel": st.column_config.NumberColumn(format="%.2f"),
        "PV non valorisé (kWh)": st.column_config.NumberColumn(format="%.0f"),
        "en % de la production réelle": st.column_config.NumberColumn(format="percent")})
    U.note("<b>Méthode.</b> « Arrêté en journée » : PV ≤ 0,5 % de Pc, soleil disponible (ciel clair &gt; 0,2 kWh/kWc), batterie "
           "en décharge vers les usagers. « Réduit à la consommation » : PV &gt; 0 mais rien n'entre ni ne sort du PCS. « Limité par la "
           "puissance de charge » : entrée PCS au niveau de son maximum observé. Sans état de charge (SOC) dans l'export, la cause "
           "« batterie pleine » est <b>probable</b>, pas démontrée : l'export 5 minutes du SOC permet de la confirmer.")

with t4:
    section_title("Une journée heure par heure")
    jours = [d.date() for d in Dc.index] or [d.date() for d in D.index]
    jsel = st.date_input("Jour", value=jours[-1], min_value=jours[0], max_value=jours[-1], key="pvp_prod_jour", format="DD/MM/YYYY")
    x = H.loc[str(jsel)] if str(jsel) in H.index.strftime("%Y-%m-%d") else pd.DataFrame()
    if len(x):
        xc = X.loc[str(jsel)]
        f = go.Figure()
        for c in [c for c in ("pv", "pcs_in", "pcs_out", "conso") if c in x]:
            f.add_scatter(x=x.index.hour, y=x[c], name=P.LIBELLES[c], line=dict(color=U.COULEURS[c], width=3 if c == "pv" else 2),
                          mode="lines+markers")
        f.add_scatter(x=xc.index.hour, y=xc["potentiel_cc"] * site.indice_ciel, name="Potentiel estimé", line=dict(color=U.BLUE, dash="dash"))
        for h_, cl in xc["classe"].items():
            if cl not in ("nuit", "normal"):
                f.add_vrect(x0=h_.hour - .5, x1=h_.hour + .5, fillcolor=P.COULEURS_CLASSES[cl], opacity=.12, line_width=0)
        f.update_layout(xaxis_title="Heure", yaxis_title="kW (moyenne horaire)")
        st.plotly_chart(U.fig(f, 420), width="stretch")
        tab = x[[c for c in ("pv", "pcs_in", "pcs_out", "ess_ch", "ess_dis", "conso") if c in x]].copy()
        tab.columns = [P.LIBELLES.get(c, c) for c in tab.columns]
        tab.insert(0, "Situation du PV", xc["classe"].map(P.CLASSES).values)
        tab.index = tab.index.strftime("%H:%M")
        st.dataframe(tab, width="stretch")
        st.caption(f"Total du jour : PV {U.fr(x['pv'].sum(), 1)} kWh · consommation {U.fr(x.get('conso', pd.Series([np.nan])).sum(), 1)} kWh · "
                   f"{int(x['pv'].notna().sum())} heure(s) renseignée(s).")
    else:
        st.info("Pas de donnée ce jour-là.")

with t5:
    c1, c2 = st.columns(2)
    with c1:
        section_title("Monotone de puissance (heures de production)")
        p = H["pv"].dropna().sort_values(ascending=False).reset_index(drop=True)
        p = p[p > 0.05]
        f = go.Figure(go.Scatter(x=np.arange(len(p)), y=p.values, fill="tozeroy", line=dict(color=U.COULEURS["pv"])))
        if site.pc_connue:
            for s_ in (0.25, 0.5, 0.75):
                f.add_hline(y=s_ * site.pc_kwc, line_dash="dot", line_color="#999", annotation_text=f"{int(s_ * 100)} % Pc")
        f.update_layout(xaxis_title="Nombre d'heures où la puissance est dépassée", yaxis_title="kW")
        st.plotly_chart(U.fig(f, 360, False), width="stretch")
    with c2:
        section_title("Répartition des productions journalières")
        f = px.histogram(Dc, x="pv", nbins=40, labels={"pv": "kWh/jour"}, color_discrete_sequence=[U.COULEURS["pv"]])
        f.add_vline(x=Dc["pv"].median(), line_dash="dash", annotation_text=f"médiane {U.fr(Dc['pv'].median(), 1)}")
        st.plotly_chart(U.fig(f, 360, False), width="stretch")
    if site.pc_connue:
        section_title("Taux de mobilisation horaire (production / Pc)")
        mob = (H["pv"] / site.pc_kwc).dropna()
        mob = mob[mob > 0.001]
        bins = pd.cut(mob, [0, .1, .25, .5, .75, .9, 1.1, 5], labels=["< 10 %", "10–25 %", "25–50 %", "50–75 %", "75–90 %", "90–110 %", "> 110 %"])
        rep = bins.value_counts().sort_index().rename("heures").to_frame()
        rep["part"] = rep["heures"] / rep["heures"].sum()
        st.dataframe(rep.T, width="stretch")

with t6:
    section_title("Jours anormaux (écart à la médiane glissante de 15 jours)")
    an = ctx.memo("anomalies_pv", P.anomalies_journalieres, Dc["pv"])
    if len(an):
        al = ctx.exp.alarmes
        an["alarmes ce jour"] = [int(((al["debut"].dt.normalize() == d)).sum()) if len(al) else 0 for d in an.index]
        st.dataframe(an.sort_index(ascending=False), width="stretch", column_config={
            "valeur": st.column_config.NumberColumn("kWh", format="%.1f"), "reference": st.column_config.NumberColumn("médiane 15 j", format="%.1f"),
            "z": st.column_config.NumberColumn("écart robuste z", format="%.1f")})
    else:
        st.success("Aucun jour anormal détecté.")
    nul = Dc[Dc["pv"] < 0.5]
    section_title("Jours complets sans production")
    if len(nul):
        st.dataframe(nul[["pv", "heures"]], width="stretch")
    else:
        st.success("Aucun.")
    st.download_button("Télécharger la production journalière (CSV)", U.csv(D), "production_journaliere.csv", "text/csv")
