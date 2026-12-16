"""Simulateur de recettes : par phase, par mois et par année, avec scénarios et prévisions.

Formule de base : nombre d'abonnés × prix moyen de recharge. Les valeurs de départ viennent des données de
l'application (recharges du Data Center, compteurs par phase) ; toutes sont modifiables."""
import hashlib
import io
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import simulateur_recettes as S
from utils.qualite import bandeau
from utils.data import BLUE, GOLD, GREEN, GREY, NAVY, RED
from utils.parametres import memoriser, valeur
from utils.recharges import COLONNES_BASE, MOIS_FR, enrichir, lire_classeur_recharges
from utils.fichiers import COMPTEURS, fichier_de_travail
from utils.storage import charger
from utils.ui import PAGE_ICON, inject_base_style, kpi_row, plotly_base_layout, render_sidebar_footer, section_title

st.set_page_config(page_title="Simulateur de recettes — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()

DATA = Path(__file__).resolve().parent.parent / "data"
PAGE = "simulateur_recettes"
COULEURS = {"Phase 1": NAVY, "Phase 2": GOLD, "Phase 3": GREEN, S.NON_CLASSE: GREY}
AUTRES = [BLUE, "#7A5C61", "#C77800", "#5B8E7D"]


# ----------------------------------------------------------------------------- formats
def n_(x, d=0) -> str:
    return "—" if x is None or pd.isna(x) else f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def f_(x) -> str:
    return "—" if x is None or pd.isna(x) else n_(x) + " F"


def m_(x) -> str:
    return "—" if x is None or pd.isna(x) else n_(x / 1e6, 1) + " M"


def pc(x, d=1) -> str:
    return "—" if x is None or pd.isna(x) else n_(x * 100, d) + " %"


def lib_mois(p) -> str:
    p = pd.Period(p, "M")
    return f"{MOIS_FR[p.month - 1]} {p.year}"


def fig_(fig, unite=True, **kw):
    """Mise en forme commune : légende sous le graphique (jamais sur le titre), axe en millions de F CFA."""
    fig = plotly_base_layout(fig, **kw)
    fig.update_layout(legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0, title_text=""))
    if unite:
        fig.update_yaxes(tickformat=",.0f")
    return fig


def table(df: pd.DataFrame, **kw):
    """Tableau de montants : entiers avec espaces, parts en pourcentage."""
    cfg = {}
    for c in df.columns:
        if str(c).startswith(("Part", "Erreur", "Biais", "Écart (%)")):
            cfg[c] = st.column_config.NumberColumn(format="percent")
        elif pd.api.types.is_numeric_dtype(df[c]):
            cfg[c] = st.column_config.NumberColumn(format="localized")
    df = df.copy()
    for c in df.columns:
        if pd.api.types.is_float_dtype(df[c]) and not str(c).startswith(("Part", "Erreur", "Biais", "Écart (%)")):
            df[c] = df[c].round(0)
    st.dataframe(df, width="stretch", hide_index=True, column_config=cfg, **kw)


# ----------------------------------------------------------------------------- données mesurées
@st.cache_data(show_spinner="Lecture du parc de compteurs par phase…", max_entries=2)
def _parc(cle: str, _contenu: bytes) -> tuple[pd.DataFrame, int]:
    p = S.parc_par_phase(_contenu)
    return p, p.attrs.get("par_prefixe", 0)


@st.cache_data(show_spinner=False, max_entries=8)
def _methodes(cle: str, _fiables: pd.DataFrame) -> pd.DataFrame:
    return S.comparer_methodes(_fiables)


reg = charger("recharges_datacenter")
if reg is None or reg.empty:
    reg = lire_classeur_recharges((DATA / "recharges_datacenter.xlsx").read_bytes())[COLONNES_BASE]
hist = enrichir(reg[[c for c in COLONNES_BASE if c in reg.columns]])
hist = hist[hist["recettes"].fillna(0) > 0].reset_index(drop=True)
fiables, ecartes = S.mois_fiables(hist)

contenu, _ = fichier_de_travail(COMPTEURS)
if contenu is None:
    st.title("🔮 Simulateur de recettes par phase")
    st.info("Le classeur des compteurs n'est pas encore dans la base. Déposez-le dans la page « Tableau de bord des compteurs ».")
    render_sidebar_footer("")
    st.stop()
parc, n_prefixe = _parc(hashlib.sha1(contenu).hexdigest(), contenu)
total_parc = int(parc["Abonnés"].sum())

st.title("🔮 Simulateur de recettes par phase")
bandeau("recettes_sim")
st.caption("Recettes simulées = nombre d'abonnés × prix moyen de recharge, par phase, par mois et par année. "
           "Les valeurs de départ viennent des données de l'application ; modifiez-les librement.")

if fiables.empty or total_parc == 0:
    st.info("Il faut des recharges mensuelles et un parc de compteurs pour lancer la simulation.")
    render_sidebar_footer("")
    st.stop()

# ----------------------------------------------------------------------------- hypothèses
section_title("1. PRIX MOYEN DE RECHARGE ET PÉRIODE")
c = st.columns([1.1, 1.3, 1, 1])


