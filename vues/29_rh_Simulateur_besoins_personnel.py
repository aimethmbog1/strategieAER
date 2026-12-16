"""Simulateur des besoins en personnel : combien d'agents faut-il, quand les recruter, et à quel coût.

Complète l'onglet « Simulation de recrutement » de la page Masse salariale, qui chiffre des profils déjà choisis.
Aucun nom d'agent n'est affiché ici."""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from utils import simulateur_rh as H
from utils.qualite import bandeau
from utils.auth import ROLES_PAIE, auth_desactivee, require_role, role
from utils.data import AMBER, BLUE, GOLD, GREEN, GREY, NAVY, RED
from utils.loader import get_data
from utils.paie import calculer_masse, get_registre, parametres_session, vers_excel
from utils.parametres import memoriser, valeur
from utils.personnel import get_effective_roster
from utils.ui import PAGE_ICON, inject_base_style, kpi_row, plotly_base_layout, render_sidebar_footer, section_title

st.set_page_config(page_title="Besoins en personnel — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()
if not auth_desactivee():
    require_role(ROLES_PAIE | {"sdmse"}, "le simulateur des besoins en personnel")
PAGE = "simulateur_rh"
COULEURS = [NAVY, GOLD, GREEN, BLUE, AMBER, "#7A5C61", GREY]


def n_(x, d=0) -> str:
    return "—" if x is None or pd.isna(x) else f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def m_(x) -> str:
    return "—" if x is None or pd.isna(x) else n_(x / 1e6, 1) + " M"


def pc(x, d=1) -> str:
    return "—" if x is None or pd.isna(x) else n_(x * 100, d) + " %"


def table(df: pd.DataFrame, **kw):
    df, cfg = df.copy(), {}
    for c in df.columns:
        if str(c).startswith(("Part", "Couverture")):
            cfg[c] = st.column_config.NumberColumn(format="percent")
        elif pd.api.types.is_numeric_dtype(df[c]):
            if c not in ("Sites par agent",):
                df[c] = df[c].round(0)
            cfg[c] = st.column_config.NumberColumn(format="localized")
    st.dataframe(df, width="stretch", hide_index=True, column_config=cfg, **kw)


def fig_(fig, **kw):
    fig = plotly_base_layout(fig, **kw)
    fig.update_layout(legend=dict(orientation="h", yanchor="top", y=-0.12, xanchor="left", x=0, title_text=""))
    fig.update_xaxes(title=None); fig.update_yaxes(title=None)
    return fig


data = get_data()
if data is None or data.equipes_rows is None or data.equipes_rows.empty or data.antennes_detail is None:
    st.info("Le classeur de données (équipes et antennes) est nécessaire pour lancer la simulation.")
    st.stop()
equipes, pool = get_effective_roster(data.equipes_rows, data.unassigned)
pres, n_equipes = H.effectif_present(equipes, pool)
sites0 = pd.to_numeric(data.antennes_detail.set_index("Antenne")["Nb sites"], errors="coerce").fillna(0)

st.title("🧑‍🔧 Simulateur des besoins en personnel")
bandeau("besoins_rh")
st.caption("Combien d'agents faut-il, combien en manque-t-il, quand les recruter et combien cela coûte. Les effectifs viennent "
           "du registre du personnel, les salaires du moteur de paie de l'application.")

# ----------------------------------------------------------------------------- hypothèses
section_title("1. PÉRIODE ET NOMBRE D'ÉQUIPES DE TERRAIN")
c = st.columns(4)
suivante = pd.Timestamp.today().year + 1
an0 = int(c[0].number_input("Première année", suivante - 1, suivante + 10, suivante, 1, key="rh_an"))
n_ans = int(c[1].number_input("Nombre d'années", 1, 10, int(valeur(PAGE, "n_ans", 5)), 1, key="rh_nans"))
memoriser(PAGE, "n_ans", n_ans)
annees = [an0 + k for k in range(n_ans)]
MODES = {"actuel": f"Garder les {n_equipes} équipes actuelles", "sites": "Calculer selon le nombre de sites"}
mode = c[2].radio("Nombre d'équipes", list(MODES), format_func=MODES.get, key="rh_mode",
                  index=list(MODES).index(valeur(PAGE, "mode", "actuel")))
memoriser(PAGE, "mode", mode)
if mode == "actuel":
    ajout_eq = int(c[3].number_input("Équipes à créer par an", 0, 50, int(valeur(PAGE, "ajout_eq", 0)), 1, key="rh_ajout_eq"))
    memoriser(PAGE, "ajout_eq", ajout_eq)
    sites_eq = float(sites0.sum() / n_equipes) if n_equipes else 0.0
else:
    ajout_eq = 0
    sites_eq = float(c[3].number_input("Sites par équipe", 1, 500, int(valeur(PAGE, "sites_eq", 31)), 1, key="rh_sites_eq",
                                       help=f"Aujourd'hui : environ {sites0.sum() / max(n_equipes, 1):.0f} sites par équipe ({sites0.sum():.0f} sites, {n_equipes} équipes)."))
    memoriser(PAGE, "sites_eq", int(sites_eq))
c = st.columns(4)
nv_sites = int(c[0].number_input("Nouveaux sites par an", 0, 1000, int(valeur(PAGE, "nv_sites", 0)), 5, key="rh_nv_sites",
                                 help="Ajoutés chaque année à partir de la deuxième, répartis entre les antennes selon leur taille."))
jours = int(c[1].number_input("Jours de terrain par équipe et par mois", 1, 26, int(valeur(PAGE, "jours", 12)), 1, key="rh_jours"))
par_jour = float(c[2].number_input("Sites visités par jour de terrain", 0.1, 10.0, float(valeur(PAGE, "par_jour", 1.0)), 0.25, key="rh_par_jour"))
for k, v in (("nv_sites", nv_sites), ("jours", jours), ("par_jour", par_jour)):
    memoriser(PAGE, k, v)

sites_an = {a: sites0 * (1 + nv_sites * i / sites0.sum()) if sites0.sum() else sites0 for i, a in enumerate(annees)}
eq_an = {a: n_equipes + ajout_eq * i if mode == "actuel" else int(H.equipes_selon_sites(sites_an[a], sites_eq).sum())
         for i, a in enumerate(annees)}
visites = {a: eq_an[a] * jours * 12 * par_jour / sites_an[a].sum() if sites_an[a].sum() else 0 for a in annees}
c[3].metric(f"Visites possibles par site en {an0}", n_(visites[an0], 1) + " / an")
st.caption(f"{n_(sites0.sum())} sites et {n_equipes} équipes aujourd'hui. Les jours de terrain et le nombre de sites par jour sont des "
           "hypothèses : remplacez-les par vos chiffres.")

section_title("2. RÈGLES DE DIMENSIONNEMENT PAR PROFIL")
CLE = "_rh_normes_base"
if CLE not in st.session_state:
    e = valeur(PAGE, "normes")
    st.session_state[CLE] = e[H.COL_NORMES] if isinstance(e, pd.DataFrame) and set(H.COL_NORMES) <= set(e.columns) else H.normes_defaut()
num = lambda lib, aide=None, pas=1: st.column_config.NumberColumn(lib, min_value=0, step=pas, help=aide, width=78)  # noqa: E731
normes = st.data_editor(
    st.session_state[CLE], key=f"rh_normes_{st.session_state.get('_rh_version', 0)}", width="stretch", hide_index=True, num_rows="dynamic",
    column_config={
        "Profil": st.column_config.TextColumn(required=True, width=230), "Compter": st.column_config.CheckboxColumn("Compter", default=True, width=70),
        "Par équipe": num("/équipe", "Agents par équipe de terrain"), "Par antenne": num("/antenne", "Agents fixes par antenne"),
        "1 agent pour N sites": num("Sites", "Un agent pour ce nombre de sites, dans chaque antenne"), "1 agent pour N abonnés": num("Abonnés", "Un agent pour ce nombre d'abonnés", pas=100),
        "Déjà présents": num("Présents", "Pour les trois profils de terrain, laissez vide : le nombre vient du registre du personnel."),
        "Catégorie": st.column_config.NumberColumn(min_value=1, max_value=12, step=1, required=True, default=7, width=78),
        "Palier": st.column_config.SelectboxColumn(options=["Aucun", "P1", "P2", "P3"], required=True, default="Aucun", width=78)})
normes = normes[normes["Profil"].notna() & (normes["Profil"].astype(str).str.strip() != "")].copy()
normes["Profil"] = normes["Profil"].astype(str).str.strip()
normes["Compter"] = normes["Compter"].fillna(False).astype(bool)
memoriser(PAGE, "normes", normes.reset_index(drop=True))
normes = normes.drop_duplicates("Profil").reset_index(drop=True)
b1, b2 = st.columns([1, 3])
if b1.button("↺ Revenir aux règles de départ", width="stretch"):
    st.session_state[CLE] = H.normes_defaut()
    st.session_state["_rh_version"] = st.session_state.get("_rh_version", 0) + 1
    st.rerun()
b2.caption("Équipe de terrain : 1 ingénieur + 2 techniciens + 1 chauffeur, la règle de votre classeur. Les autres profils ne sont pas "
           "comptés au départ : leur règle n'est pas validée et leur effectif présent n'est pas connu. Cochez « Compter » et "
           "renseignez « Présents » pour les ajouter. Colonnes « Sites » et « Abonnés » : un agent pour ce nombre.")

section_title("3. RECRUTEMENT")
c = st.columns(4)
etal = int(c[0].number_input("Combler le manque en (années)", 1, 10, int(valeur(PAGE, "etal", 3)), 1, key="rh_etal"))
mois = int(c[1].selectbox("Mois d'embauche", range(1, 13), index=int(valeur(PAGE, "mois", 1)) - 1, key="rh_mois",
                          format_func=lambda k: ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre",
                                                 "octobre", "novembre", "décembre"][k - 1]))
