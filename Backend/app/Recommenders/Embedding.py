"""
Recommandation par EMBEDDINGS (all-MiniLM-L6-v2, 384 dimensions, pgvector).

Articles et vidéos sont encodés par le même modèle : ils vivent dans le même espace,
on peut donc construire UN profil à partir des deux et chercher dans l'un ou l'autre.

Pipeline (contrat Base.py) :
    fit(catalog, interactions)     -> rien à entraîner : vérifie la couverture des vecteurs
    build_profile(user)            -> moyenne pondérée des vecteurs consultés, normalisée
    recommend(profile, type, ...)  -> plus proches voisins (cosinus) dans news ou videos
    similar(item_key, type, k)     -> contenus proches d'un contenu (même entre types)
"""
import numpy as np
import pandas as pd
from sqlalchemy import text

from Backend.app.DB import engine
from Backend.app.reco_config import ITEM_TYPES
from .Base import BaseRecommender, param, register

# item_type -> table SQL. Liste FERMÉE : jamais de nom de table venant de l'extérieur.
TABLES = {"news": "news", "video": "videos"}


def _split_key(key: str):
    """'video:abc' -> ('video', 'abc')."""
    item_type, _, item_id = key.partition(":")
    return item_type, item_id


@register
class EmbeddingRecommender(BaseRecommender):
    name = "embedding"
    item_types = ITEM_TYPES

    label = "Embeddings sémantiques"
    family = "content"
    version = "2.0.0"
    summary = ("Un modèle de langue transforme chaque article et chaque vidéo en un vecteur de 384 "
               "dimensions qui capture le sens ; PostgreSQL (pgvector) trouve les contenus les plus "
               "proches du profil du lecteur.")
    steps = [
        "Pré-calculer l'embedding (all-MiniLM-L6-v2, 384 dim.) de chaque article et de chaque vidéo, stocké dans PostgreSQL.",
        "Profil = moyenne des vecteurs des contenus aimés (articles ET vidéos), pondérée par leur score, puis normalisée.",
        "Chercher les plus proches voisins du profil avec l'opérateur cosinus <=> de pgvector, dans la table du type demandé.",
        "Exclure le déjà-vu et garder les k meilleurs.",
    ]
    formula = ("profil(u) = normalise(Σ w_i · e_i)\n"
               "sim(u, i) = 1 − distance_cos(profil(u), e_i)")
    limitations = [
        "Modèle « boîte noire » : difficile d'expliquer une recommandation.",
        "Calcul des embeddings hors du conteneur (sentence-transformers), à l'import.",
        "Approche par contenu : ignore les goûts des autres lecteurs.",
        "Les contenus les plus proches se ressemblent souvent entre eux (voir Embeddings + MMR).",
    ]

    def __init__(self):
        self.coverage = {}            # {item_type: nb de contenus ayant un vecteur}

    def parameters(self):
        return {
            "model": param("all-MiniLM-L6-v2", "Modèle d'embedding"),
            "dimensions": param(384, "Dimensions des vecteurs"),
            "distance": param("cosinus (pgvector <=>)", "Distance"),
        }

    def status(self):
        return {f"Vecteurs {'articles' if t == 'news' else 'vidéos'}": int(n)
                for t, n in self.coverage.items()}

    # ------------------------------------------------------------ fit
    def fit(self, catalog=None, interactions=None):
        """Les vecteurs sont déjà calculés et stockés en base : on mesure juste la couverture."""
        with engine.connect() as conn:
            for item_type, table in TABLES.items():
                self.coverage[item_type] = conn.execute(text(
                    f"SELECT COUNT(*) FROM {table} WHERE embedding IS NOT NULL")).scalar()
        return self

    # ------------------------------------------------------------ outils
    def _vectors(self, item_type: str, ids) -> dict:
        """{item_id: vecteur numpy} pour les ids donnés d'un type de contenu."""
        ids = list(ids)
        if not ids:
            return {}
        with engine.connect() as conn:
            rows = conn.execute(text(
                f"SELECT id, embedding::real[] FROM {TABLES[item_type]} "
                "WHERE id = ANY(:ids) AND embedding IS NOT NULL"),
                {"ids": ids}).all()
        return {r[0]: np.array(r[1]) for r in rows}

    def _nearest(self, vector, item_type: str, exclude_ids, k: int,
                 with_vectors: bool = False) -> pd.DataFrame:
        """
        Les k contenus du type donné les plus proches du vecteur (cosinus, pgvector).
        with_vectors=True ajoute la colonne `vector` (numpy) : utile pour re-classer (MMR).
        """
        extra = ", embedding::real[] AS vector" if with_vectors else ""
        sql = text(f"""
            SELECT id, category, title,
                   1 - (embedding <=> CAST(:p AS vector)) AS score{extra}
            FROM {TABLES[item_type]}
            WHERE embedding IS NOT NULL AND NOT (id = ANY(:excl))
            ORDER BY embedding <=> CAST(:p AS vector)
            LIMIT :k
        """)
        with engine.connect() as conn:
            rows = conn.execute(sql, {"p": str(np.asarray(vector).tolist()),
                                      "excl": list(exclude_ids), "k": k}).mappings().all()
        cols = ["id", "category", "title", "score"] + (["vector"] if with_vectors else [])
        df = pd.DataFrame(rows, columns=cols)
        if with_vectors and not df.empty:
            df["vector"] = df["vector"].map(np.asarray)
        df = df.rename(columns={"id": "item_id"})
        df["item_type"] = item_type
        return df

    # ------------------------------------------------------------ contrat
    def build_profile(self, user_interactions: pd.DataFrame):
        """
        Profil = moyenne pondérée des vecteurs de TOUS les contenus aimés
        (articles + vidéos), poids = score fourni par le data_loader
        (déjà décru, plafonné, pondéré par type). Vecteur 384 normalisé, ou None.
        """
        pos = self.positive_interactions(user_interactions)
        weights, vectors = [], []
        for item_type, group in pos.groupby("item_type"):
            if item_type not in TABLES:
                continue
            vecs = self._vectors(item_type, group["item_id"])
            for item_id, score in zip(group["item_id"], group["score"]):
                if item_id in vecs:
                    weights.append(float(score))
                    vectors.append(vecs[item_id])
        if not weights:
            return None

        W = np.array(weights)
        profile = (W[:, None] * np.vstack(vectors)).sum(axis=0) / W.sum()
        norm = np.linalg.norm(profile)
        return profile / norm if norm else None

    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        """Les k contenus du type demandé les plus proches du profil, hors `exclude` (item_key)."""
        self._check_item_type(item_type)
        exclude_ids = [i for t, i in map(_split_key, exclude) if t == item_type]
        return self._format(self._nearest(profile, item_type, exclude_ids, k))

    def similar(self, item_key_: str, item_type: str | None = None, k: int = 10) -> pd.DataFrame:
        """
        Contenus proches d'un contenu. item_type=None -> cherche dans tous les types
        (ex. : vidéos ET articles proches d'une vidéo).
        """
        src_type, src_id = _split_key(item_key_)
        if src_type not in TABLES:
            raise ValueError(f"Clé de contenu invalide : {item_key_}")
        vec = self._vectors(src_type, [src_id]).get(src_id)
        if vec is None:
            return self._format(None)
        targets = [item_type] if item_type else list(TABLES)
        parts = []
        for t in targets:
            self._check_item_type(t)
            excl = [src_id] if t == src_type else []
            parts.append(self._nearest(vec, t, excl, k))
        return self._format(pd.concat(parts, ignore_index=True)).head(k)
