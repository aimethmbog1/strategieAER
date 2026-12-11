"""Analyse de performance — autonomie de la centrale et heure d'extinction prévue si le PV cesse de produire."""
import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from utils import pv_logs as PL
from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Autonomie et extinction — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Autonomie et heure d'extinction",
                 "Combien de temps la batterie tient sans soleil, et à quelle heure le site s'éteindrait.", "🌙")
if ctx is None:
    st.stop()
site, Ht = ctx.site, ctx.Htout
if "conso" not in Ht.columns or not {"ess_ch", "ess_dis"} <= set(Ht.columns):
    st.error("L'export ne contient pas les signaux du stockage et du PCS nécessaires.")
    st.stop()

# --------------------------------------------------------------------------------------------- réglages
with st.container(border=True):
    c1, c2, c3, c4 = st.columns(4)
    h_arret = c1.slider("Le PV cesse de produire à", 12, 20, 17, 1, format="%d h", key="pvp_aut_h")
    jours = c2.select_slider("Profil de consommation : derniers", [7, 14, 30, 60], value=14, format_func=lambda j: f"{j} jours",
                             key="pvp_aut_j")
    base = P.autonomie(Ht, site, jours_profil=jours, heure_arret_pv=h_arret, mesures=ctx.mesures)
    soc_obs = base.get("soc_observe")
    mode = c3.radio("Énergie dans la batterie à cet instant", ["Estimée d'après les données", "Batterie pleine", "Valeur choisie"],
                    key="pvp_aut_mode")
    soc_choisi = c4.slider("Part de la fenêtre utile", 0.0, 1.0, float(soc_obs) if soc_obs and not np.isnan(soc_obs) else 1.0, 0.05,
                           key="pvp_aut_soc", disabled=mode != "Valeur choisie",
                           help="0 = seuil bas (coupure), 1 = fin de charge.")
    st.markdown("**👥 Abonnés**")
    c1, c2, c3 = st.columns([1, 1, 2])
    n0 = int(c1.number_input("Abonnés raccordés pendant la période analysée", 0, 100000, int(site.menages), 1, key="pvp_aut_n0",
                             help="Nombre de ménages (compteurs) dont la consommation figure dans l'export. Prérempli depuis la fiche."))
    n_sim = int(c2.number_input("Abonnés à simuler", 0, 100000, n0, 1, key="pvp_aut_nsim", disabled=n0 <= 0,
                                help="Pour tester un nombre d'abonnés différent (nouveaux branchements, départs)."))
    if n0 <= 0:
        c3.info("Indiquez le nombre d'abonnés : la consommation par abonné est tirée du fichier, puis multipliée par le nombre "
                "d'abonnés à simuler.")
    else:
        c3.caption("L'autonomie est calculée à partir des données du fichier (profil de consommation, énergie stockée, "
                   "consommation propre du stockage, rendement du PCS) et du nombre d'abonnés : consommation par abonné "
                   "tirée du fichier × abonnés à simuler. La consommation propre du stockage reste fixe.")
depart = {"Estimée d'après les données": None, "Batterie pleine": 1.0, "Valeur choisie": soc_choisi}[mode]
if n0 > 0:
    site = P.Site(**{**site.__dict__, "menages": n0})
au = P.autonomie(Ht, site, jours_profil=jours, soc_depart=depart, heure_arret_pv=h_arret,
                 abonnes=n_sim if n0 > 0 else None, mesures=ctx.mesures)
if not au or np.isnan(au["capacite_utile_kwh"]):
    st.error("Capacité de la batterie inconnue et aucune borne observable.")
    st.stop()

if ctx.mesures and ctx.mesures.get("cap100_kwh"):
    st.success(f"Capacité et état de charge **mesurés** dans les journaux 5 minutes : {U.fr(ctx.mesures['cap100_kwh'], 1)} kWh pour 100 % "
               f"de SOC ({ctx.mesures.get('source', '')}) ; SOC à 17 h médian {U.fr(ctx.mesures.get('soc17_median'), 0)} %. "
               "Détail nuit par nuit dans la page « Journaux 5 minutes ».")
