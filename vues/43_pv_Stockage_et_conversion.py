"""Analyse de performance — stockage (batterie) et conversion (PCS)."""
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Stockage et conversion — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Stockage et conversion",
                 "Ce que la batterie et son convertisseur (PCS) reçoivent, restituent et consomment eux-mêmes.", "🔋")
if ctx is None:
    st.stop()
k, site, H, D, M = ctx.kpi, ctx.site, ctx.H, ctx.jours, ctx.mois
if not {"ess_ch", "ess_dis"} <= set(H.columns):
    st.error("L'export ne contient pas les énergies chargée et déchargée du stockage.")
    st.stop()
Dc = D[D["complet"]]
fx = ctx.memo("pertes_fixes", P.ajuster_pertes_fixes, H)
soc = ctx.memo("soc", P.etat_charge_relatif, H)
amp_max = float(soc["amplitude_kwh"].max()) if len(soc) else np.nan

U.rangee([
    U.carte("Énergie chargée (DC)", U.energie(k.get("ess_ch_total")), f"{U.fr(k.get('ess_ch_jour'))} kWh/j", U.COULEURS["ess_ch"], "mesuré"),
    U.carte("Énergie déchargée (DC)", U.energie(k.get("ess_dis_total")), f"{U.fr(k.get('ess_dis_jour'))} kWh/j", U.COULEURS["ess_dis"], "mesuré"),
    U.carte("Rendement batterie (DC)", U.pct(k.get("rendement_dc")), "décharge / charge, auxiliaires compris", U.GREEN, "calculé"),
    U.carte("Rendement PCS charge", U.pct(k.get("rendement_pcs_charge")), "charge DC / entrée AC", U.GREEN, "calculé"),
    U.carte("Rendement PCS décharge", U.pct(k.get("rendement_pcs_decharge")), "sortie AC / décharge DC", U.AMBER, "calculé"),
    U.carte("Rendement global AC → AC", U.pct(k.get("rendement_ac_ac")), "sortie PCS / entrée PCS", U.AMBER, "calculé"),
], 6)
U.rangee([
    U.carte("Consommation propre du stockage", U.fr(fx.get("perte_fixe_kw"), 2, "kW") if fx else "—",
            f"≈ {U.fr(fx['perte_fixe_kw'] * 24, 1)} kWh/j · R² {U.fr(fx['r2'], 2)}" if fx else "", U.RED, "calculé"),
    U.carte("Rendement marginal du PCS", U.pct(min(fx.get("rendement_marginal", np.nan), 1.0), 0) if fx else "—",
            "pertes hors consommation propre", U.BLUE, "calculé"),
    U.carte("Amplitude journalière max", U.fr(amp_max, 1, "kWh"), "énergie nette stockée en un jour (borne basse de la capacité utile)", U.BLUE, "calculé"),
    U.carte("Cycles équivalents", U.fr(k.get("cycles_equivalents"), 0) if site.batterie_kwh else "—",
            f"{U.fr(k.get('cycles_par_jour'), 2)} par jour" if site.batterie_kwh else "capacité à saisir dans la fiche de la centrale", U.BLUE, "calculé"),
    U.carte("Pointe de décharge AC", U.fr(k.get("pcs_out_max_h"), 2, "kW"), "moyenne horaire", U.COULEURS["pcs_out"], "mesuré"),
    U.carte("Pointe de charge AC", U.fr(k.get("pcs_in_max_h"), 2, "kW"), "moyenne horaire", U.COULEURS["pcs_in"], "mesuré"),
], 6)

t1, t2, t3, t4, t5 = st.tabs(["⚡ Rendements", "🔥 Consommation propre", "🔄 Cycles et état de charge", "🧮 Pertes en cascade", "🗺️ Cartes"])

