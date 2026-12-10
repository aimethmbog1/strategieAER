"""Analyse de performance — bilan énergétique et consommation des usagers."""
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Bilan énergétique et consommation — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Bilan énergétique et consommation",
                 "D'où vient chaque kWh consommé, où se perdent les autres, et comment la demande évolue.", "⚖️")
if ctx is None:
    st.stop()
k, site, H, D, M = ctx.kpi, ctx.site, ctx.H, ctx.jours, ctx.mois
Dc = D[D["complet"]]
s = {c: float(H[c].sum()) for c in H.columns if c in P.LIBELLES}

# --------------------------------------------------------------------------------------------- synoptique
section_title(f"Synoptique énergétique — {U.date_fr(ctx.debut)} → {U.date_fr(ctx.fin)}")
pertes = P.pertes(H)
noeuds = [
    ("Champ PV (côté DC)", None, "non disponible", "non mesuré par le SmartLogger"),
    ("Onduleur(s) PV", s.get("pv"), "mesuré", "production AC"),
    ("PV consommé en direct", s.get("pv_direct"), "calculé", "PV − entrée PCS"),
    ("Entrée PCS", s.get("pcs_in"), "mesuré", "« Alimentation fournie par le réseau »"),
    ("Batterie chargée (DC)", s.get("ess_ch"), "mesuré", "CMU"),
    ("Batterie déchargée (DC)", s.get("ess_dis"), "mesuré", "CMU"),
    ("Sortie PCS", s.get("pcs_out"), "mesuré", "décharge vers le bus AC"),
    ("Consommation des usagers", s.get("conso"), "calculé", "PV + sortie PCS − entrée PCS"),
    ("Pertes du stockage", sum(pertes.values()) if pertes else None, "calculé", "entrée PCS − sortie PCS"),
    ("Compteur de consommation", s.get("conso_mesuree"), "mesuré" if s.get("conso_mesuree") else "non disponible",
     "absent de l'export" if not s.get("conso_mesuree") else "compteur"),
]
U.rangee([U.carte(n, U.energie(v) if v is not None else "—", d, U.NAVY if nat != "non disponible" else "#BBB", nat)
          for n, v, nat, d in noeuds], 5)
U.note("Aucun flux manquant n'est inventé. Le signal SmartLogger « Alimentation fournie par le réseau » est l'énergie prise par le "
       "PCS pour charger la batterie (écart horaire nul, voir « Import et qualité ») : ce n'est pas une consommation. La "
       "consommation des usagers inclut les auxiliaires raccordés au bus AC (SmartLogger, éclairage du local…).")

c1, c2 = st.columns([3, 2])
with c1:
    section_title("Diagramme des flux")
    sk = U.sankey(H, 440)
    if sk is not None:
        st.plotly_chart(sk, width="stretch")
with c2:
    section_title("Indicateurs du bilan")
    tab = pd.DataFrame([
        ("Consommation des usagers", U.energie(k.get("conso_total")), "calculé"),
        ("… dont PV en direct", U.pct(k.get("part_pv_direct"), 0), "calculé"),
        ("… dont via la batterie", U.pct(k.get("part_batterie"), 0), "calculé"),
        ("Couverture solaire", U.pct(k.get("taux_couverture_solaire"), 0), "aucune autre source dans l'export"),
        ("Part de la production PV qui atteint les usagers", U.pct(k.get("taux_valorisation_pv"), 0), "calculé"),
        ("Pertes de conversion à la charge", U.energie(pertes.get("conversion_charge")), "calculé"),
        ("Pertes batterie et auxiliaires", U.energie(pertes.get("batterie_aux")), "calculé (± variation de charge)"),
        ("Pertes de conversion à la décharge", U.energie(pertes.get("conversion_decharge")), "calculé"),
        ("PV non valorisé (batterie pleine)", U.energie(ctx.classes["non_valorise"].sum()), "estimé"),
    ], columns=["Indicateur", "Valeur", "Nature"])
    st.dataframe(tab, hide_index=True, width="stretch")

# --------------------------------------------------------------------------------------------- consommation
if "conso" not in H.columns:
    st.stop()