def _reprendre_prix():
    """Changer la période de référence remet le prix à la valeur observée sur cette période."""
    st.session_state["sim_prix"] = float(round(S.prix_moyen_par_abonne(fiables, total_parc, st.session_state["sim_ref"])))


ref = c[0].selectbox("Prix moyen calculé sur", [3, 6, 12, 24], index=2, format_func=lambda k: f"les {k} derniers mois fiables",
                     key="sim_ref", on_change=_reprendre_prix, help="Recette mensuelle moyenne du Data Center ÷ nombre total d'abonnés.")
prix_obs = S.prix_moyen_par_abonne(fiables, total_parc, ref)
prix_defaut = float(valeur(PAGE, "prix", 0) or round(prix_obs))
prix = c[1].number_input("Prix moyen par abonné (F/mois)", 0.0, 1_000_000.0, prix_defaut, 50.0, key="sim_prix", format="%.0f",
                         help="Appliqué à toutes les phases, sauf si vous fixez un prix propre à une phase dans le tableau.")
demain = pd.Timestamp.today().to_period("M") + 1
an_debut = int(c[2].number_input("Première année", demain.year - 1, demain.year + 10, demain.year, 1, key="sim_an"))
n_ans = int(c[3].number_input("Nombre d'années", 1, 15, int(valeur(PAGE, "n_ans", 5)), 1, key="sim_nans"))
memoriser(PAGE, "n_ans", n_ans)
if round(prix) != round(prix_obs):
    memoriser(PAGE, "prix", prix)
elif valeur(PAGE, "prix", 0):
    memoriser(PAGE, "prix", 0)
st.caption(f"Valeur observée : **{f_(prix_obs)} par abonné et par mois** ({m_(fiables['recettes'].tail(ref).mean())} de recettes "
           f"mensuelles ÷ {n_(total_parc)} abonnés). C'est une moyenne sur **tous** les abonnés, y compris ceux qui n'achètent pas.")

section_title("2. ABONNÉS ET HYPOTHÈSES PAR PHASE")
CLE_BASE = "_sim_hyp_base"


def _depart() -> pd.DataFrame:
    h = pd.DataFrame({"Phase": parc["Phase"], "Abonnés": parc["Abonnés"].astype(int),
                      "Prix moyen (F/mois)": np.nan, "Part qui achète (%)": 100.0, "Nouveaux abonnés/mois": 0.0,
                      "Plafond d'abonnés": parc["Abonnés prévus"].where(parc["Abonnés prévus"] > 0).astype(float)})
    h["Mise en service"] = pd.Series([None] * len(h), dtype=object)
    return h[S.COL_HYP]


if CLE_BASE not in st.session_state:
    enreg = valeur(PAGE, "hypotheses")
    base = enreg if isinstance(enreg, pd.DataFrame) and set(S.COL_HYP) <= set(enreg.columns) else _depart()
    st.session_state[CLE_BASE] = base[S.COL_HYP].reset_index(drop=True)
base = st.session_state[CLE_BASE].copy()
base["Mise en service"] = pd.to_datetime(base["Mise en service"], errors="coerce")
hyp = st.data_editor(
    base, key=f"sim_hyp_{st.session_state.get('_sim_version', 0)}", width="stretch", hide_index=True, num_rows="dynamic",
    column_order=[c for c in S.COL_HYP if c != "Nouveaux abonnés/mois"],
    column_config={
        "Phase": st.column_config.TextColumn(required=True),
        "Abonnés": st.column_config.NumberColumn("Abonnés", min_value=0, step=1, format="localized"),
        "Prix moyen (F/mois)": st.column_config.NumberColumn("Prix propre (F/mois)", min_value=0.0, step=50.0,
                                                             help="Vide = prix moyen général saisi au-dessus."),
        "Part qui achète (%)": st.column_config.NumberColumn(
            "Achètent (%)", min_value=0.0, max_value=100.0, step=1.0,
            help="Laissez 100 si le prix est une moyenne sur tous les abonnés. Baissez-le seulement si le prix est une moyenne par acheteur."),
        "Plafond d'abonnés": st.column_config.NumberColumn(
            "Plafond", min_value=0.0, step=100.0, format="localized",
            help="Par défaut : puissance de la phase ÷ 0,4 kW par abonné (hypothèse non validée). Vide = pas de plafond."),
        "Mise en service": st.column_config.DateColumn(format="MM/YYYY", help="Pour une phase future : aucune recette avant cette date."),
    })
hyp = hyp.dropna(subset=["Phase"])
memoriser(PAGE, "hypotheses", hyp.assign(**{"Mise en service": pd.to_datetime(hyp["Mise en service"])}).reset_index(drop=True))

b1, b2 = st.columns([1, 3])
if b1.button("↺ Revenir aux données du parc", width="stretch"):
    st.session_state[CLE_BASE] = _depart()
    st.session_state["_sim_version"] = st.session_state.get("_sim_version", 0) + 1
    for k in ("racc_total", "racc_annee", "racc_mois"):
        memoriser(PAGE, k, {})
    for k in [k for k in st.session_state if str(k).startswith(("sim_racc_tot_", "sim_racc_mois_", "_sim_racc_an_"))]:
        del st.session_state[k]
    st.rerun()