with t1:
    section_title("Rendements mensuels")
    r = pd.DataFrame(index=M.index)
    r["Batterie (DC → DC)"] = M["ess_dis"] / M["ess_ch"]
    if "pcs_in" in M:
        r["PCS à la charge"] = M["ess_ch"] / M["pcs_in"]
    if "pcs_out" in M:
        r["PCS à la décharge"] = M["pcs_out"] / M["ess_dis"]
    if {"pcs_in", "pcs_out"} <= set(M.columns):
        r["Global AC → AC"] = M["pcs_out"] / M["pcs_in"]
    r = r[M["jours_complets"] >= 5]
    f = go.Figure()
    for c, col in zip(r.columns, [U.GREEN, U.COULEURS["pcs_in"], U.COULEURS["pcs_out"], U.NAVY]):
        f.add_scatter(x=r.index, y=r[c], name=c, mode="lines+markers", line=dict(color=col, width=2))
    f.update_layout(yaxis=dict(tickformat=".0%", title="rendement"))
    st.plotly_chart(U.fig(f, 380), width="stretch")
    st.caption("Mois avec au moins 5 jours complets. Le rendement « batterie » inclut les auxiliaires alimentés par la batterie "
               "(climatisation, BMS) et la variation d'état de charge entre le début et la fin du mois.")
    section_title("Rendement du PCS à la décharge selon la puissance délivrée")
    cr = ctx.memo("courbe_pcs", P.courbe_rendement_pcs, H)
    if len(cr):
        f = go.Figure()
        f.add_scatter(x=cr["puissance_kw"], y=cr["p75"], line=dict(width=0), showlegend=False, hoverinfo="skip")
        f.add_scatter(x=cr["puissance_kw"], y=cr["p25"], fill="tonexty", fillcolor="rgba(192,80,77,.15)", line=dict(width=0),
                      name="25–75 % des heures")
        f.add_scatter(x=cr["puissance_kw"], y=cr["rendement"], name="Rendement médian observé", mode="lines+markers",
                      line=dict(color=U.COULEURS["pcs_out"], width=3))
        if fx:
            xs = np.linspace(max(cr["puissance_kw"].min(), 0.1), cr["puissance_kw"].max() * 1.6, 60)
            f.add_scatter(x=xs, y=xs / (fx["perte_fixe_kw"] + xs / fx["rendement_marginal"]), name="Modèle : perte fixe + rendement marginal",
                          line=dict(color=U.NAVY, dash="dash"))
        f.update_layout(xaxis_title="Puissance délivrée par le PCS (kW, moyenne horaire)", yaxis=dict(tickformat=".0%", title="sortie AC / décharge DC"))
        st.plotly_chart(U.fig(f, 400), width="stretch")
        if fx:
            U.note(f"<b>Lecture.</b> Décharge DC ≈ {U.fr(fx['perte_fixe_kw'], 2)} kW + sortie AC ÷ {U.fr(min(fx['rendement_marginal'], 1), 2)} "
                   f"(ajustement sur {fx['heures']} h de décharge pure, R² = {U.fr(fx['r2'], 3)}). Le rendement apparent est donc faible "
                   "quand la demande est faible (la nuit), et s'améliore mécaniquement quand la consommation augmente : à 1 kW, "
                   f"{U.pct(1 / (fx['perte_fixe_kw'] + 1 / fx['rendement_marginal']), 0)} ; à 3 kW, "
                   f"{U.pct(3 / (fx['perte_fixe_kw'] + 3 / fx['rendement_marginal']), 0)} ; à 6 kW, "
                   f"{U.pct(6 / (fx['perte_fixe_kw'] + 6 / fx['rendement_marginal']), 0)}.")

with t2:
    section_title("Consommation propre du stockage la nuit (décharge DC − sortie AC, 0 h–5 h)")
    v = ctx.memo("veille", P.veille_stockage, H)
    if len(v):
        f = go.Figure()
        f.add_bar(x=v.index, y=v["veille_kw"], name="Consommation propre (kW)", marker_color="#B0B7C3")
        f.add_scatter(x=v.index, y=v["charge_nuit_kw"], name="Consommation des usagers la nuit (kW)", line=dict(color=U.NAVY, width=3))
        f.add_scatter(x=v.index, y=v["rendement_decharge"], name="Rendement de décharge nocturne", yaxis="y2",
                      line=dict(color=U.COULEURS["pcs_out"], dash="dot"))
        f.update_layout(yaxis_title="kW (médiane)", yaxis2=dict(overlaying="y", side="right", tickformat=".0%", range=[0, 1], showgrid=False))
        st.plotly_chart(U.fig(f, 380), width="stretch")
        vv = v.copy(); vv.index = [U.mois_fr(i.to_period("M"), True) for i in vv.index]
        st.dataframe(vv, width="stretch", column_config={
            "veille_kw": st.column_config.NumberColumn("Consommation propre (kW)", format="%.2f"),
            "charge_nuit_kw": st.column_config.NumberColumn("Usagers la nuit (kW)", format="%.2f"),
            "rendement_decharge": st.column_config.NumberColumn("Rendement de décharge", format="percent"),
            "veille_kwh_j": st.column_config.NumberColumn("Consommation propre (kWh/j)", format="%.1f")})
        U.note("La consommation propre regroupe le PCS à vide, le BMS et la climatisation de l'armoire quand ils sont alimentés "
               "par la batterie. Une valeur qui monte d'un mois à l'autre (forte chaleur, climatiseur qui force, ventilateur "
               "défaillant) est à rapprocher des alarmes thermiques de l'armoire.")
    else:
        st.info("Pas assez d'heures de décharge nocturne pure.")