dep = float(c[2].number_input("Départs (% par an)", 0.0, 50.0, float(valeur(PAGE, "dep", 0.0)), 0.5, key="rh_dep",
                              help="Retraites, démissions, mutations. L'application ne connaît pas les âges : c'est à vous d'estimer.")) / 100
entree = float(c[3].number_input("Coût d'entrée par recrue (F CFA)", 0.0, 1e8, float(valeur(PAGE, "entree", 0.0)), 50_000.0, format="%.0f",
                                 key="rh_entree", help="Équipement, formation, installation. Payé une fois."))
c = st.columns(3)
avec_pool = c[0].toggle("Affecter d'abord le personnel non affecté", bool(valeur(PAGE, "pool", True)), key="rh_pool",
                        help="Ingénieurs, techniciens et chauffeurs du registre qui ne sont dans aucune équipe.")
t13 = c[1].toggle("Compter le 13e mois", bool(valeur(PAGE, "t13", True)), key="rh_t13")
manuel = c[2].toggle("Saisir moi-même le plan", bool(valeur(PAGE, "manuel", False)), key="rh_manuel")
for k, v in (("etal", etal), ("mois", mois), ("dep", dep * 100), ("entree", entree), ("pool", avec_pool), ("t13", t13), ("manuel", manuel)):
    memoriser(PAGE, k, v)