connu = hyp[hyp["Phase"].isin(parc["Phase"])].set_index("Phase")["Abonnés"]
diff = [p for p, v in parc.set_index("Phase")["Abonnés"].items() if p in connu.index and S._num(connu[p]) != v]
rythme = S.rythme_clients(fiables)
b2.caption((f"⚠️ Abonnés modifiés par rapport au parc enregistré : {', '.join(diff)}. " if diff else "")
           + f"Pour ajouter une phase future, remplissez la dernière ligne vide. Repère : le nombre de clients des relevés du "
             f"Data Center a augmenté d'environ {n_(rythme)} par mois sur un an, toutes phases confondues.")

section_title("3. NOUVEAUX RACCORDEMENTS PAR PHASE")
MODES = {"total": "Un total par phase", "annee": "Un programme par année", "mois": "Un rythme par mois"}
noms = [str(p).strip() for p in hyp["Phase"].drop_duplicates() if str(p).strip() and p != S.NON_CLASSE]
parc0 = {str(p).strip(): float(S._num(v)) for p, v in zip(hyp["Phase"], hyp["Abonnés"])}
plaf0 = {str(p).strip(): S._num(v, np.nan) for p, v in zip(hyp["Phase"], hyp["Plafond d'abonnés"])}
ancien = {str(p).strip(): float(S._num(v)) for p, v in zip(hyp["Phase"], hyp["Nouveaux abonnés/mois"])}  # réglages d'avant ce mode
mode = st.segmented_control("Comment saisir les nouveaux compteurs ?", list(MODES), format_func=MODES.get,
                            default=valeur(PAGE, "racc_mode", "mois" if any(ancien.values()) else "total"), key="sim_racc_mode") or "total"
memoriser(PAGE, "racc_mode", mode)
racc, rythmes = {}, {}


def _champs(cle: str, aide: str, pas: float, defauts: dict) -> dict:
    """Un champ de saisie par phase, avec le parc de départ et la place restante sous le plafond."""
    out = {}
    for i in range(0, len(noms), 4):
        for col, ph in zip(st.columns(4), noms[i:i + 4]):
            out[ph] = col.number_input(f"{ph} : {aide}", 0.0, 1_000_000.0, float(defauts.get(ph, 0.0)), pas, format="%.0f", key=f"{cle}_{ph}")
            place = "" if pd.isna(plaf0[ph]) or plaf0[ph] <= 0 else f" · place restante : {n_(max(plaf0[ph] - parc0[ph], 0))}"
            col.caption(f"Aujourd'hui : {n_(parc0[ph])}{place}")
    return out


if mode == "total":
    totaux = _champs("sim_racc_tot", "compteurs à ajouter", 100.0, valeur(PAGE, "racc_total", {}) or {})
    memoriser(PAGE, "racc_total", totaux)
    o = st.columns(4)
    moiss = [pd.Period(f"{an_debut}-01", "M") + k for k in range(12 * n_ans)]
    m1 = o[0].selectbox("Premier mois de raccordement", moiss, format_func=lib_mois, key=f"sim_racc_debut_{an_debut}_{n_ans}")
    duree = int(o[1].number_input("Étalés sur (mois)", 1, 120, int(valeur(PAGE, "racc_duree", 12)), 1, key="sim_racc_duree"))
    memoriser(PAGE, "racc_duree", duree)
    racc = S.calendrier_total(totaux, m1, duree)
    if any(totaux.values()) and m1 + duree - 1 > moiss[-1]:
        st.warning(f"Une partie des raccordements tombe après {lib_mois(moiss[-1])}, la fin de la simulation : elle n'est pas comptée.")
elif mode == "annee":
    st.caption("Nombre de compteurs à raccorder chaque année, réparti également sur ses 12 mois.")
    ans = [str(an_debut + k) for k in range(n_ans)]
    cle = f"_sim_racc_an_{'|'.join(noms)}_{ans[0]}_{ans[-1]}"
    if cle not in st.session_state:
        enr = valeur(PAGE, "racc_annee", {}) or {}
        st.session_state[cle] = pd.DataFrame([{"Phase": ph, **{a: float(enr.get(f"{ph}|{a}", 0.0)) for a in ans}} for ph in noms])
    prog = st.data_editor(st.session_state[cle], key=cle + "_ed", width="stretch", hide_index=True, disabled=["Phase"],
                          column_config={a: st.column_config.NumberColumn(min_value=0.0, step=50.0, format="localized") for a in ans})
    memoriser(PAGE, "racc_annee", {f"{r['Phase']}|{a}": float(S._num(r[a])) for _, r in prog.iterrows() for a in ans if S._num(r[a])})
    racc = S.calendrier_annuel(prog)
else:
    rythmes = _champs("sim_racc_mois", "nouveaux par mois", 10.0, valeur(PAGE, "racc_mois", None) or ancien)
    memoriser(PAGE, "racc_mois", rythmes)
st.caption("Un compteur raccordé commence à rapporter le mois suivant. Il est supposé acheter autant que les anciens : "
           "c'est une hypothèse, pas une mesure.")

