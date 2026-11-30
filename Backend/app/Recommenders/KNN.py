"""
Filtrage COLLABORATIF par voisinage : k plus proches voisins UTILISATEURS,
similarité = corrélation de PEARSON.

Idée : « les lecteurs qui ont les mêmes goûts que vous ont aimé… ». On ne regarde pas
le texte des contenus, seulement la matrice utilisateurs × contenus (articles ET vidéos,
fournie par data_loader.interaction_matrix).

1. Similarité de Pearson entre u et v, sur les contenus qu'ils ont TOUS LES DEUX notés (I_uv) :

        sim(u,v) = Σ_{i∈I_uv} (r_ui − r̄_u)(r_vi − r̄_v)
                   ─────────────────────────────────────────────
                   √Σ_{i∈I_uv}(r_ui − r̄_u)² · √Σ_{i∈I_uv}(r_vi − r̄_v)²

   r̄_u = score moyen de u sur TOUS ses contenus (centrage : chacun note « à sa façon »).
   Au moins MIN_COMMON contenus en commun, sinon pas de similarité fiable.
   Pondération de signifiance : sim × min(|I_uv|, SHRINK) / SHRINK
   (3 contenus en commun ne valent pas 30).

2. Voisins N(u) = les K utilisateurs de similarité POSITIVE la plus forte.

3. Prédiction (formule de Resnick) pour un contenu i noté par au moins un voisin :

        r̂_ui = r̄_u + Σ_{v∈N(u), i notée par v} sim(u,v) · (r_vi − r̄_v)
                       ─────────────────────────────────────────────────
                       Σ_{v∈N(u), i notée par v} |sim(u,v)|

   Seuls les contenus à intérêt prédit POSITIF (r̂_ui > 0) sont recommandés.

Pipeline (contrat Base.py) :
    fit(catalog, interactions)    -> matrice users × contenus, moyennes, métadonnées
    build_profile(user)           -> voisins de l'utilisateur (calculés avec SES interactions à jour)
    recommend(profile, type, ...) -> prédictions sur les contenus du type demandé, notés par les voisins
Les scores (décroissance, plafond, poids par type) viennent du data_loader.
"""
import time

import numpy as np
import pandas as pd

from Backend.app.data_loader import interaction_matrix, load_all_interactions
from .Base import BaseRecommender, param, register

K_NEIGHBORS = 20        # nombre maximal de voisins
MIN_COMMON = 2          # contenus en commun minimum pour calculer une corrélation
SHRINK = 5              # pondération de signifiance : pleine confiance à partir de 5 contenus communs
REFRESH_SECONDS = 60    # la matrice des AUTRES utilisateurs est rechargée au plus toutes les 60 s
MIN_PREDICTION = 0.0    # seuls les contenus à intérêt prédit positif sont recommandés