# ----------------------------------------------------------------------------- calcul
simu = valeur("simulateur_recettes", "resultat", {}) or {}
ab0 = float(next((v["abonnes"] for a, v in sorted(simu.items())), 36331))
abonnes = {a: float(simu.get(str(a), {}).get("abonnes", ab0)) for a in annees}
pt = pres.set_index("Profil")
presents = {}
for _, r in normes.iterrows():
    p, s = r["Profil"], pd.to_numeric(r["Déjà présents"], errors="coerce")
    presents[p] = float(s) if pd.notna(s) else float(pt.at[p, "En équipe"] + (pt.at[p, "Non affectés"] if avec_pool else 0)) if p in pt.index else 0.0
presents = pd.Series(presents, dtype=float)
besoins = {a: H.besoin(normes, eq_an[a], sites_an[a], abonnes[a]) for a in annees}
if besoins[an0].empty or sum(b.sum() for b in besoins.values()) == 0:
    st.info("Cochez « Compter » pour au moins un profil avec une règle de dimensionnement.")
    render_sidebar_footer(data.generated_on)
    st.stop()

saisi = None
if manuel:
    profs = list(besoins[an0].index)
    auto = H.planifier(besoins, presents, etalement=etal, departs=dep)
    k_ed = f"_rh_plan_{an0}_{n_ans}_{'|'.join(profs)}"
    if k_ed not in st.session_state:
        enr = valeur(PAGE, "plan", {}) or {}
        prop = auto.set_index(["Profil", "Année"])["Recrutements"]
        st.session_state[k_ed] = pd.DataFrame([{"Profil": p, **{str(a): int(enr.get(f"{p}|{a}", prop[(p, a)])) for a in annees}} for p in profs])
    st.caption("Nombre d'agents à recruter chaque année. Le tableau part de la proposition calculée.")
    saisi = st.data_editor(st.session_state[k_ed], key=k_ed + "_ed", width="stretch", hide_index=True, disabled=["Profil"],
                           column_config={str(a): st.column_config.NumberColumn(min_value=0, step=1) for a in annees})
    memoriser(PAGE, "plan", {f"{r['Profil']}|{a}": int(H._n(r[str(a)])) for _, r in saisi.iterrows() for a in annees})

