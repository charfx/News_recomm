"""
Filtrage COLLABORATIF par FACTORISATION MATRICIELLE avec biais, appris par SGD.

Modèle (Koren, « biased MF » / Funk SVD) — articles ET vidéos dans le même espace latent :

    r̂_ui = μ + b_u + b_i + p_u · q_i

    μ    moyenne globale des scores observés
    b_u  biais utilisateur (note en général plus haut / plus bas)
    b_i  biais contenu     (plaît en général plus / moins)
    p_u, q_i ∈ R^f : vecteurs latents (goûts / caractéristiques), f petit

Objectif régularisé (L2), sur les couples observés + négatifs échantillonnés :

    min Σ w_ui (r_ui − r̂_ui)² + λ_b (b_u² + b_i²) + λ_f (‖p_u‖² + ‖q_i‖²)

Données IMPLICITES : tous nos scores observés sont (presque) positifs. Sans négatifs, le
modèle apprendrait « tout plaît ». Échantillonnage négatif : à chaque époque, pour chaque
couple observé, N_NEG contenus non vus par l'utilisateur sont tirés et appris comme
« score 0 » avec un poids W_NEG < 1 (non vu ≠ détesté). Les scores négatifs réels
(not_interested, abandon vidéo) restent des exemples forts (poids 1).

Mise à jour SGD (e = r − r̂, écrêtée ; anciens p_u et q_i utilisés pour les deux mises à jour) :

    b_u ← b_u + η (w·e − λ_b b_u)          p_u ← p_u + η (w·e·q_i − λ_f p_u)
    b_i ← b_i + η (w·e − λ_b b_i)          q_i ← q_i + η (w·e·p_u − λ_f q_i)

Optimisation : scores mis à l'échelle r / SCORE_CAP ∈ [−1, 1], init N(0, 0.1), mélange à
chaque époque, pas décroissant η_t = η₀ / (1 + d·t), écrêtage de l'erreur, ARRÊT ANTICIPÉ
sur un jeu de validation (dernière interaction de chaque utilisateur), puis ré-entraînement
sur toutes les données avec le meilleur nombre d'époques.

Apprentissage « en mouvement » :
  1. entraînement complet au démarrage, puis à nouveau dès que le modèle a plus de
     RETRAIN_SECONDS (vérifié à la requête) ;
  2. FOLD-IN à chaque requête : contenus figés (b_i, q_i), on résout exactement le
     biais et le vecteur de l'utilisateur à partir de SES interactions à jour
     (régression ridge pondérée = même objectif que le SGD, côté utilisateur seul).
     Un nouvel utilisateur est donc servi dès sa première interaction.

Pipeline (contrat Base.py) :
    fit(catalog, interactions)    -> entraînement SGD
    build_profile(user)           -> fold-in : {b_u, p_u}
    recommend(profile, type, ...) -> r̂ sur les contenus du type, hors déjà-vu
    similar(item_key, ...)        -> cosinus entre vecteurs q_i (« proches par les goûts »)
"""
import time

import numpy as np
import pandas as pd

from Backend.app.data_loader import load_all_interactions
from Backend.app.reco_config import SCORE_CAP
from .Base import BaseRecommender, param, register

# ---------------------------------------------------------------- hyperparamètres
# Réglés par validation sur données synthétiques (200 users × 300 contenus, goûts connus) :
# λ_f = 0.05 écrasait les vecteurs vers 0 (|p| ≈ 0.02 : seuls les biais apprenaient, HR@10 = popularité) ;
# λ_f = 0.01 et η₀ = 0.1 : HR@10 = 0.375 contre 0.18 pour la popularité.
# Les cibles étant mises à l'échelle (r / 14 ≈ 0.1–0.4), le signal est faible : λ doit l'être aussi.
N_FACTORS = 8           # dimension f de l'espace latent (petite : peu de données)
LR = 0.1                # η₀
LR_DECAY = 0.01         # η_t = η₀ / (1 + d·t)
REG_FACTORS = 0.01      # λ_f
REG_BIAS = 0.01         # λ_b
MAX_EPOCHS = 200
PATIENCE = 10           # arrêt si la validation ne s'améliore plus pendant 10 époques
MIN_EPOCHS = 20         # époques minimales (et par défaut si aucune validation possible)
N_NEG = 4               # négatifs échantillonnés par couple observé
W_NEG = 0.3             # poids d'un négatif échantillonné
ERR_CLIP = 3.0          # écrêtage de l'erreur
INIT_STD = 0.1
SEED = 42
RETRAIN_SECONDS = 600   # ré-entraînement complet au plus toutes les 10 min
MIN_VAL_INTERACTIONS = 3  # un utilisateur doit avoir ≥ 3 interactions pour en prêter 1 à la validation