with st.expander("⚙️ Autres hypothèses : évolution du prix, départs, tarif, saisons"):
    o = st.columns(3)
    evo = o[0].number_input("Évolution du prix moyen (% par an)", -50.0, 50.0, float(valeur(PAGE, "evo", 0.0)), 0.5, key="sim_evo") / 100
    dep = o[1].number_input("Abonnés perdus (% par an)", 0.0, 50.0, float(valeur(PAGE, "dep", 0.0)), 0.5, key="sim_dep") / 100
    saison = o[2].toggle("Tenir compte des saisons", bool(valeur(PAGE, "saison", True)), key="sim_saison",
                         help="Coefficients mensuels observés sur les années complètes de l'historique.")
    o = st.columns(4)
    tarif = o[0].number_input("Tarif actuel (F par kWh)", 1.0, 1000.0, float(valeur(PAGE, "tarif", 100.0)), 5.0, key="sim_tarif")
    hausse = o[1].number_input("Changement de tarif (%)", -80.0, 200.0, float(valeur(PAGE, "hausse", 0.0)), 5.0, key="sim_hausse") / 100
    d_tarif = o[2].date_input("À partir du", valeur(PAGE, "d_tarif", date(an_debut, 1, 1)), format="DD/MM/YYYY", key="sim_dtarif")
    baisse = o[3].number_input("Baisse de consommation qui en résulte (%)", 0.0, 100.0, float(valeur(PAGE, "baisse", 0.0)), 1.0,
                               key="sim_baisse", help="Quand le tarif monte, les abonnés consomment en général moins. Aucune donnée "
                                                      "de l'AER ne permet de mesurer cet effet : c'est à vous de l'estimer.") / 100
    for k, v in (("evo", evo * 100), ("dep", dep * 100), ("saison", saison), ("tarif", tarif), ("hausse", hausse * 100),
                 ("d_tarif", d_tarif), ("baisse", baisse * 100)):
        memoriser(PAGE, k, v)

# ----------------------------------------------------------------------------- calcul
h = hyp.copy()
h["Prix moyen (F/mois)"] = pd.to_numeric(h["Prix moyen (F/mois)"], errors="coerce").fillna(prix)
h["Nouveaux abonnés/mois"] = [rythmes.get(str(p).strip(), 0.0) for p in h["Phase"]]  # seul le mode choisi compte
coef = S.saisonnalite(fiables) if saison else np.ones(12)
debut, n_mois = pd.Period(f"{an_debut}-01", "M"), 12 * n_ans
commun = dict(evolution_prix=evo, departs=dep, coef_mois=coef, tarif=tarif, hausse_tarif=hausse,
              mois_tarif=pd.Period(d_tarif, "M"), baisse_conso=baisse)
if h.empty or pd.to_numeric(h["Abonnés"], errors="coerce").fillna(0).sum() + h["Nouveaux abonnés/mois"].sum() + sum(racc.values()) == 0:
    st.info("Saisissez au moins une phase avec des abonnés.")
    render_sidebar_footer("")
    st.stop()
sans = S.projeter(h.assign(**{"Nouveaux abonnés/mois": 0.0}), debut, n_mois, **commun)
commun["raccordements"] = racc
sim = S.projeter(h, debut, n_mois, **commun)
refus = sim.groupby("Phase", sort=False)["refuses"].sum()
refus = refus[refus >= 0.5]
if len(refus):
    st.warning("Plafond atteint, compteurs non comptés : " + ", ".join(f"{p} ({n_(v)})" for p, v in refus.items())
               + ". Le plafond vient de l'hypothèse de 0,4 kW par abonné ; modifiez ou videz la colonne « Plafond » si elle ne convient pas.")
annees = sorted(sim["annee"].unique())
# Résultat repris par le simulateur des besoins en personnel (comparaison des coûts aux recettes).
memoriser(PAGE, "resultat", {str(a): {"recettes": round(float(g["recettes"].sum())),
                                      "abonnes": round(float(g[g["mois"] == g["mois"].min()]["abonnes"].sum()))}
                             for a, g in sim.groupby("annee")})
for i, p in enumerate([p for p in sim["Phase"].unique() if p not in COULEURS]):
    COULEURS[p] = AUTRES[i % len(AUTRES)]

t_phase, t_racc, t_temps, t_scen, t_prev, t_cible, t_meth = st.tabs(
    ["💰 Ce que produit chaque phase", "🔌 Effet des raccordements", "📅 Par mois et par année", "🔀 Scénarios", "📈 Prévision sur l'historique",
     "🎯 Objectif et sensibilité", "ℹ️ Méthode et export"])

