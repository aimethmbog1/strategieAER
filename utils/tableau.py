"""Liste harmonisée : filtres, recherche, classement A → Z / Z → A, tableau, puis export Excel mis en forme et CSV.

Même présentation que « Liste des sites » (page Parc solaire). Une page qui a déjà ses propres filtres les décrit dans `deja`
(voir `decrire`) : ils sont alors rappelés en tête du fichier Excel. Le classeur n'est fabriqué qu'au clic sur le bouton."""
from __future__ import annotations

import datetime as dt
import io
import numbers
from typing import Callable

import pandas as pd
import streamlit as st
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .tri import classer, cle_alpha

ORIGINE = "Ordre par défaut"
MIME_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
VERT, VERT_CLAIR, RAYURE, GRIS = "14532D", "DCFCE7", "F6FBF7", "6B7280"
LIMITE_MISE_EN_FORME = 3000  # au-delà : en-tête, dates et largeurs seulement (bordures et rayures satureraient la mémoire)
_ACCENTS = {"priorite": "priorité", "systeme": "système", "equipe": "équipe", "prevue": "prévue", "region": "région", "quantite": "quantité",
            "reference": "référence", "severite": "sévérité", "categorie": "catégorie", "etat": "état", "cout": "coût", "cree": "créé",
            "arret": "arrêt", "materiel": "matériel", "resultat": "résultat", "echeance": "échéance", "designation": "désignation",
            "facturee": "facturée", "duree": "durée", "numero": "numéro", "frequence": "fréquence", "criticite": "criticité",
            "unite": "unité", "delai": "délai", "resolution": "résolution", "achevement": "achèvement", "telephone": "téléphone",
            "creation": "création", "derniere": "dernière", "premiere": "première", "periode": "période", "localite": "localité",
            "energie": "énergie", "arrivee": "arrivée", "affectee": "affectée", "remplacee": "remplacée", "prevus": "prévus", "detail": "détail",
            "modele": "modèle", "age": "âge", "ht": "HT", "ttc": "TTC", "tva": "TVA", "id": "N°", "bi": "BI",
            "j": "(j)", "h": "(h)", "min": "(min)", "kwh": "(kWh)", "kwc": "(kWc)", "role": "rôle",
            "gravite": "gravité", "debut": "début", "recurrence": "récurrence", "mediane": "médiane", "completer": "compléter",
            "serie": "série", "paye": "payé", "sn": "n° de série", "pieces": "pièces", "systemes": "systèmes"}
_BORD = Border(*[Side(style="thin", color="D1D5DB")] * 4)


# ------------------------------------------------------------------------------------------------ outils
def decrire(filtres: dict) -> list[str]:
    """{"Région": ["Est"], "Recherche": ""} → ["Région = Est"] : seuls les filtres remplis sont gardés."""
    out = []
    for nom, v in filtres.items():
        if isinstance(v, (list, tuple, set)):
            if v:
                out.append(f"{nom} = {', '.join(map(str, v))}")
        elif v not in (None, ""):
            out.append(f"{nom} = {v}")
    return out


def _est_texte(s: pd.Series) -> bool:
    if pd.api.types.is_numeric_dtype(s) or pd.api.types.is_bool_dtype(s) or pd.api.types.is_datetime64_any_dtype(s):
        return False
    v = s.dropna()
    return bool(len(v)) and v.map(lambda x: isinstance(x, str)).mean() > 0.5


def colonnes_de_tri(df: pd.DataFrame) -> list:
    """Colonnes de texte court ayant au moins deux valeurs : les seules qu'un ordre alphabétique aide à lire."""
    out = []
    for c in df.columns:
        if _est_texte(df[c]):
            v = df[c].dropna().astype(str)
            if v.nunique() > 1 and v.str.len().mean() <= 45:
                out.append(c)
    return out


def _config(config: dict | None, c) -> tuple[str | None, str | None, str | None]:
    """Libellé, type et format d'affichage déclarés dans column_config."""
    k = (config or {}).get(c)
    if isinstance(k, str):
        return k, None, None
    if not isinstance(k, dict):
        return None, None, None
    t = k.get("type_config") or {}
    return k.get("label"), t.get("type"), t.get("format")