elif site.batterie_kwh <= 0:
    st.warning(f"Capacité de la batterie non saisie : le calcul utilise une **borne basse** observée ({U.fr(au['capacite_utile_kwh'], 1)} kWh, "
               "plus grande énergie stockée en un jour). L'autonomie réelle est donc probablement **plus longue**. Saisissez la capacité "
               "nominale dans la page « Fiche de la centrale ».")

ext = au["heure_extinction"]
quand = ("le soir même" if au.get("jour_extinction") == 0 else "le lendemain" if au.get("jour_extinction") == 1
         else f"J+{au.get('jour_extinction')}" if au.get("jour_extinction") else "")
soc_abs = site.soc_min + au["soc_depart"] * (site.soc_max - site.soc_min)
U.rangee([
    U.carte(f"Extinction prévue (PV arrêté à {h_arret} h)", f"{ext} {quand}" if ext else "après 72 h",
            f"au bout de {U.fr(au['autonomie_h'], 1)} h", U.RED if not au["tient_la_nuit"] else U.GREEN, "estimé"),
    U.carte("Tient jusqu'au matin ?", "Oui" if au["tient_la_nuit"] else "Non",
            f"reprise du PV vers {au['heure_reprise_pv']} h · marge {U.fr(au['marge_au_matin_kwh'], 1)} kWh",
            U.GREEN if au["tient_la_nuit"] else U.RED, "estimé"),
    U.carte(f"Énergie disponible à {h_arret} h", U.fr(au["energie_depart_kwh"], 1, "kWh"),
            f"SOC ≈ {U.pct(soc_abs, 0)} ({U.pct(au['soc_depart'], 0)} de la fenêtre utile) · {au.get('source_soc17', '')}", U.BLUE,
            "mesuré" if au.get("soc17_mesure_pct") is not None and mode == "Estimée d'après les données" else "estimé"),
    U.carte("Besoin de la nuit", U.fr(au["besoin_nuit_dc_kwh"], 1, "kWh"), f"de {h_arret} h à {au['heure_reprise_pv']} h, côté batterie", U.NAVY, "calculé"),
    U.carte("Autonomie batterie pleine", U.fr(au["autonomie_pleine_h"], 1, "h"), f"≈ {U.fr(au['autonomie_sans_soleil_j'], 2)} jour(s) sans soleil", U.BLUE, "estimé"),
    U.carte("Capacité utile", U.fr(au["capacite_utile_kwh"], 1, "kWh"), au["source_capacite"], U.GREY,
            "mesuré" if ctx.mesures and ctx.mesures.get("cap100_kwh") else ("calculé" if site.batterie_kwh else "estimé")),
], 6)
if n0 > 0:
    U.rangee([
        U.carte("Abonnés simulés", U.fr(n_sim, 0), f"{U.fr(n0, 0)} raccordés pendant la période"
                + (f" ({n_sim - n0:+d})" if n_sim != n0 else ""), U.NAVY),
        U.carte("Consommation par abonné", U.fr(au["profil"].sum() / n_sim if n_sim else np.nan, 2, "kWh/j"),
                f"tirée du fichier ({jours} derniers jours complets)", U.NAVY, "calculé"),
        U.carte("Consommation totale simulée", U.fr(au["profil"].sum(), 1, "kWh/j"), "usagers, hors consommation propre", U.NAVY, "calculé"),
        U.carte("Consommation propre du stockage", U.fr(au["perte_fixe_kw"] * 24, 1, "kWh/j"),
                f"{U.fr(au['perte_fixe_kw'], 2)} kW, indépendante du nombre d'abonnés", U.GREY, "calculé"),
    ], 4)

t1, t2, t3, t4 = st.tabs(["🌙 Décharge heure par heure", "🧪 Scénarios", "📆 Nuits passées", "📐 Méthode"])

