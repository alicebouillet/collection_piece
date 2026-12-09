"""
Détourage d'une pièce, port Python de frontend/src/detourage.js.

Les deux implémentations doivent produire des images comparables : les
embeddings du catalogue sont calculés ici, ceux des photos dans le
navigateur, et la recherche compare les deux. Un détourage différent de
chaque côté suffirait à décaler les vecteurs.

D'où les choix repris à l'identique de la version navigateur :
  - fond estimé par la médiane des quatre coins
  - plus grande composante connexe issue du centre
  - rayon déduit de la surface, pas de la boîte englobante
  - masque circulaire sur fond BLANC (les références BCE sont sur blanc)
  - sortie 224x224, réduction par paliers de moitié
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

ANALYSE = 256   # côté de l'image de travail pour la détection
SORTIE = 224    # entrée attendue par CLIP
MARGE = 1.08    # espace laissé autour du disque
SEUIL = 42      # écart au fond, en distance de Manhattan


def _couleur_fond(a: np.ndarray) -> np.ndarray:
    """Médiane des quatre coins : robuste à une ombre dans un seul angle."""
    c = 12
    h, w = a.shape[:2]
    coins = [
        a[0:c, 0:c], a[0:c, w - c:w],
        a[h - c:h, 0:c], a[h - c:h, w - c:w],
    ]
    moyennes = np.array([bloc.reshape(-1, 3).mean(axis=0) for bloc in coins])
    return np.median(moyennes, axis=0)


def _composante_principale(masque: np.ndarray) -> np.ndarray | None:
    """
    Plus grande composante connexe atteinte depuis le centre de l'image.

    Parcours en largeur sur une pile, comme la version JS — scipy.label
    ferait la même chose en plus court, mais on garde le même comportement
    des deux côtés plutôt qu'un équivalent « presque pareil ».
    """
    h, w = masque.shape
    vu = np.zeros_like(masque, dtype=bool)
    meilleure = None

    departs = [
        (int(fy * h), int(fx * w))
        for fy in (0.35, 0.50, 0.65)
        for fx in (0.35, 0.50, 0.65)
    ]

    for y0, x0 in departs:
        if not masque[y0, x0] or vu[y0, x0]:
            continue

        pile = [(y0, x0)]
        vu[y0, x0] = True
        pixels = []

        while pile:
            y, x = pile.pop()
            pixels.append((y, x))
            for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and masque[ny, nx] and not vu[ny, nx]:
                    vu[ny, nx] = True
                    pile.append((ny, nx))

        if meilleure is None or len(pixels) > len(meilleure):
            meilleure = pixels

    return np.array(meilleure) if meilleure else None


def trouver_disque(image: Image.Image) -> tuple[float, float, float] | None:
    """Centre et rayon du disque dans les coordonnées de l'image d'origine."""
    petite = image.convert("RGB").resize((ANALYSE, ANALYSE), Image.BILINEAR)
    a = np.asarray(petite, dtype=np.int16)

    fond = _couleur_fond(a)
    ecart = np.abs(a - fond).sum(axis=2)
    masque = ecart > SEUIL

    pixels = _composante_principale(masque)
    if pixels is None:
        return None

    surface = len(pixels)
    part = surface / (ANALYSE * ANALYSE)
    # Trop petit : du bruit. Trop grand : le fond entier a été pris pour l'objet.
    if part < 0.04 or part > 0.92:
        return None

    cy, cx = pixels.mean(axis=0)
    # Rayon du disque de même surface : plus stable qu'une boîte englobante,
    # qui serait tirée par le moindre reflet en bordure.
    rayon = float(np.sqrt(surface / np.pi))

    ex = image.width / ANALYSE
    ey = image.height / ANALYSE
    # La détection travaille sur un carré : une photo 4:3 y est déformée et
    # le disque devient une ellipse. La surface se reconvertit par la moyenne
    # géométrique des deux échelles — avec min(), le rayon est sous-estimé
    # d'une dizaine de pour cent et le bord de la pièce se trouve rogné.
    return cx * ex, cy * ey, rayon * float(np.sqrt(ex * ey))


def _reduire(image: Image.Image, cote: int) -> Image.Image:
    """
    Réduction par paliers de moitié.

    Passer de 3000 px à 224 en une fois ne retient qu'un pixel sur treize et
    donne un résultat mou ; en divisant par deux à chaque étape, chaque pixel
    conserve la moyenne de ses voisins.
    """
    while image.width > cote * 2:
        image = image.resize(
            (max(cote, image.width // 2), max(cote, image.height // 2)),
            Image.LANCZOS,
        )
    return image.resize((cote, cote), Image.LANCZOS)


def detourer(image: Image.Image) -> tuple[Image.Image, bool]:
    """
    Renvoie la pièce détourée en 224x224 sur fond blanc, et si le contour
    a été détecté. Faute de détection, repli sur un recadrage carré centré.
    """
    image = image.convert("RGB")
    disque = trouver_disque(image)
    detecte = disque is not None

    if disque:
        cx, cy, rayon = disque
        r = rayon * MARGE
    else:
        cx, cy = image.width / 2, image.height / 2
        r = min(image.width, image.height) / 2

    # Recadrage carré autour du disque, bords blancs si l'on déborde.
    boite = (int(cx - r), int(cy - r), int(cx + r), int(cy + r))
    carre = image.crop(boite)
    if carre.width == 0 or carre.height == 0:
        carre = image

    carre = _reduire(carre, SORTIE)

    # Masque circulaire : tout ce qui dépasse du disque devient blanc.
    yy, xx = np.ogrid[:SORTIE, :SORTIE]
    centre = (SORTIE - 1) / 2
    dehors = (xx - centre) ** 2 + (yy - centre) ** 2 > centre ** 2

    a = np.asarray(carre, dtype=np.uint8).copy()
    a[dehors] = 255

    return Image.fromarray(a), detecte


def detourer_fichier(chemin: str | Path) -> tuple[Image.Image, bool]:
    with Image.open(chemin) as image:
        return detourer(image)