@register
class MatrixFactorizationRecommender(BaseRecommender):
    name = "mf_sgd"

    label = "Factorisation matricielle avec biais (SGD)"
    family = "collaborative"
    version = "1.0.0"
    summary = ("Apprend un espace latent où chaque lecteur et chaque contenu (article ou vidéo) devient "
               "un vecteur ; la prédiction combine moyenne globale, biais lecteur, biais contenu et "
               "affinité latente. Entraînée par SGD régularisé avec échantillonnage négatif.")
    steps = [
        "Couples (lecteur, contenu) observés, scores ramenés dans [−1, 1].",
        "Échantillonnage négatif : pour chaque couple observé, des contenus non vus appris comme « score 0 » avec un poids réduit.",
        "SGD : corriger biais lecteur, biais contenu et vecteurs latents dans le sens qui réduit l'erreur, avec régularisation L2.",
        "Arrêt anticipé sur la dernière interaction de chaque lecteur, puis ré-entraînement sur tout.",
        "Fold-in à chaque requête : contenus figés, biais et vecteur du lecteur résolus exactement à partir de ses interactions à jour.",
        "Ré-entraînement complet automatique à intervalle régulier.",
    ]
    formula = ("r̂_ui = μ + b_u + b_i + p_u · q_i\n"
               "min Σ w_ui (r_ui − r̂_ui)² + λ_b (b_u² + b_i²) + λ_f (‖p_u‖² + ‖q_i‖²)\n"
               "b_u ← b_u + η (w·e − λ_b b_u)      p_u ← p_u + η (w·e·q_i − λ_f p_u)\n"
               "b_i ← b_i + η (w·e − λ_b b_i)      q_i ← q_i + η (w·e·p_u − λ_f q_i)\n"
               "η_t = η₀ / (1 + d·t)")
    limitations = [
        "Ne recommande que des contenus déjà vus par au moins un lecteur.",
        "Avec très peu de lecteurs, les vecteurs latents apprennent peu : les biais dominent.",
        "Entraînement en Python pur, synchrone : à accélérer et passer en tâche de fond quand la base grandit.",
    ]

    def parameters(self):
        return {
            "factors": param(self.f, "Dimensions latentes (f)"),
            "lr": param(self.lr, "Pas d'apprentissage η₀"),
            "lr_decay": param(self.lr_decay, "Décroissance du pas (d)"),
            "reg_factors": param(self.reg_f, "Régularisation des vecteurs λ_f",
                                 "Trop forte, elle écrase les vecteurs vers 0 : seuls les biais apprennent."),
            "reg_bias": param(self.reg_b, "Régularisation des biais λ_b"),
            "negatives": param(self.n_neg, "Négatifs par interaction"),
            "neg_weight": param(self.w_neg, "Poids d'un négatif"),
            "max_epochs": param(self.max_epochs, "Époques max. (arrêt anticipé)"),
            "retrain": param(f"{self.retrain_seconds // 60} min", "Ré-entraînement complet"),
        }

    def status(self):
        if not hasattr(self, "keys"):
            return {}
        out = {"Lecteurs": int(len(self.users)), "Contenus avec vecteur": int(len(self.keys)),
               "Moyenne globale μ (échelle [−1, 1])": round(float(self.mu), 3),
               "Époques retenues": int(self.best_epochs)}
        if self.history:
            out["RMSE de validation (meilleure)"] = round(min(h["val_rmse"] for h in self.history), 4)
        out["Entraîné il y a"] = f"{int(time.time() - self.trained_at)} s"
        return out

    def __init__(self, n_factors=N_FACTORS, lr=LR, lr_decay=LR_DECAY, reg_factors=REG_FACTORS,
                 reg_bias=REG_BIAS, max_epochs=MAX_EPOCHS, patience=PATIENCE, min_epochs=MIN_EPOCHS,
                 n_neg=N_NEG, w_neg=W_NEG, seed=SEED, retrain_seconds=RETRAIN_SECONDS):
        self.f = n_factors
        self.lr, self.lr_decay = lr, lr_decay
        self.reg_f, self.reg_b = reg_factors, reg_bias
        self.max_epochs, self.patience, self.min_epochs = max_epochs, patience, min_epochs
        self.n_neg, self.w_neg = n_neg, w_neg
        self.seed = seed
        self.retrain_seconds = retrain_seconds

    # ================================================================ fit
    def fit(self, catalog: pd.DataFrame, interactions: pd.DataFrame | None = None):
        self.meta = catalog.set_index("item_key")[["item_type", "item_id", "category", "title"]]
        self._train(interactions if interactions is not None else load_all_interactions())
        return self

    def _train(self, interactions: pd.DataFrame):
        """Choisit le nombre d'époques sur une validation, puis ré-entraîne sur tout."""
        df = interactions[["user_id", "item_key", "score", "last_ts"]].copy()
        self.users = np.sort(df["user_id"].unique())
        self.keys = np.sort(df["item_key"].unique())
        self.user_pos = {int(u): j for j, u in enumerate(self.users)}
        self.key_pos = {k: j for j, k in enumerate(self.keys)}
        self.key_type = np.array([k.split(":", 1)[0] for k in self.keys])
        df["u"] = df["user_id"].map(self.user_pos)
        df["i"] = df["item_key"].map(self.key_pos)
        df["r"] = (df["score"].astype(float) / SCORE_CAP).clip(-1, 1)
        self.trained_at = time.time()
        self.history, self.final_history = [], []
        if df.empty:
            self._init_params(0, 0, 0.0)
            self.best_epochs = 0
            return

        # 1. Validation : la DERNIÈRE interaction des utilisateurs assez actifs
        df = df.sort_values("last_ts")
        counts = df.groupby("u")["i"].transform("size")
        val_mask = (counts >= MIN_VAL_INTERACTIONS) & ~df.duplicated("u", keep="last")
        train, val = df[~val_mask], df[val_mask]

        if len(val):
            self._sgd(train, epochs=self.max_epochs, val=val, n_users=len(self.users))
            best = int(np.argmin([h["val_rmse"] for h in self.history])) + 1
            self.best_epochs = max(best, self.min_epochs)
        else:
            self.best_epochs = self.min_epochs

        # 2. Modèle final : toutes les données, meilleur nombre d'époques
        self._sgd(df, epochs=self.best_epochs, val=None, n_users=len(self.users))

    def _init_params(self, n_users, n_items, mu):
        rng = np.random.default_rng(self.seed)
        self.mu = mu
        self.bu = np.zeros(n_users)
        self.bi = np.zeros(n_items)
        self.P = rng.normal(0, INIT_STD, (n_users, self.f))
        self.Q = rng.normal(0, INIT_STD, (n_items, self.f))

    def _samples(self, data: pd.DataFrame, seen: dict, rng) -> np.ndarray:
        """Observés (poids 1) + N_NEG négatifs par observé (cible 0, poids W_NEG), mélangés."""
        u = data["u"].to_numpy()
        i = data["i"].to_numpy()
        r = data["r"].to_numpy()
        n_items = len(self.keys)
        neg_u = np.repeat(u, self.n_neg)
        neg_i = rng.integers(0, n_items, len(neg_u))
        # rejeter les tirages déjà vus par l'utilisateur (non vu ≠ vu)
        ok = np.array([j not in seen[a] for a, j in zip(neg_u, neg_i)], dtype=bool)
        neg_u, neg_i = neg_u[ok], neg_i[ok]
        S = np.column_stack([
            np.concatenate([u, neg_u]).astype(float),
            np.concatenate([i, neg_i]).astype(float),
            np.concatenate([r, np.zeros(len(neg_u))]),
            np.concatenate([np.ones(len(u)), np.full(len(neg_u), self.w_neg)]),
        ])
        return S[rng.permutation(len(S))]

    def _sgd(self, data: pd.DataFrame, epochs: int, val, n_users: int):
        """Boucle SGD avec biais, régularisation, pas décroissant et écrêtage."""
        rng = np.random.default_rng(self.seed)
        self._init_params(n_users, len(self.keys), float(data["r"].mean()))
        seen = {u: set(g) for u, g in data.groupby("u")["i"]}
        if val is not None:                       # négatifs de validation FIXES (comparables d'une époque à l'autre)
            vseen = {u: seen.get(u, set()) | set(g) for u, g in val.groupby("u")["i"]}
            vs = self._samples(val, vseen, np.random.default_rng(self.seed + 1))
        best_rmse, stale = np.inf, 0
        history = []                              # une entrée par époque
        if val is not None:
            self.history = history                # phase de validation
        else:
            self.final_history = history          # modèle final

        for t in range(epochs):
            eta = self.lr / (1 + self.lr_decay * t)
            loss = 0.0
            for uf, jf, r, w in self._samples(data, seen, rng):
                u, j = int(uf), int(jf)
                pu, qi = self.P[u].copy(), self.Q[j].copy()           # anciennes valeurs
                e = float(np.clip(r - (self.mu + self.bu[u] + self.bi[j] + pu @ qi), -ERR_CLIP, ERR_CLIP))
                loss += w * e * e
                self.bu[u] += eta * (w * e - self.reg_b * self.bu[u])
                self.bi[j] += eta * (w * e - self.reg_b * self.bi[j])
                self.P[u] += eta * (w * e * qi - self.reg_f * pu)
                self.Q[j] += eta * (w * e * pu - self.reg_f * qi)

            entry = {"epoch": t + 1, "lr": eta, "train_loss": loss / max(len(data), 1)}
            history.append(entry)
            if val is not None:
                entry["val_rmse"] = self._rmse(vs)
                if entry["val_rmse"] < best_rmse - 1e-6:
                    best_rmse, stale = entry["val_rmse"], 0
                else:
                    stale += 1
                if stale >= self.patience and t + 1 >= self.min_epochs:
                    break

    def _rmse(self, S: np.ndarray) -> float:
        u, j = S[:, 0].astype(int), S[:, 1].astype(int)
        pred = self.mu + self.bu[u] + self.bi[j] + np.einsum("nf,nf->n", self.P[u], self.Q[j])
        w = S[:, 3]
        return float(np.sqrt((w * (S[:, 2] - pred) ** 2).sum() / w.sum()))

    def _maybe_retrain(self):
        if time.time() - self.trained_at > self.retrain_seconds:
            self._train(load_all_interactions())

    # ================================================================ contrat
    def build_profile(self, user_interactions: pd.DataFrame):
        """
        FOLD-IN : contenus figés, on résout exactement [b_u, p_u] pour cet utilisateur,
        avec ses interactions À JOUR. Négatifs : tous les contenus non vus, avec un poids
        total égal à celui de l'entraînement (N_NEG × W_NEG par couple observé).
        Régularisation × nombre d'échantillons de l'utilisateur (équivalent du SGD).
        """
        if user_interactions is None or user_interactions.empty:
            return None
        self._maybe_retrain()
        known = user_interactions[user_interactions["item_key"].isin(self.key_pos)]
        if known.empty or len(self.keys) == 0:
            return None

        pos = known["item_key"].map(self.key_pos).to_numpy()
        r = (known["score"].astype(float) / SCORE_CAP).clip(-1, 1).to_numpy()
        unseen = np.setdiff1d(np.arange(len(self.keys)), pos)
        w_each = self.w_neg * self.n_neg * len(pos) / max(len(unseen), 1)

        idx = np.concatenate([pos, unseen])
        y = np.concatenate([r, np.zeros(len(unseen))]) - self.mu - self.bi[idx]
        w = np.concatenate([np.ones(len(pos)), np.full(len(unseen), w_each)])
        X = np.column_stack([np.ones(len(idx)), self.Q[idx]])           # [1 | q_i]
        n_samples = len(pos) * (1 + self.n_neg)
        reg = np.diag([self.reg_b] + [self.reg_f] * self.f) * n_samples
        sol = np.linalg.solve(X.T @ (w[:, None] * X) + reg, X.T @ (w * y))
        return {"b_u": float(sol[0]), "p_u": sol[1:], "n_known": int(len(pos))}

    def predict(self, profile, cols: np.ndarray) -> np.ndarray:
        """r̂ (échelle [−1, 1]) pour les colonnes données."""
        return self.mu + profile["b_u"] + self.bi[cols] + self.Q[cols] @ profile["p_u"]

    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        """Contenus du type demandé triés par r̂, hors déjà-vu. Score renvoyé à l'échelle des scores (× SCORE_CAP)."""
        self._check_item_type(item_type)
        cols = np.flatnonzero(self.key_type == item_type)
        excluded = set(exclude)
        cols = np.array([j for j in cols if self.keys[j] not in excluded
                         and self.keys[j] in self.meta.index], dtype=int)
        if len(cols) == 0:
            return self._format(None)
        pred = self.predict(profile, cols)
        top = np.argsort(pred)[::-1][:k]
        df = self.meta.loc[self.keys[cols[top]]].reset_index()
        df["score"] = pred[top] * SCORE_CAP
        return self._format(df, sort=False)

    def similar(self, item_key_: str, item_type: str | None = None, k: int = 10) -> pd.DataFrame:
        """Contenus dont le vecteur latent q_i est le plus proche (cosinus) : « aimés par les mêmes »."""
        if item_key_ not in self.key_pos:
            raise ValueError(f"Contenu inconnu du modèle : {item_key_}")
        Qn = self.Q / np.maximum(np.linalg.norm(self.Q, axis=1, keepdims=True), 1e-12)
        sims = Qn @ Qn[self.key_pos[item_key_]]
        mask = self.keys != item_key_
        if item_type:
            self._check_item_type(item_type)
            mask &= self.key_type == item_type
        cols = np.flatnonzero(mask & np.isin(self.keys, self.meta.index))
        top = cols[np.argsort(sims[cols])[::-1][:k]]
        df = self.meta.loc[self.keys[top]].reset_index()
        df["score"] = sims[top]
        return self._format(df, sort=False)