with t1:
    section_title(f"Énergie restante dans la batterie si le PV s'arrête à {h_arret} h")
    f = go.Figure()
    lib_med = "Mesurée (SOC à 17 h médian)" if au.get("soc17_mesure_pct") is not None else "Estimée (médiane des jours pleins)"
    scen = {"Batterie pleine": 1.0, lib_med: au["soc_observe"] if not np.isnan(au["soc_observe"]) else None}
    s17 = au["soc_17h"]
    if len(s17) and s17["pleine"].any():
        scen["Prudente (minimum observé)"] = float(s17["soc_fenetre"].min())
    if ctx.mesures and ctx.mesures.get("soc17_min") == ctx.mesures.get("soc17_min"):
        scen["Prudente (minimum observé)"] = float(np.clip((ctx.mesures["soc17_min"] - site.soc_min * 100)
                                                          / max((site.soc_max - site.soc_min) * 100, 5), 0, 1))
    if mode == "Valeur choisie":
        scen["Valeur choisie"] = soc_choisi
    couleurs = [U.GREEN, U.BLUE, U.AMBER, U.NAVY]
    t0 = pd.Timestamp("2000-01-01") + pd.Timedelta(hours=h_arret)
    for (nom, soc), col in zip(scen.items(), couleurs):
        if soc is None:
            continue
        r = P.simuler_nuit(au["profil"], au["capacite_utile_kwh"] * soc, au["perte_fixe_kw"], au["rendement_pcs"], h_arret,
                           au["heure_reprise_pv"])
        T = r["trajectoire"]
        x = [t0 + pd.Timedelta(hours=float(h)) for h in list(T["heure_rel"]) + [T["heure_rel"].iloc[-1] + 1]]
        y = list(T["energie_debut"]) + [T["energie_fin"].iloc[-1]]
        j_ = r.get("jour_extinction")
        f.add_scatter(x=x, y=y, name=f"{nom} → {r['heure_extinction'] or '> 72 h'}" + (f" (J+{j_})" if j_ else ""),
                      line=dict(color=col, width=3))
    f.add_vline(x=t0 + pd.Timedelta(hours=au["duree_nuit_h"]), line_dash="dash", line_color=U.GOLD,
                annotation_text=f"reprise habituelle du PV ({au['heure_reprise_pv']} h)")
    f.add_hline(y=0, line_color=U.RED, annotation_text=f"seuil bas ({U.pct(site.soc_min, 0)} SOC) : coupure")
    f.update_layout(yaxis_title="kWh utiles restants", xaxis=dict(tickformat="%Hh\nJ+%d"), xaxis_title="")
    f.update_xaxes(tickformat="%H h", dtick=3 * 3600 * 1000)
    st.plotly_chart(U.fig(f, 440), width="stretch")
    c1, c2 = st.columns(2)
    with c1:
        section_title("Profil de consommation utilisé (kW moyen)")
        pf = au["profil"]
        f2 = go.Figure(go.Bar(x=pf.index, y=pf.values, marker_color=[U.NAVY if (h >= h_arret or h < au["heure_reprise_pv"]) else "#B8C4D6"
                                                                    for h in pf.index]))
        f2.update_layout(xaxis_title="Heure", yaxis_title="kW")
        st.plotly_chart(U.fig(f2, 300, False), width="stretch")
    with c2:
        section_title("Bilan de la nuit")
        nuit_conso = sum(au["profil"].iloc[h % 24] for h in range(h_arret, 24 + au["heure_reprise_pv"]))
        st.dataframe(pd.DataFrame([
            ("Consommation des usagers", nuit_conso), ("Consommation propre du stockage", au["perte_fixe_kw"] * au["duree_nuit_h"]),
            ("Pertes de conversion du PCS", nuit_conso / au["rendement_pcs"] - nuit_conso),
            ("Total prélevé sur la batterie", au["besoin_nuit_dc_kwh"]), ("Énergie disponible au départ", au["energie_depart_kwh"]),
            ("Marge au lever du jour", au["marge_au_matin_kwh"])], columns=["poste", "kWh"]),
            hide_index=True, width="stretch", column_config={"kWh": st.column_config.NumberColumn(format="%.1f")})
        st.caption("Pertes de conversion à 0 : l'ajustement attribue la quasi-totalité des pertes du PCS à sa consommation "
                   "permanente (ligne du dessus), qui ne dépend pas de la charge.")