with t3:
    section_title("Charge et décharge journalières")
    f = go.Figure()
    f.add_bar(x=D.index, y=D["ess_ch"], name="Chargé (DC)", marker_color=U.COULEURS["ess_ch"])
    f.add_bar(x=D.index, y=-D["ess_dis"], name="Déchargé (DC)", marker_color=U.COULEURS["ess_dis"])
    if site.batterie_kwh:
        f.add_hline(y=site.batterie_kwh, line_dash="dash", annotation_text="capacité nominale")
    f.update_layout(barmode="relative", yaxis_title="kWh")
    st.plotly_chart(U.fig(f, 340), width="stretch")
    c1, c2 = st.columns(2)
    with c1:
        section_title("Énergie stockée depuis minuit (jours choisis)")
        jours = [d.date() for d in Dc.index]
        if jours:
            choix = st.multiselect("Jours", jours, default=jours[-3:], key="pvp_soc_jours",
                                   format_func=lambda d: d.strftime("%d/%m/%Y"))
            f = go.Figure()
            for d in choix:
                x = H.loc[str(d)]
                cum = (x["ess_ch"].fillna(0) - x["ess_dis"].fillna(0)).cumsum()
                f.add_scatter(x=x.index.hour + 1, y=cum, name=d.strftime("%d/%m"), mode="lines+markers")
            f.update_layout(xaxis_title="Heure (fin d'heure)", yaxis_title="kWh nets stockés depuis 0 h")
            st.plotly_chart(U.fig(f, 360), width="stretch")
            st.caption("Sans état de charge (SOC) dans l'export, cette courbe est relative : un palier en milieu de journée "
                       "signale une batterie pleine (la charge s'arrête).")
    with c2:
        section_title("Amplitude journalière de l'énergie stockée")
        if len(soc):
            s2 = soc[soc.index.isin(Dc.index)]
            f = px.histogram(s2, x="amplitude_kwh", nbins=40, labels={"amplitude_kwh": "kWh"}, color_discrete_sequence=[U.BLUE])
            if site.batterie_kwh:
                f.add_vline(x=site.batterie_kwh, line_dash="dash", annotation_text="capacité nominale")
            st.plotly_chart(U.fig(f, 360, False), width="stretch")
            st.caption(f"Amplitude médiane {U.fr(s2['amplitude_kwh'].median(), 1)} kWh, maximum {U.fr(s2['amplitude_kwh'].max(), 1)} kWh. "
                       + ("La profondeur de décharge journalière médiane vaut environ "
                          f"{U.pct(s2['amplitude_kwh'].median() / site.batterie_kwh, 0)} de la capacité nominale." if site.batterie_kwh else
                          "Saisissez la capacité nominale pour en déduire la profondeur de décharge."))
    section_title("Besoin de la nuit (18 h – 6 h) servi par la batterie")
    if "pcs_out" in H.columns:
        n = H["ess_dis"].where((H.index.hour >= 18) | (H.index.hour < 6))
        nuit = n.groupby((H.index - pd.Timedelta(hours=18)).normalize()).sum(min_count=20).dropna()
        f = go.Figure(go.Scatter(x=nuit.index, y=nuit.values, mode="lines", line=dict(color=U.COULEURS["ess_dis"]), name="Décharge DC de la nuit"))
        tm = nuit.resample("MS").mean()
        pr = P.projection(tm.iloc[:-1] if len(tm) > 1 else tm, 12, 6)
        if len(pr):
            f.add_scatter(x=pr.index, y=pr["prevision"], name="Projection (6 derniers mois)", line=dict(color=U.NAVY, dash="dash"))
            f.add_scatter(x=pr.index, y=pr["haut"], mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip")
            f.add_scatter(x=pr.index, y=pr["bas"], mode="lines", fill="tonexty", fillcolor="rgba(31,56,100,.10)", line=dict(width=0), name="Intervalle ±2σ")
        ref = site.batterie_kwh * 0.9 if site.batterie_kwh else amp_max
        f.add_hline(y=ref, line_dash="dot", line_color=U.RED,
                    annotation_text="90 % de la capacité nominale" if site.batterie_kwh else "amplitude max observée (borne basse)")
        f.update_layout(yaxis_title="kWh par nuit")
        st.plotly_chart(U.fig(f, 360), width="stretch")
        if len(pr) and (pr["prevision"] > ref).any():
            st.warning(f"Au rythme actuel, le besoin nocturne dépasserait la référence vers {U.mois_fr(pr.index[(pr['prevision'] > ref).argmax()].to_period('M'))}.")
        st.caption("Projection linéaire indicative : elle ne tient pas compte de nouveaux raccordements ni de la saisonnalité.")

with t4:
    section_title("Des kWh envoyés au PCS aux kWh rendus aux usagers")
    if {"pcs_in", "pcs_out"} <= set(H.columns):
        s = {c: H[c].sum() for c in ("pcs_in", "ess_ch", "ess_dis", "pcs_out")}
        f = go.Figure(go.Waterfall(
            orientation="v", measure=["absolute", "relative", "relative", "relative", "total"],
            x=["Entrée PCS (AC)", "Pertes conversion charge", "Pertes batterie et auxiliaires", "Pertes conversion décharge", "Sortie PCS (AC)"],
            y=[s["pcs_in"], -(s["pcs_in"] - s["ess_ch"]), -(s["ess_ch"] - s["ess_dis"]), -(s["ess_dis"] - s["pcs_out"]), 0],
            text=[U.energie(s["pcs_in"]), U.energie(s["pcs_in"] - s["ess_ch"]), U.energie(s["ess_ch"] - s["ess_dis"]),
                  U.energie(s["ess_dis"] - s["pcs_out"]), U.energie(s["pcs_out"])], textposition="outside",
            decreasing=dict(marker=dict(color="#C9CED6")), totals=dict(marker=dict(color=U.COULEURS["pcs_out"])),
            increasing=dict(marker=dict(color=U.COULEURS["pcs_in"]))))
        f.update_layout(yaxis_title="kWh")
        st.plotly_chart(U.fig(f, 420, False), width="stretch")
        tot = s["pcs_in"] - s["pcs_out"]
        if fx:
            fixe = fx["perte_fixe_kw"] * len(H.dropna(subset=["ess_dis"]))
            U.note(f"Pertes totales du stockage : <b>{U.energie(tot)}</b>, dont environ <b>{U.energie(fixe)}</b> "
                   f"({U.pct(fixe / tot, 0)}) dues à la consommation propre permanente de {U.fr(fx['perte_fixe_kw'], 2)} kW. "
                   "Réduire cette consommation (climatisation, veille du PCS) est le levier le plus rentable.")

with t5:
    section_title("Puissance nette de la batterie : heure × jour (charge + / décharge −)")
    net = (H["ess_ch"] - H["ess_dis"]).rename("net").to_frame()
    cc = P.carte_chaleur(net, "net")
    lim = float(np.nanpercentile(np.abs(cc.values), 98)) if cc.size else 1
    f = go.Figure(go.Heatmap(z=cc.values, x=[str(c) for c in cc.columns], y=cc.index, colorscale="RdBu", zmid=0, zmin=-lim, zmax=lim,
                             colorbar=dict(title="kW"), hovertemplate="%{x} · %{y} h : %{z:.2f} kW<extra></extra>"))
    f.update_yaxes(autorange="reversed", title="Heure")
    st.plotly_chart(U.fig(f, 420, False), width="stretch")
    st.caption("Bleu : la batterie se charge ; rouge : elle se décharge. Du rouge en plein après-midi signale une batterie pleine "
               "dont la décharge a pris le relais d'un PV arrêté.")
