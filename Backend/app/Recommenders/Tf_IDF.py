"""
Recommandation par TF-IDF, entraînée sur TOUT le catalogue (articles + vidéos).

Un seul vectoriseur, un seul vocabulaire : un article et une vidéo qui parlent du même
sujet partagent les mêmes mots, donc un profil construit sur l'un retrouve l'autre.
  - texte d'un article : titre + résumé
  - texte d'une vidéo  : titre + description + tags   (cf. data_loader.load_catalog)

Pipeline (contrat Base.py) :
    fit(catalog)                   -> matrice TF-IDF contenus × mots (lignes normalisées L2)
    build_profile(user)            -> moyenne pondérée des lignes des contenus aimés
    recommend(profile, type, ...)  -> cosinus avec les lignes du type demandé seulement
    similar(item_key, type, k)     -> contenus proches d'un contenu (même entre types)

Le vectoriseur est entraîné au démarrage : après un import de vidéos, redémarrer le backend.
"""
import numpy as np
import pandas as pd
from sklearn.feature_extraction.text import TfidfVectorizer

from Backend.app.reco_config import ITEM_TYPES
from .Base import BaseRecommender, param, register


@register
class TfidfRecommender(BaseRecommender):
    name = "tfidf"
    item_types = ITEM_TYPES

    label = "TF-IDF + cosinus"
    family = "content"
    version = "2.0.0"
    summary = ("Représente chaque contenu (article ou vidéo) par les mots qui le distinguent, dans un "
               "vocabulaire commun, et recommande ceux dont les mots ressemblent le plus à ce que "
               "le lecteur a aimé.")
    steps = [
        "Texte d'un article = titre + résumé ; texte d'une vidéo = titre + description + tags.",
        "Entraîner un seul vectoriseur TF-IDF sur tout le catalogue (articles + vidéos) : un vocabulaire commun.",
        "Profil = moyenne des vecteurs des contenus aimés (articles ET vidéos), pondérée par leur score.",
        "Similarité cosinus entre le profil et chaque contenu du type demandé.",
        "Exclure le déjà-vu et garder les k meilleurs.",
    ]
    formula = ("tfidf(t, d) = tf(t, d) × log((1 + N) / (1 + df(t))) + 1   (vecteurs normalisés L2)\n"
               "profil(u) = Σ w_i · x_i / Σ w_i   (w_i = score du data_loader, > 0)\n"
               "score(u, d) = profil(u) · x_d")
    limitations = [
        "Compare des mots, pas un sens : « resistance » aux antibiotiques ≈ « resistance » politique.",
        "Les contenus d'une autre langue ne partagent pas le vocabulaire.",
        "Entraîné au démarrage : un nouveau contenu n'est connu qu'après redémarrage du backend.",
    ]

    def __init__(self, max_features=50000, min_df=2):
        self.max_features, self.min_df = max_features, min_df
        self.vectorizer = TfidfVectorizer(stop_words="english", lowercase=True,
                                          max_features=max_features, min_df=min_df)

    def parameters(self):
        return {
            "max_features": param(self.max_features, "Taille max. du vocabulaire"),
            "min_df": param(self.min_df, "Fréquence documentaire minimale",
                            "Un mot doit apparaître dans au moins ce nombre de contenus."),
            "stop_words": param("english", "Mots vides retirés"),
        }

    def status(self):
        if not hasattr(self, "X"):
            return {}
        return {"Contenus indexés": int(self.X.shape[0]),
                "Mots du vocabulaire": int(self.X.shape[1]),
                "Articles": int(len(self.rows["news"])), "Vidéos": int(len(self.rows["video"]))}

    # ------------------------------------------------------------ fit
    def fit(self, catalog: pd.DataFrame, interactions=None):
        """catalog = load_catalog() : une ligne par contenu, colonne `text`."""
        self.catalog = catalog.reset_index(drop=True)
        self.X = self.vectorizer.fit_transform(self.catalog["text"])   # contenus × mots
        self.row_of = pd.Series(np.arange(len(self.catalog)), index=self.catalog["item_key"])
        # Lignes et sous-matrice de chaque type : la recherche ne parcourt que le type demandé
        self.rows = {t: np.flatnonzero(self.catalog["item_type"].to_numpy() == t)
                     for t in self.item_types}
        self.X_by_type = {t: self.X[r] for t, r in self.rows.items()}
        return self

    # ------------------------------------------------------------ contrat
    def build_profile(self, user_interactions: pd.DataFrame):
        """
        Profil = moyenne pondérée des lignes TF-IDF des contenus aimés (articles ET vidéos),
        poids = score fourni par le data_loader. Vecteur dense de la taille du vocabulaire, ou None.
        """
        pos = self.positive_interactions(user_interactions)
        pos = pos[pos["item_key"].isin(self.row_of.index)]
        if pos.empty:
            return None
        rows = self.row_of[pos["item_key"]].to_numpy()
        w = pos["score"].to_numpy(dtype=float)
        return np.asarray(self.X[rows].T @ w / w.sum()).ravel()

    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        """Cosinus profil × contenus du type demandé, hors `exclude` (item_key)."""
        self._check_item_type(item_type)
        rows = self.rows[item_type]
        scores = self.X_by_type[item_type] @ profile                 # une valeur par contenu du type
        excluded = self.row_of.reindex(list(exclude)).dropna().astype(int).to_numpy()
        if len(excluded):
            local = np.searchsorted(rows, excluded)                  # ligne globale -> position dans le type
            valid = (local < len(rows)) & (rows[np.minimum(local, len(rows) - 1)] == excluded)
            scores[local[valid]] = -np.inf
        top = np.argsort(scores)[::-1][:k]
        top = top[np.isfinite(scores[top])]
        out = self.catalog.iloc[rows[top]].copy()
        out["score"] = scores[top]
        return self._format(out)

    def similar(self, item_key_: str, item_type: str | None = None, k: int = 10) -> pd.DataFrame:
        """Contenus proches d'un contenu ; item_type=None -> tous types confondus."""
        if item_key_ not in self.row_of.index:
            raise ValueError(f"Contenu inconnu : {item_key_}")
        vec = self.X[int(self.row_of[item_key_])].toarray().ravel()
        targets = [item_type] if item_type else list(self.item_types)
        parts = [self.recommend(vec, t, exclude={item_key_}, k=k) for t in targets]
        return self._format(pd.concat(parts, ignore_index=True)).head(k)