def libelle(c, config: dict | None = None) -> str:
    """Nom lisible d'une colonne : celui de l'écran, sinon « date_prevue » → « Date prévue »."""
    t = _config(config, c)[0] or str(c)
    if not t or t != t.lower() or not t.replace("_", "").isascii():
        return t
    mots = " ".join(_ACCENTS.get(m, m) for m in t.split("_") if m)
    return mots[:1].upper() + mots[1:]


def _valeur(v):
    """Valeur acceptée par Excel ; le texte reste du texte."""
    if v is None or (not isinstance(v, (list, dict, tuple, set)) and pd.isna(v)):
        return None
    if isinstance(v, (bool,)) or type(v).__name__ == "bool_":
        return "Oui" if v else "Non"
    if isinstance(v, pd.Timestamp):
        return v.tz_localize(None).to_pydatetime() if v.tz is not None else v.to_pydatetime()
    if isinstance(v, dt.datetime):
        return v.replace(tzinfo=None)
    if isinstance(v, (dt.date, dt.time)):
        return v
    if isinstance(v, numbers.Number):
        v = v.item() if hasattr(v, "item") else v
        if isinstance(v, float):
            if v in (float("inf"), float("-inf")):
                return None
            return int(v) if v.is_integer() else v
        return v if isinstance(v, int) else float(v)
    return ILLEGAL_CHARACTERS_RE.sub("", str(v))[:32000]


def _format_excel(nom: str, typ: str | None, fmt: str | None, valeurs: list) -> str | None:
    dates = [v for v in valeurs if isinstance(v, (dt.date, dt.datetime))]
    if dates:
        if fmt in ("MM/YYYY",):
            return "mm/yyyy"
        heure = typ == "datetime" or (typ is None and any(isinstance(v, dt.datetime) and (v.hour or v.minute) for v in dates))
        return "dd/mm/yyyy hh:mm" if heure else "dd/mm/yyyy"
    nombres = [v for v in valeurs if isinstance(v, (int, float))]
    if not nombres:
        return None
    if fmt == "percent":
        return "0.0%"
    bas = nom.lower()
    if "latitude" in bas or "longitude" in bas:
        return "0.0000"
    if any(isinstance(v, float) for v in nombres):
        return "#,##0.0" if max(abs(v) for v in nombres) >= 10 else "#,##0.00"
    if nom in ("N°", "N° site", "Année", "Exercice", "Année de mise en service", "Id") or bas.startswith(("n°", "année")):
        return "0"
    return "#,##0"


