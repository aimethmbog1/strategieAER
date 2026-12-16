"""Tableau de bord des compteurs AER : export Holley rattaché aux 499 centrales.

Reprend l'intégralité du classeur « tableau_de_bord_compteurs_AER_complet.xlsx » (tableau de bord, par localité,
priorités, hypothèses, fiche antenne, plan d'action, adresses à valider, liste filtrée, contrôles qualité,
journal, méthode). Les formules du classeur sont recalculées ici (utils/tableau_compteurs.py) : filtres et ratio
se choisissent dans la barre latérale, comme les cellules jaunes du classeur.
"""
import hashlib
from datetime import date
from pathlib import Path

import pandas as pd
import plotly.express as px
import streamlit as st

from utils.tableau import tableau
from utils.data import GOLD, GREEN, NAVY, RED
from utils.storage import (
    charger_fichiers, enregistrer_fichiers, mettre_a_jour, registre_a_change, session_ou_stockage, version_base,
)
from utils.tableau_compteurs import (
    COLONNES_PLAN_EDITABLES, STATUTS, STATUTS_ACTION, Filtres, fiche_antenne, filtrer_compteurs,
    indicateurs, lire_classeur, lire_onglet_brut, par_antenne, par_localite, plan_avec_retard, priorites,
    region_x_phase, repartition, sensibilite, synthese_plan, top_localites,
)
from utils.ui import PAGE_ICON, inject_base_style, kpi_row, plotly_base_layout, render_sidebar_footer, section_title