# ------------------------------------------------------------------ par phase
with t_phase:
    an = st.segmented_control("Année", annees, default=annees[0], key="sim_an_phase") or annees[0]
    bilan = S.bilan_phases(sim, an, parc)
    tot = bilan["Recettes de l'année"].sum()
    kpi_row([(f"Recettes {an}, toutes phases", m_(tot), None)]
            + [(r["Phase"], m_(r["Recettes de l'année"]), None) for _, r in bilan.iterrows() if r["Phase"] != S.NON_CLASSE][:5])
    st.caption("Montants en millions de F CFA. **Simulé** : les recettes réelles par phase ne sont pas encore connues "
               "(les relevés du Data Center donnent seulement un total).")
    g1, g2 = st.columns([1, 1])
    with g1:
        bm = bilan.assign(**{"Recettes de l'année": bilan["Recettes de l'année"] / 1e6})
        fig = px.bar(bm, x="Recettes de l'année", y="Phase", orientation="h", color="Phase", color_discrete_map=COULEURS,
                     title=f"Recettes simulées par phase en {an} (millions F CFA)",
                     text=[f"{m_(a)} · {pc(b)}" for a, b in zip(bilan["Recettes de l'année"], bilan["Part des recettes"])])
        fig.update_traces(textposition="auto", cliponaxis=False)
        fig.update_yaxes(title=None, autorange="reversed")
        fig.update_xaxes(title=None, range=[0, max(bm["Recettes de l'année"].max() * 1.15, 1)])
        st.plotly_chart(plotly_base_layout(fig, height=330, legend=False), width="stretch")
    with g2:
        if an == annees[0] and len(annees) == 1:
            x = sim.copy(); x["x"] = x["mois_num"].map(lambda k: MOIS_FR[k - 1])
        else:
            x = sim.groupby(["annee", "Phase"], sort=False)["recettes"].sum().reset_index(); x["x"] = x["annee"].astype(str)
        fig = px.bar(x.assign(recettes=x["recettes"] / 1e6), x="x", y="recettes", color="Phase", color_discrete_map=COULEURS,
                     title="Évolution par phase (millions F CFA)")
        fig.update_xaxes(title=None, type="category"); fig.update_yaxes(title=None)
        st.plotly_chart(fig_(fig, height=330), width="stretch")
    table(bilan)

    ventes = S.ventes_par_phase(charger("ventes_register"))
    with st.expander("🧾 Recettes réellement mesurées par phase", expanded=not ventes.empty):
        if ventes.empty:
            st.info("Importez un état de vente avec le numéro de compteur dans la page **Recettes et abonnés** : la phase sera "
                    "déduite du numéro (251 = Phase 1, 241 = Phase 2, 5 = Phase 3) et les recettes réelles s'afficheront ici. "
                    "C'est le seul moyen de savoir si une phase achète plus qu'une autre.")
        else:
            table(ventes)
            st.caption("Pour utiliser ces prix, saisissez-les dans la colonne « Prix propre » et mettez dans « Achètent (%) » "
                       "la part d'abonnés qui achètent chaque mois.")

# ------------------------------------------------------------------ effet des raccordements
with t_racc:
    nouveaux = sim["raccordes"].sum()
    if nouveaux < 0.5:
        st.info("Aucun nouveau raccordement saisi. Indiquez un nombre de compteurs par phase dans la partie 3, en haut de la page.")
    else:
        an_r = st.segmented_control("Année", annees, default=annees[-1], key="sim_an_racc") or annees[-1]
        ef = S.effet_raccordements(sim, sans, an_r)
        tot_r = ef.iloc[-1]
        kpi_row([(f"Nouveaux compteurs à fin {an_r}", n_(tot_r["Nouveaux raccordements"]), None),
                 (f"Recettes {an_r} sans raccordement", m_(tot_r["Recettes sans raccordement"]), None),
                 (f"Recettes {an_r} avec raccordements", m_(tot_r["Recettes avec raccordements"]), None),
                 ("Recettes ajoutées", m_(tot_r["Recettes ajoutées"]),
                  f"+{pc(tot_r['Recettes ajoutées'] / tot_r['Recettes sans raccordement'])}" if tot_r["Recettes sans raccordement"] else None)])
        gain = (sim.groupby(["annee", "Phase"], sort=False)["recettes"].sum() - sans.groupby(["annee", "Phase"], sort=False)["recettes"].sum()).reset_index()
        gain = gain[gain["Phase"] != S.NON_CLASSE].assign(recettes=lambda d: d["recettes"] / 1e6)
        fig = px.bar(gain, x="annee", y="recettes", color="Phase", color_discrete_map=COULEURS,
                     title="Recettes ajoutées par les nouveaux raccordements (millions F CFA)")
        fig.update_xaxes(title=None, type="category"); fig.update_yaxes(title=None)
        st.plotly_chart(fig_(fig, height=340), width="stretch")
        table(ef)
        st.caption(f"Recettes ajoutées sur toute la période : **{m_(sim['recettes'].sum() - sans['recettes'].sum())}**. La première année "
                   "rapporte moins, car les compteurs sont posés au fil des mois. Le coût des raccordements n'est pas déduit.")

# ------------------------------------------------------------------ mois et années
with t_temps:
    pa = S.par_annee(sim)
    section_title("PAR ANNÉE (F CFA)")
    aff = pa.copy(); aff.columns = [str(c) for c in aff.columns]
    aff["Cumul"] = aff.sum(axis=1)
    table(aff.reset_index())
    section_title("PAR MOIS (F CFA)")
    an2 = st.segmented_control("Année affichée", annees, default=annees[0], key="sim_an_mois") or annees[0]
    s2 = sim[sim["annee"] == an2]
    fig = px.bar(s2.assign(recettes=s2["recettes"] / 1e6, m=s2["mois_num"].map(lambda k: MOIS_FR[k - 1])), x="m", y="recettes", color="Phase",
                 color_discrete_map=COULEURS, title=f"Recettes mensuelles simulées en {an2} (millions F CFA)")
    fig.update_xaxes(title=None); fig.update_yaxes(title=None)
    st.plotly_chart(fig_(fig, height=360), width="stretch")
    pm = S.par_mois(s2)
    pm.insert(0, "Mois", [lib_mois(m) for m in pm.index])
    pm["Abonnés"] = s2.groupby("mois")["abonnes"].sum()
    table(pm.reset_index(drop=True))