@register
class UserKNNRecommender(BaseRecommender):
    name = "knn"

    label = "k plus proches voisins (utilisateurs, Pearson)"
    family = "collaborative"
    version = "1.0.0"
    summary = ("Trouve les lecteurs dont les goûts sont corrélés aux vôtres (corrélation de Pearson) "
               "et recommande ce qu'ils ont aimé — articles ET vidéos. N'utilise pas le texte des "
               "contenus, seulement la matrice utilisateurs × contenus.")
    steps = [
        "Construire la matrice utilisateurs × contenus (articles + vidéos) à partir des interactions fusionnées.",
        "Centrer les scores de chaque lecteur sur sa moyenne (chacun note « à sa façon »).",
        "Corrélation de Pearson avec chaque autre lecteur sur les contenus communs, pondérée par leur nombre.",
        "Garder les k voisins de corrélation positive la plus forte.",
        "Prédire l'intérêt (Resnick) pour les contenus notés par les voisins ; garder les prédictions positives.",
        "Sans voisin fiable : repli sur la popularité.",
    ]
    formula = ("sim(u,v) = Σᵢ (r_ui − r̄_u)(r_vi − r̄_v) / (√Σᵢ(r_ui − r̄_u)² · √Σᵢ(r_vi − r̄_v)²)\n"
               "sim'(u,v) = sim(u,v) · min(|I_uv|, 5) / 5\n"
               "r̂_ui = r̄_u + Σ_v sim'(u,v) · (r_vi − r̄_v) / Σ_v |sim'(u,v)|")
    limitations = [
        "Matrice très creuse : avec peu de lecteurs, beaucoup n'ont aucun voisin fiable.",
        "Ne recommande que des contenus déjà notés par un voisin (pas les nouveaux contenus).",
        "Peut renvoyer moins de k contenus.",
        "Coût en O(utilisateurs × contenus) par requête.",
    ]

    def __init__(self, k_neighbors=K_NEIGHBORS, min_common=MIN_COMMON, shrink=SHRINK,
                 refresh_seconds=REFRESH_SECONDS):
        self.k_neighbors = k_neighbors
        self.min_common = min_common
        self.shrink = shrink
        self.refresh_seconds = refresh_seconds

    def parameters(self):
        return {
            "neighbors": param(self.k_neighbors, "Voisins (k)", "Nombre maximal de lecteurs similaires."),
            "min_common": param(self.min_common, "Contenus communs minimum"),
            "shrink": param(self.shrink, "Pondération de signifiance",
                            "Pleine confiance à partir de ce nombre de contenus communs."),
            "min_prediction": param(MIN_PREDICTION, "Prédiction minimale recommandée"),
            "refresh": param(f"{self.refresh_seconds} s", "Rechargement de la matrice"),
        }

    def status(self):
        if not hasattr(self, "M"):
            return {}
        return {"Lecteurs dans la matrice": int(self.M.shape[0]),
                "Contenus dans la matrice": int(self.M.shape[1]),
                "Interactions": int(self.rated.sum()),
                "Matrice rechargée il y a": f"{int(time.time() - self.built_at)} s"}

    # ------------------------------------------------------------ fit
    def fit(self, catalog: pd.DataFrame, interactions: pd.DataFrame | None = None):
        """Retient les métadonnées du catalogue et construit la matrice users × contenus."""
        self.meta = catalog.set_index("item_key")[["item_type", "item_id", "category", "title"]]
        self._build(interactions if interactions is not None else load_all_interactions())
        return self

    def _build(self, interactions: pd.DataFrame):
        R, users, keys = interaction_matrix(interactions)
        self.users = users                                        # n_users
        self.keys = keys                                          # n_items (item_key)
        self.key_pos = {k: j for j, k in enumerate(keys)}
        self.key_type = np.array([k.split(":", 1)[0] for k in keys])
        self.M = R.toarray()                                      # scores (0 = pas d'interaction)
        # « noté » = une ligne existe dans les interactions (même si le score vaut 0)
        self.rated = np.zeros_like(self.M, dtype=bool)
        if len(interactions):
            rows = np.searchsorted(users, interactions["user_id"].to_numpy())
            cols = np.searchsorted(keys, interactions["item_key"].to_numpy())
            self.rated[rows, cols] = True
        counts = self.rated.sum(axis=1)
        self.means = np.divide(self.M.sum(axis=1), counts,
                               out=np.zeros(len(users)), where=counts > 0)
        self.built_at = time.time()

    def _refresh(self):
        """Les voisins évoluent : recharger leurs interactions si la matrice a vieilli."""
        if time.time() - self.built_at > self.refresh_seconds:
            self._build(load_all_interactions())

    # ------------------------------------------------------------ Pearson
    def pearson(self, r_u, rated_u, mean_u, v: int):
        """(similarité pondérée, nb de contenus communs) entre l'utilisateur u et la ligne v."""
        common = rated_u & self.rated[v]
        n = int(common.sum())
        if n < self.min_common:
            return 0.0, n
        du = r_u[common] - mean_u
        dv = self.M[v, common] - self.means[v]
        den = np.sqrt((du ** 2).sum() * (dv ** 2).sum())
        if den == 0:                                              # notes toutes identiques : indéfini
            return 0.0, n
        return float(du @ dv / den) * min(n, self.shrink) / self.shrink, n

    # ------------------------------------------------------------ contrat
    def build_profile(self, user_interactions: pd.DataFrame):
        """
        Profil = l'utilisateur (ses scores à jour) + ses K voisins de corrélation positive.
        None si aucun voisin fiable (pas assez de contenus en commun avec quiconque).
        """
        if user_interactions is None or user_interactions.empty:
            return None
        self._refresh()
        uid = int(user_interactions["user_id"].iloc[0])
        r_u = np.zeros(len(self.keys))
        rated_u = np.zeros(len(self.keys), dtype=bool)
        for key, score in zip(user_interactions["item_key"], user_interactions["score"]):
            j = self.key_pos.get(key)
            if j is not None:
                r_u[j], rated_u[j] = score, True
        mean_u = float(user_interactions["score"].mean())

        neighbors = []
        for v, other in enumerate(self.users):
            if int(other) == uid:
                continue
            sim, n = self.pearson(r_u, rated_u, mean_u, v)
            if sim > 0:
                neighbors.append((v, sim, n))
        if not neighbors:
            return None
        neighbors.sort(key=lambda x: x[1], reverse=True)
        neighbors = neighbors[: self.k_neighbors]
        return {"user_id": uid, "mean": mean_u,
                "neighbors": [(int(self.users[v]), sim, n) for v, sim, n in neighbors],
                "_rows": np.array([v for v, _, _ in neighbors]),
                "_sims": np.array([s for _, s, _ in neighbors])}

    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        """Prédiction de Resnick sur les contenus du type demandé, notés par au moins un voisin."""
        self._check_item_type(item_type)
        rows, sims = profile["_rows"], profile["_sims"]
        cols = np.flatnonzero(self.key_type == item_type)
        if len(cols) == 0:
            return self._format(None)

        rated = self.rated[np.ix_(rows, cols)]                    # voisins × contenus du type
        dev = (self.M[np.ix_(rows, cols)] - self.means[rows][:, None]) * rated
        num = sims @ dev
        den = np.abs(sims) @ rated
        support = rated.sum(axis=0)                               # nb de voisins ayant noté le contenu

        keep = den > 0
        excluded = set(exclude)
        out = []
        for j, ok in zip(cols, keep):
            key = self.keys[j]
            if not ok or key in excluded or key not in self.meta.index:
                continue
            out.append(key)
        if not out:
            return self._format(None)

        pos = {self.keys[j]: idx for idx, j in enumerate(cols)}
        df = self.meta.loc[out].reset_index()
        idx = [pos[key] for key in out]
        df["score"] = profile["mean"] + num[idx] / den[idx]
        df["n_neighbors"] = support[idx]
        # On ne recommande que ce qui devrait PLAIRE : intérêt prédit > 0.
        # (Un contenu que les voisins ont moins aimé que d'habitude a une prédiction basse ou négative.)
        df = df[df["score"] > MIN_PREDICTION]
        df = df.sort_values(["score", "n_neighbors"], ascending=False).head(k)
        return self._format(df, sort=False)
