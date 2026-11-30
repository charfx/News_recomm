"""
Embeddings + MMR (Maximal Marginal Relevance) : pertinence ET diversité.

Problème de l'embedding seul : les k contenus les plus proches du profil se
ressemblent souvent entre eux (5 articles sur le même procès, 3 vidéos sur le
même sommet). MMR re-classe les candidats en pénalisant ceux qui ressemblent
à ce qui est déjà sélectionné :

    MMR(c) = λ · sim(c, profil) − (1 − λ) · max_{s ∈ S} sim(c, s)

    λ = 1   -> pertinence pure (identique à l'algorithme `embedding`)
    λ = 0.7 -> défaut : surtout pertinent, mais sans doublons de sujet
    λ = 0   -> diversité pure

Même pipeline que tous les algorithmes (contrat Base.py) :
    fit(catalog, interactions)    -> hérité d'EmbeddingRecommender (vecteurs en base)
    build_profile(user)           -> hérité : même profil articles + vidéos
    recommend(profile, type, ...) -> pool de candidats pgvector, puis sélection MMR
    similar(item_key, ...)        -> hérité
S'applique aux articles ET aux vidéos (même espace de vecteurs).
"""
import numpy as np
import pandas as pd

from .Base import param, register
from .Embedding import EmbeddingRecommender, _split_key

DEFAULT_LAMBDA = 0.7     # cf. paramètre « λ MMR » de la page Algorithmes
POOL_FACTOR = 3          # candidats examinés = max(POOL_MIN, POOL_FACTOR × k)
POOL_MIN = 30


def mmr_order(relevance: np.ndarray, vectors: np.ndarray, k: int, lam: float) -> list[int]:
    """
    Sélection gloutonne MMR. relevance[i] = sim(candidat i, profil) ;
    vectors = vecteurs normalisés des candidats. Renvoie les indices choisis, dans l'ordre.
    """
    n = len(relevance)
    if n == 0:
        return []
    sim = vectors @ vectors.T                         # cosinus entre candidats (vecteurs normalisés)
    selected = [int(np.argmax(relevance))]            # 1er choix = le plus pertinent
    max_sim = sim[selected[0]].copy()                 # ressemblance max de chaque candidat à S
    remaining = np.ones(n, dtype=bool)
    remaining[selected[0]] = False
    while len(selected) < min(k, n):
        mmr = lam * relevance - (1 - lam) * max_sim
        mmr[~remaining] = -np.inf
        best = int(np.argmax(mmr))
        selected.append(best)
        remaining[best] = False
        max_sim = np.maximum(max_sim, sim[best])
    return selected


@register
class EmbeddingMMRRecommender(EmbeddingRecommender):
    name = "embedding_mmr"

    label = "Embeddings + MMR (diversité)"
    version = "1.0.0"
    summary = ("Même profil sémantique que les embeddings, puis re-classement MMR : on garde des "
               "contenus pertinents mais on évite qu'ils se ressemblent tous entre eux.")
    steps = [
        "Construire le profil sémantique du lecteur (articles ET vidéos aimés), comme les embeddings.",
        "Pool de candidats : les max(30, 3k) contenus du type demandé les plus proches du profil.",
        "Choisir d'abord le plus pertinent.",
        "Puis, à chaque tour, le candidat qui maximise λ · pertinence − (1 − λ) · ressemblance maximale avec ceux déjà choisis.",
        "S'arrêter à k contenus.",
    ]
    formula = ("MMR(c) = λ · sim(c, profil) − (1 − λ) · max_{s ∈ S} sim(c, s)\n"
               "λ = 1 → embeddings classiques ; λ = 0 → diversité pure")
    limitations = [
        "Un peu moins pertinent en moyenne que les embeddings seuls : c'est le prix de la diversité.",
        "Diversité limitée par la taille du pool et du catalogue (48 vidéos).",
    ]

    def __init__(self, lam: float = DEFAULT_LAMBDA):
        super().__init__()
        if not 0 <= lam <= 1:
            raise ValueError("λ doit être entre 0 et 1")
        self.lam = lam

    def parameters(self):
        return {
            **super().parameters(),
            "lambda": param(self.lam, "λ MMR", "1 = pertinence pure ; plus λ baisse, plus la liste est diversifiée."),
            "pool": param(f"max({POOL_MIN}, {POOL_FACTOR}·k)", "Candidats examinés"),
        }

    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        """
        1. pool = les max(30, 3k) contenus du type les plus proches du profil (pgvector) ;
        2. sélection MMR de k contenus dans ce pool.
        Le score renvoyé reste la pertinence sim(c, profil) ; l'ORDRE est celui du MMR.
        """
        self._check_item_type(item_type)
        exclude_ids = [i for t, i in map(_split_key, exclude) if t == item_type]
        pool = self._nearest(profile, item_type, exclude_ids,
                             max(POOL_MIN, POOL_FACTOR * k), with_vectors=True)
        if pool.empty:
            return self._format(None)
        order = mmr_order(pool["score"].to_numpy(dtype=float),
                          np.vstack(pool["vector"].to_numpy()), k, self.lam)
        return self._format(pool.iloc[order].drop(columns="vector"), sort=False)