# ------------------------------------------------------------------ scénarios
with t_scen:
    st.caption("Chaque scénario ajoute ses effets aux hypothèses ci-dessus, nouveaux raccordements compris. Les abonnés en plus sont répartis entre les phases "
               "au prorata de leurs abonnés, dans la limite de leur plafond.")
    defaut = pd.DataFrame({"Scénario": ["Prudent", "Central", "Optimiste"],
                           "Abonnés en plus par mois": [0.0, float(round(rythme / 2, -1)), float(round(rythme, -1))],
                           "Évolution du prix (% par an)": [-3.0, 0.0, 2.0], "Abonnés perdus (% par an)": [3.0, 1.0, 0.0]})
    if "_sim_scen_base" not in st.session_state:
        e = valeur(PAGE, "scenarios")
        st.session_state["_sim_scen_base"] = e if isinstance(e, pd.DataFrame) and list(e.columns) == list(defaut.columns) else defaut
    scen = st.data_editor(st.session_state["_sim_scen_base"], key="sim_scen", width="stretch", hide_index=True, num_rows="dynamic")
    scen = scen.dropna(subset=["Scénario"]).drop_duplicates("Scénario")
    memoriser(PAGE, "scenarios", scen.reset_index(drop=True))
    res = {"Hypothèses saisies": sim}
    for _, r in scen.iterrows():
        res[str(r["Scénario"])] = S.projeter(h, debut, n_mois, **{
            **commun, "evolution_prix": (1 + evo) * (1 + S._num(r["Évolution du prix (% par an)"]) / 100) - 1,
            "departs": min(0.95, 1 - (1 - dep) * (1 - S._num(r["Abonnés perdus (% par an)"]) / 100))},
            ajout_mensuel=S._num(r["Abonnés en plus par mois"]))
    ts = pd.DataFrame({k: v.groupby("annee")["recettes"].sum() for k, v in res.items()})
    coul = {"Hypothèses saisies": GREY, "Prudent": RED, "Central": NAVY, "Optimiste": GREEN}
    fig = go.Figure()
    for i, k in enumerate(ts.columns):
        fig.add_trace(go.Scatter(x=[str(a) for a in ts.index], y=ts[k] / 1e6, name=k, mode="lines+markers",
                                 line=dict(color=coul.get(k, AUTRES[i % len(AUTRES)]), width=3 if k != "Hypothèses saisies" else 2,
                                           dash="dot" if k == "Hypothèses saisies" else "solid")))
    fig.update_layout(title="Recettes annuelles par scénario (millions F CFA)"); fig.update_xaxes(type="category"); fig.update_yaxes(rangemode="tozero")
    st.plotly_chart(fig_(fig, height=380), width="stretch")
    out = ts.T; out.columns = [str(a) for a in out.columns]; out["Cumul"] = out.sum(axis=1)
    out["Abonnés à la fin"] = [v[v["mois"] == v["mois"].max()]["abonnes"].sum() for v in res.values()]
    table(out.rename_axis("Scénario").reset_index())
    cs = st.selectbox("Détail par phase du scénario", list(res), index=min(2, len(res) - 1), key="sim_scen_det")
    d = S.par_annee(res[cs]); d.columns = [str(a) for a in d.columns]
    table(d.reset_index())
    st.caption(f"Valeurs de départ : « Optimiste » reprend la hausse du nombre de clients observée sur un an (≈ {n_(rythme)} par mois), "
               "« Central » la moitié. Les pourcentages sont des exemples à remplacer par les vôtres.")