P = parametres_session()
P["OPTIONS"].update(valeur("paie", "options", {}) or {})  # mêmes réglages que la page Masse salariale
P["PATRONAL"]["at"] = float(valeur("paie", "taux_at", P["PATRONAL"]["at"]))
plan = H.planifier(besoins, presents, etalement=etal, departs=dep, saisi=saisi)
cout, exclus = H.cout_plan(plan, normes, P, mois_embauche=mois, treizieme=t13, cout_entree=entree)
par_an = plan.groupby("Année")[["Début d'année", "Départs", "Recrutements", "Fin d'année", "Besoin", "Manque", "Au-dessus du besoin"]].sum()
c_an = cout.groupby("Année")[["Salaires et charges", "13e mois", "Entrée (équipement, formation)", "Économie des départs", "Coût net"]].sum()
if len(exclus):
    st.warning("Profils non chiffrés : " + " ; ".join(f"{r['Profil']} ({r['Motif']})" for _, r in exclus.iterrows()))

t_bes, t_plan, t_cout, t_sens, t_meth = st.tabs(["👥 Besoin et manque", "🗓️ Plan de recrutement", "💰 Coût et recettes",
                                                 "🎚️ Sites par équipe", "ℹ️ Méthode et export"])

# ------------------------------------------------------------------ besoin et manque
with t_bes:
    b = besoins[an0]
    ec = pd.DataFrame({"Profil": b.index, "Besoin": b.values, "Présents": [int(round(presents[p])) for p in b.index]})
    ec["Manque"] = (ec["Besoin"] - ec["Présents"]).clip(lower=0)
    ec["Couverture"] = (ec["Présents"] / ec["Besoin"].where(ec["Besoin"] > 0)).clip(upper=1)
    kpi_row([(f"Équipes de terrain {an0}", n_(eq_an[an0]), None), ("Agents nécessaires", n_(ec["Besoin"].sum()), None),
             ("Agents présents", n_(ec["Présents"].sum()), None), ("Agents à recruter", n_(ec["Manque"].sum()), None)])
    fig = go.Figure([go.Bar(x=ec["Profil"], y=ec[["Présents", "Besoin"]].min(axis=1), name="Présents", marker_color=NAVY),
                     go.Bar(x=ec["Profil"], y=ec["Manque"], name="Manque", marker_color=RED, text=ec["Manque"].map(lambda v: f"−{v}" if v else ""),
                            textposition="inside")])
    fig.update_layout(barmode="stack", title=f"Effectif nécessaire par profil en {an0} (agents)")
    st.plotly_chart(fig_(fig, height=340), width="stretch")
    table(ec)
    libres = int(pres["Non affectés"].sum())
    st.caption((f"{libres} agents de profil terrain ne sont dans aucune équipe ; ils sont comptés comme présents, à condition de pouvoir être "
                "mutés. " if avec_pool else f"{libres} agents de profil terrain non affectés ne sont pas comptés. ")
               + "Les agents classés « personnel additionnel » et les postes de direction ne sont pas comptés.")
    if mode == "sites":
        section_title(f"ÉQUIPES NÉCESSAIRES PAR ANTENNE EN {an0}")
        q = H.equipes_selon_sites(sites_an[an0], sites_eq)
        table(pd.DataFrame({"Antenne": q.index, "Sites": sites_an[an0].values, "Équipes nécessaires": q.values}))
        st.caption("Le découpage des antennes solaires diffère de celui du fichier du personnel : le manque se lit au niveau national, pas "
                   "antenne par antenne, tant que l'AER n'a pas validé une correspondance entre les deux.")
    else:
        section_title("POSTES À POURVOIR PAR ANTENNE (FICHIER DU PERSONNEL)")
        e = equipes.assign(Profil=equipes["Rôle"].map(H._profil)).dropna(subset=["Profil"])
        vac = e[(e["Statut"] != "OK") | (e["Nom"].astype(str).str.strip() == H.MANQUANT)]
        t = pd.DataFrame({"Postes": e.groupby("Antenne").size()})
        for p in H.PROFILS_TERRAIN:
            t[f"{p} manquant"] = vac[vac["Profil"] == p].groupby("Antenne").size()
        t = t.fillna(0).astype(int)
        t["Total à pourvoir"] = t.filter(like="manquant").sum(axis=1)
        table(t.sort_values("Total à pourvoir", ascending=False).reset_index())
        st.caption("Avant affectation du personnel disponible.")

