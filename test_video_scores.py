from sqlalchemy import create_engine
from sqlalchemy.orm import Session
from Backend.app.DB import DATABASE_URL
from Backend.app.Recommenders.score_videos import video_scores
from Backend.app.Recommenders.Embedding import EmbeddingRecommender

with Session(create_engine(DATABASE_URL)) as db:
    for r in video_scores(db):
        print(r)
    rec = EmbeddingRecommender()
    vs = video_scores(db, user_id=5)
    profile = rec.build_user_profile(None, vs)
    print(rec.recommend_videos(profile, [r["video_id"] for r in vs], k=5))