# ------------------------------------------------------------------ prévision statistique
with t_prev:
    st.caption("Ici, aucune hypothèse d'abonnés ou de prix : l'application prolonge les recettes réelles du Data Center. "
               "Servez-vous-en pour vérifier que votre simulation reste crédible.")
    comp = _methodes(hashlib.sha1(fiables[["mois", "recettes"]].to_csv().encode()).hexdigest(), fiables)
    meilleure = comp.sort_values("Erreur moyenne")["Méthode"].iloc[0]
    q = st.columns([2, 1])
    meth = q[0].selectbox("Méthode", S.METHODES, index=S.METHODES.index(meilleure), key="sim_meth",
                          help="La méthode proposée est celle qui s'est le moins trompée sur le passé.")
    an_fin = int(q[1].number_input("Prévoir jusqu'à", an_debut, an_debut + 4, an_debut, 1, key="sim_fin"))
    prev = S.prevision_historique(fiables, pd.Period(f"{an_fin}-12", "M"), meth, comp)
    cour = int(fiables["annee"].max())
    att = S.atterrissage(fiables, prev, cour)
    prec = hist[hist["annee"] == cour - 1]["recettes"].sum()
    e = comp.set_index("Méthode").loc[meth]
    an_prev = prev.groupby(pd.to_datetime(prev["mois"]).dt.year)["prevision"].sum()
    kpi_row([(f"Total probable {cour}", m_(att["total"]), f"{pc(att['total'] / prec - 1)} sur {cour - 1}" if prec else None),
             (f"dont {att['mois_reels']} mois réels", m_(att["reel"]), None),
             (f"Prévision {an_fin}", m_(an_prev.get(an_fin, np.nan)), None),
             ("Erreur moyenne passée", pc(e["Erreur moyenne"]), None)])
    fig = go.Figure()
    fig.add_trace(go.Scatter(x=list(prev["mois"]) + list(prev["mois"])[::-1], y=list(prev["haut"] / 1e6) + list(prev["bas"] / 1e6)[::-1],
                             fill="toself", fillcolor="rgba(46,92,153,0.15)", line=dict(width=0), name="Plage probable (8 cas sur 10)",
                             hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=fiables["mois"], y=fiables["recettes"] / 1e6, name="Réel", line=dict(color=NAVY, width=2)))
    fig.add_trace(go.Scatter(x=prev["mois"], y=prev["prevision"] / 1e6, name="Prévision", mode="lines", line=dict(color=BLUE, width=2, dash="dash")))
    sm = sim.groupby("mois")["recettes"].sum()
    sm = sm[sm.index <= prev["mois"].max()]
    fig.add_trace(go.Scatter(x=sm.index, y=sm.values / 1e6, name="Votre simulation", mode="lines", line=dict(color=GOLD, width=2)))
    fig.update_layout(title="Recettes mensuelles : réel, prévision et simulation (millions F CFA)"); fig.update_yaxes(rangemode="tozero")
    st.plotly_chart(fig_(fig, height=420), width="stretch")
    cmp_ = pd.DataFrame({"Année": [str(a) for a in an_prev.index if a in annees],
                         "Prévision sur l'historique": [an_prev[a] for a in an_prev.index if a in annees],
                         "Votre simulation": [sim[sim["annee"] == a]["recettes"].sum() for a in an_prev.index if a in annees]})
    if len(cmp_):
        cmp_["Écart (%)"] = cmp_["Votre simulation"] / cmp_["Prévision sur l'historique"] - 1
        table(cmp_)
    st.markdown("**Fiabilité des méthodes** — chacune a dû prévoir 12 mois déjà connus, depuis plusieurs dates passées.")
    table(comp.drop(columns=["_bas", "_haut"]).sort_values("Erreur moyenne"))
    st.caption("Un biais négatif signifie que la méthode a prévu trop bas. Au-delà de 12 mois, l'erreur n'a pas été mesurée : "
               "la plage affichée est alors trop étroite.")
    if len(ecartes):
        st.warning("Mois écartés des moyennes et remplacés par une estimation : "
                   + " ; ".join(f"{r['libelle']} ({f_(r['recettes'])}) — {r['motif']}" for _, r in ecartes.iterrows())
                   + ". Corrigez-les dans la page « Recharges Data Center ».")

# ------------------------------------------------------------------ objectif, sensibilité
with t_cible:
    an3 = st.segmented_control("Année visée", annees, default=annees[0], key="sim_an_cible") or annees[0]
    base3 = float(sim[sim["annee"] == an3]["recettes"].sum())
    # Sans objectif saisi, la proposition suit la simulation (+ 20 %) ; un objectif saisi est conservé.
    propose, saisi = float(round(base3 * 1.2, -6)), float(valeur(PAGE, "cible", 0))
    cible = st.number_input("Objectif de recettes pour l'année (F CFA)", 0.0, 1e12, saisi or propose, 10_000_000.0,
                            key="sim_cible" if saisi else f"sim_cible_{propose:.0f}", format="%.0f",
                            help="Proposition de départ : recettes simulées + 20 %.")
    if cible != (saisi or propose):
        memoriser(PAGE, "cible", cible)
    a = S.pour_atteindre(sim, an3, cible)
    kpi_row([(f"Recettes simulées {an3}", m_(a["base"]), None), ("Objectif", m_(cible), pc(a["facteur"] - 1) if a["base"] else None),
             ("Écart à combler", m_(cible - a["base"]), None)])
    if a["base"] and cible > a["base"]:
        st.markdown(f"Pour atteindre cet objectif, en changeant **un seul** levier :\n"
                    f"- le prix moyen par abonné passe de {f_(a['prix_actuel'])} à **{f_(a['prix'])} par mois** ;\n"
                    f"- ou le nombre moyen d'abonnés sur l'année passe de {n_(a['abonnes_moyen'])} à **{n_(a['abonnes'])}**, "
                    f"soit {n_(a['abonnes'] - a['abonnes_moyen'])} de plus, au même prix moyen.")
    elif a["base"]:
        st.success("La simulation atteint déjà cet objectif.")
    section_title(f"SENSIBILITÉ DES RECETTES {an3} (MILLIONS F CFA)")
    var = [-0.3, -0.2, -0.1, 0, 0.1, 0.2, 0.3]
    z = [[base3 * (1 + x) * (1 + y) / 1e6 for x in var] for y in var]
    e_ = [("inchangé" if v == 0 else f"{v * 100:+.0f} %") for v in var]
    fig = go.Figure(go.Heatmap(z=z, x=e_, y=e_, text=[[n_(v) for v in l] for l in z], texttemplate="%{text}",
                               colorscale=[[0, "#F4F7FB"], [1, BLUE]], showscale=False))
    fig.update_xaxes(title="Prix moyen par abonné", type="category"); fig.update_yaxes(title="Nombre d'abonnés", type="category")
    st.plotly_chart(plotly_base_layout(fig, height=400, legend=False), width="stretch")

    section_title("SI TOUS LES ABONNÉS PRÉVUS ÉTAIENT RACCORDÉS")
    pot = parc[parc["Abonnés prévus"] > 0][["Phase", "Centrales", "kWc", "Abonnés", "Abonnés prévus"]].copy()
    pp = h.drop_duplicates("Phase").set_index("Phase")
    mensuel = pot["Phase"].map(pp["Prix moyen (F/mois)"] * pp["Part qui achète (%)"].fillna(100) / 100).fillna(prix)
    pot["Recettes par an, parc actuel"] = pot["Abonnés"] * mensuel * 12
    pot["Recettes par an, parc prévu"] = pot["Abonnés prévus"] * mensuel * 12
    pot["Recettes supplémentaires"] = pot["Recettes par an, parc prévu"] - pot["Recettes par an, parc actuel"]
    tt = pot.drop(columns="Phase").sum(); tt["Phase"] = "Total"
    table(pd.concat([pot, pd.DataFrame([tt])], ignore_index=True))
    st.caption("Parc prévu = puissance ÷ 0,4 kW par abonné. Ce ratio n'est pas validé techniquement : ne présentez pas ce montant "
               "comme un engagement. Les nouveaux abonnés peuvent aussi acheter moins que les anciens.")