# ------------------------------------------------------------------ plan
with t_plan:
    kpi_row([("Recrutements sur la période", n_(par_an["Recrutements"].sum()), None), ("Départs estimés", n_(par_an["Départs"].sum()), None),
             (f"Effectif fin {annees[-1]}", n_(par_an["Fin d'année"].iloc[-1]), None),
             (f"Manque restant fin {annees[-1]}", n_(par_an["Manque"].iloc[-1]), None)])
    x = plan.copy(); x["Année"] = x["Année"].astype(str)
    g1, g2 = st.columns(2)
    with g1:
        fig = px.bar(x, x="Année", y="Recrutements", color="Profil", color_discrete_sequence=COULEURS, title="Recrutements par année (agents)")
        fig.update_xaxes(type="category")
        st.plotly_chart(fig_(fig, height=340), width="stretch")
    with g2:
        xa = [str(a) for a in par_an.index]
        fig = go.Figure([go.Bar(x=xa, y=par_an["Fin d'année"], name="Effectif en fin d'année", marker_color=NAVY),
                         go.Scatter(x=xa, y=par_an["Besoin"], name="Besoin", mode="lines+markers", line=dict(color=RED, width=2, dash="dash"))])
        fig.update_layout(title="Effectif et besoin (agents)"); fig.update_xaxes(type="category")
        st.plotly_chart(fig_(fig, height=340), width="stretch")
    piv = plan.pivot_table(index="Profil", columns="Année", values="Recrutements", aggfunc="sum", sort=False)
    piv.columns = [str(a) for a in piv.columns]
    piv["Total"] = piv.sum(axis=1); piv.loc["Total"] = piv.sum()
    section_title("AGENTS À RECRUTER"); table(piv.reset_index())
    section_title("ÉVOLUTION DE L'EFFECTIF"); aff = par_an.reset_index(); aff["Année"] = aff["Année"].astype(str); table(aff)

