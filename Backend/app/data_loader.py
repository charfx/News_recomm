"""
Couche DONNÉES de la recommandation.

Le data_loader est le seul endroit qui lit les tables brutes (news, videos, events,
video_events) pour la recommandation. Il livre aux algorithmes trois formats
indépendants du type de contenu :

    load_catalog()               -> tous les contenus recommandables (articles + vidéos)
    load_interactions(user_id)   -> un score par couple (user, contenu), fusionné
    load_raw_events(user_id)     -> les événements un par un (modèles de séquence)
    interaction_matrix(df)       -> matrice creuse users × contenus (algos de voisinage)

Chaque contenu est identifié par (item_type, item_id) et par une clé unique
item_key = "news:N55528" / "video:Hd1-u8WjDWI".

Les règles (décroissance, plafond, poids par type, « déjà vu ») viennent de
reco_config : les algorithmes reçoivent des scores déjà prêts et ne les recalculent pas.
"""
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.sparse import csr_matrix
from sqlalchemy import text

from Backend.app.DB import engine
from Backend.app.reco_config import (HALF_LIFE_DAYS, SCORE_CAP, TYPE_WEIGHT,
                                     VIDEO_SEEN_COMPLETION, item_key)
from Backend.app.Recommenders.score_videos import SQL as VIDEO_SCORES_SQL

DATA_PATH = Path(__file__).resolve().parents[2] / "data" / "news_clean.csv"

INTERACTION_COLUMNS = ["user_id", "item_type", "item_id", "item_key", "score",
                       "raw_score", "last_ts", "n_events", "completion", "seen"]


# ===================================================================== Catalogue
CATALOG_SQL = text("""
    SELECT 'news' AS item_type, id AS item_id, category, title,
           title || ' ' || COALESCE(abstract, '') AS text,
           published_at
    FROM news
    UNION ALL
    SELECT 'video', id, category, title,
           title || '. ' || COALESCE(description, '') || '. '
                 || REPLACE(COALESCE(tags, ''), '|', ', '),
           published_at
    FROM videos
    ORDER BY item_type, item_id
""")


def load_catalog() -> pd.DataFrame:
    """
    Tous les contenus recommandables, une ligne par contenu, index 0..n-1.
    Colonnes : item_type, item_id, item_key, category, title, text, published_at.
    Le texte vidéo est le même que celui utilisé pour calculer son embedding.
    """
    cat = pd.read_sql(CATALOG_SQL, engine)
    cat["item_key"] = cat["item_type"] + ":" + cat["item_id"]
    cat["text"] = cat["text"].fillna("")
    return cat[["item_type", "item_id", "item_key", "category", "title",
                "text", "published_at"]].reset_index(drop=True)


# ================================================================= Interactions
NEWS_SCORES_SQL = text("""
    SELECT user_id,
           news_id         AS item_id,
           SUM(weight)     AS raw_score,
           MAX(ts)         AS last_ts,
           COUNT(*)        AS n_events
    FROM events
    WHERE CAST(:uid AS INTEGER) IS NULL OR user_id = :uid
    GROUP BY user_id, news_id
""")


def _news_interactions(user_id):
    df = pd.read_sql(NEWS_SCORES_SQL, engine, params={"uid": user_id})
    if df.empty:
        return pd.DataFrame(columns=INTERACTION_COLUMNS)
    age_days = (pd.Timestamp.now(tz="UTC")
                - pd.to_datetime(df["last_ts"], utc=True)).dt.total_seconds() / 86400
    decay = 0.5 ** (age_days / HALF_LIFE_DAYS)
    df["raw_score"] = df["raw_score"].astype(float)
    df["score"] = df["raw_score"].clip(-SCORE_CAP, SCORE_CAP) * decay
    df["completion"] = np.nan
    df["seen"] = True                                   # article touché = déjà vu
    df["item_type"] = "news"
    return df


def _video_interactions(user_id):
    df = pd.read_sql(VIDEO_SCORES_SQL, engine,
                     params={"uid": user_id, "half_life": HALF_LIFE_DAYS})
    if df.empty:
        return pd.DataFrame(columns=INTERACTION_COLUMNS)
    df = df.rename(columns={"video_id": "item_id"})
    df["completion"] = df["completion"].astype(float)
    df["score"] = df["score"].astype(float).clip(-SCORE_CAP, SCORE_CAP)  # décroissance déjà dans le SQL
    df["raw_score"] = np.nan                            # le SQL vidéo ne livre que le score décru
    df["n_events"] = np.nan
    df["seen"] = (df["completion"] >= VIDEO_SEEN_COMPLETION) | (df["score"] > 0)
    df["item_type"] = "video"
    return df


