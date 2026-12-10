"""Analyse de performance — rapport Word, classeur Excel et notes de méthode."""
import pandas as pd
import streamlit as st

from utils import pv_perf as P
from utils import pv_perf_ui as U
from utils.ui import PAGE_ICON, inject_base_style, section_title

st.set_page_config(page_title="Rapport et exports — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

ctx = U.contexte("Rapport et exports", "Le rapport de diagnostic et les données calculées, prêts à transmettre.", "📑")
if ctx is None:
    st.stop()
site, H, exp = ctx.site, ctx.H, ctx.exp
nom = (site.nom or "centrale").replace(" ", "_")
suffixe = f"{nom}_{ctx.debut:%Y%m%d}_{ctx.fin:%Y%m%d}"

c1, c2, c3 = st.columns(3)
with c1:
    section_title("Rapport de diagnostic (Word)")
    st.caption("Indicateurs clés, constats avec preuves et actions, bilan mensuel, méthode et limites.")
    titre = st.text_input("Titre", value=f"Analyse de performance — {site.nom}", key="pvp_rap_titre")
    if st.button("Préparer le rapport Word", key="pvp_rap_go", width="stretch"):
        st.session_state["pvp_rap_docx"] = (ctx.cle, P.rapport_word(exp, H, site, ctx.constats, titre))
    r = st.session_state.get("pvp_rap_docx")
    if r and r[0] == ctx.cle:
        st.download_button("⬇️ Télécharger le rapport (.docx)", r[1], f"Rapport_performance_{suffixe}.docx",
                           "application/vnd.openxmlformats-officedocument.wordprocessingml.document", width="stretch", type="primary")
with c2:
    section_title("Classeur de données (Excel)")
    st.caption("Indicateurs, diagnostic, données horaires, journalières, mensuelles, alarmes, opérations, trous de données, paramètres.")
    if st.button("Préparer le classeur Excel", key="pvp_xls_go", width="stretch"):
        st.session_state["pvp_xls"] = (ctx.cle, P.classeur_excel(exp, H, site, ctx.constats))
    r = st.session_state.get("pvp_xls")
    if r and r[0] == ctx.cle:
        st.download_button("⬇️ Télécharger le classeur (.xlsx)", r[1], f"Donnees_performance_{suffixe}.xlsx",
                           "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", width="stretch", type="primary")
with c3:
    section_title("Données brutes")
    st.caption("Séries horaires consolidées et signaux bruts par appareil, au format CSV (séparateur « ; », virgule décimale).")
    st.download_button("Horaire consolidé (CSV)", U.csv(H.rename(columns=P.LIBELLES)), f"horaire_{suffixe}.csv", "text/csv", width="stretch")
    st.download_button("Journalier (CSV)", U.csv(ctx.jours.rename(columns=P.LIBELLES)), f"journalier_{suffixe}.csv", "text/csv", width="stretch")
    if len(exp.alarmes):
        st.download_button("Alarmes (CSV)", U.csv(exp.alarmes), f"alarmes_{nom}.csv", "text/csv", width="stretch")

section_title("Résumé à copier (message, courriel)")
k = ctx.kpi
maj = [c for c in ctx.constats if c["gravite"] in ("Critique", "Majeure")]
resume = (f"Centrale {site.nom} — période du {ctx.debut:%d/%m/%Y} au {ctx.fin:%d/%m/%Y} "
          f"({k.get('jours_complets', 0)} jours complets, couverture {U.pct(k.get('couverture'), 0)}).\n"
          f"• Production PV : {U.energie(k.get('pv_total'))} ({U.fr(k.get('pv_jour'))} kWh/j"
          + (f", {U.fr(k.get('productible'), 2)} kWh/kWc/j" if site.pc_connue else "") + ").\n"
          f"• Consommation des usagers (calculée) : {U.fr(k.get('conso_jour'))} kWh/j, pointe {U.fr(k.get('conso_pointe_h'))} kW ; "
          f"{U.pct(k.get('part_batterie'), 0)} servie par la batterie.\n"
          f"• Rendement du stockage AC → AC : {U.pct(k.get('rendement_ac_ac'), 0)}.\n"
          f"• {len(maj)} constat(s) majeur(s) : " + ("; ".join(c["titre"] for c in maj) if maj else "aucun") + ".")
st.code(resume, language=None)

section_title("Méthode, définitions et limites")
for a, b in P.METHODE:
    st.markdown(f"- **{a}** — {b}")
U.note("Cette analyse s'appuie uniquement sur ce que le SmartLogger enregistre. Elle ne remplace pas une inspection : les "
       "constats de confiance « moyenne » sont des hypothèses fortes à vérifier sur site ou avec l'export 5 minutes (état de "
       "charge de la batterie, puissances instantanées).")

section_title("Paramètres de la centrale utilisés")
st.dataframe(pd.DataFrame({"paramètre": list(site.__dict__), "valeur": [str(v) for v in site.__dict__.values()]}),
             hide_index=True, width="stretch")