# ------------------------------------------------------------------------------------------------ classeur
def _feuille(wb: Workbook, onglet: str, d: pd.DataFrame, titre: str, infos: list[str], config: dict | None, totaux: list, leger: bool) -> None:
    ws = wb.create_sheet(onglet)
    noms = ["Rang"] + [libelle(c, config) for c in d.columns]
    cols = [[_valeur(v) for v in d.iloc[:, j].tolist()] for j in range(d.shape[1])]
    formats = [_format_excel(noms[j + 1], *_config(config, c)[1:], cols[j]) for j, c in enumerate(d.columns)]
    nb, h = len(d), len(infos) + 3
    derniere = get_column_letter(len(noms))

    largeurs = [8.0]
    for j, c in enumerate(cols):
        long = max([min(len(str(v)), 60) if isinstance(v, str) else 16 if isinstance(v, dt.datetime) and formats[j] and "hh" in formats[j]
                    else 10 if isinstance(v, (dt.date, dt.datetime)) else len(f"{v:,.1f}" if isinstance(v, float) else f"{v:,}")
                    for v in c if v is not None] or [0])
        mots = max((len(m) for m in noms[j + 1].split()), default=4)
        largeurs.append(float(min(max(long + 3, mots + 4, len(noms[j + 1]) / 2 + 4, 9), 55)))
    for j, l in enumerate(largeurs, 1):
        ws.column_dimensions[get_column_letter(j)].width = l

    ws.sheet_view.showGridLines = leger
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", 9  # A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.page_margins.left = ws.page_margins.right = 0.4
    ws.oddFooter.left.text, ws.oddFooter.right.text = "AER", "Page &P / &N"
    ws.print_title_rows = f"{h}:{h}"
    ws.freeze_panes = f"{'C' if len(noms) > 2 else 'A'}{h + 1}"
    if nb:
        ws.auto_filter.ref = f"A{h}:{derniere}{h + nb}"

    def cellule(v, police=None, fond=None, bord=False, align=None, fmt=None):
        c = WriteOnlyCell(ws, v)
        if isinstance(v, str):
            c.data_type = "s"  # un texte commençant par « = » n'est jamais une formule
        if police:
            c.font = police
        if fond:
            c.fill = fond
        if bord:
            c.border = _BORD
        if align:
            c.alignment = align
        if fmt:
            c.number_format = fmt
        return c

    p_titre, p_info = Font(name="Calibri", bold=True, size=16, color=VERT), Font(name="Calibri", size=10, color=GRIS)
    p_tete, p_tot = Font(name="Calibri", bold=True, color="FFFFFF"), Font(name="Calibri", bold=True, color=VERT)
    p_corps = Font(name="Calibri", size=10)
    f_tete, f_tot, f_raie = (PatternFill("solid", fgColor=x) for x in (VERT, VERT_CLAIR, RAYURE))
    centre = Alignment(horizontal="center", vertical="center", wrap_text=True)
    droite = Alignment(horizontal="right", vertical="center")
    aligns = [Alignment(horizontal="center", vertical="center")]
    for j, c in enumerate(cols):
        if formats[j] and not any(isinstance(v, (dt.date, dt.datetime)) for v in c):
            aligns.append(droite)
        elif formats[j]:
            aligns.append(aligns[0])
        else:
            aligns.append(Alignment(horizontal="left", vertical="center", indent=1, wrap_text=largeurs[j + 1] >= 55))

    ws.row_dimensions[1].height, ws.row_dimensions[h].height = 26, 34
    ws.append([cellule(titre, p_titre)])
    for t in infos:
        ws.append([cellule(t, p_info)])
    ws.append([])
    ws.append([cellule(n, p_tete, f_tete, True, centre) for n in noms])
    for i in range(nb):
        ligne = [i + 1] + [c[i] for c in cols]
        if leger:  # grands volumes : seules les dates, les décimales et les textes « = » ont besoin d'une cellule particulière
            ws.append([cellule(v, fmt=formats[j - 1]) if j and (isinstance(v, (float, dt.date, dt.datetime)) or (isinstance(v, str) and v[:1] == "="))
                       else v for j, v in enumerate(ligne)])
        else:
            raie = f_raie if i % 2 else None
            ws.append([cellule(v, p_corps, raie, True, aligns[j], formats[j - 1] if j else None) for j, v in enumerate(ligne)])
    pied = [cellule("Total", p_tot, f_tot, True)]
    for j, c in enumerate(d.columns):
        v = f"{nb} ligne(s)" if j == 0 else None
        if c in totaux:
            v = _valeur(round(float(pd.to_numeric(d[c], errors="coerce").sum()), 2))
        pied.append(cellule(v, p_tot, f_tot, True, droite if c in totaux else None, formats[j] if c in totaux else None))
    ws.append(pied)


def classeur(feuilles: dict[str, pd.DataFrame], titre: str, infos: list[str] | None = None, config: dict | None = None,
             totaux: list | None = None) -> bytes:
    """Classeur mis en forme, une feuille par tableau (nom d'onglet → données, déjà filtrées et classées)."""
    wb = Workbook(write_only=True)
    lignes = [f"Édité le {pd.Timestamp.now(tz='Africa/Douala'):%d/%m/%Y à %H:%M}"] + list(infos or [])
    for onglet, d in feuilles.items():
        nom = "".join(" " if x in "[]:*?/\\" else x for x in onglet)[:31]
        _feuille(wb, nom, d, titre if len(feuilles) == 1 else f"{titre} — {onglet}", lignes, config, totaux or [],
                 len(d) > LIMITE_MISE_EN_FORME)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