def load_interactions(user_id: int | None = None) -> pd.DataFrame:
    """
    Interactions FUSIONNÉES articles + vidéos, une ligne par couple (user, contenu).
      - user_id donné -> cet utilisateur (profil, « déjà vu »)
      - user_id None  -> tous les utilisateurs (popularité, voisinage, évaluation)

    Colonnes :
      user_id, item_type, item_id, item_key,
      score      : signal final = plafonné × décroissance × poids du type (α)
      raw_score  : somme brute des poids (articles ; NaN pour les vidéos)
      last_ts    : dernière interaction
      n_events   : nombre d'événements (articles ; NaN pour les vidéos)
      completion : part regardée (vidéos ; NaN pour les articles)
      seen       : à exclure des recommandations de cet utilisateur
    """
    parts = [p for p in (_news_interactions(user_id), _video_interactions(user_id))
             if not p.empty]
    if not parts:
        return pd.DataFrame(columns=INTERACTION_COLUMNS)
    df = pd.concat(parts, ignore_index=True)
    df["score"] = df["score"] * df["item_type"].map(TYPE_WEIGHT).fillna(1.0)
    df["item_key"] = [item_key(t, i) for t, i in zip(df["item_type"], df["item_id"])]
    df["last_ts"] = pd.to_datetime(df["last_ts"], utc=True)
    df["user_id"] = df["user_id"].astype(int)
    df["seen"] = df["seen"].astype(bool)
    return df[INTERACTION_COLUMNS]


def load_user_interactions(user_id: int) -> pd.DataFrame:
    """Raccourci : les interactions fusionnées d'un utilisateur."""
    return load_interactions(user_id)


def load_all_interactions() -> pd.DataFrame:
    """Raccourci : les interactions fusionnées de tous les utilisateurs."""
    return load_interactions(None)


# ============================================================ Événements bruts
RAW_EVENTS_SQL = text("""
    SELECT user_id, 'news' AS item_type, news_id AS item_id, event_type, ts,
           weight, NULL::float AS watch_seconds, session_id
    FROM events
    WHERE CAST(:uid AS INTEGER) IS NULL OR user_id = :uid
    UNION ALL
    SELECT user_id, 'video', video_id, event_type, ts,
           NULL::float, watch_seconds, session_id
    FROM video_events
    WHERE CAST(:uid AS INTEGER) IS NULL OR user_id = :uid
    ORDER BY ts
""")


def load_raw_events(user_id: int | None = None) -> pd.DataFrame:
    """Tous les événements, articles + vidéos, dans l'ordre chronologique."""
    df = pd.read_sql(RAW_EVENTS_SQL, engine, params={"uid": user_id})
    df["item_key"] = df["item_type"] + ":" + df["item_id"]
    return df


# ======================================================== Matrice de voisinage
def interaction_matrix(interactions: pd.DataFrame, positive_only: bool = False):
    """
    Matrice creuse users × contenus pour les algorithmes de voisinage (KNN, ALS...).
    Renvoie (R, user_ids, item_keys) : R[u, i] = score de user_ids[u] pour item_keys[i].
    """
    df = interactions[interactions["score"] > 0] if positive_only else interactions
    user_ids = np.sort(df["user_id"].unique())
    item_keys = np.sort(df["item_key"].unique())
    rows = np.searchsorted(user_ids, df["user_id"].to_numpy())
    cols = np.searchsorted(item_keys, df["item_key"].to_numpy())
    R = csr_matrix((df["score"].to_numpy(dtype=float), (rows, cols)),
                   shape=(len(user_ids), len(item_keys)))
    return R, user_ids, item_keys


# ========================================== Anciennes fonctions (transition)
# Encore utilisées par main.py tant que les algorithmes ne sont pas migrés
# (étapes 2 à 4). À supprimer à la fin de la migration.
def load_news() -> pd.DataFrame:
    """[OBSOLÈTE -> load_catalog] Articles avec les colonnes attendues par l'ancien TF-IDF."""
    sql = """
        SELECT id AS "News_id", category AS "Category",
               title AS "Title", COALESCE(abstract, '') AS "Abstract"
        FROM news
        ORDER BY id
    """
    news = pd.read_sql(sql, engine)
    news["text"] = news["Title"] + " " + news["Abstract"]
    return news


def load_user_events(user_id: int) -> pd.DataFrame:
    """[OBSOLÈTE -> load_user_interactions] Somme des poids par article."""
    sql = """
        SELECT news_id, SUM(weight) AS score, MAX(ts) AS last_ts
        FROM events
        WHERE user_id = %(uid)s
        GROUP BY news_id
    """
    return pd.read_sql(sql, engine, params={"uid": user_id})
