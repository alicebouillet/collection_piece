#!/usr/bin/env python3
"""
Remonte les étiquettes validées vers Supabase.

    python dataset_push.py            # pousse les nouvelles validations
    python dataset_push.py --compte   # affiche seulement l'état

Chaque image validée devient un vecteur de référence supplémentaire du type
auquel elle a été rattachée. La recherche compare alors les photos à des
clichés pris dans des conditions comparables, et non plus à la seule image
studio de la BCE.

Reprenable : une image déjà poussée n'est pas renvoyée.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
from pathlib import Path
from time import sleep

import numpy as np
from dotenv import load_dotenv

load_dotenv()

RACINE = Path(__file__).resolve().parent
BASE = RACINE / "etiquetage.db"
LOT = 25
VALEUR = 200


def client():
    from supabase import create_client
    # L'écriture dans coin_embeddings est bloquée pour la clé anon par le RLS.
    return create_client(
        os.environ["SUPABASE_URL"],
        os.environ["SUPABASE_SERVICE_ROLE_KEY"],
    )


def envoyer(sb, lignes: list[dict]) -> None:
    """Un lot, avec réessais : Supabase coupe parfois le flux sur une rafale."""
    for tentative in range(1, 6):
        try:
            sb.table("coin_embeddings").insert(lignes).execute()
            return
        except Exception as e:
            if tentative == 5:
                raise
            attente = 2 ** tentative
            print(f"    réseau instable ({type(e).__name__}), "
                  f"nouvel essai dans {attente}s")
            sleep(attente)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--compte", action="store_true")
    args = ap.parse_args()

    cx = sqlite3.connect(BASE)
    cx.row_factory = sqlite3.Row

    # Marque locale des images déjà envoyées, pour pouvoir relancer.
    cx.execute("""
        create table if not exists pousses (
            fichier text primary key,
            envoye_le timestamp default current_timestamp
        )
    """)
    cx.commit()

    lignes = list(cx.execute("""
        select c.fichier, c.type_valide, c.embedding
        from candidats c
        left join pousses p on p.fichier = c.fichier
        where c.statut = 'valide' and c.type_valide is not null
          and p.fichier is null
    """))

    total_valide = cx.execute(
        "select count(*) from candidats where statut = 'valide'").fetchone()[0]
    deja = cx.execute("select count(*) from pousses").fetchone()[0]
    print(f"{total_valide} validées, {deja} déjà poussées, {len(lignes)} à envoyer")

    if args.compte or not lignes:
        cx.close()
        return

    sb = client()

    for debut in range(0, len(lignes), LOT):
        lot = lignes[debut:debut + LOT]
        charge = [{
            "coin_type_id": r["type_valide"],
            "valeur": VALEUR,
            "embedding": np.frombuffer(r["embedding"], dtype=np.float32).tolist(),
            "source": "dataset",
            "image_url": r["fichier"],
        } for r in lot]

        envoyer(sb, charge)

        cx.executemany("insert or replace into pousses (fichier) values (?)",
                       [(r["fichier"],) for r in lot])
        cx.commit()
        print(f"  {min(debut + LOT, len(lignes))} / {len(lignes)}")
        sleep(0.3)

    cx.close()
    print("\nTerminé. Pense à recalibrer l'index :")
    print("  reindex index coin_embeddings_vector_idx;")


if __name__ == "__main__":
    main()
