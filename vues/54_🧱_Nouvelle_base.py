"""Étape 1 de l'architecture cible : sites, lieux et antennes copiés dans la nouvelle base, comparés, et lieux à trancher."""
import pandas as pd
import streamlit as st

from cible import base as B
from cible import referentiel as RC
from utils import organisation as O
from utils.auth import peut_modifier, require_role, utilisateur
from utils.loader import get_data
from utils.tableau import tableau
from utils.ui import PAGE_ICON, inject_base_style, kpi_row, render_sidebar_footer, section_title

st.set_page_config(page_title="Nouvelle base — AER", page_icon=PAGE_ICON, layout="wide")
inject_base_style()
require_role({"admin", "sdmse"}, "la nouvelle base")
data = get_data(brut=True)
if data is None or data.sites is None or data.sites.empty:
    st.stop()

st.title("🧱 Nouvelle base — sites, lieux et antennes")
st.caption("Première étape du passage à une base où chaque information n'existe qu'une fois. Les autres pages continuent de lire les données actuelles : "
           "rien ne change pour les utilisateurs tant que la bascule n'est pas décidée.")
edition, moi = peut_modifier(), (utilisateur() or {}).get("nom", "")
if st.session_state.get("_nb_ok"):
    st.success(st.session_state.pop("_nb_ok"))

if not B.disponible():
    st.info("Cette étape demande une base PostgreSQL. L'application utilise ici un fichier local : rien à faire.")
    render_sidebar_footer(data.generated_on)
    st.stop()


def agir(fn, message: str) -> None:
    try:
        r = fn()
    except Exception as exc:  # noqa: BLE001
        st.error(f"Rien n'a été modifié : {getattr(exc, 'orig', exc)}")
        return
    st.session_state["_nb_ok"] = message(r) if callable(message) else message
    st.rerun()


e = O.lire(data.equipes_rows, data.unassigned)


def _s(n: int) -> str:
    return f"{n} site" + ("s" if n > 1 else "")


def copier() -> dict:
    B.migrer()
    bilan = RC.synchroniser(data.sites, e, moi)
    RC.noter_comparaison(RC.comparer(data.sites, e)[0], moi)
    return bilan


def resume(b: dict) -> str:
    return "Copie terminée : " + (", ".join(f"{v} {k}" for k, v in b.items() if v) or "rien n'avait changé") + "."


if not B.creee():
    st.info("La nouvelle base n'est pas encore créée. La création ajoute des tables à côté des données actuelles, sans les modifier. Téléchargez d'abord une sauvegarde (Administration).")
    if st.button("🧱 Créer et remplir la nouvelle base", type="primary", disabled=not edition):
        agir(copier, resume)
    render_sidebar_footer(data.generated_on)
    st.stop()

controles, ecarts = RC.comparer(data.sites, e)
if edition:
    RC.noter_comparaison(controles, moi)
p, decisions = RC.preparation(), RC.a_trancher()
n_dec = len(decisions["noms"]) + len(decisions["paires"]) + len(decisions["doubles"])
kpi_row([("Contrôles identiques", f"{int((controles['Écarts'] == 0).sum())} / {len(controles)}", None), ("Écarts", str(int(controles["Écarts"].sum())), None),
         ("Jours écoulés sans écart", f"{p['ecoules']} / {RC.JOURS_REQUIS}", f"{p['jours']} jour(s) contrôlé(s)"), ("Lieux à trancher", str(n_dec), None)])

t1, t2, t3 = st.tabs(["🔁 Comparaison", "📍 Lieux à trancher", "🕰️ Antennes dans le temps"], key="nb_onglet", on_change="rerun")
with t1:
    if p["pret"]:
        st.success("Les deux bases concordent depuis assez longtemps : la bascule des pages peut être préparée.")
    elif ecarts.empty:
        st.info(f"Les deux bases concordent. Avant de basculer, il faut {RC.JOURS_REQUIS} jours sans écart, avec un contrôle fait au moins 3 jours différents. Ouvrir cette page suffit à faire le contrôle du jour.")
    else:
        st.warning("Les données actuelles ont changé depuis la dernière copie. Mettez la nouvelle base à jour ; si l'écart reste après la copie, signalez-le.")
    if st.button("🔁 Mettre à jour la nouvelle base", type="primary", disabled=not edition):
        agir(copier, resume)
    st.dataframe(controles, width="stretch", hide_index=True, height=38 + 35 * len(controles),
                 column_config={c: st.column_config.NumberColumn(format="localized") for c in ("Application", "Nouvelle base")})
    if not ecarts.empty:
        tableau(ecarts, "nb_ecarts", "Écarts site par site", "AER_ecarts_nouvelle_base", filtres=["Champ"], unite="écart(s)")
    with st.expander("Historique des contrôles"):
        st.dataframe(RC.historique(), width="stretch", hide_index=True, column_config={"Le": st.column_config.DatetimeColumn(format="DD/MM/YYYY HH:mm")})