# ------------------------------------------------------------------------------------------------ affichage
def tableau(df: pd.DataFrame, cle: str, titre: str, fichier: str, *, filtres: list | tuple = (), recherche: bool = False,
            deja: list[str] | None = None, tri: list | tuple | None = None, classement: str = "ordre par défaut de la page", style: Callable | None = None, config: dict | None = None,
            totaux: list | tuple = (), hauteur: int | None = 420, compact: bool = False, limite: int | None = None,
            feuilles: Callable[[pd.DataFrame], dict] | None = None, unite: str = "ligne(s)") -> pd.DataFrame:
    """Affiche la liste `df` et renvoie la sélection (filtrée et classée).

    filtres : colonnes proposées en filtre ; recherche : zone de texte sur toutes les colonnes ; deja : filtres de la page déjà appliqués ;
    style : fonction DataFrame → Styler ; limite : lignes affichées au plus (les fichiers contiennent tout) ; feuilles : onglets
    supplémentaires du classeur ; classement : ordre reçu, rappelé dans le fichier ; compact : présentation pour une demi-page."""
    if df.empty:
        st.dataframe(df, width="stretch", hide_index=True, column_config=config)
        return df
    total, appliques = len(df), list(deja or [])
    vue = df

    # 1. filtres et recherche
    proposes = [c for c in filtres if c in df.columns and df[c].nunique() > 1]
    champs = proposes + (["_q"] if recherche else [])
    par_ligne = 2 if compact else 5
    for debut in range(0, len(champs), par_ligne):
        lot = champs[debut:debut + par_ligne]
        for zone, c in zip(st.columns(par_ligne if len(champs) > par_ligne else len(lot)), lot):
            if c == "_q":
                q = zone.text_input("Rechercher", key=f"{cle}_q").strip()
                if q:
                    masque = pd.Series(False, index=vue.index)
                    for col in df.columns:
                        masque |= vue[col].astype(str).map(cle_alpha).str.contains(cle_alpha(q) or q, regex=False, na=False)
                    vue = vue[masque]
                    appliques.append(f"recherche « {q} »")
            else:
                opts = sorted({str(x) for x in df[c].dropna() if str(x).strip()}, key=cle_alpha)
                choix = zone.multiselect(libelle(c, config), opts, key=f"{cle}_f_{c}")
                if choix:
                    vue = vue[vue[c].astype(str).isin(choix)]
                    appliques += decrire({libelle(c, config): choix})

    # 2. classement
    cols_tri = [c for c in (tri if tri is not None else colonnes_de_tri(df)) if c in df.columns]
    info = st
    if cols_tri:
        z = st.columns(2 if compact else [1, 1, 2], vertical_alignment="bottom")
        choisi = z[0].selectbox("Classer par", [ORIGINE, *cols_tri], format_func=lambda c: c if c == ORIGINE else libelle(c, config),
                                key=f"{cle}_tri")
        sens = z[1].segmented_control("Ordre alphabétique", ["A → Z", "Z → A"], default="A → Z", key=f"{cle}_sens",
                                      disabled=choisi == ORIGINE)
        info = st if compact else z[2]
        if choisi != ORIGINE:
            second = next((c for c in cols_tri if c != choisi), None)
            vue = classer(vue, choisi, puis=second, decroissant=sens == "Z → A")
            classement = libelle(choisi, config) + (", de Z à A" if sens == "Z → A" else ", de A à Z")
    compte = f"{len(vue)} {unite}" + (f" sur {total}" if len(vue) < total else "")
    info.caption(compte
                 + (f" — les {limite} premières sont affichées, les fichiers contiennent tout" if limite and len(vue) > limite else ""))

    # 3. tableau
    montre = vue.head(limite) if limite else vue
    kw = {"height": hauteur} if hauteur else {}
    st.dataframe(style(montre) if style else montre, width="stretch", hide_index=True, column_config=config, **kw)

    # 4. fichiers, fabriqués au clic
    infos = [compte, "Filtres : " + (" ; ".join(appliques) if appliques else "aucun"), f"Classement : {classement}"]

    def xlsx() -> bytes:
        return classeur({"Liste": vue, **(feuilles(vue) if feuilles else {})}, titre, infos, config, list(totaux))

    def csv() -> bytes:
        return vue.to_csv(index=False, sep=";", date_format="%d/%m/%Y %H:%M").encode("utf-8-sig")

    b = st.columns(2 if compact else [1.2, 1.2, 1.6])
    nom = f"{fichier}_{pd.Timestamp.now(tz='Africa/Douala'):%Y-%m-%d}"
    b[0].download_button("📗 Excel (mis en forme)" if compact else "📗 Télécharger en Excel (mis en forme)", xlsx, f"{nom}.xlsx", MIME_XLSX,
                         key=f"{cle}_xlsx", type="primary", width="stretch", disabled=vue.empty)
    b[1].download_button("⬇️ CSV" if compact else "⬇️ Télécharger en CSV", csv, f"{nom}.csv", "text/csv", key=f"{cle}_csv", width="stretch",
                         disabled=vue.empty)
    return vue
