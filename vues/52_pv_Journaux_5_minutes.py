"""Analyse de performance — journaux 5 minutes des appareils (SmartLogger, PCS, onduleur PV, armoire batterie, DC-DC)."""
import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import pv_logs as PL
from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.auth import peut_modifier
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Journaux 5 minutes — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Journaux 5 minutes des appareils",
                 "Mesures fines de chaque appareil : état de charge, capacité, nuits, coupures, thermique, chaînes PV, phases, "
                 "et les liaisons entre tous ces paramètres.", "⏱️")
if ctx is None:
    st.stop()
site = ctx.site

# --------------------------------------------------------------------------------------------- import
with st.expander("📥 Ajouter ou remplacer des journaux (.tar.gz)", expanded=ctx.journaux is None):
    st.caption("SmartLogger › Maintenance › Journaux d'appareil : une archive .tar.gz par appareil (SmartLogger, PCS, onduleur, "
               "CMU, DC-DC). Déposez-les ensemble ; un fichier de même nom remplace l'ancien, les autres s'ajoutent et les relevés "
               "se fusionnent (le plus récent l'emporte).")
    up = st.file_uploader("Journaux d'appareil", type=["gz", "tgz", "tar", "zip", "csv"], accept_multiple_files=True, key="pvp_logs_up")
    remplacer = st.checkbox("Remplacer tous les journaux déjà enregistrés pour cette centrale", key="pvp_logs_repl")
    if up:
        nouveaux = [(f.name, f.getvalue()) for f in up]
        Jn = PL.charger_journaux(nouveaux)
        if len(Jn.fichiers):
            st.dataframe(Jn.fichiers[["fichier", "appareil", "numero_serie", "debut", "fin", "releves"]], hide_index=True, width="stretch",
                         column_config={"debut": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"),
                                        "fin": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm")})
        for a in Jn.avertissements:
            st.warning(a)
        if st.button(f"Enregistrer ces journaux pour {site.nom}", type="primary", disabled=not (len(Jn.fichiers) and peut_modifier()),
                     key="pvp_logs_go"):
            ok = U.enregistrer_journaux(ctx.fichier, nouveaux, remplacer)
            st.toast("Journaux enregistrés dans la base." if ok else "Journaux gardés pour cette session (base indisponible).",
                     icon="✅" if ok else "ℹ️")
            st.rerun()
    if ctx.journaux is not None and st.button("Supprimer les journaux de cette centrale", key="pvp_logs_del", disabled=not peut_modifier()):
        U.supprimer_journaux(ctx.fichier)
        st.rerun()

J = ctx.journaux
if J is None:
    st.info(f"Aucun journal 5 minutes pour {site.nom}. Les analyses utilisent alors l'export horaire seul (estimations).")
    st.stop()
T = ctx.T
seuil_plein = site.soc_max * 100 - 2
coupure = site.soc_min * 100

st.dataframe(J.fichiers[["appareil", "numero_serie", "debut", "fin", "releves", "pas_min"]], hide_index=True, width="stretch",
             column_config={"debut": st.column_config.DatetimeColumn("Du", format="DD/MM/YYYY HH:mm"),
                            "fin": st.column_config.DatetimeColumn("Au", format="DD/MM/YYYY HH:mm"),
                            "pas_min": st.column_config.NumberColumn("Pas (min)", format="%.0f")})

b = ctx.memo("j_bridage", PL.bridage_confirme, T, seuil_plein)
cap = ctx.mesures or {}
N = ctx.memo("j_nuits", PL.nuits, T, 17, 7, coupure)
cp = ctx.memo("j_coupures", PL.coupures, T, ctx.exp.alarmes)
th = ctx.memo("j_thermique", PL.thermique, T)
ch = ctx.memo("j_chaines", PL.chaines, J)
ph = ctx.memo("j_phases", PL.phases, T)
U.rangee([
    U.carte("Bridage confirmé", U.pct(b.get("part_arret_plein"), 0) if b else "—", "des relevés de jour : PV arrêté, batterie pleine", U.COULEURS["pv"], "mesuré"),
    U.carte("Capacité de la batterie", U.fr(cap.get("cap100_kwh"), 1, "kWh") if cap else "—",
            f"retenue : {'bilan' if cap.get('choix') == 'bilan' else 'BMS'} · BMS {U.fr(cap.get('cap_bms_kwh'), 1)} · bilan {U.fr(cap.get('cap_bilan_kwh'), 1)}"
            if cap else "", U.BLUE, "mesuré"),
    U.carte("SOC à 17 h", f"{U.fr(N['soc_soir'].median(), 0)} %" if len(N) else "—", f"min {U.fr(N['soc_soir'].min(), 0)} % · {len(N)} nuits" if len(N) else "", U.GREEN, "mesuré"),
    U.carte("SOC minimum la nuit", f"{U.fr(N['soc_min'].min(), 0)} %" if len(N) else "—", f"seuil de coupure {U.fr(coupure, 0)} %", U.RED if len(N) and N["soc_min"].min() < coupure + 15 else U.GREEN, "mesuré"),
    U.carte("Coupures courtes", str(cp.get("nombre", 0)) if cp else "—", (f"vers {cp['heure_modale']} ({U.pct(cp['part_heure_fixe'], 0)})" if cp and cp.get("recurrente") else ""), U.RED if cp and cp.get("nombre") else U.GREEN, "mesuré"),
    U.carte("Armoire batterie", f"{U.fr(th.get('t_moy'), 1)} °C" if th else "—", f"ventilation active {U.pct(th.get('part_ventil'), 1)}" if th else "", U.AMBER, "mesuré"),
    U.carte("Déséquilibre des phases", U.pct(ph.get("desequilibre_median"), 0) if ph else "—", f"cos φ faible charge {U.fr(ph.get('cosphi_faible_charge'), 2)}" if ph else "", U.NAVY, "mesuré"),
], 7)

t1, t2, t3, t4, t5, t6, t7, t8 = st.tabs(["🔆 Bridage et SOC", "🔋 Capacité réelle", "🌙 Nuits et autonomie", "⚡ Coupures courtes",
                                          "🌡️ Thermique de l'armoire", "🧵 Chaînes PV", "🔀 Phases du réseau", "🕸️ Liaisons entre paramètres"])

# --------------------------------------------------------------------------------------------- 1. bridage
with t1:
    if not b:
        st.info("Il faut les journaux du SmartLogger (SOC) et de l'onduleur PV.")
    else:
        U.note(f"Sur {U.fr(b['releves'], 0)} relevés de jour (9 h – 16 h) : <b>{U.fr(b['arret_plein'], 0)}</b> où l'onduleur PV est arrêté "
               f"avec une batterie à {U.fr(b['seuil'], 0)} % ou plus, et <b>{U.fr(b['arret_autre'], 0)}</b> arrêté sans batterie pleine. "
               f"Tension des panneaux pendant les arrêts : <b>{U.fr(b['upv_median_arret'], 0)} V</b> (à vide), contre "
               f"{U.fr(b['upv_median_production'], 0)} V en production : panneaux sains, onduleur arrêté volontairement.")
        jours = sorted({d.date() for d in T.index if d.hour == 12}) if "soc" in T else []
        jsel = st.select_slider("Journée", jours, value=jours[-2] if len(jours) > 1 else jours[-1],
                                format_func=lambda d: d.strftime("%d/%m/%Y"), key="pvp_j_jour") if jours else None
        if jsel:
            x = T.loc[str(jsel)]
            f = go.Figure()
            if "p_pv_site" in x:
                f.add_scatter(x=x.index, y=x["p_pv_site"], name="Production PV (kW)", line=dict(color=U.COULEURS["pv"], width=3), fill="tozeroy",
                              fillcolor="rgba(242,169,0,.15)")
            if "p_charge_site" in x:
                f.add_scatter(x=x.index, y=x["p_charge_site"], name="Consommation (kW)", line=dict(color=U.NAVY))
            if "p_bat_site" in x:
                f.add_scatter(x=x.index, y=x["p_bat_site"], name="Batterie (kW, + décharge)", line=dict(color=U.COULEURS["pcs_out"], dash="dot"))
            f.add_scatter(x=x.index, y=x["soc"], name="SOC (%)", yaxis="y2", line=dict(color=U.GREEN, width=3))
            if "pv_upv_max" in x:
                f.add_scatter(x=x.index, y=x["pv_upv_max"] / 10, name="Tension PV ÷ 10 (V)", yaxis="y2", line=dict(color="#999", dash="dash"))
            f.add_hline(y=b["seuil"], yref="y2", line_dash="dot", line_color=U.GREEN, annotation_text="fin de charge")
            f.update_layout(yaxis_title="kW", yaxis2=dict(overlaying="y", side="right", range=[0, 100], title="%"))
            st.plotly_chart(U.fig(f, 420), width="stretch")
            st.caption("Lecture : quand le SOC atteint la fin de charge, la production PV tombe à zéro et la tension des panneaux "
                       "remonte à vide ; la batterie prend alors le relais pour alimenter les abonnés.")
        c1, c2 = st.columns(2)
        with c1:
            section_title("SOC : heure × jour")
            s = T["soc"].dropna()
            m = s.groupby([s.index.date, s.index.hour]).mean().unstack(0)
            f = go.Figure(go.Heatmap(z=m.values, x=[str(c) for c in m.columns], y=m.index, colorscale="RdYlGn", zmin=0, zmax=100,
                                     colorbar=dict(title="%")))
            f.update_yaxes(autorange="reversed", title="Heure")
            st.plotly_chart(U.fig(f, 360, False), width="stretch")
        with c2:
            section_title("Heure à laquelle la batterie est pleine")
            jj = b["jours"].copy()
            jj = jj[jj["heure_pleine"] != ""]
            if len(jj):
                hh = pd.to_datetime(jj["heure_pleine"], format="%H:%M")
                f = px.histogram(x=hh.dt.hour + hh.dt.minute / 60, nbins=24, labels={"x": "heure"}, color_discrete_sequence=[U.GREEN])
                st.plotly_chart(U.fig(f, 360, False), width="stretch")
                med = sorted(jj["heure_pleine"])[len(jj) // 2]
                st.caption(f"Médiane : {med} ; batterie pleine {len(jj)} jours sur {len(b['jours'])}.")

# --------------------------------------------------------------------------------------------- 2. capacité
with t2:
    if not cap:
        st.info("Il faut le journal de l'armoire batterie (CMU).")
    else:
        H_borne = P.capacite_utile(ctx.Htout, P.Site(**{**site.__dict__, "batterie_kwh": 0}))[0]
        U.rangee([U.carte("Capacité déclarée par le BMS", U.fr(cap.get("cap_bms_kwh"), 1, "kWh"),
                          f"chargeable + déchargeable, de {U.fr(cap.get('cap_bms_min'), 1)} à {U.fr(cap.get('cap_bms_max'), 1)} kWh", U.BLUE, "mesuré"),
                  U.carte("Capacité par bilan énergie / SOC", U.fr(cap.get("cap_bilan_kwh"), 1, "kWh"),
                          f"10–90 % des soirées : {U.fr(cap.get('cap_bilan_p10'), 0)}–{U.fr(cap.get('cap_bilan_p90'), 0)} kWh", U.BLUE, "mesuré"),
                  U.carte("Ancienne estimation (export horaire)", U.fr(H_borne, 1, "kWh"), "borne basse, désormais remplacée", U.GREY, "estimé"),
                  U.carte("Capacité utile retenue", U.fr((cap.get("cap100_kwh") or 0) * (site.soc_max - site.soc_min), 1, "kWh"),
                          f"{cap.get('source', '')} × fenêtre {U.pct(site.soc_min, 0)} → {U.pct(site.soc_max, 0)}", U.GREEN, "mesuré")], 4)
        choix = st.radio("Capacité utilisée pour l'autonomie dans toute l'application", ["auto", "bms", "bilan"],
                         format_func={"auto": "Automatique : celle qui reproduit le mieux les nuits mesurées (recommandé)",
                                      "bms": "Déclarée par le BMS", "bilan": "Bilan énergie / SOC"}.get,
                         horizontal=True, key="pvp_choix_capacite")
        val = cap.get("validation", pd.DataFrame())
        if len(val):
            st.dataframe(val[["source", "cap100_kwh", "ecart_moyen_pts", "ecart_abs_median_pts", "nuits"]], hide_index=True, width="stretch",
                         column_config={"cap100_kwh": st.column_config.NumberColumn("Capacité (kWh / 100 % SOC)", format="%.1f"),
                                        "ecart_moyen_pts": st.column_config.NumberColumn("Écart moyen du SOC du matin prévu (points)", format="%+.1f"),
                                        "ecart_abs_median_pts": st.column_config.NumberColumn("Écart absolu médian (points)", format="%.1f")})
            st.caption(f"Retenue : {cap.get('source', '')}. Un écart moyen positif signifie que cette capacité rend le modèle optimiste "
                       "(il prévoit plus d'énergie le matin que la batterie n'en a réellement).")
        U.note("Deux mesures indépendantes : le BMS déclare l'énergie encore chargeable et encore déchargeable ; le bilan rapporte "
               "l'énergie réellement sortie de la batterie à la baisse du SOC, soirée par soirée. Un écart notable peut venir de la "
               "consommation des auxiliaires, de l'étalonnage du SOC, ou d'un vieillissement que le BMS ne reflète pas encore.")
        c1, c2 = st.columns(2)
        with c1:
            section_title("Capacité par soirée (bilan)")
            S = cap.get("soirees", pd.DataFrame())
            if len(S):
                f = go.Figure()
                f.add_scatter(x=S["jour"], y=S["cap_kwh"], mode="markers", name="bilan par soirée", marker=dict(color=U.BLUE))
                if cap.get("cap_bms_kwh"):
                    f.add_hline(y=cap["cap_bms_kwh"], line_dash="dash", line_color=U.GREEN, annotation_text="BMS")
                f.update_layout(yaxis_title="kWh pour 100 % de SOC")
                st.plotly_chart(U.fig(f, 340), width="stretch")
        with c2:
            section_title("Résistance apparente de la batterie (par semaine)")
            rb = ctx.memo("j_resistance", PL.resistance_batterie, T)
            if rb:
                ps = rb["par_semaine"]
                f = go.Figure(go.Scatter(x=ps["semaine"], y=ps["r_ohm"] * 1000, mode="lines+markers", line=dict(color=U.NAVY)))
                f.update_layout(yaxis_title="mΩ (ensemble de la batterie)")
                st.plotly_chart(U.fig(f, 340, False), width="stretch")
                st.caption(f"Ajustement tension = U0 + R × courant + k × SOC sur {U.fr(rb['releves'], 0)} relevés (SOC 50–85 %) : "
                           f"R ≈ {U.fr(rb['r_ohm'] * 1000, 0)} mΩ. Une hausse durable signale un vieillissement ; une seule valeur ne juge pas l'état.")
        if {"bat_u", "soc"} <= set(T.columns):
            section_title("Tension de la batterie selon l'état de charge")
            z = T[["bat_u", "soc", "bat_i"]].dropna().sample(min(6000, int(T["bat_u"].notna().sum())), random_state=1)
            f = px.scatter(z, x="soc", y="bat_u", color="bat_i", color_continuous_scale="RdBu", opacity=.5,
                           labels={"soc": "SOC (%)", "bat_u": "Tension (V)", "bat_i": "Courant (A)"})
            st.plotly_chart(U.fig(f, 360), width="stretch")

# --------------------------------------------------------------------------------------------- 3. nuits
with t3:
    if N.empty:
        st.info("Il faut le journal du SmartLogger (SOC).")
    else:
        f = go.Figure()
        f.add_scatter(x=N["nuit"], y=N["soc_soir"], name="SOC à 17 h", mode="lines+markers", line=dict(color=U.GREEN))
        f.add_scatter(x=N["nuit"], y=N["soc_matin"], name="SOC à 7 h", mode="lines+markers", line=dict(color=U.BLUE))
        f.add_scatter(x=N["nuit"], y=N["soc_min"], name="SOC minimum", mode="markers", marker=dict(color=U.RED, symbol="triangle-down"))
        f.add_hline(y=coupure, line_color=U.RED, annotation_text="seuil de coupure")
        f.add_hline(y=coupure + 15, line_dash="dot", line_color=U.AMBER, annotation_text="marge faible")
        f.update_layout(yaxis=dict(title="SOC (%)", range=[0, 100]))
        st.plotly_chart(U.fig(f, 380), width="stretch")
        au = P.autonomie(ctx.Htout, site, mesures=ctx.mesures)
        ver = ctx.memo("j_verif", PL.verifier_modele, T, N, (ctx.mesures or {}).get("cap100_kwh"), coupure,
                       au.get("perte_fixe_kw", 0.4), au.get("rendement_pcs", 1.0))
        c1, c2 = st.columns(2)
        with c1:
            section_title("Le modèle d'autonomie vérifié nuit par nuit")
            if len(ver):
                f = go.Figure()
                f.add_scatter(x=ver["soc_matin_mesure"], y=ver["soc_matin_prevu"], mode="markers", marker=dict(color=U.NAVY),
                              text=ver["nuit"].dt.strftime("%d/%m"), name="nuits")
                f.add_scatter(x=[0, 100], y=[0, 100], mode="lines", line=dict(dash="dot", color="#999"), name="prévision parfaite")
                f.update_layout(xaxis_title="SOC à 7 h mesuré (%)", yaxis_title="SOC à 7 h prévu par le modèle (%)")
                st.plotly_chart(U.fig(f, 360), width="stretch")
                st.caption(f"Écart moyen {U.fr(ver['ecart_pts'].mean(), 1)} point(s), écart absolu médian "
                           f"{U.fr(ver['ecart_pts'].abs().median(), 1)} point(s) sur {len(ver)} nuits (capacité {cap.get('source', '')}, "
                           f"consommation propre {U.fr(au.get('perte_fixe_kw'), 2)} kW). Un écart positif = le modèle est optimiste.")
        with c2:
            section_title("Prévision pour le dernier soir mesuré")
            pr = PL.prevoir_ce_soir(T, (ctx.mesures or {}).get("cap100_kwh"), coupure, au.get("profil", pd.Series(0, index=range(24))),
                                    au.get("perte_fixe_kw", 0.4), au.get("rendement_pcs", 1.0))
            if pr:
                st.markdown(f"Le **{pr['jour']:%d/%m/%Y}**, SOC mesuré à 17 h : **{U.fr(pr['soc_17h'], 0)} %**, soit "
                            f"**{U.fr(pr['energie_kwh'], 1)} kWh** au-dessus du seuil de coupure.")
                st.markdown(f"Si le PV s'arrêtait à 17 h : extinction prévue **{pr['heure_extinction'] or 'au-delà de 72 h'}"
                            + (f" (J+{pr['jour_extinction']})" if pr.get("jour_extinction") else "") + f"** ; la nuit est "
                            f"**{'couverte' if pr['tient_la_nuit'] else 'non couverte'}**"
                            + (f", marge au matin {U.fr(pr['marge_au_matin_kwh'], 1)} kWh." if pr["tient_la_nuit"] else "."))
        st.dataframe(N.sort_values("nuit", ascending=False), hide_index=True, width="stretch", column_config={
            "nuit": st.column_config.DateColumn(format="DD/MM/YYYY"), "heure_soc_min": st.column_config.DatetimeColumn(format="DD/MM HH:mm"),
            "energie_dc_kwh": st.column_config.NumberColumn("Énergie déchargée (kWh)", format="%.1f"),
            "conso_site_kwh": st.column_config.NumberColumn("Consommation (kWh)", format="%.1f"),
            "t_batt_moy": st.column_config.NumberColumn("T armoire (°C)", format="%.1f")})

# --------------------------------------------------------------------------------------------- 4. coupures
with t4:
    if not cp:
        st.info("Il faut le journal du PCS.")
    elif not cp.get("nombre"):
        st.success("Aucune coupure du bus AC dans les journaux.")
    else:
        E = cp["evenements"]
        U.note(f"<b>{cp['nombre']}</b> coupure(s) sur {cp['jours_observes']} jours"
               + (f", dont <b>{U.pct(cp['part_heure_fixe'], 0)}</b> vers <b>{cp['heure_modale']}</b> : coupure programmée probable"
                  if cp["recurrente"] else "") + ". Chaque coupure dure entre 1 et 15 minutes environ (résolution 5 min). "
               f"SOC juste avant : médiane {U.fr(E['soc_avant'].median(), 0)} %, la batterie n'était donc pas vide.")
        f = px.scatter(E, x="debut", y=E["debut"].dt.hour + E["debut"].dt.minute / 60, color="cause_probable", size="duree_min_max",
                       hover_data=["soc_avant", "charge_avant_kw"] + (["alarmes_associees"] if "alarmes_associees" in E else []),
                       labels={"y": "heure", "debut": ""})
        f.update_yaxes(range=[24, 0], dtick=2)
        st.plotly_chart(U.fig(f, 340), width="stretch")
        ev = st.selectbox("Zoom sur une coupure", list(range(len(E))), index=len(E) - 1,
                          format_func=lambda i: f"{E['debut'].iloc[i]:%d/%m/%Y %H:%M}", key="pvp_j_cp")
        t0 = E["debut"].iloc[ev]
        z = T.loc[t0 - pd.Timedelta(minutes=40): t0 + pd.Timedelta(minutes=40)]
        f = go.Figure()
        for c, n in (("pcs_u1", "Tension phase 1 (V)"), ("pcs_p", "Puissance PCS (kW) × 50")):
            if c in z:
                f.add_scatter(x=z.index, y=z[c] * (50 if c == "pcs_p" else 1), name=n, mode="lines+markers")
        if "pcs_statut" in z:
            f.add_scatter(x=z.index, y=z["pcs_statut"], name="État du PCS (code)", yaxis="y2", mode="lines+markers", line=dict(dash="dot"))
        f.update_layout(yaxis2=dict(overlaying="y", side="right", showgrid=False))
        st.plotly_chart(U.fig(f, 320), width="stretch")
        st.caption(f"Code d'état du PCS : {PL.STATUT_PCS_NORMAL} = fonctionnement normal ; les autres valeurs (arrêt, démarrage) sont à "
                   "interpréter avec la documentation Huawei.")
        st.dataframe(E.sort_values("debut", ascending=False), hide_index=True, width="stretch", column_config={
            "debut": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm"), "retour_normal": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm")})

# --------------------------------------------------------------------------------------------- 5. thermique
with t5:
    if not th:
        st.info("Il faut le journal de l'armoire batterie (CMU).")
    else:
        U.rangee([U.carte("Température moyenne", U.fr(th["t_moy"], 1, "°C"), f"min {U.fr(th['t_min'], 1)} · max {U.fr(th['t_max'], 1)} °C", U.AMBER, "mesuré"),
                  U.carte("Temps au-dessus de 30 °C", U.pct(th["part_sup_30"], 0), f"au-dessus de 35 °C : {U.pct(th['part_sup_35'], 1)}", U.RED, "mesuré"),
                  U.carte("Humidité", U.fr(th.get("hr_moy"), 0, "%"), f"max {U.fr(th.get('hr_max'), 0)} %", U.BLUE, "mesuré"),
                  U.carte("Marge au point de rosée", U.fr(th.get("ecart_rosee_min"), 1, "°C"), "minimum observé (risque de condensation si proche de 0)", U.BLUE, "mesuré"),
                  U.carte("Ventilation en marche", U.pct(th.get("part_ventil"), 1), f"quand l'armoire dépasse 32 °C : {U.pct(th.get('ventil_quand_chaud'), 1)}", U.RED, "mesuré")], 5)
        x = T[["t_batt"] + [c for c in ("hr_batt", "ventil_rpm", "p_bat_site") if c in T]].resample("30min").mean()
        f = go.Figure()
        f.add_scatter(x=x.index, y=x["t_batt"], name="Température armoire (°C)", line=dict(color=U.RED))
        if "hr_batt" in x:
            f.add_scatter(x=x.index, y=x["hr_batt"], name="Humidité (%)", yaxis="y2", line=dict(color=U.BLUE, width=1))
        if "ventil_rpm" in x:
            f.add_bar(x=x.index, y=(x["ventil_rpm"] > 0).astype(int) * 40, name="Ventilateurs en marche", marker_color="#2E7D32", opacity=.5)
        f.add_hline(y=30, line_dash="dot", annotation_text="30 °C")
        f.update_layout(yaxis_title="°C", yaxis2=dict(overlaying="y", side="right", title="%", showgrid=False))
        st.plotly_chart(U.fig(f, 380), width="stretch")
        al = ctx.exp.alarmes
        if len(al):
            th_al = al[al["appareil"].str.contains("CMU|ESS", na=False)]
            st.caption(f"Alarmes de l'armoire dans l'export horaire : {len(th_al)} (dont « ventilateur d'évacuation défectueux » : "
                       f"{int(th_al['nom'].str.contains('entilateur', na=False).sum())}). Elles concordent avec des ventilateurs presque toujours à l'arrêt.")
        section_title("Température moyenne selon l'heure")
        f = go.Figure(go.Bar(x=th["par_heure"].index, y=th["par_heure"].values, marker_color=U.AMBER))
        f.update_layout(xaxis_title="Heure", yaxis_title="°C")
        st.plotly_chart(U.fig(f, 280, False), width="stretch")

# --------------------------------------------------------------------------------------------- 6. chaînes
with t6:
    if not ch:
        st.info("Il faut le journal de l'onduleur PV.")
    else:
        E = ch["entrees"]
        st.dataframe(E, hide_index=True, width="stretch", column_config={
            "u_moy_prod": st.column_config.NumberColumn("U moy. en production (V)", format="%.0f"),
            "i_moy_prod": st.column_config.NumberColumn("I moy. en production (A)", format="%.2f"),
            "i_max": st.column_config.NumberColumn("I max (A)", format="%.2f"), "u_max": st.column_config.NumberColumn("U max (V)", format="%.0f"),
            "ecart_courant": st.column_config.NumberColumn("Écart à la moyenne", format="percent")})
        c1, c2 = st.columns(2)
        with c1:
            section_title("Énergie DC cumulée par MPPT")
            f = go.Figure(go.Bar(x=list(ch["mppt"]), y=list(ch["mppt"].values()),
                                 marker_color=[U.RED if v == 0 else U.COULEURS["pv"] for v in ch["mppt"].values()],
                                 text=[U.fr(v, 0) for v in ch["mppt"].values()], textposition="outside"))
            f.update_layout(yaxis_title="kWh depuis la mise en service")
            st.plotly_chart(U.fig(f, 320, False), width="stretch")
            st.caption(f"Écart entre MPPT actifs : {U.pct(ch['ecart_mppt'], 1)} · rendement de l'onduleur {U.pct(ch['rendement'], 1)} · "
                       f"Pdc max {U.fr(ch['pdc_max'], 1)} kW · température max {U.fr(ch['t_max'], 1)} °C.")
        with c2:
            section_title("Courant de chaque entrée rapporté à la moyenne (par semaine)")
            ev_ = ch["evolution"]
            if len(ev_):
                f = go.Figure()
                for c in ev_.columns:
                    f.add_scatter(x=ev_.index, y=ev_[c], name=c, mode="lines+markers")
                f.add_hline(y=1, line_dash="dot")
                f.update_layout(yaxis=dict(title="rapport à la moyenne", tickformat=".0%"))
                st.plotly_chart(U.fig(f, 320), width="stretch")
                st.caption("Une entrée qui décroche durablement sous 100 % signale une chaîne qui se dégrade (salissure, ombrage, module, connecteur).")
        U.note("« Tension sans courant » sur une entrée paire est normal quand une seule chaîne est raccordée par MPPT (les deux entrées "
               "du MPPT partagent la même tension). Une entrée « inactive » n'a jamais vu de tension : prévue vide ou chaîne déconnectée, "
               "à vérifier sur les plans.")

# --------------------------------------------------------------------------------------------- 7. phases
with t7:
    if not ph:
        st.info("Il faut le journal du PCS.")
    else:
        pm = ph["part_phase_max"]
        U.rangee([U.carte("Déséquilibre médian", U.pct(ph["desequilibre_median"], 0), f"10 % du temps > {U.pct(ph['desequilibre_p90'], 0)}", U.NAVY, "mesuré"),
                  U.carte("Phase la plus chargée", max(pm, key=pm.get).replace("pcs_i", "phase "), f"{U.pct(max(pm.values()), 0)} du temps", U.NAVY, "mesuré"),
                  U.carte("Tension", f"{U.fr(ph['u_min'], 0)} – {U.fr(ph['u_max'], 0)} V", f"déséquilibre de tension max {U.pct(ph.get('desequilibre_u_max'), 1)}", U.BLUE, "mesuré"),
                  U.carte("cos φ", U.fr(ph.get("cosphi_median"), 2), f"à faible charge {U.fr(ph.get('cosphi_faible_charge'), 2)} · Q {U.fr(ph.get('q_median'), 2)} kVAr", U.AMBER, "mesuré"),
                  U.carte("Fréquence", f"{U.fr(ph.get('f_min'), 2)} – {U.fr(ph.get('f_max'), 2)} Hz", "hors coupures", U.GREEN, "mesuré")], 5)
        c1, c2 = st.columns(2)
        with c1:
            section_title("Courant moyen par phase selon l'heure")
            g = ph["par_heure"]
            f = go.Figure()
            for c, col in zip(g.columns, [U.RED, U.GOLD, U.BLUE]):
                f.add_scatter(x=g.index, y=g[c], name=c.replace("pcs_i", "Phase "), line=dict(color=col, width=3))
            f.update_layout(xaxis_title="Heure", yaxis_title="A")
            st.plotly_chart(U.fig(f, 340), width="stretch")
        with c2:
            section_title("Déséquilibre et cos φ selon la charge")
            if not {"p_charge_site", "desequilibre_i"} <= set(T.columns):
                st.info("Il faut aussi le journal du SmartLogger (consommation du site) pour ce graphique.")
            else:
                cols = ["p_charge_site", "desequilibre_i"] + (["pcs_cosphi"] if "pcs_cosphi" in T.columns else [])
                z = T[cols].dropna()
                z = z.sample(min(5000, len(z)), random_state=1) if len(z) else z
                f = go.Figure()
                f.add_scatter(x=z["p_charge_site"], y=z["desequilibre_i"], mode="markers", name="déséquilibre", marker=dict(size=4, color=U.NAVY, opacity=.4))
                if "pcs_cosphi" in z:
                    f.add_scatter(x=z["p_charge_site"], y=z["pcs_cosphi"].abs(), mode="markers", name="cos φ", marker=dict(size=4, color=U.AMBER, opacity=.4))
                f.update_layout(xaxis_title="consommation du site (kW)", yaxis=dict(tickformat=".0%"))
                st.plotly_chart(U.fig(f, 340), width="stretch")
        U.note("Les abonnés monophasés doivent être répartis sur les trois phases. Une phase qui porte durablement plus de courant "
               "limite la puissance utilisable du PCS et fait chuter la tension chez les abonnés de cette phase.")

# --------------------------------------------------------------------------------------------- 8. liaisons
with t8:
    mode = st.radio("Corrélations calculées sur", ["brut", "hors_cycle"], horizontal=True, key="pvp_j_mode",
                    format_func={"brut": "les valeurs mesurées", "hors_cycle": "les écarts à la même heure (sans l'effet jour / nuit)"}.get)
    C, Li = ctx.memo(f"j_liaisons_{mode}", PL.liaisons, T, 200, mode)
    if C.empty:
        st.info("Pas assez de grandeurs pour calculer des liaisons.")
    else:
        U.note("Coefficient de Spearman entre −1 et +1 : proche de +1, les deux grandeurs montent ensemble ; proche de −1, l'une monte "
               "quand l'autre baisse ; proche de 0, pas de liaison. Sur les valeurs brutes, le soleil fait varier presque tout en même "
               "temps : la vue « sans l'effet jour / nuit » isole les liaisons directes.")
        absentes = PL.liaisons_attendues_absentes(ctx.memo("j_liaisons_brut", PL.liaisons, T, 200, "brut")[1])
        for a in absentes:
            st.warning(a)
        c1, c2 = st.columns([3, 2])
        with c1:
            section_title("Matrice des liaisons")
            f = go.Figure(go.Heatmap(z=C.values, x=C.columns, y=C.index, colorscale="RdBu", zmid=0, zmin=-1, zmax=1,
                                     text=np.round(C.values, 2), texttemplate="%{text}", textfont=dict(size=9)))
            f.update_layout(height=640, margin=dict(l=10, r=10, t=10, b=10))
            st.plotly_chart(f, width="stretch")
        with c2:
            section_title("Réseau des liaisons fortes (|r| ≥ 0,5)")
            fortes = Li[Li["force"] >= 0.5]
            noeuds = sorted(set(fortes["parametre_1"]) | set(fortes["parametre_2"]))
            if noeuds:
                ang = np.linspace(0, 2 * np.pi, len(noeuds), endpoint=False)
                pos = {n: (np.cos(a), np.sin(a)) for n, a in zip(noeuds, ang)}
                f = go.Figure()
                for r in fortes.itertuples():
                    (x0, y0), (x1, y1) = pos[r.parametre_1], pos[r.parametre_2]
                    f.add_scatter(x=[x0, x1], y=[y0, y1], mode="lines", showlegend=False, hoverinfo="skip",
                                  line=dict(width=1 + 5 * (r.force - 0.5) * 2, color=U.BLUE if r.r > 0 else U.RED))
                f.add_scatter(x=[p[0] for p in pos.values()], y=[p[1] for p in pos.values()], mode="markers+text", text=noeuds,
                              textposition="top center", marker=dict(size=12, color=U.NAVY), showlegend=False, textfont=dict(size=10))
                f.update_xaxes(visible=False, range=[-1.6, 1.6]); f.update_yaxes(visible=False, range=[-1.3, 1.3])
                f.update_layout(height=640, margin=dict(l=10, r=10, t=10, b=10))
                st.plotly_chart(f, width="stretch")
                st.caption("Trait bleu : les deux grandeurs varient ensemble ; rouge : en sens opposé ; épaisseur : force de la liaison.")
        section_title("Toutes les liaisons, de la plus forte à la plus faible")
        st.dataframe(Li[["parametre_1", "parametre_2", "r", "niveau", "sens", "releves", "lecture"]], hide_index=True, width="stretch",
                     column_config={"r": st.column_config.NumberColumn(format="%+.2f")})
        section_title("Examiner une liaison")
        codes = [c for c in PL.LIB if c in T.columns]
        c1, c2, c3 = st.columns(3)
        a = c1.selectbox("Paramètre horizontal", codes, index=codes.index("soc") if "soc" in codes else 0, format_func=PL.LIB.get, key="pvp_j_a")
        bb = c2.selectbox("Paramètre vertical", codes, index=codes.index("bat_u") if "bat_u" in codes else 1, format_func=PL.LIB.get, key="pvp_j_b")
        coul = c3.selectbox("Couleur", ["heure", "mois"] + codes, format_func=lambda c: {"heure": "Heure", "mois": "Mois"}.get(c, PL.LIB.get(c, c)), key="pvp_j_c")
        z = T[list(dict.fromkeys([a, bb] + ([coul] if coul in T else [])))].dropna()
        z = z.assign(heure=z.index.hour, mois=z.index.to_period("M").astype(str))
        z = z.sample(min(8000, len(z)), random_state=1) if len(z) else z
        if len(z):
            f = px.scatter(z, x=a, y=bb, color=coul, opacity=.5, labels={a: PL.LIB[a], bb: PL.LIB[bb]},
                           color_continuous_scale="Twilight" if coul == "heure" else "Viridis")
            st.plotly_chart(U.fig(f, 420), width="stretch")
            r = z[[a, bb]].corr(method="spearman").iloc[0, 1]
            lect = PL.INTERPRETATION.get(frozenset({a, bb}), "")
            st.caption(f"Spearman r = {U.fr(r, 2)} sur {len(z)} relevés. {lect}")