with t2:
    st.caption("L'application propose, vous décidez. Vos choix sont enregistrés dans la nouvelle base et dans son journal ; ils apparaîtront dans les autres pages au moment de la bascule.")
    if not n_dec:
        st.success("Tout est tranché.")
    if decisions["paires"]:
        section_title(f"NOMS PRESQUE IDENTIQUES ({len(decisions['paires'])})")
        for x, y in decisions["paires"]:
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([2.4, 1.2, 1.2, 1.1], vertical_alignment="center")
                c1.markdown(f"**{x['nom']}** ({_s(x['sites'])}) et **{y['nom']}** ({_s(y['sites'])})  \n{x['departement']}, {x['region']}")
                for c, g, a in ((c2, x, y), (c3, y, x)):
                    if c.button(f"Même lieu : {g['nom']}", key=f"nb_m_{g['id']}_{a['id']}", width="stretch", disabled=not edition):
                        agir(lambda g=g, a=a: RC.meme_lieu(g["id"], a["id"], moi), f"{a['nom']} et {g['nom']} réunis sous « {g['nom']} ».")
                if c4.button("Lieux différents", key=f"nb_d_{x['id']}_{y['id']}", width="stretch", disabled=not edition):
                    agir(lambda x=x, y=y: RC.lieux_differents(x["id"], y["id"], moi), f"{x['nom']} et {y['nom']} restent deux lieux distincts.")
    if decisions["noms"]:
        section_title(f"ORTHOGRAPHE À CHOISIR ({len(decisions['noms'])})")
        st.caption("Ces noms ne diffèrent que par un accent, un tiret, une espace ou une majuscule. Vérifiez la colonne « Nom à retenir », corrigez-la au besoin, puis validez.")
        base = pd.DataFrame([{"Valider": False, "Niveau": x["niveau"], "Région": x["region"], "Département": x["departement"] or x["nom"], "Orthographes trouvées": ", ".join(x["variantes"]),
                              "Nom à retenir": x["nom"], "Sites": x["sites"], "_id": x["id"]} for x in decisions["noms"]])
        with st.form("nb_noms"):
            tout = st.checkbox("Valider toutes les lignes")
            ed = st.data_editor(base.drop(columns="_id"), hide_index=True, width="stretch", height=38 + 35 * len(base), disabled=["Niveau", "Région", "Département", "Orthographes trouvées", "Sites"], key=f"nb_ed_{len(base)}")
            if st.form_submit_button("✅ Enregistrer les noms validés", type="primary", disabled=not edition):
                choix = [(r["Niveau"], int(i), r["Nom à retenir"]) for (_, r), i in zip(ed.iterrows(), base["_id"]) if tout or r["Valider"]]
                if not choix:
                    st.error("Cochez au moins une ligne.")
                else:
                    agir(lambda: [RC.retenir_nom(n, i, v, moi) for n, i, v in choix], f"{len(choix)} nom(s) enregistré(s).")
    if decisions["doubles"]:
        section_title(f"MÊME ARRONDISSEMENT DANS DEUX DÉPARTEMENTS ({len(decisions['doubles'])})")
        st.caption("Un arrondissement n'appartient qu'à un département : l'un des deux est sans doute une erreur de saisie. La correction se fait dans le classeur du parc solaire.")
        st.dataframe(pd.DataFrame([{"Région": g[0]["region"], "Arrondissement": g[0]["nom"], "Départements trouvés": ", ".join(f"{x['departement']} ({_s(x['sites'])})" for x in g)} for g in decisions["doubles"]]), width="stretch", hide_index=True)
with t3:
    st.dataframe(RC.lire_decoupages(), width="stretch", hide_index=True, column_config={c: st.column_config.DateColumn(format="DD/MM/YYYY") for c in ("Du", "Au")})
    jour = st.date_input("Antennes en vigueur le", pd.Timestamp.now(tz="Africa/Douala").date(), format="DD/MM/YYYY", key="nb_jour")
    g = RC.lire_sites(jour).groupby("Antenne proposée")["Puissance (kWc)"].agg(["size", "sum"]).reset_index()
    g.columns = ["Antenne", "Sites", "Puissance (kWc)"]
    tableau(g, "nb_ant", f"Antennes au {pd.Timestamp(jour):%d/%m/%Y}", "AER_antennes_a_une_date", unite="antenne(s)", totaux=["Sites", "Puissance (kWc)"])

render_sidebar_footer(data.generated_on)
