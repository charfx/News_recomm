import csv
from datetime import datetime
from pathlib import Path

from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from Backend.app.DB import DATABASE_URL
from Backend.app.Models import Video

ROOT = Path(__file__).resolve().parent.parent.parent      # News_recomm/
CSV_PATH = ROOT / "data" / "videos_clean.csv"


def load_rows():
    rows = []
    with CSV_PATH.open(encoding="utf-8") as f:
        for r in csv.DictReader(f):
            rows.append({
                "id": r["id"],
                "title": r["title"],
                "description": r["description"] or None,
                "tags": r["tags"] or None,
                "duration_s": int(r["duration_s"]),
                "thumbnail_url": r["thumbnail_url"] or None,
                "embed_url": r["embed_url"],
                # "2026-11-19T14:45:08Z" -> datetime avec fuseau UTC
                "published_at": datetime.fromisoformat(r["published_at"].replace("Z", "+00:00")),
            })
    return rows


def main():
    if not CSV_PATH.exists():
        raise SystemExit(f"CSV introuvable : {CSV_PATH} (lance d'abord import_videos.py)")

    rows = load_rows()
    engine = create_engine(DATABASE_URL)

    stmt = insert(Video).values(rows)
    # Idempotent : si l'id existe déjà, on met à jour le texte (pas category/embedding)
    stmt = stmt.on_conflict_do_update(
        index_elements=[Video.id],
        set_={c: stmt.excluded[c] for c in
              ["title", "description", "tags", "duration_s",
               "thumbnail_url", "embed_url", "published_at"]},
    )

    with Session(engine) as session:
        session.execute(stmt)
        session.commit()
        total = session.scalar(select(func.count()).select_from(Video))

    print(f"{len(rows)} vidéos lues dans le CSV, {total} vidéos dans la table videos")


if __name__ == "__main__":
    main()