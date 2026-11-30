"""
POPULARITÉ : le même classement pour tous les lecteurs (non personnalisé).

    - articles : ranker LightGBM (LambdaRank) entraîné sur l'historique d'impressions MIND
                 (Popularity_cold_start.PopularityRecommender), top 100 gardé en mémoire ;
    - vidéos   : somme des scores de TOUS les spectateurs (interactions fusionnées,
                 décroissance comprise), départage par date de publication.

Activable par l'admin comme tout algorithme du registre. C'est aussi le repli
(démarrage à froid) utilisé par l'API quand un autre algorithme ne sait rien du lecteur.
"""
import time

import pandas as pd

from Backend.app.data_loader import load_all_interactions
from .Base import BaseRecommender, param, register
from .Popularity_cold_start import PopularityRecommender as ArticleRanker
from .Popularity_cold_start import MODEL_PATH

REFRESH_SECONDS = 60     # recalcul de la popularité des vidéos au plus toutes les 60 s


@register
class PopularityAlgorithm(BaseRecommender):
    name = "popularity"

    label = "Popularité (ranker appris + tendances vidéo)"
    family = "popularity"
    version = "2.0.0"
    summary = ("Recommande à tous les lecteurs ce qui marche auprès de tout le monde. Articles : "
               "un ranker LightGBM appris sur l'historique MIND ; vidéos : les plus regardées et "
               "aimées sur la plateforme. Sert aussi de démarrage à froid pour les autres algorithmes.")
    steps = [
        "Articles : calculer en SQL des features de popularité sans fuite temporelle (clics 1 h / 24 h, affichages, CTR lissé, âge, CTR de la catégorie).",
        "Les classer avec le ranker LightGBM (objectif LambdaRank) et garder le top 100 en mémoire.",
        "Vidéos : additionner les scores implicites de tous les spectateurs (avec décroissance), départager par date.",
        "Exclure ce que le lecteur a déjà vu et renvoyer les k premiers.",
    ]
    formula = ("articles : score(i) = LGBMRanker(clicks_1h, clicks_24h, imps_24h, ctr_smooth_24h, age_hours, cat_ctr_24h)\n"
               "ctr_smooth = (clics + 0,04 × 20) / (affichages + 20)\n"
               "vidéos   : pop(v) = Σ_u score(u, v)")
    limitations = [
        "Non personnalisé : tout le monde reçoit la même liste.",
        "Classement des articles figé à la fin de l'historique MIND (recalculé au démarrage).",
        "Favorise les contenus déjà populaires (effet « riche devient plus riche »).",
    ]

    def __init__(self):
        self.ranker = None

    # ------------------------------------------------------------ fit
    def fit(self, catalog: pd.DataFrame, interactions: pd.DataFrame | None = None):
        self.ranker = ArticleRanker().fit()
        videos = catalog[catalog["item_type"] == "video"]
        self.videos = videos.set_index("item_key")[["item_type", "item_id", "category", "title",
                                                     "published_at"]]
        self._video_popularity(interactions if interactions is not None else load_all_interactions())
        return self

    def _video_popularity(self, interactions: pd.DataFrame):
        vid = interactions[interactions["item_type"] == "video"] if len(interactions) else interactions
        self.video_pop = vid.groupby("item_key")["score"].sum() if len(vid) else pd.Series(dtype=float)
        self.built_at = time.time()

    def _refresh(self):
        if time.time() - self.built_at > REFRESH_SECONDS:
            self._video_popularity(load_all_interactions())

    # ------------------------------------------------------------ contrat
    def build_profile(self, user_interactions):
        """Non personnalisé : tout lecteur, même sans historique, a un « profil »."""
        return {"n_interactions": 0 if user_interactions is None else int(len(user_interactions))}

    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        self._check_item_type(item_type)
        excluded = set(exclude)
        if item_type == "news":
            seen_ids = [key.split(":", 1)[1] for key in excluded if key.startswith("news:")]
            df = self.ranker.recommend(k, exclude=seen_ids).rename(columns={"id": "item_id"})
            df["item_type"] = "news"
            return self._format(df, sort=False)

        self._refresh()
        df = self.videos[~self.videos.index.isin(excluded)].copy()
        df["score"] = self.video_pop.reindex(df.index).fillna(0.0).to_numpy()
        df["published_at"] = pd.to_datetime(df["published_at"], utc=True)
        df = df.sort_values(["score", "published_at"], ascending=False).head(k).reset_index()
        return self._format(df, sort=False)

    # ------------------------------------------------------------ description
    def sources(self):
        """Ce fichier + le ranker d'articles qu'il utilise."""
        from pathlib import Path
        ranker = Path(__file__).with_name("Popularity_cold_start.py")
        return super().sources() + [{"path": "app/Recommenders/Popularity_cold_start.py",
                                     "content": ranker.read_text(encoding="utf-8")}]

    def parameters(self):
        return {
            "model": param("LightGBM LGBMRanker (lambdarank)", "Modèle articles"),
            "top_n": param(100, "Articles classés gardés en mémoire"),
            "prior": param("CTR 0,04 · poids 20", "Lissage du CTR"),
            "video_refresh": param(f"{REFRESH_SECONDS} s", "Recalcul de la popularité vidéo"),
        }

    def status(self):
        if self.ranker is None:
            return {}
        return {"Articles classés": int(len(self.ranker.ranked)),
                "Vidéos ayant des interactions": int((self.video_pop > 0).sum()),
                "Modèle": MODEL_PATH.split("/")[-1]}
