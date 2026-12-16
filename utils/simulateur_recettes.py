"""Simulateur de recettes par phase, par mois et par année (calculs purs, sans Streamlit).

Formule : recettes du mois = abonnés de la phase × part d'abonnés qui achètent × prix moyen de recharge
          × coefficient saisonnier × effets de prix (évolution annuelle, changement de tarif).

Trois natures de chiffres, à ne jamais confondre à l'affichage :
- mesuré  : historique des recharges du Data Center, nombre de compteurs, ventes importées ;
- calculé : moyennes tirées de ces mesures (prix moyen, saisonnalité) ;
- simulé  : tout ce qui dépend d'une hypothèse saisie.
"""
from __future__ import annotations

import io

import numpy as np
import pandas as pd

PHASES = ["Phase 1", "Phase 2", "Phase 3"]
NON_CLASSE = "Non classés"
COL_HYP = ["Phase", "Abonnés", "Prix moyen (F/mois)", "Part qui achète (%)", "Nouveaux abonnés/mois", "Plafond d'abonnés",
           "Mise en service"]


# ----------------------------------------------------------------------------- parc par phase
def parc_par_phase(contenu: bytes, kw_par_abonne: float = 0.4) -> pd.DataFrame:
    """Compteurs, localités et puissance par phase, lus dans le classeur des compteurs.

    La phase est celle de la centrale de rattachement ; à défaut (compteur non rattaché), celle du préfixe du
    numéro ; sinon « Non classés ». Aucun compteur n'est écarté : le total est celui de l'export."""
    import openpyxl

    wb = openpyxl.load_workbook(io.BytesIO(contenu), data_only=True, read_only=True)
    it = wb["Compteurs"].iter_rows(values_only=True)
    tete = list(next(it))
    i_ph, i_px = tete.index("Phase"), tete.index("Phase selon préfixe")
    n: dict[str, int] = {}
    par_prefixe = 0
    for r in it:
        if all(c is None for c in r):
            continue
        ph = r[i_ph]
        if ph not in PHASES:
            ph = r[i_px] if r[i_px] in PHASES else NON_CLASSE
            par_prefixe += ph != NON_CLASSE
        n[ph] = n.get(ph, 0) + 1
    sites = pd.DataFrame([r[:8] for r in wb["Par localité"].iter_rows(min_row=2, values_only=True) if r and r[0] is not None],
                         columns=["Localité", "Site", "Phase", "N°", "Région", "Antenne", "Département", "kWc"])
    wb.close()
    sites["kWc"] = pd.to_numeric(sites["kWc"], errors="coerce").fillna(0.0)
    sites["prevus"] = np.floor(sites["kWc"] / kw_par_abonne + 0.5)  # arrondi par centrale, comme la page des compteurs
    g = sites.groupby("Phase").agg(size=("kWc", "size"), sum=("kWc", "sum"), prevus=("prevus", "sum"))
    out = pd.DataFrame([{"Phase": p, "Abonnés": n.get(p, 0), "Centrales": int(g["size"].get(p, 0)),
                         "kWc": float(g["sum"].get(p, 0.0)), "Abonnés prévus": int(g["prevus"].get(p, 0))}
                        for p in PHASES + [NON_CLASSE]])
    out = out[(out["Abonnés"] > 0) | (out["Centrales"] > 0)].reset_index(drop=True)
    out.attrs["par_prefixe"] = int(par_prefixe)
    return out


def phase_du_compteur(numero) -> str:
    """Convention AER : 251… = Phase 1, 241… = Phase 2, 5… = Phase 3."""
    s = str(numero).strip()
    for prefixe, phase in (("251", PHASES[0]), ("241", PHASES[1]), ("5", PHASES[2])):
        if s.startswith(prefixe):
            return phase
    return NON_CLASSE