U.rangee([
    U.carte("Consommation moyenne", U.fr(k.get("conso_jour"), 1, "kWh/j"), f"{len(Dc)} jours complets", U.NAVY, "calculé"),
    U.carte("Pointe horaire", U.fr(k.get("conso_pointe_h"), 2, "kW"), U.date_fr(k.get("conso_pointe_t"), True), U.NAVY, "calculé"),
    U.carte("Talon (5e centile)", U.fr(k.get("conso_base_kw"), 2, "kW"), "consommation minimale permanente", U.NAVY, "calculé"),
    U.carte("Part de nuit (19 h – 6 h)", U.pct(k.get("conso_nuit_part"), 0),
            f"{U.fr(k.get('conso_nuit_moy_kw'), 2)} kW la nuit / {U.fr(k.get('conso_jour_moy_kw'), 2)} kW le jour", U.NAVY, "calculé"),
], 4)

t1, t2, t3, t4 = st.tabs(["📈 Évolution et projection", "🕐 Profils", "🧩 Origine de l'énergie", "📊 Distribution"])

with t1:
    section_title("Consommation journalière, ruptures de niveau et projection")
    rup = ctx.memo("ruptures_conso", P.ruptures, Dc["conso"])
    f = go.Figure()
    f.add_scatter(x=Dc.index, y=Dc["conso"], name="Consommation du jour", mode="lines", line=dict(color=U.NAVY, width=1))
    f.add_scatter(x=Dc.index, y=Dc["conso"].rolling(14, center=True, min_periods=5).mean(), name="Moyenne glissante 14 j",
                  line=dict(color=U.GOLD, width=3))
    bornes = [Dc.index.min()] + list(rup) + [Dc.index.max() + pd.Timedelta(days=1)]
    for a, b in zip(bornes[:-1], bornes[1:]):
        seg = Dc.loc[(Dc.index >= a) & (Dc.index < b), "conso"]
        if len(seg):
            f.add_scatter(x=[a, b - pd.Timedelta(days=1)], y=[seg.mean()] * 2, mode="lines", line=dict(color=U.RED, width=2, dash="dot"),
                          showlegend=False, hovertemplate=f"palier : {seg.mean():.1f} kWh/j<extra></extra>")
    Mc = M[M["jours_complets"] >= 20]["conso_j"].dropna()
    pr = P.projection(Mc, 12, 6)
    if len(pr):
        f.add_scatter(x=pr.index + pd.Timedelta(days=14), y=pr["prevision"], name="Projection (6 derniers mois complets)",
                      line=dict(color=U.BLUE, dash="dash"))
        f.add_scatter(x=pr.index + pd.Timedelta(days=14), y=pr["haut"], mode="lines", line=dict(width=0), showlegend=False, hoverinfo="skip")
        f.add_scatter(x=pr.index + pd.Timedelta(days=14), y=pr["bas"], mode="lines", fill="tonexty", fillcolor="rgba(46,92,153,.12)",
                      line=dict(width=0), name="Intervalle ±2σ")
    f.update_layout(yaxis_title="kWh/j")
    st.plotly_chart(U.fig(f, 420), width="stretch")
    if rup:
        lignes = []
        for a, b in zip(bornes[:-1], bornes[1:]):
            seg = Dc.loc[(Dc.index >= a) & (Dc.index < b), "conso"]
            lignes.append({"du": a, "au": b - pd.Timedelta(days=1), "jours": len(seg), "kWh/j moyen": seg.mean()})
        tl = pd.DataFrame(lignes)
        tl["variation"] = tl["kWh/j moyen"].pct_change()
        st.dataframe(tl, hide_index=True, width="stretch", column_config={
            "du": st.column_config.DateColumn(format="DD/MM/YYYY"), "au": st.column_config.DateColumn(format="DD/MM/YYYY"),
            "kWh/j moyen": st.column_config.NumberColumn(format="%.1f"), "variation": st.column_config.NumberColumn(format="percent")})
        st.caption("Paliers détectés automatiquement : une hausse brutale correspond souvent à de nouveaux raccordements ou à un nouvel "
                   "usage (moulin, pompe, commerce) ; une baisse, à des coupures, des fraudes ou des abonnés non rechargés.")
    t = P.tendance(Mc)
    if t:
        st.markdown(f"Tendance sur {len(Mc)} mois complets : **{U.fr(t['pente_par_mois'], 2)} kWh/j de plus chaque mois** "
                    f"({U.pct(t['evolution_annuelle'], 0)} par an au rythme actuel ; R² = {U.fr(t['r2'], 2)}).")