# ------------------------------------------------------------------ coût
with t_cout:
    regime = float(c_an["Coût net"].iloc[-1])
    kpi_row([(f"Coût net {an0}", m_(c_an["Coût net"].iloc[0]), None), (f"Coût net {annees[-1]}", m_(regime), None),
             ("Cumul sur la période", m_(c_an["Coût net"].sum()), None)])
    st.caption("Millions de F CFA. Coût employeur des recrues (salaires, indemnités, charges patronales), moins les salaires des agents partis. "
               "Le personnel déjà en place n'est pas compris.")
    cx = cout.assign(**{"Année": cout["Année"].astype(str), "v": (cout["Coût net"] + 0) / 1e6})
    fig = px.bar(cx, x="Année", y="v", color="Profil", color_discrete_sequence=COULEURS, title="Coût net des recrutements par année (millions F CFA)")
    fig.update_xaxes(type="category")
    st.plotly_chart(fig_(fig, height=340), width="stretch")
    aff = c_an.reset_index(); aff["Année"] = aff["Année"].astype(str); table(aff)

    section_title("COMPARAISON AVEC LES RECETTES")
    comp = pd.DataFrame({"Année": [str(a) for a in annees if str(a) in simu],
                         "Recettes simulées": [simu[str(a)]["recettes"] for a in annees if str(a) in simu],
                         "Coût net des recrutements": [c_an.at[a, "Coût net"] for a in annees if str(a) in simu]})
    if comp.empty:
        st.info("Ouvrez une fois la page « Simulateur de recettes par phase » : ses résultats s'afficheront ici pour comparaison.")
    else:
        comp["Part des recettes"] = comp["Coût net des recrutements"] / comp["Recettes simulées"].where(comp["Recettes simulées"] > 0)
        table(comp)
        st.caption("Les recettes viennent de votre dernière simulation dans « Simulateur de recettes par phase ». Cette part ne couvre que les "
                   "nouvelles embauches : elle ne dit pas si les recettes paient l'ensemble des charges de l'AER.")
    section_title("COÛT D'UN AGENT PAR PROFIL (ÉCHELON A, APRÈS ESSAI)")
    u = []
    for _, r in normes.iterrows():
        try:
            k = H.cout_agent(r["Catégorie"], r["Palier"], P, t13)
            u.append({"Profil": r["Profil"], "Catégorie": int(r["Catégorie"]), "Palier": r["Palier"], "Net mensuel": k["net"],
                      "Coût employeur mensuel": k["mois"], "Coût employeur annuel": k["an"]})
        except Exception:  # noqa: BLE001
            pass
    table(pd.DataFrame(u))
    if auth_desactivee() or role() in ROLES_PAIE:
        res, ex_ = calculer_masse(get_registre(equipes, pool), P)
        if res.empty:
            st.caption("Masse salariale actuelle : inconnue ici, car les catégories et échelons ne sont pas saisis dans le registre de paie "
                       "(page « Masse salariale »).")
        else:
            act = res["Coût employeur"].sum() * 12
            st.caption(f"Masse salariale actuelle, d'après les {len(res)} agents complets du registre de paie : {m_(act)} par an hors 13e mois "
                       f"({len(ex_)} agents incomplets non comptés). Le plan l'augmenterait de {pc(regime / act)} en {annees[-1]}.")

