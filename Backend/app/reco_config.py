"""
Règles communes de la recommandation : UNE seule source de vérité.

Tout ce qui transforme une interaction brute en signal (décroissance, plafond,
poids d'un type de contenu, « déjà vu ») est réglé ici et lu par le data_loader,
le score vidéo et le tableau de bord. Aucun algorithme ne doit redéfinir ces valeurs.
"""

ITEM_TYPES = ("news", "video")

HALF_LIFE_DAYS = 7          # un signal perd la moitié de son poids en 7 jours
SCORE_CAP = 14.0            # plafond |score| d'un couple (user, contenu) — ≈ max d'un article (1+2+1+3+3+4) et d'une vidéo (2+3+2+3+4)
TYPE_WEIGHT = {             # α : poids relatif d'un type de contenu dans le profil
    "news": 1.0,
    "video": 1.0,
}
VIDEO_SEEN_COMPLETION = 0.5  # une vidéo est « vue » à partir de 50 % de complétion (ou score > 0)


def item_key(item_type: str, item_id: str) -> str:
    """Identifiant unique tous contenus confondus : 'news:N55528', 'video:Hd1-u8WjDWI'."""
    return f"{item_type}:{item_id}"
