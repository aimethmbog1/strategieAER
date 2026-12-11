"""Analyse de performance — fiche de la centrale : identité, ménages, mise en service, branchements, capacité d'accueil."""
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Fiche de la centrale — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Fiche de la centrale",
                 "Identité, abonnés, mise en service, nouveaux branchements et capacité d'accueil.", "🪪")
if ctx is None:
    st.stop()
site, exp = ctx.site, ctx.exp
Ht = ctx.Htout  # la fiche porte sur tout l'historique, indépendamment de la période choisie

t1, t2, t3, t4, t5 = st.tabs(["🪪 Identité", "📅 Mise en service", "🔌 Nouveaux branchements", "🏠 Ménages et capacité d'accueil",
                              "💰 Gains et pertes"])

with t1:
    c1, c2 = st.columns([3, 2])
    with c1:
        section_title("Fiche (modifiable)")
        U.editeur_fiche(ctx)
    with c2:
        section_title("Résumé")
        lignes = [("Localité", site.nom), ("Région", site.region), ("Département", site.departement),
                  ("Arrondissement", site.arrondissement), ("Phase", site.phase), ("Tranche", site.tranche),
                  ("Coordonnées", f"{U.fr(site.lat, 4)} °N · {U.fr(site.lon, 4)} °E"),
                  ("Mise en service", U.date_fr(pd.Timestamp(site.date_mes)) if site.date_mes else "non renseignée"),
                  ("Ménages raccordés", U.fr(site.menages, 0) if site.menages else "non renseigné"),
                  ("Puissance souscrite", U.fr(site.puissance_souscrite_kw, 1, "kW") + f" ({U.fr(site.puissance_compteur_w, 0)} W par compteur)"
                   if site.menages else "—"),
                  ("Puissance crête", U.fr(site.pc_kwc, 1, "kWc") if site.pc_connue else "—"),
                  ("Onduleurs PV / PCS", f"{U.fr(site.pac_kw, 0, 'kW') if site.pac_kw else '—'} / {U.fr(site.pcs_kw, 0, 'kW') if site.pcs_kw else '—'}"),
                  ("Batterie", U.fr(site.batterie_kwh, 0, "kWh") if site.batterie_kwh else "non renseignée"),
                  ("Fenêtre de SOC utilisée", f"{U.pct(site.soc_min, 0)} → {U.pct(site.soc_max, 0)}")]
        st.dataframe(pd.DataFrame(lignes, columns=["", "valeur"]), hide_index=True, width="stretch")
        cons = P.consignes_batterie(exp.journal)
        if cons.get("fin_de_charge"):
            U.note(f"<b>Consignes lues dans le journal du SmartLogger</b> : fin de charge hors réseau "
                   f"<b>{U.pct(cons['fin_de_charge'], 0)}</b> (réglée le {U.date_fr(cons['fin_de_charge_date'])})"
                   + (f" ; seuil bas probable <b>{U.pct(cons['seuil_bas_probable'], 0)}</b> (table de consignes, à confirmer)"
                      if cons.get("seuil_bas_probable") else "") + ". Ces valeurs préremplissent la fenêtre de SOC.")
        ref = U.referentiel_sites()
        r = ref[ref["nom"].map(U._normaliser) == U._normaliser(site.nom)]
        if len(r) > 1 and site.phase:
            r = r[r["phase"].astype(str) == site.phase] if (r["phase"].astype(str) == site.phase).any() else r
        if len(r):
            U.carte_parc_solaire(r.head(1))
        else:
            st.caption("Centrale absente du classeur de la page « Parc solaire ».")