with t2:
    c1, c2 = st.columns(2)
    with c1:
        section_title("Journée type par mois (kW moyen)")
        pt = P.profil_type(H, ["conso"], "mois")
        pt["mois"] = pt["groupe"].map(lambda x: U.mois_fr(x, True))
        f = px.line(pt, x="heure", y="conso", color="mois", labels={"conso": "kW", "heure": "Heure", "mois": ""},
                    color_discrete_sequence=px.colors.sequential.Viridis)
        st.plotly_chart(U.fig(f, 380), width="stretch")
    with c2:
        section_title("Semaine et week-end")
        x = H[["conso"]].copy()
        x["type"] = np.where(x.index.dayofweek >= 5, "Samedi–dimanche", "Lundi–vendredi")
        x["heure"] = x.index.hour
        g = x.groupby(["type", "heure"])["conso"].mean().reset_index()
        f = px.line(g, x="heure", y="conso", color="type", labels={"conso": "kW", "heure": "Heure", "type": ""},
                    color_discrete_sequence=[U.NAVY, U.GOLD])
        st.plotly_chart(U.fig(f, 380), width="stretch")
    section_title("Carte de chaleur de la consommation : heure × jour")
    cc = P.carte_chaleur(H, "conso")
    f = go.Figure(go.Heatmap(z=cc.values, x=[str(c) for c in cc.columns], y=cc.index, colorscale="Blues",
                             colorbar=dict(title="kW"), hovertemplate="%{x} · %{y} h : %{z:.2f} kW<extra></extra>"))
    f.update_yaxes(autorange="reversed", title="Heure")
    st.plotly_chart(U.fig(f, 380, False), width="stretch")

with t3:
    section_title("Origine de l'énergie consommée, par mois")
    o = M[["pv_direct", "pcs_out"]].rename(columns={"pv_direct": "PV en direct", "pcs_out": "Via la batterie"})
    f = go.Figure()
    f.add_bar(x=o.index, y=o["PV en direct"], name="PV en direct", marker_color=U.COULEURS["pv"])
    f.add_bar(x=o.index, y=o["Via la batterie"], name="Via la batterie", marker_color=U.COULEURS["pcs_out"])
    f.update_layout(barmode="stack", yaxis_title="kWh")
    st.plotly_chart(U.fig(f, 360), width="stretch")
    section_title("Journée type : qui alimente les usagers à chaque heure ?")
    pt = P.profil_type(H, ["pv_direct", "pcs_out", "pcs_in", "conso"], "periode")
    f = go.Figure()
    f.add_scatter(x=pt["heure"], y=pt["pv_direct"], stackgroup="a", name="PV en direct", line=dict(color=U.COULEURS["pv"]))
    f.add_scatter(x=pt["heure"], y=pt["pcs_out"], stackgroup="a", name="Batterie", line=dict(color=U.COULEURS["pcs_out"]))
    f.add_scatter(x=pt["heure"], y=pt["pcs_in"], name="PV envoyé à la batterie", line=dict(color=U.COULEURS["pcs_in"], dash="dash"))
    f.update_layout(xaxis_title="Heure", yaxis_title="kW moyen")
    st.plotly_chart(U.fig(f, 380), width="stretch")
    st.caption("Moyenne sur la période choisie (une journée moyenne, pas une somme de jours).")

with t4:
    c1, c2 = st.columns(2)
    with c1:
        section_title("Monotone de la consommation horaire")
        p = H["conso"].dropna().sort_values(ascending=False).reset_index(drop=True)
        f = go.Figure(go.Scatter(x=np.arange(len(p)) / max(len(p), 1), y=p.values, fill="tozeroy", line=dict(color=U.NAVY)))
        if site.pcs_kw:
            f.add_hline(y=site.pcs_kw, line_dash="dash", line_color=U.RED, annotation_text="puissance du PCS")
        f.update_layout(xaxis=dict(tickformat=".0%", title="part du temps où la puissance est dépassée"), yaxis_title="kW")
        st.plotly_chart(U.fig(f, 360, False), width="stretch")
    with c2:
        section_title("Consommation journalière : répartition")
        f = px.box(Dc.assign(mois=Dc.index.to_period("M").astype(str)), x="mois", y="conso", labels={"conso": "kWh/j", "mois": ""},
                   color_discrete_sequence=[U.NAVY])
        st.plotly_chart(U.fig(f, 360, False), width="stretch")
    st.download_button("Télécharger le bilan journalier (CSV)", U.csv(D), "bilan_journalier.csv", "text/csv")