if ctx.mesures and ctx.mesures.get("soc17_min") == ctx.mesures.get("soc17_min"):
    soc_couvert = float(np.clip((ctx.mesures["soc17_min"] - site.soc_min * 100) / max((site.soc_max - site.soc_min) * 100, 5), 0, 1))
elif len(s17) and s17["pleine"].any():
    soc_couvert = float(s17["soc_fenetre"].min())
else:
    soc_couvert = 0.6

with t2:
    section_title("Et si… ? Heure d'extinction selon les scénarios")
    c1, c2 = st.columns(2)
    n_plus = c1.number_input("Nouveaux ménages à raccorder", 0, 5000, 20, 5, key="pvp_aut_n",
                             disabled=n0 <= 0, help="Nécessite le nombre d'abonnés de la période.")
    croiss = c2.slider("Croissance de la consommation existante", -30, 200, 0, 5, format="%d %%", key="pvp_aut_c")
    M = P.mensuel(Ht)
    Mc = M[M["jours_complets"] >= 20]["conso_j"].dropna()
    pr = P.projection(Mc, 12, 6)
    lignes = [("Situation actuelle" + (f" ({n0} abonnés)" if n0 else ""), 0, 1.0)]
    if n0 > 0 and n_sim != n0:
        lignes.append((f"{n_sim} abonnés (valeur simulée)", n_sim - n0, 1.0))
    if n0 > 0:
        lignes += [(f"+{n_plus} abonnés", n_plus, 1.0), (f"+{2 * n_plus} abonnés", 2 * n_plus, 1.0)]
    if croiss:
        lignes.append((f"Consommation {croiss:+d} %", 0, 1 + croiss / 100))
    if len(pr) and len(Mc):
        for m in (6, 12):
            lignes.append((f"Dans {m} mois (tendance)", 0, float(pr["prevision"].iloc[m - 1] / Mc.iloc[-1])))
    res = []
    for nom, n_, fac in lignes:
        for soc_nom, soc in (("batterie pleine", 1.0), ("après un jour couvert", soc_couvert)):
            a_ = P.autonomie(Ht, site, jours_profil=jours, soc_depart=soc, menages_en_plus=n_, facteur_charge=fac, heure_arret_pv=h_arret, mesures=ctx.mesures)
            res.append({"Scénario": nom, "Batterie à 17 h": soc_nom, "Consommation (kWh/j)": a_["profil"].sum(),
                        "Besoin de nuit (kWh)": a_["besoin_nuit_dc_kwh"],
                        "Extinction": (a_["heure_extinction"] or "> 72 h") + (f" (J+{a_['jour_extinction']})" if a_.get("jour_extinction") else ""),
                        "Autonomie (h)": a_["autonomie_h"], "Tient la nuit": a_["tient_la_nuit"], "Marge au matin (kWh)": a_["marge_au_matin_kwh"]})
    R = pd.DataFrame(res)
    st.dataframe(R, hide_index=True, width="stretch", column_config={
        "Consommation (kWh/j)": st.column_config.NumberColumn(format="%.1f"), "Besoin de nuit (kWh)": st.column_config.NumberColumn(format="%.1f"),
        "Autonomie (h)": st.column_config.NumberColumn(format="%.1f"), "Marge au matin (kWh)": st.column_config.NumberColumn(format="%.1f"),
        "Tient la nuit": st.column_config.CheckboxColumn()})
    st.caption("« Après un jour couvert » : énergie à 17 h égale au plus bas SOC à 17 h mesuré dans les journaux 5 minutes, sinon au "
               "minimum estimé les jours où la batterie a été pleine (ou 60 % de la fenêtre utile à défaut). Les nouveaux ménages sont supposés consommer comme les ménages actuels.")
    if n0 > 0:
        section_title("Autonomie et heure d'extinction selon le nombre d'abonnés (batterie pleine à 17 h)")
        pas = max(1, n0 // 25)
        vals = list(range(max(pas, n0 // 4), n0 * 4 + 1, pas))
        A = P.autonomie_selon_abonnes(Ht, site, vals, jours, 1.0, h_arret, ctx.mesures)
        if len(A):
            f = go.Figure()
            f.add_scatter(x=A["abonnes"], y=A["autonomie_h"], mode="lines", name="Autonomie (h)", line=dict(color=U.NAVY, width=3),
                          customdata=A[["heure_extinction", "jour_extinction"]].astype(str).values,
                          hovertemplate="%{x} abonnés : %{y:.1f} h (extinction %{customdata[0]}, J+%{customdata[1]})<extra></extra>")
            f.add_hline(y=au["duree_nuit_h"], line_dash="dash", line_color=U.RED,
                        annotation_text=f"durée de la nuit ({h_arret} h → {au['heure_reprise_pv']} h)")
            f.add_vline(x=n0, line_dash="dot", line_color=U.GREY, annotation_text="aujourd'hui")
            lim = A[A["tient_la_nuit"]]["abonnes"].max() if A["tient_la_nuit"].any() else None
            if lim and lim < A["abonnes"].max():
                f.add_vline(x=lim, line_dash="dot", line_color=U.RED, annotation_text=f"limite ≈ {lim}")
            f.update_layout(xaxis_title="nombre d'abonnés", yaxis_title="heures d'autonomie après l'arrêt du PV")
            st.plotly_chart(U.fig(f, 360, False), width="stretch")
            if lim and lim < A["abonnes"].max():
                st.markdown(f"Batterie pleine à {h_arret} h, la nuit reste couverte jusqu'à environ **{lim} abonnés** "
                            f"({lim - n0:+d} par rapport à aujourd'hui).")
            st.caption("Même consommation par abonné que dans le fichier ; la capacité utile et la consommation propre du "
                       "stockage restent celles tirées du fichier (ou de la fiche si la capacité nominale y est saisie).")

with t3:
    if ctx.journaux is not None:
        Nm = PL.nuits(ctx.T, 17, 7, site.soc_min * 100)
        if len(Nm):
            section_title("Nuits mesurées (journaux 5 minutes) : SOC à 17 h, au matin et minimum")
            f = go.Figure()
            f.add_scatter(x=Nm["nuit"], y=Nm["soc_soir"], name="SOC à 17 h", mode="lines+markers", line=dict(color=U.GREEN))
            f.add_scatter(x=Nm["nuit"], y=Nm["soc_matin"], name="SOC à 7 h", mode="lines+markers", line=dict(color=U.BLUE))
            f.add_scatter(x=Nm["nuit"], y=Nm["soc_min"], name="SOC minimum", mode="markers", marker=dict(color=U.RED, symbol="triangle-down"))
            f.add_hline(y=site.soc_min * 100, line_color=U.RED, annotation_text="seuil de coupure")
            f.update_layout(yaxis=dict(title="SOC (%)", range=[0, 100]))
            st.plotly_chart(U.fig(f, 340), width="stretch")
            st.caption(f"{len(Nm)} nuits mesurées ; {int((Nm['etat'] != 'marge suffisante').sum())} avec une marge faible ; minimum "
                       f"{U.fr(Nm['soc_min'].min(), 0)} %. Vérification du modèle et prévision : page « Journaux 5 minutes ».")
    section_title("Nuits des 60 derniers jours (export horaire) : énergie à 17 h et ce que la nuit a réellement consommé")
    s60 = P.soc_a_heure(Ht, site, h_arret, 60)
    nuits = []
    for d in s60["jour"]:
        fen = Ht.loc[d + pd.Timedelta(hours=h_arret): d + pd.Timedelta(hours=24 + au["heure_reprise_pv"] - 1)]
        if fen["ess_dis"].notna().sum() < 0.8 * au["duree_nuit_h"]:
            nuits.append((d, np.nan, np.nan)); continue
        dc = float((fen["ess_dis"].fillna(0) - fen["ess_ch"].fillna(0)).sum())
        coup = int(((fen["conso"] < 0.05) & (fen["pcs_out"] < 0.05)).sum())
        nuits.append((d, dc, coup))
    N = s60.merge(pd.DataFrame(nuits, columns=["jour", "nuit_dc", "heures_sans_courant"]), on="jour")
    N["marge"] = N["energie_kwh"] - N["nuit_dc"]
    f = go.Figure()
    f.add_bar(x=N["jour"], y=N["nuit_dc"], name="Prélevé sur la batterie pendant la nuit (mesuré)", marker_color=U.COULEURS["ess_dis"])
    f.add_scatter(x=N["jour"], y=N["energie_kwh"], name=f"Énergie estimée à {h_arret} h (jours batterie pleine)", mode="markers",
                  marker=dict(color=U.GREEN, size=9, symbol="diamond"))
    f.add_hline(y=au["capacite_utile_kwh"], line_dash="dot", annotation_text="capacité utile retenue")
    f.update_layout(yaxis_title="kWh")
    st.plotly_chart(U.fig(f, 380), width="stretch")
    coup = N[N["heures_sans_courant"] > 0]
    c1, c2, c3 = st.columns(3)
    c1.metric("Nuits analysées", int(N["nuit_dc"].notna().sum()))
    c2.metric("Nuits où la batterie était pleine à 17 h", int(N["pleine"].sum()))
    c3.metric("Nuits avec des heures sans courant", len(coup))
    if len(coup):
        st.warning("Heures de nuit sans aucune consommation ni sortie du PCS (coupure probable) : "
                   + ", ".join(f"{d:%d/%m} ({int(h)} h)" for d, h in zip(coup["jour"], coup["heures_sans_courant"])) + ".")
    neg = N[(N["marge"] < 0) & N["pleine"]]
    if len(neg) and site.batterie_kwh <= 0:
        st.info(f"{len(neg)} nuit(s) ont consommé plus que la borne basse retenue sans coupure : la capacité réelle est supérieure. "
                "Saisir la capacité nominale améliorera la prévision.")
    st.caption("Une nuit qui consomme plus que l'énergie estimée à 17 h sans coupure signifie que la capacité retenue est trop faible. "
               "Une nuit avec des heures sans courant signale une coupure réelle (batterie vide, défaut ou délestage).")

with t4:
    U.note(f"""<b>Comment l'heure d'extinction est calculée.</b><br>
1. <b>Capacité utile</b> = capacité nominale × (SOC de fin de charge − SOC de coupure) = {U.fr(site.batterie_kwh, 0)} kWh ×
({U.pct(site.soc_max, 0)} − {U.pct(site.soc_min, 0)}). Sans capacité saisie : plus grande énergie nette stockée en un jour (borne basse).<br>
2. <b>Énergie à {h_arret} h</b> : les jours où le PV a été arrêté ou réduit en journée, la batterie était pleine à ce moment-là ;
on retire la décharge nette entre ce moment et {h_arret} h. Médiane sur les 30 derniers jours ({au['jours_batterie_pleine']} jours pleins
sur {au['jours_analyses']}).<br>
3. <b>Prélèvement horaire</b> sur la batterie = consommation propre du stockage ({U.fr(au['perte_fixe_kw'], 2)} kW) + consommation de
l'heure ÷ rendement marginal du PCS ({U.pct(au['rendement_pcs'], 0)}), relation ajustée sur les heures de décharge.<br>
4. <b>Consommation de l'heure</b> = moyenne de la même heure sur les {jours} derniers jours complets.<br>
5. On retire heure par heure jusqu'au seuil bas : l'instant où il est atteint est l'heure d'extinction (interpolée dans l'heure).<br>
<b>Limites</b> : pas d'état de charge mesuré dans l'export (l'export 5 minutes du SOC permettrait de valider) ; une soirée de forte
consommation ou une batterie vieillie avancent l'extinction ; le BMS peut couper un peu avant le seuil théorique.""")