with t2:
    section_title("Date de mise en service : saisie et indices tirés de l'export")
    ms = ctx.memo("mes", P.mise_en_service, exp)
    lab = {"premiere_production": "Premier jour avec plus de 1 kWh de PV",
           "production_reguliere": "Début d'une production quotidienne continue (7 jours de suite)",
           "premier_black_start": "Premier démarrage du réseau (« black start ») dans le journal",
           "premiere_boite_noire": "Premier enregistrement de boîte noire (onduleur ou PCS)",
           "premiere_operation": "Première opération utilisateur conservée",
           "premier_demarrage_logger": "Premier démarrage du SmartLogger conservé",
           "premiere_donnee": "Première heure de données horaires",
           "premiere_annee_compteurs": "Début des compteurs annuels (peut précéder la mise en service)"}
    t = pd.DataFrame([{"Indice": lab[k_], "Date": ms.get(k_)} for k_ in lab if ms.get(k_) is not None])
    st.dataframe(t, hide_index=True, width="stretch", column_config={"Date": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm")})
    pp = ms.get("premiere_production")
    if site.date_mes:
        dm = pd.Timestamp(site.date_mes)
        ecart = (pp - dm).days if pp is not None else None
        st.markdown(f"Date saisie : **{U.date_fr(dm)}**" + (f" · écart avec la première production : **{ecart:+d} jours**" if ecart is not None else ""))
        if pp is not None:
            age = (pd.Timestamp(ctx.Htout.index.max()) - dm).days
            st.markdown(f"Âge de la centrale à la date de l'export : **{age // 365} an(s) et {(age % 365) // 30} mois**.")
    elif pp is not None:
        st.info(f"Date de mise en service non saisie. Estimation la plus probable d'après l'export : **{U.date_fr(pp)}** "
                "(premier jour de production), à confirmer par le procès-verbal de réception.")
    U.note("Le SmartLogger ne conserve qu'un historique limité et peut avoir été réinitialisé : ces dates sont des indices. "
           "Le premier black start coïncide en général avec la mise sous tension du réseau des abonnés.")

with t3:
    section_title("Paliers de consommation : dates probables de nouveaux branchements")
    rc = ctx.memo("raccordements", P.raccordements, Ht, site)
    if len(rc):
        D = P.journalier(Ht)
        Dc = D[D["complet"]]
        soir = Ht["conso"].where((Ht.index.hour >= 19) & (Ht.index.hour <= 22)).resample("D").mean().reindex(Dc.index)
        f = go.Figure()
        f.add_scatter(x=Dc.index, y=Dc["conso"], name="Consommation du jour (kWh)", line=dict(color=U.NAVY, width=1))
        f.add_scatter(x=soir.index, y=soir, name="Pointe du soir 19 h–22 h (kW moyen)", yaxis="y2", line=dict(color=U.GOLD, width=1))
        for r in rc.itertuples():
            f.add_scatter(x=[r.debut, r.fin], y=[r.conso_j] * 2, mode="lines", line=dict(color=U.RED, width=3), showlegend=False,
                          hovertemplate=f"{r.debut:%d/%m/%Y} → {r.fin:%d/%m/%Y} : {r.conso_j:.1f} kWh/j<extra></extra>")
            if isinstance(r.evenement, str) and r.evenement.startswith("hausse"):
                f.add_vline(x=r.debut, line_dash="dot", line_color=U.GREEN)
        f.update_layout(yaxis_title="kWh/j", yaxis2=dict(overlaying="y", side="right", title="kW", showgrid=False))
        st.plotly_chart(U.fig(f, 420), width="stretch")
        cols = {"debut": st.column_config.DateColumn("Du", format="DD/MM/YYYY"), "fin": st.column_config.DateColumn("Au", format="DD/MM/YYYY"),
                "conso_j": st.column_config.NumberColumn("kWh/j", format="%.1f"),
                "pointe_soir_kw": st.column_config.NumberColumn("Pointe du soir (kW)", format="%.2f"),
                "pointe_h_kw": st.column_config.NumberColumn("Pointe horaire (kW)", format="%.2f"),
                "variation_conso": st.column_config.NumberColumn("Δ kWh/j", format="%+.1f"),
                "variation_pct": st.column_config.NumberColumn("Δ %", format="percent"),
                "menages_estimes": st.column_config.NumberColumn("Ménages estimés", format="%d"),
                "nouveaux_menages_estimes": st.column_config.NumberColumn("Nouveaux ménages estimés", format="%+d"),
                "evenement": "Lecture"}
        st.dataframe(rc, hide_index=True, width="stretch", column_config=cols)
        if site.menages:
            U.note(f"Ménages estimés : on suppose que les {site.menages} ménages actuels consomment chacun la même chose, et on "
                   "remonte le temps palier par palier (moyenne de la consommation journalière et de la pointe du soir). C'est un "
                   "<b>ordre de grandeur</b> : un nouveau moulin ou un commerce produit le même saut que plusieurs foyers.")
        else:
            st.info("Saisissez le nombre de ménages raccordés dans la fiche pour estimer le nombre de ménages de chaque palier.")
    else:
        st.info("Pas assez de jours complets pour détecter des paliers (au moins 30).")

with t4:
    km = P.indicateurs_menages(Ht, site)
    if not km:
        st.info("Saisissez le nombre de ménages raccordés dans l'onglet « Identité » pour obtenir ces indicateurs.")
    else:
        U.rangee([
            U.carte("Puissance souscrite", U.fr(km["puissance_souscrite_kw"], 1, "kW"), f"{site.menages} × {U.fr(site.puissance_compteur_w, 0)} W", U.NAVY),
            U.carte("Consommation par ménage", U.fr(km["conso_menage_j"], 2, "kWh/j"), f"≈ {U.fr(km['conso_menage_mois'], 1)} kWh/mois (30 derniers jours)", U.NAVY, "calculé"),
            U.carte("Pointe par ménage", U.fr(km["pointe_par_menage_w"], 0, "W"), f"pointe horaire {U.fr(km['pointe_kw'], 2)} kW", U.NAVY, "calculé"),
            U.carte("Coefficient de foisonnement", U.pct(km["foisonnement"], 1), "pointe / puissance souscrite", U.BLUE, "calculé"),
            U.carte("Utilisation de la puissance souscrite", U.pct(km["taux_utilisation_souscrite"], 1), "puissance moyenne / souscrite", U.BLUE, "calculé"),
            U.carte("Consommation de nuit par ménage", U.fr(km["conso_nuit_menage_j"], 2, "kWh"), "18 h – 7 h", U.NAVY, "calculé"),
        ], 6)
        U.note("Le coefficient de foisonnement compare la pointe réelle (moyenne horaire) à la somme des puissances des "
               "compteurs : une valeur faible est normale (tous les foyers ne consomment pas leur maximum en même temps) et "
               "indique la marge réelle avant que le PCS ne soit saturé.")
        section_title("Capacité d'accueil de nouveaux ménages")
        ca = ctx.memo("accueil", P.capacite_accueil, Ht, site, ctx.mesures)
        if ca:
            lib = {"stockage": "Stockage de nuit", "energie_pv": "Énergie PV disponible", "pcs": "Puissance du PCS"}
            c1, c2 = st.columns([2, 3])
            c1.markdown(U.carte("Ménages supplémentaires possibles", U.fr(ca["menages_supplementaires"], 0),
                                f"contrainte limitante : {lib.get(ca['contrainte'], ca['contrainte']).lower()}", U.GREEN, "estimé"),
                        unsafe_allow_html=True)
            f = go.Figure(go.Bar(x=[lib.get(k_, k_) for k_ in ca["limites"]], y=list(ca["limites"].values()),
                                 marker_color=[U.RED if k_ == ca["contrainte"] else U.GREY for k_ in ca["limites"]],
                                 text=[f"{v:+d}" for v in ca["limites"].values()], textposition="outside"))
            f.update_layout(yaxis_title="ménages en plus")
            c2.plotly_chart(U.fig(f, 300, False), width="stretch")
            U.note(f"Hypothèses : chaque nouveau ménage consomme comme les ménages actuels ({U.fr(ca['conso_menage_j'], 2)} kWh/j, dont "
                   f"{U.fr(ca['nuit_menage_kwh'], 2)} kWh la nuit) ; la nuit doit être couverte avec 10 % de marge ; potentiel PV "
                   f"estimé à {U.fr(ca['potentiel_pv_j'], 0)} kWh/j (indice de ciel {U.fr(site.indice_ciel, 2)}) ; pointe sous 80 % du PCS. "
                   + ("Capacité de batterie non saisie : la limite « stockage » repose sur une borne basse, donc prudente."
                      if not site.batterie_kwh else ""))

with t5:
    section_title("Énergie servie, gains et pertes (période choisie)")
    ec = ctx.memo("economie", P.economie, ctx.H, site)
    if ec:
        cartes = [U.carte("Énergie servie aux usagers", U.energie(ec["energie_servie_kwh"]), "calculée", U.NAVY, "calculé"),
                  U.carte("Gazole évité", U.fr(ec["gazole_evite_l"], 0, "L"), f"hypothèse {U.fr(P.GAZOLE_L_PAR_KWH, 2)} L/kWh (groupe électrogène)", U.GREEN, "estimé"),
                  U.carte("CO₂ évité", U.fr(ec["co2_evite_t"], 1, "t"), f"{U.fr(P.CO2_KG_PAR_L, 2)} kg CO₂ par litre de gazole", U.GREEN, "estimé"),
                  U.carte("PV non valorisé", U.energie(ec["pv_non_valorise_kwh"]), "batterie pleine (voir Production)", U.RED, "estimé")]
        if site.tarif_fcfa:
            cartes += [U.carte("Recettes théoriques", U.fr(ec["recettes_theoriques_fcfa"], 0, "FCFA"), f"{U.fr(site.tarif_fcfa, 0)} FCFA/kWh × énergie servie", U.NAVY, "calculé"),
                       U.carte("Valeur du PV non valorisé", U.fr(ec["valeur_non_valorisee_fcfa"], 0, "FCFA"), "si cette énergie était vendue", U.RED, "estimé"),
                       U.carte("Valeur des pertes du stockage", U.fr(ec["valeur_pertes_stockage_fcfa"], 0, "FCFA"), "conversion + batterie + auxiliaires", U.AMBER, "calculé")]
        U.rangee(cartes, 4)
        if not site.tarif_fcfa:
            st.caption("Saisissez le prix moyen du kWh dans la fiche pour chiffrer les montants en FCFA.")
        U.note("Les recettes théoriques supposent que toute l'énergie servie est facturée au prix moyen saisi ; elles ne tiennent "
               "pas compte des impayés ni de la fraude. À rapprocher des recharges réelles enregistrées au Data Center.")
