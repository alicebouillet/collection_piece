#!/usr/bin/env python3
"""
Validation des étiquettes du dataset, en local.

    pip install streamlit pillow
    streamlit run etiquetage_app.py

Deux vues :
  - Grille : douze propositions à la fois, cochées par défaut. On décoche
    les fausses et on valide le lot. Triées par score décroissant, les
    premières centaines défilent très vite.
  - Une par une : pour les cas écartés en grille, avec la liste complète
    des types du pays.

Rien ne part sur le réseau ici : tout est lu et écrit dans etiquetage.db.
La remontée vers Supabase se fait ensuite avec dataset_push.py.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import streamlit as st

RACINE = Path(__file__).resolve().parent
BASE = RACINE / "etiquetage.db"
IMAGES = RACINE / "dataset_hf" / "Dataset_Value" / "2-euro"
# Images de référence du catalogue, déjà optimisées pour le site.
REFERENCES = RACINE.parent / "frontend" / "public"

COLONNES = 4
PAR_PAGE = 12

st.set_page_config(page_title="Étiquetage des pièces", layout="wide")


@st.cache_resource
def connexion() -> sqlite3.Connection:
    cx = sqlite3.connect(BASE, check_same_thread=False)
    cx.row_factory = sqlite3.Row
    return cx


@st.cache_data
def catalogue() -> dict[str, dict]:
    return {r["id"]: dict(r) for r in connexion().execute("select * from types")}


def libelle(type_id: str | None) -> str:
    if not type_id:
        return "aucune proposition"
    t = catalogue().get(type_id)
    if not t:
        return type_id
    morceaux = [t["pays"]]
    if t["annee"]:
        morceaux.append(str(t["annee"]))
    if t["theme"]:
        morceaux.append(t["theme"][:60])
    return " · ".join(morceaux)


def image_reference(type_id: str | None) -> Path | None:
    if not type_id:
        return None
    t = catalogue().get(type_id)
    if not t or not t["image_url"]:
        return None
    chemin = REFERENCES / t["image_url"]
    return chemin if chemin.exists() else None


def marquer(fichier: str, statut: str, type_id: str | None = None) -> None:
    cx = connexion()
    cx.execute(
        "update candidats set statut = ?, type_valide = ? where fichier = ?",
        (statut, type_id, fichier),
    )
    cx.commit()


# ------------------------------------------------------------------ barre

cx = connexion()
compte = {r["statut"]: r["n"] for r in cx.execute(
    "select statut, count(*) as n from candidats group by statut")}
total = sum(compte.values())
valides = compte.get("valide", 0)

st.sidebar.metric("Validées", f"{valides} / {total}")
if total:
    st.sidebar.progress(valides / total)
st.sidebar.caption(
    f"{compte.get('a_valider', 0)} à voir · "
    f"{compte.get('a_revoir', 0)} à revoir · "
    f"{compte.get('ecarte', 0)} écartées"
)

pays_dispo = [r[0] for r in cx.execute(
    "select distinct pays_dataset from candidats order by 1")]
pays = st.sidebar.selectbox("Pays", ["tous"] + pays_dispo)
seuil = st.sidebar.slider("Score minimum", 0.0, 1.0, 0.0, 0.05)

st.sidebar.divider()
st.sidebar.caption(
    "Images : EURO-Coin Dataset (CC BY-NC 4.0), "
    "Cirillo, Solimando & Virgili, 2023."
)


def selection(statut: str, limite: int, decalage: int = 0) -> list[sqlite3.Row]:
    conditions = ["statut = ?", "prop1_score >= ?"]
    params: list = [statut, seuil]
    if pays != "tous":
        conditions.append("pays_dataset = ?")
        params.append(pays)
    params += [limite, decalage]
    return list(cx.execute(
        f"select * from candidats where {' and '.join(conditions)} "
        "order by prop1_score desc limit ? offset ?", params))


# ----------------------------------------------------------------- grille

onglet_grille, onglet_unitaire = st.tabs(["Grille", "Une par une"])

with onglet_grille:
    lot = selection("a_valider", PAR_PAGE)

    if not lot:
        st.success("Plus rien à valider avec ces filtres.")
    else:
        st.caption(
            "Les propositions sont cochées par défaut. Décoche celles qui sont "
            "fausses — elles reviendront dans l'onglet « Une par une »."
        )

        cases: dict[str, bool] = {}
        for depart in range(0, len(lot), COLONNES):
            for colonne, ligne in zip(st.columns(COLONNES), lot[depart:depart + COLONNES]):
                with colonne:
                    photo = IMAGES / ligne["fichier"]
                    if photo.exists():
                        st.image(str(photo), use_container_width=True)

                    reference = image_reference(ligne["prop1_id"])
                    if reference:
                        st.image(str(reference), width=70)

                    score = ligne["prop1_score"] or 0
                    cases[ligne["fichier"]] = st.checkbox(
                        f"{libelle(ligne['prop1_id'])}  ·  {score:.0%}",
                        value=score >= 0.85,
                        key=f"c_{ligne['fichier']}",
                    )

        if st.button("Valider le lot", type="primary"):
            for ligne in lot:
                if cases[ligne["fichier"]]:
                    marquer(ligne["fichier"], "valide", ligne["prop1_id"])
                else:
                    marquer(ligne["fichier"], "a_revoir")
            st.rerun()


# -------------------------------------------------------------- unitaire

with onglet_unitaire:
    restants = selection("a_revoir", 1)
    if not restants:
        restants = selection("a_valider", 1)

    if not restants:
        st.success("Rien à revoir avec ces filtres.")
    else:
        ligne = restants[0]
        gauche, droite = st.columns([1, 1])

        with gauche:
            photo = IMAGES / ligne["fichier"]
            if photo.exists():
                st.image(str(photo), use_container_width=True)
            st.caption(ligne["fichier"])
            if not ligne["detecte"]:
                st.warning("Contour non détecté : l'embedding est peu fiable.")

        with droite:
            st.write("**Propositions**")
            for rang in (1, 2, 3):
                type_id = ligne[f"prop{rang}_id"]
                if not type_id:
                    continue
                score = ligne[f"prop{rang}_score"] or 0
                col_img, col_txt = st.columns([1, 4])
                reference = image_reference(type_id)
                if reference:
                    col_img.image(str(reference), width=60)
                if col_txt.button(f"{libelle(type_id)} · {score:.0%}",
                                  key=f"p{rang}_{ligne['fichier']}",
                                  use_container_width=True):
                    marquer(ligne["fichier"], "valide", type_id)
                    st.rerun()

            st.divider()
            st.write("**Autre type**")
            choix = {
                libelle(t["id"]): t["id"]
                for t in catalogue().values()
                if pays == "tous" or t["pays_code"] == ligne["pays_code"]
            }
            autre = st.selectbox("Chercher", [""] + sorted(choix), key=f"s_{ligne['fichier']}")
            if autre and st.button("Valider ce type", key=f"v_{ligne['fichier']}"):
                marquer(ligne["fichier"], "valide", choix[autre])
                st.rerun()

            st.divider()
            if st.button("Écarter cette image",
                         help="Plusieurs pièces, filigrane, image inutilisable",
                         key=f"e_{ligne['fichier']}"):
                marquer(ligne["fichier"], "ecarte")
                st.rerun()