st.set_page_config(page_title="Tableau de bord des compteurs — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

CLE_CLASSEUR = "tableau_compteurs_classeur"      # classeur déposé (base de données)
CLE_PLAN = "tableau_compteurs_plan"              # suivi du plan d'action saisi dans l'application
CLE_DECISIONS = "tableau_compteurs_decisions"    # décisions AER sur les adresses à valider
FICHIER_INTEGRE = Path(__file__).resolve().parent.parent / "data" / "tableau_de_bord_compteurs_AER.xlsx"


# ----------------------------------------------------------------------------- formats
def _n(x) -> str:
    return "—" if x is None or pd.isna(x) else f"{x:,.0f}".replace(",", " ")


def _p(x, d: int = 1) -> str:
    return "—" if x is None or pd.isna(x) else f"{x * 100:.{d}f} %".replace(".", ",")


def _dec(x, d: int = 2) -> str:
    return "—" if x is None or pd.isna(x) else f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def _csv(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False, sep=";").encode("utf-8-sig")


def _fig(fig, **kw):
    fig = plotly_base_layout(fig, **kw)
    fig.update_layout(separators=", ")
    return fig


COL_PCT = st.column_config.NumberColumn(format="percent")
COL_INT = st.column_config.NumberColumn(format="localized")


# ----------------------------------------------------------------------------- source des données
@st.cache_data(show_spinner=False, max_entries=2)
def _charger(cle: str, _contenu: bytes):
    return lire_classeur(_contenu)


@st.cache_data(show_spinner=False, max_entries=2)
def _onglet(cle: str, _contenu: bytes, onglet: str) -> pd.DataFrame:
    return lire_onglet_brut(_contenu, onglet)


with st.sidebar:
    st.markdown("### 📟 Classeur des compteurs")
    depot = st.file_uploader("tableau_de_bord_compteurs_AER_complet.xlsx", type=["xlsx"], key="tdbc_depot",
                             help="Nouvelle version du classeur (nouvel export Holley rattaché). Elle est enregistrée "
                                  "dans la base et remplace la version intégrée pour tous les utilisateurs.")

contenu, source = None, ""
if depot is not None:
    contenu, source = depot.getvalue(), f"classeur déposé : {depot.name}"
    if st.session_state.get("_tdbc_enregistre") != (depot.name, len(contenu)):
        try:
            _charger(hashlib.sha1(contenu).hexdigest(), contenu)  # refuse un classeur sans les onglets attendus
            if enregistrer_fichiers(CLE_CLASSEUR, [{"fichier": depot.name, "contenu": contenu}],
                                    f"classeur des compteurs : {depot.name}"):
                st.toast("Classeur enregistré dans la base de données", icon="💾")
            st.session_state["_tdbc_enregistre"] = (depot.name, len(contenu))
            st.session_state.pop("_tdbc_base", None)
        except Exception as exc:  # noqa: BLE001
            st.error(f"Classeur refusé : {exc}")
            contenu = None
if contenu is None:
    if "_tdbc_base" not in st.session_state or registre_a_change(CLE_CLASSEUR, st.session_state.get("_tdbc_version")):
        st.session_state["_tdbc_base"] = charger_fichiers(CLE_CLASSEUR) or []
        st.session_state["_tdbc_version"] = version_base(CLE_CLASSEUR)
    if st.session_state["_tdbc_base"]:
        f0 = st.session_state["_tdbc_base"][-1]
        contenu, source = f0["contenu"], f"base de données : {f0['fichier']}"
    elif FICHIER_INTEGRE.exists():
        contenu, source = FICHIER_INTEGRE.read_bytes(), "classeur intégré à l'application"

st.title("📟 Tableau de bord des compteurs")
if msg := st.session_state.pop("_tdbc_msg", None):
    st.success(msg)
if contenu is None:
    st.info("Aucun classeur disponible. Dépose **tableau_de_bord_compteurs_AER_complet.xlsx** dans la barre latérale.")
    render_sidebar_footer("")
    st.stop()

cle = hashlib.sha1(contenu).hexdigest()
with st.spinner("Lecture du classeur (première ouverture : quelques secondes)…"):
    try:
        cl = _charger(cle, contenu)
    except Exception as exc:  # noqa: BLE001
        st.error(f"Lecture du classeur impossible : {exc}")
        st.stop()

st.caption(cl.sous_titre.split(" Choisissez")[0] if cl.sous_titre else
           "Export Holley rattaché aux 499 centrales du parc solaire AER.")

# ----------------------------------------------------------------------------- filtres (cellules jaunes)
cpt = cl.compteurs
with st.sidebar:
    st.caption(f"Source : **{source}** — {_n(len(cpt))} compteurs, {len(cl.sites)} centrales.")
    st.markdown("### 🔎 Filtres")
    st.caption("Vide = tous, comme dans le classeur. Ils s'appliquent aux onglets Tableau de bord, Par localité, "
               "Priorités et Liste des compteurs.")
    opts = lambda col: [""] + sorted(v for v in cpt[col].unique() if v)  # noqa: E731
    fmt = lambda v: "(tous)" if v == "" else v  # noqa: E731
    flt = Filtres(
        region=st.selectbox("Région", opts("Région"), format_func=fmt, key="tdbc_region"),
        phase=st.selectbox("Phase", [""] + sorted(cl.sites["Phase"].dropna().unique()), format_func=fmt,
                           key="tdbc_phase"),
        antenne=st.selectbox("Antenne (proposée)", [""] + sorted(cl.sites["Antenne"].dropna().unique()),
                             format_func=fmt, key="tdbc_antenne"),
        localite=st.text_input("Localité (texte contenu)", key="tdbc_localite",
                               help="« Ndokayo » retient Ndokayo et Ndokayo II.").strip(),
        statut=st.selectbox("Statut de rattachement", [""] + STATUTS, format_func=fmt, key="tdbc_statut"),
        type_client=st.selectbox("Type de client", opts("Type client"), format_func=fmt, key="tdbc_type"),
    )
    st.markdown("### 🧮 Hypothèse")
    ratio = st.number_input("Puissance moyenne par compteur (kW)", min_value=0.05, max_value=5.0,
                            value=float(cl.ratio_defaut), step=0.05, format="%.2f", key="tdbc_ratio",
                            help="Compteurs prévus = kWc du site ÷ ce ratio. Hypothèse non validée techniquement.")

pl = par_localite(cl, flt, ratio)
sel = filtrer_compteurs(cpt, flt)
ind = indicateurs(cl, flt, pl)
DEJA = [f"{k.replace('_', ' ')} = {', '.join(map(str, v)) if isinstance(v, (list, tuple, set)) else v}" for k, v in vars(flt).items() if v]
filtre_actif = any([flt.region, flt.phase, flt.antenne, flt.localite, flt.statut, flt.type_client])

# Plan d'action : valeurs du classeur + suivi saisi dans l'application (prioritaire), fusionnés par ID.
plan = cl.plan.copy()
suivi = session_ou_stockage(CLE_PLAN, lambda: pd.DataFrame(columns=["ID"] + COLONNES_PLAN_EDITABLES))
if suivi is not None and not suivi.empty and not plan.empty:
    s = suivi.drop_duplicates("ID", keep="last").set_index("ID")
    for c in COLONNES_PLAN_EDITABLES:
        if c in s.columns:
            v = plan["ID"].map(s[c])
            if c in ("Échéance", "Date de résolution"):
                v = pd.to_datetime(v, errors="coerce").map(lambda d: None if pd.isna(d) else d.date())
                plan[c] = v.where(plan["ID"].isin(s.index), plan[c])
            else:
                plan[c] = v.where(plan["ID"].isin(s.index), plan[c]).fillna("")
plan = plan_avec_retard(plan, date.today()) if not plan.empty else plan

# ----------------------------------------------------------------------------- cartes cliquables → détail
CARTES = [
    ("retenus", "Compteurs retenus", _n(ind["Compteurs retenus"]), None),
    ("rattaches", "Rattachés de façon sûre", _n(ind["Rattachés de façon sûre"]), _p(ind["Part rattachée de façon sûre"])),
    ("proposes", "Proposés (à valider)", _n(ind["Proposés (à valider)"]), None),
    ("non_rattaches", "Non rattachés", _n(ind["Non rattachés"]), None),
    ("prefixe", "Préfixe incohérent", _n(ind["Préfixe incohérent"]), None),
    ("equipees", "Localités équipées", f"{ind['Localités équipées']} / {ind['Localités retenues']}", None),
    ("sans_compteur", "Localités sans compteur", _n(ind["Localités sans compteur"]), None),
    ("puissance", "Puissance retenue (kWc)", _n(ind["Puissance des localités retenues (kWc)"]), None),
    ("prevus", f"Compteurs prévus (÷ {_dec(ratio)} kW)", _n(ind["Compteurs prévus"]), None),
    ("realisation", "Réalisation / prévu", _p(ind["Réalisation / prévu"]), None),
]

st.markdown("""<style>
div[class*="st-key-kpic_"] button {min-height: 104px; height: 100%; align-items: flex-start; justify-content: flex-start;
  text-align: left; padding: .7rem .9rem; border-radius: 12px; border: 1px solid rgba(20,40,80,.15);
  background: var(--secondary-background-color); transition: transform .12s ease, box-shadow .12s ease;}
div[class*="st-key-kpic_"] button:hover {transform: translateY(-2px); box-shadow: 0 6px 18px rgba(20,40,80,.12);
  border-color: rgba(20,40,80,.35);}
div[class*="st-key-kpic_"] button p {font-size: .82rem; line-height: 1.35; margin: 0; opacity: .85; text-align: left;}
div[class*="st-key-kpic_"] button strong {display: block; font-size: 1.65rem; line-height: 1.25; opacity: 1; margin: .15rem 0;}
</style>""", unsafe_allow_html=True)

for ligne in (CARTES[:5], CARTES[5:]):
    for col, (cle_k, titre, valeur, sous) in zip(st.columns(len(ligne)), ligne):
        with col, st.container(key=f"kpic_{cle_k}"):
            libelle = f"{titre}  \n**{valeur}**  \n" + (f"{sous} · " if sous else "") + "🔎 voir le détail"
            if st.button(libelle, key=f"kpib_{cle_k}", width="stretch", help="Cliquer pour voir le détail"):
                st.session_state["tdbc_detail"] = cle_k


def _liste(df: pd.DataFrame, nom: str, cols: list[str] | None = None, hauteur: int = 320):
    vue = df[[c for c in cols if c in df.columns]] if cols else df
    tableau(vue, f"tdbc_det_{nom}", f"Compteurs — {nom.replace('_', ' ')}", f"AER_{nom}", hauteur=hauteur, deja=DEJA, limite=2000,
            tri=[c for c in ("Localité", "Site", "Nom du client", "Région", "Antenne", "Phase", "Statut", "Localité rattachée") if c in vue])


def _barres(df: pd.DataFrame, x: str, y: str, couleur=NAVY, hauteur: int | None = None):
    df = df.sort_values(y)
    fig = px.bar(df, x=y, y=x, orientation="h", text=y, color_discrete_sequence=[couleur])
    fig.update_traces(texttemplate="%{text:,.0f}", textposition="outside")
    st.plotly_chart(_fig(fig, height=hauteur or max(220, 30 * len(df) + 60), legend=False), width="stretch")


def _repartition_par(df: pd.DataFrame, col: str, couleur=NAVY):
    r = df[col].replace("", "(non renseigné)").value_counts().rename("Compteurs").rename_axis(col).reset_index()
    _barres(r, col, "Compteurs", couleur)


COLS_CPT = ["N° compteur", "N° client", "Nom du client", "Adresse saisie", "Localité", "Région", "Antenne", "Phase",
            "Statut détaillé", "Règle appliquée", "Type client"]


@st.dialog("🔎 Détail de la statistique", width="large")
def _detail(cle_k: str):
    titre, valeur = next((t, v) for k, t, v, _ in CARTES if k == cle_k)
    st.subheader(f"{titre} : {valeur}")
    if filtre_actif:
        st.caption("Selon les filtres actifs de la barre latérale.")
    eq = pl[pl["Dans le filtre"] == 1]

    if cle_k == "retenus":
        st.markdown("**Par statut détaillé de rattachement**")
        _repartition_par(sel, "Statut détaillé")
        st.markdown("**Par région**")
        _repartition_par(sel, "Région", GOLD)
        _liste(sel, "compteurs_retenus", COLS_CPT)
    elif cle_k == "rattaches":
        d = sel[sel["Statut"] == "Rattaché"]
        st.markdown("**Comment ces compteurs ont été rattachés à leur centrale**")
        _repartition_par(d, "Règle appliquée", GREEN)
        _liste(d, "compteurs_rattaches", COLS_CPT)
    elif cle_k == "proposes":
        d = sel[sel["Statut"] == "Proposé (à valider)"]
        st.info("Rattachement proposé mais non certain : à confirmer dans l'onglet « 📮 Adresses à valider ».")
        _repartition_par(d, "Statut détaillé", GOLD)
        _liste(d, "compteurs_proposes", ["N° compteur", "Nom du client", "Adresse saisie", "Adresse corrigée (site)",
                                         "Région", "Antenne", "Statut détaillé"])
    elif cle_k == "non_rattaches":
        d = sel[sel["Statut"] == "Non rattaché"]
        st.markdown("**Motif**")
        _repartition_par(d, "Statut détaillé", RED)
        st.markdown("**Adresses saisies les plus fréquentes** (à corriger dans Holley ou à valider)")
        top = (d["Adresse saisie"].fillna("").astype(str).str.strip()
               .replace({"": "(vide)", "nan": "(vide)", "None": "(vide)"}).value_counts().head(20)
               .rename("Compteurs").rename_axis("Adresse saisie").reset_index())
        st.dataframe(top, width="stretch", hide_index=True, height=260)
        _liste(d, "compteurs_non_rattaches", COLS_CPT)
    elif cle_k == "prefixe":
        d = sel[sel["Préfixe cohérent"] == "Non"]
        st.info("Le préfixe du numéro de compteur (251 → Phase 1, 241 → Phase 2, 5 → Phase 3) ne correspond pas à la "
                "phase de la centrale de rattachement : erreur d'adresse, compteur déplacé ou stock d'une autre phase.")
        par_loc = (d.groupby(["Localité", "Phase", "Phase selon préfixe"]).size().rename("Compteurs").reset_index()
                   .sort_values("Compteurs", ascending=False))
        st.markdown("**Par localité**")
        st.dataframe(par_loc, width="stretch", hide_index=True, height=260)
        _liste(d, "compteurs_prefixe_incoherent", ["N° compteur", "Nom du client", "Adresse saisie", "Localité",
                                                   "Phase", "Phase selon préfixe", "Antenne"])
    elif cle_k in ("equipees", "sans_compteur"):
        d = eq[eq["Compteurs (filtre)"] > 0] if cle_k == "equipees" else eq[eq["Compteurs (filtre)"] == 0]
        st.markdown("**Par antenne**")
        _barres(d.groupby("Antenne").size().rename("Localités").reset_index(), "Antenne", "Localités",
                GREEN if cle_k == "equipees" else RED)
        cols = ["Site", "Phase", "Région", "Antenne", "Département", "kWc", "Compteurs (filtre)", "Compteurs prévus"]
        _liste(d.sort_values("Compteurs (filtre)", ascending=cle_k != "equipees"), f"localites_{cle_k}", cols)
    elif cle_k == "puissance":
        st.markdown("**Puissance installée par région (kWc)**")
        _barres(eq.groupby("Région")["kWc"].sum().reset_index(), "Région", "kWc", GOLD)
        _liste(eq.sort_values("kWc", ascending=False), "puissance_localites",
               ["Site", "Phase", "Région", "Antenne", "kWc", "Compteurs (filtre)"])
    elif cle_k == "prevus":
        st.info(f"Compteurs prévus = puissance de la centrale ÷ {_dec(ratio)} kW par compteur, arrondi. Hypothèse non "
                "validée techniquement : voir l'onglet « 🧮 Hypothèses ».")
        _liste(priorites(pl, None), "compteurs_prevus_par_localite", hauteur=380)
    elif cle_k == "realisation":
        st.warning("Taux fondé sur une hypothèse de dimensionnement non validée : ne pas le présenter comme une "
                   "performance officielle.")
        g = (eq.groupby("Antenne")[["Compteurs (filtre)", "Compteurs prévus"]].sum().reset_index())
        g["Réalisation"] = g["Compteurs (filtre)"] / g["Compteurs prévus"].where(g["Compteurs prévus"] > 0)
        g = g.sort_values("Réalisation")
        fig = px.bar(g, x="Réalisation", y="Antenne", orientation="h", text="Réalisation",
                     color_discrete_sequence=[NAVY])
        fig.update_traces(texttemplate="%{text:.0%}", textposition="outside")
        fig.update_xaxes(tickformat=".0%")
        st.plotly_chart(_fig(fig, height=60 + 32 * len(g), legend=False), width="stretch")
        st.dataframe(g, width="stretch", hide_index=True, column_config={"Réalisation": COL_PCT})


if st.session_state.get("tdbc_detail"):
    _detail(st.session_state.pop("tdbc_detail"))

st.caption(f"{'Filtres actifs. ' if filtre_actif else ''}Compteurs par localité équipée : "
           f"{_dec(ind['Compteurs par localité équipée'], 1)} — compteurs par kWc : {_dec(ind['Compteurs par kWc'])}. "
           "Le taux de réalisation repose sur une hypothèse de dimensionnement non validée : ne pas le présenter "
           "comme une performance officielle.")

onglets = st.tabs(["📊 Tableau de bord", "📍 Par localité", "🎯 Priorités", "🧮 Hypothèses", "🗂️ Fiche antenne",
                   "✅ Plan d'action", "📮 Adresses à valider", "📋 Liste des compteurs", "🔍 Qualité et méthode",
                   "💾 Données sources"])

# ----------------------------------------------------------------------------- 1. tableau de bord
with onglets[0]:
    col1, col2 = st.columns([3, 2])
    with col1:
        section_title("Compteurs par région et par phase")
        rp = region_x_phase(sel)
        long = rp.drop(index="Total", columns="Total").reset_index().melt("Région", var_name="Phase",
                                                                          value_name="Compteurs")
        fig = px.bar(long, x="Région", y="Compteurs", color="Phase", barmode="stack",
                     color_discrete_sequence=[NAVY, GOLD, GREEN])
        fig.update_yaxes(tickformat=",.0f")
        st.plotly_chart(_fig(fig, height=360), width="stretch")
        st.dataframe(rp, width="stretch", column_config={c: COL_INT for c in rp.columns})
    with col2:
        section_title("Par statut de rattachement")
        rs = repartition(sel, "Statut", STATUTS)
        fig = px.pie(rs, names="Statut", values="Compteurs", hole=.55, color="Statut",
                     color_discrete_map={"Rattaché": GREEN, "Proposé (à valider)": GOLD, "Non rattaché": RED})
        st.plotly_chart(_fig(fig, height=260), width="stretch")
        st.dataframe(rs, width="stretch", hide_index=True, column_config={"Part": COL_PCT, "Compteurs": COL_INT})
        section_title("Par type de client")
        st.dataframe(repartition(sel, "Type client"), width="stretch", hide_index=True,
                     column_config={"Part": COL_PCT, "Compteurs": COL_INT})

    col1, col2 = st.columns(2)
    with col1:
        section_title("Par antenne (proposée)")
        pa = par_antenne(sel, pl)
        fig = px.bar(pa.sort_values("Compteurs"), x="Compteurs", y="Antenne", orientation="h", text="Compteurs",
                     color_discrete_sequence=[NAVY])
        fig.update_traces(texttemplate="%{text:,.0f}", textposition="outside")
        st.plotly_chart(_fig(fig, height=360, legend=False), width="stretch")
        st.dataframe(pa, width="stretch", hide_index=True, column_config={"Compteurs": COL_INT})
    with col2:
        section_title("Les 15 localités les plus équipées (selon les filtres)")
        tl = top_localites(pl, 15)
        if tl.empty:
            st.info("Aucune localité équipée avec ces filtres.")
        else:
            fig = px.bar(tl.iloc[::-1], x="Compteurs", y="Localité", orientation="h", text="Compteurs",
                         color_discrete_sequence=[GOLD])
            fig.update_traces(textposition="outside")
            st.plotly_chart(_fig(fig, height=520, legend=False), width="stretch")

# ----------------------------------------------------------------------------- 2. par localité
with onglets[1]:
    section_title("Localités du filtre (une ligne par centrale)")
    vue = pl[pl["Dans le filtre"] == 1].drop(columns=["Dans le filtre"])
    seulement = st.radio("Afficher", ["Toutes", "Équipées", "Sans compteur"], horizontal=True, key="tdbc_vue_loc")
    if seulement == "Équipées":
        vue = vue[vue["Compteurs (filtre)"] > 0]
    elif seulement == "Sans compteur":
        vue = vue[vue["Compteurs (filtre)"] == 0]
    st.caption(f"{len(vue)} localités. « Compteurs (filtre) » tient compte des filtres statut et type de client ; "
               "« tous statuts » non.")
    tableau(vue, "tdbc_loc", "Compteurs par localité", "AER_compteurs_par_localite", recherche=True, hauteur=520, unite="localité(s)",
            deja=DEJA + ([] if seulement == "Toutes" else [seulement]), tri=["Localité", "Région", "Antenne", "Département", "Phase"],
            totaux=["kWc", "Compteurs (filtre)", "Compteurs prévus", "Restant à poser (filtre)"],
            config={"Réalisation / prévu": COL_PCT, "kWc": st.column_config.NumberColumn(format="%.1f")})

# ----------------------------------------------------------------------------- 3. priorités
with onglets[2]:
    section_title("Localités prioritaires : classement par compteurs restant à poser")
    st.caption(f"Ratio utilisé : {_dec(ratio)} kW par compteur. Le nombre de compteurs manquants, et non le taux, "
               "indique où le potentiel est le plus grand. Classement selon les filtres région, phase, antenne, "
               "localité, statut et type de client.")
    n_prio = st.slider("Nombre de localités", 10, 499, 60, step=10, key="tdbc_nprio")
    pr = priorites(pl, n_prio)
    tableau(pr, "tdbc_prio", "Localités prioritaires", "AER_localites_prioritaires", hauteur=520, deja=DEJA + [f"{n_prio} premières localités"], recherche=True,
            tri=["Localité", "Région", "Antenne", "Phase"], classement="compteurs restant à poser, décroissant", unite="localité(s)",
            totaux=["kWc", "Compteurs", "Prévus", "Restant à poser"],
            config={"Réalisation": COL_PCT, "Restant à poser": st.column_config.ProgressColumn(
                format="%d", min_value=0, max_value=int(pr["Restant à poser"].max() or 1))})

# ----------------------------------------------------------------------------- 4. hypothèses
with onglets[3]:
    section_title("Hypothèse de calcul et sensibilité au ratio (ensemble du parc, sans filtre)")
    st.warning("Le nombre de compteurs « prévus » est une estimation : puissance du site ÷ puissance moyenne par "
               "compteur. Ce ratio n'est pas validé techniquement : ne pas présenter le taux de réalisation comme une "
               "performance officielle.")
    se = sensibilite(cl, ratio)
    st.dataframe(se, width="stretch", hide_index=True,
                 column_config={"Réalisation": COL_PCT, "Ratio (kW / compteur)": st.column_config.NumberColumn(
                     format="%.2f"), "Compteurs prévus": COL_INT, "Restant à poser": COL_INT})
    fig = px.bar(se, x="Lecture", y="Compteurs prévus", text="Compteurs prévus", color_discrete_sequence=[NAVY])
    fig.add_hline(y=se["Compteurs reliés à un site"].iloc[0], line_dash="dash", line_color=GOLD,
                  annotation_text="compteurs reliés à un site")
    fig.update_traces(texttemplate="%{text:,.0f}", textposition="outside")
    st.plotly_chart(_fig(fig, height=360, legend=False), width="stretch")
    st.caption(f"Ratio par défaut du classeur : {_dec(cl.ratio_defaut)} kW. Modifie le ratio dans la barre latérale : "
               "tout l'onglet Par localité, les Priorités, la Fiche antenne et le Tableau de bord se recalculent.")

# ----------------------------------------------------------------------------- 5. fiche antenne
with onglets[4]:
    antennes = sorted(cl.sites["Antenne"].dropna().unique())
    ant = st.selectbox("Antenne", antennes, key="tdbc_fiche_ant",
                       index=antennes.index(flt.antenne) if flt.antenne in antennes else 0)
    st.caption("Chiffres sans filtre (seul le ratio de la barre latérale s'applique), comme la Fiche antenne du "
               "classeur.")
    kpi, tab_ant = fiche_antenne(cl, par_localite(cl, Filtres(), ratio), plan, ant)
    kpi_row([
        ("Localités équipées", f"{kpi['Localités équipées']} / {kpi['Localités']}", None),
        ("Puissance (kWc)", _n(kpi["Puissance installée (kWc)"]), None),
        ("Compteurs reliés", _n(kpi["Compteurs reliés à un site"]),
         f"{_n(kpi['dont rattachés de façon sûre'])} sûrs · {_n(kpi['dont proposés (à valider)'])} proposés"),
        ("Réalisation / prévu", _p(kpi["Réalisation / prévu"]), f"{_n(kpi['Compteurs prévus (hypothèse)'])} prévus"),
        ("Restant à poser", _n(kpi["Compteurs restant à poser"]), None),
    ])
    st.caption(f"Localités sans compteur : {kpi['Localités sans compteur']} — préfixes incohérents : "
               f"{kpi['Compteurs au préfixe incohérent']} — actions ouvertes : {kpi['Actions ouvertes (plan d’action)']}"
               f", résolues : {kpi['Actions résolues']}.")
    section_title("Localités de l'antenne, de la plus en retard à la plus avancée")
    tableau(tab_ant, "tdbc_fiche", f"Fiche antenne — {ant}", f"AER_fiche_{ant.replace(' ', '_')}", hauteur=480, recherche=True, deja=[f"Antenne = {ant}"],
            classement="de la plus en retard à la plus avancée", tri=["Localité", "Région", "Phase"], unite="localité(s)",
            totaux=["kWc", "Compteurs", "Prévus", "Restant à poser"], config={"Réalisation": COL_PCT})

# ----------------------------------------------------------------------------- 6. plan d'action
with onglets[5]:
    if plan.empty:
        st.info("Le classeur ne contient pas d'onglet « Plan d'action ».")
    else:
        section_title("Suivi de la résolution des écarts")
        sp = synthese_plan(plan)
        st.dataframe(sp, width="stretch", hide_index=True, column_config={"% traité": COL_PCT})
        n_retard = int(plan["En retard"].sum())
        if n_retard:
            st.warning(f"{n_retard} action(s) en retard (échéance dépassée, ni résolue ni sans objet).")

        section_title("Actions")
        c1, c2, c3, c4 = st.columns(4)
        f_type = c1.multiselect("Type d'écart", sorted(plan["Type d’écart"].dropna().unique()), key="tdbc_pa_type")
        f_resp = c2.multiselect("Responsable", sorted(v for v in plan["Responsable"].unique() if v), key="tdbc_pa_resp")
        f_stat = c3.multiselect("Statut", STATUTS_ACTION, key="tdbc_pa_stat")
        f_grav = c4.multiselect("Gravité", ["Haute", "Moyenne", "Basse"], key="tdbc_pa_grav")
        vue = plan
        for col, val in [("Type d’écart", f_type), ("Responsable", f_resp), ("Statut", f_stat), ("Gravité", f_grav)]:
            if val:
                vue = vue[vue[col].isin(val)]
        antennes_resp = sorted((set(plan["Responsable"].unique()) | set(antennes) |
                                {"Siège Yaoundé (SDMSE)", "À désigner (Siège)"}) - {""})
        with st.form("tdbc_form_plan"):
            edite = st.data_editor(
                vue, width="stretch", hide_index=True, height=480, key="tdbc_editor_plan",
                disabled=[c for c in vue.columns if c not in COLONNES_PLAN_EDITABLES],
                column_config={
                    "Responsable": st.column_config.SelectboxColumn(options=antennes_resp),
                    "Statut": st.column_config.SelectboxColumn(options=STATUTS_ACTION, required=True),
                    "Échéance": st.column_config.DateColumn(format="DD/MM/YYYY"),
                    "Date de résolution": st.column_config.DateColumn(format="DD/MM/YYYY"),
                    "Commentaire": st.column_config.TextColumn(width="large"),
                    "En retard": st.column_config.CheckboxColumn(disabled=True),
                })
            ok = st.form_submit_button("💾 Enregistrer le suivi", type="primary")
        if ok:
            base = suivi if suivi is not None and not suivi.empty else pd.DataFrame(
                columns=["ID"] + COLONNES_PLAN_EDITABLES)
            nouv = edite[["ID"] + COLONNES_PLAN_EDITABLES].copy()
            orig = cl.plan.set_index("ID")
            # seules les lignes différentes du classeur sont conservées dans la base
            change = nouv.apply(lambda r: any(str(r[c] if pd.notna(r[c]) else "") !=
                                              str(orig.at[r["ID"], c] if pd.notna(orig.at[r["ID"], c]) else "")
                                              for c in COLONNES_PLAN_EDITABLES), axis=1)
            nouv = nouv[change]
            for c in ("Échéance", "Date de résolution"):
                nouv[c] = pd.to_datetime(nouv[c], errors="coerce").dt.strftime("%Y-%m-%d")
            fusion = pd.concat([base[~base["ID"].isin(edite["ID"])], nouv], ignore_index=True).fillna("")
            if mettre_a_jour(CLE_PLAN, fusion, f"plan d'action compteurs : {len(nouv)} action(s) suivie(s)"):
                st.session_state["_tdbc_msg"] = f"Suivi enregistré ({len(fusion)} action(s) suivie(s) au total)."
            else:
                st.session_state[CLE_PLAN] = fusion
                st.warning("Suivi gardé pour cette session seulement : base de données indisponible.")
            st.rerun()
        st.download_button("⬇️ Exporter le plan d'action (CSV)", _csv(plan), "plan_action_compteurs.csv", "text/csv",
                           key="tdbc_dl_plan")

# ----------------------------------------------------------------------------- 7. adresses à valider
with onglets[6]:
    if cl.adresses.empty:
        st.info("Le classeur ne contient pas d'onglet « Adresses à valider ».")
    else:
        section_title("Adresses saisies dans Holley à valider par l'AER")
        st.caption("Une ligne par adresse saisie. Renseigne la décision AER (site retenu, « rejeté », etc.) : elle est "
                   "enregistrée dans la base. Les rattachements eux-mêmes ne sont recalculés qu'à la prochaine "
                   "version du classeur.")
        adr = cl.adresses.copy()
        dec = session_ou_stockage(CLE_DECISIONS, lambda: pd.DataFrame(columns=["Adresse saisie", "Décision AER"]))
        if dec is not None and not dec.empty:
            m = dec.drop_duplicates("Adresse saisie", keep="last").set_index("Adresse saisie")["Décision AER"]
            adr["Décision AER"] = adr["Adresse saisie"].map(m).where(adr["Adresse saisie"].isin(m.index),
                                                                     adr["Décision AER"]).fillna("")
        f_st = st.multiselect("Statut", sorted(adr["Statut"].dropna().unique()), key="tdbc_adr_stat")
        vue = adr[adr["Statut"].isin(f_st)] if f_st else adr
        st.caption(f"{len(vue)} adresses — {_n(vue['Compteurs'].sum())} compteurs concernés.")
        with st.form("tdbc_form_adr"):
            ed = st.data_editor(vue, width="stretch", hide_index=True, height=480, key="tdbc_editor_adr",
                                disabled=[c for c in vue.columns if c != "Décision AER"],
                                column_config={"Décision AER": st.column_config.TextColumn(width="large"),
                                               "Sites candidats": st.column_config.TextColumn(width="large")})
            ok = st.form_submit_button("💾 Enregistrer les décisions", type="primary")
        if ok:
            base = dec if dec is not None and not dec.empty else pd.DataFrame(columns=["Adresse saisie", "Décision AER"])
            nouv = ed[["Adresse saisie", "Décision AER"]]
            fusion = pd.concat([base[~base["Adresse saisie"].isin(nouv["Adresse saisie"])],
                                nouv[nouv["Décision AER"].str.strip() != ""]], ignore_index=True)
            if mettre_a_jour(CLE_DECISIONS, fusion, f"décisions AER : {len(fusion)} adresse(s)"):
                st.session_state["_tdbc_msg"] = f"Décisions enregistrées ({len(fusion)} adresse(s) décidée(s))."
            else:
                st.session_state[CLE_DECISIONS] = fusion
                st.warning("Décisions gardées pour cette session seulement : base de données indisponible.")
            st.rerun()
        st.download_button("⬇️ Exporter (CSV)", _csv(adr), "adresses_a_valider.csv", "text/csv", key="tdbc_dl_adr")

# ----------------------------------------------------------------------------- 8. liste des compteurs
with onglets[7]:
    section_title("Compteurs correspondant aux filtres (toutes les données par compteur)")
    recherche = st.text_input("Rechercher (n° compteur, n° client, nom, adresse)", key="tdbc_recherche").strip()
    liste = sel
    if recherche:
        cols = ["N° compteur", "N° client", "Nom du client", "Adresse saisie", "Adresse corrigée (site)"]
        m = pd.Series(False, index=liste.index)
        for c in cols:
            m |= liste[c].fillna("").str.contains(recherche, case=False, regex=False)
        liste = liste[m]
    tableau(liste, "tdbc_liste", "Compteurs correspondant aux filtres", "AER_compteurs", hauteur=560, limite=2000, unite="compteur(s)",
            tri=["Nom du client", "Localité", "Site", "Région", "Département", "Antenne", "Phase", "Statut"],
            deja=DEJA + ([f"recherche « {recherche} »"] if recherche else []))

# ----------------------------------------------------------------------------- 9. qualité et méthode
with onglets[8]:
    col1, col2 = st.columns([2, 3])
    with col1:
        section_title("Contrôles qualité de l'export Holley")
        if not cl.controles.empty:
            st.dataframe(cl.controles, width="stretch", hide_index=True)
    with col2:
        section_title("Méthode et règles de rattachement")
        st.markdown("\n".join(f"- {l}" for l in cl.methode[1:]) if len(cl.methode) > 1 else "—")
    if not cl.controles_detail.empty:
        with st.expander(f"Détail des {len(cl.controles_detail)} compteurs au numéro douteux"):
            tableau(cl.controles_detail, "tdbc_ctrl", "Compteurs au numéro douteux", "AER_compteurs_numero_douteux", hauteur=360, recherche=True,
                    filtres=["Anomalie", "Statut", "Antenne"], unite="compteur(s)")
    section_title("Journal de traçabilité des rattachements")
    for titre, notes, tab in cl.journal:
        with st.expander(f"{titre} ({len(tab)})", expanded=titre.startswith("A.")):
            for n_ in notes:
                st.caption(n_)
            st.dataframe(tab, width="stretch", hide_index=True)

# ----------------------------------------------------------------------------- 10. données sources
with onglets[9]:
    section_title("Classeur et onglets volumineux")
    st.caption("Ces onglets (≈ 36 000 lignes chacun) ne sont lus qu'à la demande.")
    st.download_button("⬇️ Classeur Excel complet", contenu, "tableau_de_bord_compteurs_AER_complet.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", key="tdbc_dl_xlsx")
    for onglet, fichier, aide in [
        ("Export Holley corrigé", "export_holley_corrige.csv",
         "Export d'origine (13 colonnes) avec l'adresse remplacée par le nom officiel du site pour les compteurs "
         "rattachés ou proposés : à réimporter dans Holley."),
        ("Contrôle des adresses", "controle_des_adresses.csv", "Adresse d'origine et nouvelle adresse, ligne à ligne."),
    ]:
        if st.toggle(f"Charger « {onglet} »", key=f"tdbc_lazy_{onglet}", help=aide):
            try:
                df_o = _onglet(cle, contenu, onglet)
                st.dataframe(df_o.head(500), width="stretch", hide_index=True, height=300)
                st.caption(f"{_n(len(df_o))} lignes (500 premières affichées).")
                st.download_button(f"⬇️ {onglet} (CSV)", _csv(df_o), fichier, "text/csv", key=f"tdbc_dl_{fichier}")
            except KeyError:
                st.info(f"Onglet « {onglet} » absent de ce classeur.")

render_sidebar_footer("")
