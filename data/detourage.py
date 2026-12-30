"""
Détourage d'une pièce, port Python de frontend/src/detourage.js.

Les deux implémentations doivent produire des images comparables : les
embeddings du catalogue sont calculés ici, ceux des photos dans le
navigateur, et la recherche compare les deux.

La pièce est trouvée par son contour rond (transformée de Hough sur le
gradient), pas par sa couleur : la première version comparait chaque pixel à
la couleur des coins de l'image, ce qui ne marchait que sur un fond uni et
clair. Sur un tissu, un papier imprimé ou un fond sombre, elle gardait
surtout le fond.

Étapes, identiques dans la version navigateur :
  - image réduite à 320 px de grand côté, en gris, légèrement floutée
  - gradient de Sobel ; on garde les 8 % de pixels les plus contrastés
  - chaque pixel vote pour les centres possibles le long de sa normale
  - au centre retenu, le rayon est le plus grand cercle bien couvert
    (le bord extérieur, pas la limite du cœur doré)
  - masque circulaire sur fond BLANC, sortie 224x224
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

TAILLE = 320    # grand côté de l'image de travail pour la détection
SORTIE = 224    # entrée attendue par CLIP
MARGE = 1.08    # espace laissé autour du disque
PART_CONTOURS = 0.92   # quantile du gradient au-delà duquel un pixel est un contour


def _flou(a: np.ndarray, rayon: int) -> np.ndarray:
    """Flou en boîte séparable."""
    k = np.ones(2 * rayon + 1, dtype=np.float32) / (2 * rayon + 1)
    a = np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 0, a)
    return np.apply_along_axis(lambda v: np.convolve(v, k, mode="same"), 1, a)


def _sobel(g: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    p = np.pad(g, 1, mode="edge")
    h, w = g.shape
    gx = (p[0:h, 0:w] + 2 * p[1:h + 1, 0:w] + p[2:h + 2, 0:w]
          - p[0:h, 2:w + 2] - 2 * p[1:h + 1, 2:w + 2] - p[2:h + 2, 2:w + 2])
    gy = (p[0:h, 0:w] + 2 * p[0:h, 1:w + 1] + p[0:h, 2:w + 2]
          - p[2:h + 2, 0:w] - 2 * p[2:h + 2, 1:w + 1] - p[2:h + 2, 2:w + 2])
    return gx, gy


def trouver_disque(image: Image.Image) -> tuple[float, float, float] | None:
    """Centre et rayon du disque dans les coordonnées de l'image d'origine."""
    w0, h0 = image.size
    e = TAILLE / max(w0, h0)
    w, h = max(1, round(w0 * e)), max(1, round(h0 * e))
    g = np.asarray(image.convert("L").resize((w, h), Image.BILINEAR), dtype=np.float32)
    g = _flou(g, 1)

    gx, gy = _sobel(g)
    mag = np.hypot(gx, gy)
    seuil = float(np.quantile(mag, PART_CONTOURS))
    ys, xs = np.nonzero(mag > max(seuil, 1e-3))
    if len(xs) < 20:
        return None
    dx, dy = gx[ys, xs] / mag[ys, xs], gy[ys, xs] / mag[ys, xs]

    rmin = max(4, int(min(w, h) * 0.08))
    rmax = int(max(w, h) * 0.5)
    rayons = np.arange(rmin, rmax + 1, dtype=np.float32)

    # Chaque contour vote le long de sa normale, dans les deux sens : la
    # pièce peut être plus claire ou plus sombre que le fond.
    acc = np.zeros((h, w), dtype=np.float32)
    for sens in (1, -1):
        cx = np.rint(xs[:, None] + sens * dx[:, None] * rayons[None, :]).astype(int)
        cy = np.rint(ys[:, None] + sens * dy[:, None] * rayons[None, :]).astype(int)
        ok = (cx >= 0) & (cx < w) & (cy >= 0) & (cy < h)
        np.add.at(acc, (cy[ok], cx[ok]), 1)
    acc = _flou(acc, 2)
    cy0, cx0 = np.unravel_index(int(np.argmax(acc)), acc.shape)

    # Rayon : à chaque distance du centre, la part du cercle couverte par des
    # contours orientés vers lui. On retient le plus grand rayon bien couvert,
    # c'est-à-dire le bord de la pièce plutôt que celui du cœur doré.
    vx, vy = xs - cx0, ys - cy0
    dist = np.hypot(vx, vy)
    aligne = np.abs((vx * dx + vy * dy) / np.maximum(dist, 1e-6)) > 0.85
    hist = np.bincount(np.rint(dist[aligne]).astype(int), minlength=rmax + 3)[: rmax + 3]
    hist = np.convolve(hist.astype(np.float32), [1, 1, 1], mode="same")
    couverture = hist / np.maximum(2 * np.pi * np.arange(len(hist)), 1)
    couverture[:rmin] = 0
    if couverture.max() < 0.15:
        return None
    r = int(np.nonzero(couverture >= 0.5 * couverture.max())[0].max())

    return cx0 / e, cy0 / e, r / e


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

    # Recadrage carré autour du disque. Image.crop remplit de noir ce qui
    # dépasse de la photo : on colle plutôt sur un carré blanc.
    cote = max(1, int(round(2 * r)))
    carre = Image.new("RGB", (cote, cote), (255, 255, 255))
    carre.paste(image, (int(round(r - cx)), int(round(r - cy))))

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
