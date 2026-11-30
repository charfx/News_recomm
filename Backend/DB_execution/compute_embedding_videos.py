from sentence_transformers import SentenceTransformer
from sqlalchemy import create_engine, select, text
from sqlalchemy.orm import Session

from Backend.app.DB import DATABASE_URL
from Backend.app.Models import Video

MODEL_NAME = "all-MiniLM-L6-v2"      # le même que pour les articles
EXCLUDED = ("video",)                # format, pas un sujet
MIN_ARTICLES = 100                   # catégories trop petites = centroïde peu fiable
MIN_SIM = 0.0                       # en dessous : catégorie par défaut
DEFAULT_CAT = "news"


def video_text(v):
    tags = (v.tags or "").replace("|", ", ")
    return f"{v.title}. {v.description or ''}. {tags}"


MARGIN = 0.08   # une catégorie doit battre "news" d'au moins 0.03


def main():
    engine = create_engine(DATABASE_URL)
    model = SentenceTransformer(MODEL_NAME)

    with Session(engine) as session:
        # 1) Embeddings des vidéos
        videos = session.scalars(select(Video)).all()
        vectors = model.encode([video_text(v) for v in videos],
                               normalize_embeddings=True, show_progress_bar=True)
        for v, vec in zip(videos, vectors):
            v.embedding = vec.tolist()
        session.commit()
        print(f"{len(videos)} embeddings calculés")

        # 2) Similarité de chaque vidéo avec CHAQUE centroïde
        rows = session.execute(text("""
            WITH centroids AS (
                SELECT category, AVG(embedding) AS c
                FROM news
                WHERE embedding IS NOT NULL AND category <> ALL(:excluded)
                GROUP BY category
                HAVING COUNT(*) >= :min_n
            ),
            scores AS (
                SELECT v.id, v.title, c.category, 1 - (v.embedding <=> c.c) AS sim
                FROM videos v CROSS JOIN centroids c
            ),
            best AS (
                SELECT DISTINCT ON (id) id, title, category, sim
                FROM scores
                ORDER BY id, sim DESC
            )
            SELECT b.id, b.title, b.category, b.sim, n.sim AS news_sim
            FROM best b
            JOIN scores n ON n.id = b.id AND n.category = 'news'
        """), {"excluded": list(EXCLUDED), "min_n": MIN_ARTICLES}).all()

        # 3) Règle de la marge + contrôle qualité
        for vid, title, cat, sim, news_sim in rows:
            margin = sim - news_sim
            final = cat if margin >= MARGIN else DEFAULT_CAT
            session.execute(text("UPDATE videos SET category = :c WHERE id = :id"),
                            {"c": final, "id": vid})
            note = f"(meilleur: {cat} +{margin:.2f})" if final != cat else ""
            print(f"{final:<14} marge {margin:+.2f}  {title[:55]} {note}")
        session.commit()

if __name__ == "__main__":
    main()