# ------------------------------------------------------------------ sensibilité
with t_sens:
    st.caption(f"Que se passe-t-il si l'on confie moins de sites à chaque équipe ? Calcul pour {an0}, antenne par antenne, avec au moins une "
               "équipe par antenne.")
    tr = sorted({15, 20, 25, 31, 40, 50} | ({int(sites_eq)} if mode == "sites" else set()))
    se = H.sensibilite(normes, sites_an[an0], abonnes[an0], presents, P, tr, t13)
    se.insert(2, "Visites par site et par an", se["Équipes"] * jours * 12 * par_jour / sites_an[an0].sum())
    se["Coût annuel des postes à pourvoir"] = se["Coût annuel des postes à pourvoir"].round(0)
    fig = go.Figure(go.Bar(x=[str(v) for v in se["Sites par équipe"]], y=se["À recruter"], marker_color=BLUE, text=se["À recruter"]))
    fig.update_layout(title="Agents à recruter selon le nombre de sites par équipe"); fig.update_xaxes(type="category")
    st.plotly_chart(fig_(fig, height=320, legend=False), width="stretch")
    st.dataframe(se, width="stretch", hide_index=True, column_config={
        "Visites par site et par an": st.column_config.NumberColumn(format="%.1f"),
        "Coût annuel des postes à pourvoir": st.column_config.NumberColumn(format="localized")})
    st.caption("Les petites antennes gardent une équipe entière même avec peu de sites : c'est pourquoi 31 sites par équipe donne plus "
               f"d'équipes que les {n_equipes} actuelles.")

# ------------------------------------------------------------------ méthode
with t_meth:
    st.markdown(f"""
**Besoin** = agents par équipe × équipes + agents par antenne × antennes + agents selon le nombre de sites et d'abonnés, arrondi à l'agent supérieur.

**Recrutement** = le manque, partagé sur {etal} an{'s' if etal > 1 else ''}. Les départs ont lieu en début d'année et sont remplacés.

**Coût** = moteur de paie de l'application (Statut du personnel) : échelon A à l'embauche, salaire de base seul pendant l'essai, avancement d'un échelon tous les 24 mois{', 13e mois compris' if t13 else ', sans 13e mois'}.

**Limites à connaître**
- La règle « 1 + 2 + 1 » vient de votre classeur. Le nombre de sites par équipe et les règles des autres profils sont des propositions, pas des normes validées par l'AER.
- Les catégories par profil (ingénieur 10, technicien 7, chauffeur 3…) sont des hypothèses, à confirmer avec la DRH.
- Les 499 sites sont tous comptés, même ceux qui ne fonctionnent pas encore.
- Les véhicules, missions et logements ne sont pas chiffrés. Chaque nouvelle équipe demande aussi un véhicule.
- L'onglet « Simulation de recrutement » de la page Masse salariale ne compte pas le 13e mois : son total sera plus bas pour les mêmes embauches.
""")
    hyp = pd.DataFrame({"Réglage": ["Nombre d'équipes", "Sites par équipe", "Équipes à créer par an", "Nouveaux sites par an",
                                    "Années pour combler le manque", "Mois d'embauche", "Départs par an", "Coût d'entrée par recrue",
                                    "Personnel non affecté compté", "13e mois compté"],
                        "Valeur": [MODES[mode], round(sites_eq, 1), ajout_eq, nv_sites, etal, mois, dep, entree,
                                   "Oui" if avec_pool else "Non", "Oui" if t13 else "Non"]})
    hyp["Valeur"] = hyp["Valeur"].astype(str)
    st.download_button("⬇️ Télécharger la simulation (Excel)",
                       vers_excel({"Réglages": hyp, "Règles par profil": normes, "Besoin et manque": ec, "Plan par année": plan,
                                   "Coût par année": c_an.round(0).reset_index(), "Coût par profil": cout.round(0), "Sites par équipe": se.round(1)}),
                       f"simulation_personnel_AER_{an0}.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", type="primary")

render_sidebar_footer(data.generated_on)
