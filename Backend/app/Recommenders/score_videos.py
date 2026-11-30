from sqlalchemy import text
from sqlalchemy.orm import Session

from Backend.app.reco_config import HALF_LIFE_DAYS

SQL = text("""
WITH agg AS (
    SELECT
        e.user_id,
        e.video_id,
        LEAST(COALESCE(SUM(e.watch_seconds), 0) / NULLIF(v.duration_s, 0), 1) AS completion,
        BOOL_OR(e.event_type = 'ended')                      AS ended,
        BOOL_OR(e.event_type = 'play')                       AS played,
        COUNT(*) FILTER (WHERE e.event_type = 'seek_backward') AS n_back,
        BOOL_OR(e.event_type = 'like')                       AS liked,
        BOOL_OR(e.event_type = 'share')                      AS shared,
        MAX(e.ts)                                            AS last_ts
    FROM video_events e
    JOIN videos v ON v.id = e.video_id
    WHERE CAST(:uid AS INTEGER) IS NULL OR e.user_id = :uid
    GROUP BY e.user_id, e.video_id, v.duration_s
)
SELECT
    user_id,
    video_id,
    completion,
    liked,
    shared,
    ended,
    last_ts,
    (
        CASE WHEN completion >= 0.5 THEN 2 ELSE 0 END
      + CASE WHEN ended  THEN 3 ELSE 0 END
      + LEAST(n_back, 2)
      + CASE WHEN liked  THEN 3 ELSE 0 END
      + CASE WHEN shared THEN 4 ELSE 0 END
      + CASE WHEN played AND completion < 0.1 AND NOT liked AND NOT shared
             THEN -1 ELSE 0 END
    ) * POWER(0.5, EXTRACT(EPOCH FROM (now() - last_ts)) / 86400.0 / :half_life)
      AS score
FROM agg
""")


def video_scores(db: Session, user_id: int | None = None):
    """
    Score implicite par (user, vidéo).
    - user_id donné  -> les scores de CET utilisateur (pour son profil)
    - user_id = None -> les scores de TOUS (pour la popularité)
    Renvoie une liste de dicts {user_id, video_id, completion, score}.
    """
    rows = db.execute(SQL, {"uid": user_id, "half_life": HALF_LIFE_DAYS}).mappings().all()
    return [{**r, "completion": float(r["completion"]), "score": float(r["score"])} for r in rows]