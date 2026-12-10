"""Analyse de performance — synthèse et diagnostic automatique d'une centrale."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Synthèse et diagnostic — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Synthèse et diagnostic",
                 "Les indicateurs qui comptent et les constats tirés automatiquement des données, avec leurs preuves.", "🩺")
if ctx is None:
    st.stop()
k, site, H = ctx.kpi, ctx.site, ctx.H
X = ctx.classes
constats = ctx.constats
nv = float(X["non_valorise"].sum()) if "non_valorise" in X else np.nan

# --------------------------------------------------------------------------------------------- indicateurs
U.rangee([
    U.carte("Production PV", U.energie(k.get("pv_total")), f"{U.fr(k.get('pv_jour'))} kWh/j sur {k.get('jours_complets', 0)} jours complets",
            U.COULEURS["pv"], "mesuré"),
    U.carte("Productible", U.fr(k.get("productible"), 2, "kWh/kWc/j") if site.pc_connue else "—",
            (f"{U.pct(k.get('ratio_productible'), 0)} de la référence" if k.get("ratio_productible") else "référence non renseignée"),
            U.COULEURS["pv"], "calculé"),
    U.carte("Consommation des usagers", U.energie(k.get("conso_total")), f"{U.fr(k.get('conso_jour'))} kWh/j · pointe {U.fr(k.get('conso_pointe_h'))} kW",
            U.NAVY, "calculé"),
    U.carte("Part servie par la batterie", U.pct(k.get("part_batterie"), 0), f"{U.pct(k.get('part_pv_direct'), 0)} en direct du PV",
            U.COULEURS["pcs_out"], "calculé"),
], 4)
U.rangee([
    U.carte("Rendement du stockage (AC → AC)", U.pct(k.get("rendement_ac_ac"), 0),
            f"DC {U.pct(k.get('rendement_dc'), 0)} · PCS charge {U.pct(k.get('rendement_pcs_charge'), 0)} · décharge {U.pct(k.get('rendement_pcs_decharge'), 0)}",
            U.GREEN if (k.get("rendement_ac_ac") or 0) > 0.75 else U.AMBER, "calculé"),
    U.carte("PV non valorisé (estimation)", U.energie(nv), f"{U.pct(P._div(nv, k.get('pv_total')), 0)} de la production réelle · hypothèse indice de ciel {U.fr(site.indice_ciel, 2)}",
            U.RED, "estimé"),
    U.carte("Alarmes sur la période", U.fr(len(ctx.exp.alarmes[(ctx.exp.alarmes['debut'] >= pd.Timestamp(ctx.debut)) &
                                                          (ctx.exp.alarmes['debut'] < pd.Timestamp(ctx.fin) + pd.Timedelta(days=1))]) if len(ctx.exp.alarmes) else 0, 0),
            f"{int(ctx.exp.alarmes['en_cours'].sum()) if len(ctx.exp.alarmes) else 0} encore active(s) à l'export", U.AMBER, "mesuré"),
    U.carte("Couverture des données", U.pct(k.get("couverture"), 0), f"{k.get('jours_complets', 0)} jours complets sur {k.get('jours', 0)}",
            U.GREEN if (k.get("couverture") or 0) > 0.98 else U.AMBER, "mesuré"),
], 4)

# --------------------------------------------------------------------------------------------- état par domaine
section_title("État par domaine")
etat = U.etat_domaines(constats)
cols = st.columns(len(etat))
for c, (d, g) in zip(cols, etat.items()):
    coul = U.COULEUR_GRAVITE.get(g, U.GREEN)
    c.markdown(f"<div style='border-radius:12px;padding:.6rem;text-align:center;background:{coul}14;border:1px solid {coul}55'>"
               f"<div style='font-size:.75rem;color:#5A6270;font-weight:700;text-transform:uppercase'>{d}</div>"
               f"<div style='font-weight:800;color:{coul};font-size:1.05rem'>{'Rien à signaler' if g == 'RAS' else g}</div></div>",
               unsafe_allow_html=True)
st.write("")

# --------------------------------------------------------------------------------------------- ce qu'il faut retenir
section_title("Ce qu'il faut retenir")
phrases = []
if site.pc_connue and not np.isnan(k.get("productible", np.nan)):
    part_b = X.loc[X["classe"] != "nuit", "classe"].isin(["arret_jour", "suivi_charge"]).mean()
    phrases.append(f"Le champ PV de {U.fr(site.pc_kwc, 1)} kWc produit **{U.fr(k['productible'], 2)} kWh/kWc/j** en moyenne. "
                   f"Pendant **{U.pct(part_b, 0)}** des heures de jour, il est arrêté ou réduit alors que le soleil est là : "
                   "la batterie est pleine et la demande ne suffit pas à absorber la production.")
if "conso_jour" in k:
    phrases.append(f"Les usagers consomment **{U.fr(k['conso_jour'])} kWh/j** (pointe horaire {U.fr(k.get('conso_pointe_h'))} kW, "
                   f"{U.pct(k.get('conso_nuit_part'), 0)} la nuit) ; **{U.pct(k.get('part_batterie'), 0)}** de cette énergie passe par la batterie.")
fx = ctx.memo("pertes_fixes", P.ajuster_pertes_fixes, H)
if fx:
    phrases.append(f"Le stockage consomme environ **{U.fr(fx['perte_fixe_kw'], 2)} kW en permanence** "
                   f"(≈ {U.fr(fx['perte_fixe_kw'] * 24, 1)} kWh/j) : c'est la première source de pertes du système.")
maj = [c for c in constats if c["gravite"] in ("Critique", "Majeure")]
phrases.append(f"**{len(maj)} constat(s) critique(s) ou majeur(s)** et {len(constats) - len(maj)} autre(s) — détail ci-dessous.")
for p in phrases:
    st.markdown(f"- {p}")

# --------------------------------------------------------------------------------------------- constats
section_title("Diagnostic détaillé")
f_g = st.multiselect("Gravité", P.GRAVITES, default=P.GRAVITES, key="pvp_diag_g")
for c in [c for c in constats if c["gravite"] in f_g]:
    coul = U.COULEUR_GRAVITE.get(c["gravite"], U.BLUE)
    with st.expander(f"{c['gravite'].upper()} · {c['domaine']} — {c['titre']}", expanded=c["gravite"] in ("Critique", "Majeure")):
        st.markdown(f"<div style='border-left:4px solid {coul};padding-left:.8rem'>"
                    f"<p><b>Constat.</b> {c['constat']}</p><p><b>Preuves.</b> {c['preuves']}</p>"
                    f"<p><b>Confiance :</b> {c['confiance']}</p><p><b>Action recommandée.</b> {c['action']}</p></div>",
                    unsafe_allow_html=True)
if not constats:
    st.success("Aucun constat sur la période.")

# --------------------------------------------------------------------------------------------- vue mensuelle et flux
section_title("Production, consommation et PV non valorisé par mois")
M = ctx.mois
nvm = X["non_valorise"].resample("MS").sum()
f = go.Figure()
f.add_bar(x=M.index, y=M.get("conso"), name="Consommation (calculée)", marker_color=U.NAVY)
f.add_bar(x=M.index, y=M.get("pv"), name="Production PV (mesurée)", marker_color=U.COULEURS["pv"])
f.add_bar(x=nvm.index, y=nvm.values, name="PV non valorisé (estimé)", marker_color=U.COULEURS["non_valorise"])
if site.pc_connue and "pv_j" in M:
    f.add_scatter(x=M.index, y=M["pv_j"] / site.pc_kwc, name="Productible (kWh/kWc/j)", yaxis="y2",
                  mode="lines+markers", line=dict(color="#7A3E00", width=2))
    f.update_layout(yaxis2=dict(overlaying="y", side="right", title="kWh/kWc/j", showgrid=False, rangemode="tozero"))
f.update_layout(barmode="group", yaxis_title="kWh")
st.plotly_chart(U.fig(f, 400), width="stretch")
section_title("Flux d'énergie de la période")
sk = U.sankey(H, 400)
if sk is not None:
    st.plotly_chart(sk, width="stretch")
U.note("<b>Lecture.</b> « Mesuré » : valeur du SmartLogger. « Calculé » : obtenu par bilan de mesures. « Estimé » : "
       "dépend d'une hypothèse affichée (indice de ciel, réglable dans la page « Fiche de la centrale »). Les constats sont des "
       "aides à la décision : ceux marqués « confiance moyenne » doivent être confirmés sur site ou par l'export 5 minutes (SOC).")