def ventes_par_phase(ventes: pd.DataFrame) -> pd.DataFrame:
    """Recettes réellement mesurées par phase, à partir des états de vente importés (une ligne par vente)."""
    if ventes is None or ventes.empty:
        return pd.DataFrame()
    v = ventes.copy()
    v["Mois"] = pd.to_datetime(v["Date"]).dt.to_period("M")
    v["Phase"] = v["Compteur"].map(phase_du_compteur)
    n_mois = v["Mois"].nunique()
    g = v.groupby("Phase").agg(Recettes=("Montant (FCFA)", "sum"), Compteurs=("Compteur", "nunique"), Ventes=("Compteur", "size"))
    acheteurs_mois = v.groupby(["Phase", "Mois"])["Compteur"].nunique().groupby("Phase").sum()
    g["Recettes par mois"] = g["Recettes"] / n_mois
    g["Prix moyen par acheteur (F/mois)"] = g["Recettes"] / acheteurs_mois
    g["Part des recettes"] = g["Recettes"] / g["Recettes"].sum()
    return g.reset_index()


# ----------------------------------------------------------------------------- historique
def mois_fiables(d: pd.DataFrame, aujourd_hui: pd.Timestamp | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Sépare les mois utilisables des mois à écarter des moyennes (en cours, mal saisis, visiblement incomplets)."""
    aujourd_hui = aujourd_hui or pd.Timestamp.today()
    d = d.sort_values("mois").reset_index(drop=True)
    motif = pd.Series("", index=d.index, dtype=object)
    precedent = d["recettes"].shift(1).rolling(12, min_periods=6).median()
    motif[d["recettes"] < 0.5 * precedent] = "recettes inférieures à la moitié du niveau habituel (mois sans doute incomplet)"
    motif[d["clients"].notna() & (d["clients"] == d["energie_kwh"])] = "clients identiques à l'énergie (erreur de saisie)"
    motif[d["mois"].dt.to_period("M") >= aujourd_hui.to_period("M")] = "mois en cours"
    ecartes = d.loc[motif != "", ["mois", "libelle", "recettes"]].assign(motif=motif[motif != ""])
    return d[motif == ""].reset_index(drop=True), ecartes.reset_index(drop=True)


def prix_moyen_par_abonne(fiables: pd.DataFrame, n_abonnes: int, n_mois: int = 12) -> float:
    """Recette mensuelle moyenne des `n_mois` derniers mois fiables ÷ nombre total d'abonnés."""
    if fiables.empty or n_abonnes <= 0:
        return 0.0
    return float(fiables["recettes"].tail(n_mois).mean() / n_abonnes)


def saisonnalite(fiables: pd.DataFrame) -> np.ndarray:
    """12 coefficients (moyenne = 1) : part de chaque mois dans son année, moyenne des années complètes."""
    lignes = []
    for _, a in fiables.groupby("annee"):
        if len(a) == 12:
            a = a.sort_values("mois_num")
            lignes.append((a["recettes"] / a["recettes"].mean()).to_numpy())
    if not lignes:
        return np.ones(12)
    c = np.mean(lignes, axis=0)
    return c / c.mean()


def rythme_clients(fiables: pd.DataFrame) -> float:
    """Hausse mensuelle moyenne du nombre de clients : 3 derniers mois contre les 3 mêmes mois un an plus tôt."""
    f = fiables.set_index(fiables["mois"].dt.to_period("M"))["clients"]
    recents = f.index[-3:]
    avant = [p - 12 for p in recents]
    if len(recents) < 3 or not all(p in f.index for p in avant):
        return 0.0
    return float((f[recents].mean() - f[avant].mean()) / 12)


# ----------------------------------------------------------------------------- projection
def projeter(hyp: pd.DataFrame, debut: pd.Period, n_mois: int, *, evolution_prix: float = 0.0, departs: float = 0.0,
             coef_mois: np.ndarray | None = None, tarif: float = 100.0, hausse_tarif: float = 0.0,
             mois_tarif: pd.Period | None = None, baisse_conso: float = 0.0, ajout_mensuel: float = 0.0,
             raccordements: dict[tuple[str, pd.Period], float] | None = None) -> pd.DataFrame:
    """Recettes simulées, une ligne par mois et par phase.

    evolution_prix, departs : par an (0,02 = 2 %). hausse_tarif, baisse_conso : appliqués à partir de mois_tarif.
    ajout_mensuel : abonnés supplémentaires par mois pour tout le parc, répartis au prorata des abonnés actuels.
    raccordements : nouveaux compteurs programmés, {(phase, mois): nombre} (voir calendrier_total, calendrier_annuel).
    Ce qui dépasserait le plafond d'une phase n'est pas ajouté ; le nombre écarté est rendu dans la colonne « refuses ».
    Les nouveaux abonnés d'un mois paient à partir du mois suivant ; le premier mois porte donc sur le parc de départ."""
    coef = np.ones(12) if coef_mois is None else np.asarray(coef_mois, float)
    h = hyp.copy()
    total0 = pd.to_numeric(h["Abonnés"], errors="coerce").fillna(0).sum()
    garde = (1 - departs) ** (1 / 12)
    prog = raccordements or {}
    lignes = []
    for _, r in h.iterrows():
        if pd.isna(r["Phase"]) or not str(r["Phase"]).strip():
            continue
        n = float(_num(r["Abonnés"]))
        ajout = float(_num(r["Nouveaux abonnés/mois"])) + (ajout_mensuel * n / total0 if total0 else 0.0)
        plafond = _num(r.get("Plafond d'abonnés"), np.nan)
        plafond = np.inf if pd.isna(plafond) or plafond <= 0 else max(float(plafond), n)  # jamais sous le parc actuel
        service = r.get("Mise en service")
        service = None if service is None or pd.isna(service) else pd.Period(pd.Timestamp(service), "M")
        prix0, part = float(_num(r["Prix moyen (F/mois)"])), float(_num(r["Part qui achète (%)"], 100)) / 100
        for k in range(n_mois):
            m = debut + k
            actif = service is None or m >= service
            prix = prix0 * (1 + evolution_prix) ** (k / 12)
            t = tarif
            if hausse_tarif and (mois_tarif is None or m >= mois_tarif):
                prix *= (1 + hausse_tarif) * (1 - baisse_conso)
                t = tarif * (1 + hausse_tarif)
            rec = n * part * prix * coef[m.month - 1] if actif else 0.0
            # Avant la mise en service, seuls les raccordements programmés s'accumulent (ni rythme, ni départs).
            reste = n * garde if actif else n
            demande = (ajout if actif else 0.0) + float(prog.get((str(r["Phase"]).strip(), m), 0.0))
            retenu = min(demande, max(plafond - reste, 0.0))
            lignes.append((m.to_timestamp(), m.year, m.month, str(r["Phase"]).strip(), n if actif else 0.0,
                           n * part if actif else 0.0, prix, rec, rec / t if t else np.nan, bool(actif and n >= plafond),
                           retenu, demande - retenu))
            n = reste + retenu
    return pd.DataFrame(lignes, columns=["mois", "annee", "mois_num", "Phase", "abonnes", "acheteurs", "prix", "recettes",
                                         "energie_kwh", "plafonne", "raccordes", "refuses"])


def calendrier_total(totaux: dict[str, float], premier: pd.Period, duree: int) -> dict[tuple[str, pd.Period], float]:
    """Étale un total de raccordements par phase sur `duree` mois égaux à partir de `premier`."""
    duree = max(int(duree), 1)
    return {(ph, premier + k): float(n) / duree for ph, n in totaux.items() if _num(n) > 0 for k in range(duree)}


def calendrier_annuel(table: pd.DataFrame) -> dict[tuple[str, pd.Period], float]:
    """Programme par année (colonne Phase, puis une colonne par année) étalé sur les 12 mois de chaque année."""
    cal = {}
    for _, r in table.iterrows():
        for c in table.columns:
            if c != "Phase" and _num(r[c]) > 0:
                for k in range(12):
                    cal[(str(r["Phase"]).strip(), pd.Period(f"{int(c)}-01", "M") + k)] = float(r[c]) / 12
    return cal


def effet_raccordements(avec: pd.DataFrame, sans: pd.DataFrame, annee: int) -> pd.DataFrame:
    """Par phase : compteurs ajoutés depuis le début, et recettes de l'année avec et sans les raccordements."""
    g = avec[avec["annee"] <= annee].groupby("Phase", sort=False)
    a, b = (x[x["annee"] == annee].groupby("Phase", sort=False)["recettes"].sum() for x in (avec, sans))
    out = pd.DataFrame({"Compteurs au départ": g["abonnes"].first(), "Nouveaux raccordements": g["raccordes"].sum(),
                        "Recettes sans raccordement": b, "Recettes avec raccordements": a, "Recettes ajoutées": a - b})
    out.loc["Total"] = out.sum()
    return out.rename_axis("Phase").reset_index()


def _num(x, defaut=0.0):
    v = pd.to_numeric(x, errors="coerce")
    return defaut if pd.isna(v) else v


def par_annee(p: pd.DataFrame) -> pd.DataFrame:
    """Recettes par phase (lignes) et par année (colonnes), avec total."""
    t = p.pivot_table(index="Phase", columns="annee", values="recettes", aggfunc="sum", sort=False)
    t.loc["Total"] = t.sum()
    return t


def par_mois(p: pd.DataFrame) -> pd.DataFrame:
    t = p.pivot_table(index="mois", columns="Phase", values="recettes", aggfunc="sum", sort=False)
    t["Total"] = t.sum(axis=1)
    return t


def bilan_phases(p: pd.DataFrame, annee: int, parc: pd.DataFrame | None = None) -> pd.DataFrame:
    """Ce que chaque phase produit sur une année : recettes, part, abonnés en fin d'année, recette par kWc."""
    a = p[p["annee"] == annee]
    g = a.groupby("Phase", sort=False).agg(**{"Recettes de l'année": ("recettes", "sum"), "Énergie vendue (kWh)": ("energie_kwh", "sum"),
                                              "Abonnés fin d'année": ("abonnes", "last")}).reset_index()
    nb = a["mois"].nunique() or 1
    g.insert(2, "Recettes par mois", g["Recettes de l'année"] / nb)
    tot = g["Recettes de l'année"].sum()
    g.insert(3, "Part des recettes", g["Recettes de l'année"] / tot if tot else np.nan)
    if parc is not None and not parc.empty:
        k = parc.set_index("Phase")["kWc"]
        kwc = g["Phase"].map(k)
        g["Recette par kWc"] = np.where(kwc > 0, g["Recettes de l'année"] / kwc.where(kwc > 0), np.nan)
    return g


# ----------------------------------------------------------------------------- objectif
def pour_atteindre(p: pd.DataFrame, annee: int, cible: float) -> dict:
    """Ce qu'il faut changer, un seul levier à la fois, pour atteindre `cible` sur l'année."""
    a = p[p["annee"] == annee]
    base = float(a["recettes"].sum())
    if base <= 0:
        return {"base": base, "facteur": np.nan, "prix": np.nan, "prix_actuel": np.nan, "abonnes": np.nan, "abonnes_moyen": np.nan}
    nb = a["mois"].nunique()
    moyen = a["abonnes"].sum() / nb
    par_abonne = base / a["abonnes"].sum()           # F par abonné et par mois, tous effets compris
    return {"base": base, "facteur": cible / base, "prix_actuel": par_abonne, "prix": par_abonne * cible / base,
            "abonnes_moyen": moyen, "abonnes": moyen * cible / base}


# ----------------------------------------------------------------------------- prévision sur l'historique
METHODES = ["Même mois de l'année précédente", "Moyenne des 12 derniers mois", "Tendance sur 24 mois", "Tendance sur 36 mois"]


def _prevoir(serie: pd.Series, n: int, methode: str, coef: np.ndarray) -> np.ndarray:
    """Prévision de `n` mois après la fin de `serie` (index PeriodIndex mensuel)."""
    fin = serie.index[-1]
    futurs = [fin + k for k in range(1, n + 1)]
    if methode == METHODES[0]:
        connu = dict(serie.items())
        out = []
        for m in futurs:
            connu[m] = connu.get(m - 12, serie.tail(12).mean() * coef[m.month - 1])
            out.append(connu[m])
        return np.array(out)
    net = serie / np.array([coef[m.month - 1] for m in serie.index])
    if methode == METHODES[1]:
        niveau = np.full(n, net.tail(12).mean())
    else:
        f = net.tail(24 if "24" in methode else 36)
        x = np.array([(m - fin).n for m in f.index], float)
        b, a = np.polyfit(x, f.to_numpy(), 1)
        niveau = a + b * np.arange(1, n + 1)
    return np.maximum(niveau, 0) * np.array([coef[m.month - 1] for m in futurs])


def _serie(fiables: pd.DataFrame) -> pd.Series:
    return pd.Series(fiables["recettes"].to_numpy(float), index=pd.PeriodIndex(fiables["mois"], freq="M"))


def comparer_methodes(fiables: pd.DataFrame, horizon: int = 12) -> pd.DataFrame:
    """Essai à l'aveugle : chaque méthode prévoit `horizon` mois déjà connus, depuis plusieurs dates de départ passées.
    La saisonnalité est recalculée avec les seules données disponibles à chaque date."""
    s = _serie(fiables)
    erreurs: dict[str, list[float]] = {m: [] for m in METHODES}
    for coupe in range(36, len(s) - 2, 3):
        appris = s.iloc[:coupe]
        coef = saisonnalite(fiables.iloc[:coupe])
        for m in METHODES:
            prev = pd.Series(_prevoir(appris, horizon, m, coef), index=[appris.index[-1] + k for k in range(1, horizon + 1)])
            commun = [i for i in prev.index if i in s.index]
            erreurs[m] += [(prev[i] - s[i]) / s[i] for i in commun]
    return pd.DataFrame([{"Méthode": m, "Erreur moyenne": float(np.mean(np.abs(e))) if e else np.nan,
                          "Biais": float(np.mean(e)) if e else np.nan, "Essais": len(e),
                          "_bas": float(np.quantile(e, 0.1)) if e else np.nan,
                          "_haut": float(np.quantile(e, 0.9)) if e else np.nan} for m, e in erreurs.items()])


def prevision_historique(fiables: pd.DataFrame, jusqu_a: pd.Period, methode: str, comparaison: pd.DataFrame) -> pd.DataFrame:
    """Prévision mensuelle jusqu'à `jusqu_a`, avec une plage tirée des erreurs passées de la méthode (8 cas sur 10)."""
    s = _serie(fiables)
    n = (jusqu_a - s.index[-1]).n
    if n <= 0:
        return pd.DataFrame(columns=["mois", "prevision", "bas", "haut"])
    v = _prevoir(s, n, methode, saisonnalite(fiables))
    e = comparaison.set_index("Méthode").loc[methode]
    # erreur = (prévu - réel) / réel  →  réel = prévu / (1 + erreur)
    return pd.DataFrame({"mois": [(s.index[-1] + k).to_timestamp() for k in range(1, n + 1)], "prevision": v,
                         "bas": v / (1 + max(e["_haut"], 0)), "haut": v / (1 + min(e["_bas"], 0))})


def atterrissage(fiables: pd.DataFrame, prev: pd.DataFrame, annee: int) -> dict:
    """Total probable de l'année : mois réels fiables + mois manquants estimés."""
    r = fiables[fiables["annee"] == annee]
    q = prev[pd.to_datetime(prev["mois"]).dt.year == annee]
    return {"reel": float(r["recettes"].sum()), "mois_reels": len(r), "estime": float(q["prevision"].sum()),
            "mois_estimes": len(q), "total": float(r["recettes"].sum() + q["prevision"].sum())}