# ------------------------------------------------------------------ méthode, export
with t_meth:
    st.markdown(f"""
**Formule** : abonnés × part qui achète × prix moyen × coefficient du mois. Les nouveaux abonnés paient à partir du mois qui suit leur raccordement.

**Données mesurées**
- Recettes : relevés mensuels du Data Center, {len(fiables)} mois fiables de {lib_mois(fiables['mois'].iloc[0])} à {lib_mois(fiables['mois'].iloc[-1])}.
- Abonnés : {n_(total_parc)} compteurs de l'export Holley, un compteur comptant pour un abonné. La phase est celle de la centrale de rattachement ; pour {n_(n_prefixe)} compteurs non rattachés, elle vient du préfixe du numéro.

**Limites à connaître**
- Les relevés ne séparent pas les phases. Avec un prix unique, la part de chaque phase reflète son nombre d'abonnés, pas ses achats réels.
- Le prix moyen divise des recettes passées par le parc d'aujourd'hui. Si le parc a grandi pendant la période, il est légèrement sous-estimé.
- Une recette n'est pas un bénéfice : les charges d'exploitation ne sont pas déduites.
- Le plafond d'abonnés repose sur 0,4 kW par abonné, une hypothèse non validée.
""")
    if saison:
        st.markdown("**Coefficients des mois** (1 = mois moyen) : "
                    + ", ".join(f"{MOIS_FR[i]} {n_(v, 2)}" for i, v in enumerate(coef)) + ".")
    tampon = io.BytesIO()
    with pd.ExcelWriter(tampon, engine="openpyxl") as w:
        hx = h.copy(); hx["Mise en service"] = pd.to_datetime(hx["Mise en service"]).dt.strftime("%m/%Y")
        hx.to_excel(w, sheet_name="Hypothèses", index=False)
        pd.DataFrame({"Réglage": ["Prix moyen général (F/mois)", "Évolution du prix par an", "Abonnés perdus par an", "Tarif (F/kWh)",
                                  "Changement de tarif", "Date du changement", "Baisse de consommation", "Saisons prises en compte"],
                      "Valeur": [prix, evo, dep, tarif, hausse, d_tarif.strftime("%d/%m/%Y"), baisse, "Oui" if saison else "Non"]}
                     ).to_excel(w, sheet_name="Réglages", index=False)
        S.effet_raccordements(sim, sans, annees[-1]).round(0).to_excel(w, sheet_name=f"Raccordements à fin {annees[-1]}", index=False)
        S.par_annee(sim).round(0).reset_index().to_excel(w, sheet_name="Par année", index=False)
        pmx = S.par_mois(sim).round(0); pmx.insert(0, "Mois", [lib_mois(m) for m in pmx.index])
        pmx.to_excel(w, sheet_name="Par mois", index=False)
        out.round(0).rename_axis("Scénario").reset_index().to_excel(w, sheet_name="Scénarios", index=False)
        prev.assign(mois=[lib_mois(m) for m in prev["mois"]]).round(0).to_excel(w, sheet_name="Prévision historique", index=False)
        for ws in w.book.worksheets:
            for col in ws.columns:
                ws.column_dimensions[col[0].column_letter].width = min(45, 3 + max(len(str(x.value or "")) for x in col))
                for x in col[1:]:
                    if isinstance(x.value, (int, float)) and abs(x.value) >= 1000:
                        x.number_format = "#,##0"
            ws.freeze_panes = "B2"
    st.download_button("⬇️ Télécharger la simulation (Excel)", tampon.getvalue(), f"simulation_recettes_AER_{an_debut}.xlsx",
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")

render_sidebar_footer("")
