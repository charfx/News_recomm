from fastapi import FastAPI, Depends, HTTPException
from sqlalchemy.orm import Session
from Backend.app.DB import SessionLocal
from Backend.app.Models import News
from fastapi.middleware.cors import CORSMiddleware
from Backend.app.data_loader import load_catalog, load_all_interactions, load_user_interactions
from Backend.app.Recommenders.Base import REGISTRY
# Importer un module d'algorithme suffit à l'inscrire dans REGISTRY (@register)
from Backend.app.Recommenders import Popularity, Tf_IDF, Embedding, Embedding_MMR, KNN, MF_SGD  # noqa: F401
import uuid
from datetime import datetime, timezone
from pydantic import BaseModel
from Backend.app.Models import User, UserSession, Event
from typing import Literal
from Backend.app.auth import get_current_user, require_admin,create_token, hash_password, verify_password
from sqlalchemy import func, distinct
from Backend.app.Models import User, UserSession, Event,AppSetting
from Backend.app.Recommenders.score_videos import video_scores

app = FastAPI(title="News Recommender API")

# Pipeline unifié : chaque algorithme du registre est entraîné une fois, au démarrage,
# sur le catalogue complet (articles + vidéos) et les interactions fusionnées.
# Après un import de vidéos : redémarrer le backend pour ré-entraîner.
_CATALOG = load_catalog()
_INTERACTIONS = load_all_interactions()
RECOMMENDERS = {name: cls().fit(_CATALOG, _INTERACTIONS) for name, cls in REGISTRY.items()}
del _CATALOG, _INTERACTIONS

POP = RECOMMENDERS["popularity"].ranker            # cold start articles (même ranker, entraîné une seule fois)

# Ordre d'affichage (page Algorithmes, sélecteur de l'accueil) ; un nouvel algo du registre s'ajoute à la fin
ALGO_ORDER = ["popularity", "tfidf", "embedding", "embedding_mmr", "knn", "mf_sgd"]
ALGO_FAMILIES = [
    {"id": "popularity", "name": "Popularité",
     "description": "Recommandent ce qui marche auprès de tout le monde. Servent aussi de démarrage à froid "
                    "quand on ne connaît pas encore le lecteur."},
    {"id": "content", "name": "Basés sur le contenu",
     "description": "Comparent le texte ou le sens des contenus à ce que le lecteur a déjà aimé : "
                    "pas besoin des autres lecteurs."},
    {"id": "collaborative", "name": "Filtrage collaboratif",
     "description": "S'appuient sur les interactions de tous les lecteurs : « ceux qui vous ressemblent ont aimé… ». "
                    "N'utilisent pas le texte des contenus."},
    {"id": "hybrid", "name": "Hybrides",
     "description": "Combinent plusieurs familles pour cumuler leurs forces."},
]


def ordered_algorithms() -> list[str]:
    return ([a for a in ALGO_ORDER if a in RECOMMENDERS]
            + sorted(a for a in RECOMMENDERS if a not in ALGO_ORDER))

app.add_middleware(CORSMiddleware,
    allow_origins=["http://127.0.0.1:5500", "http://localhost:5500"],
    allow_methods=["*"], allow_headers=["*"])



def get_db():
    db = SessionLocal()
    try:
        yield db          
    finally:
        db.close()        

@app.get("/news")
def list_news(limit: int = 20, offset: int = 0, db: Session = Depends(get_db)):
    rows = (db.query(News).order_by(News.published_at.desc())
              .offset(offset).limit(limit).all())
    return [{"id": n.id, "category": n.category, "title": n.title,
             "abstract": n.abstract, "published_at": n.published_at} for n in rows]

def recommend_items(db: Session, user_id: int, item_type: str, k: int) -> dict:
    """
    Point d'entrée UNIQUE de la recommandation, articles comme vidéos :
    interactions fusionnées -> algorithme choisi par l'admin -> recommend_for.
    Repli sur la popularité si l'utilisateur est inconnu de l'algo (cold start)
    ou s'il ne reste aucun candidat.
    """
    algo = get_active_algorithm(db)                 # choisi par l'admin, pas par le client
    model = RECOMMENDERS[algo]
    user = load_user_interactions(user_id)          # articles + vidéos
    recos = model.recommend_for(user, item_type, k=k)
    seen_ids = [key.split(":", 1)[1] for key in model.seen_keys(user)
                if key.startswith(item_type + ":")]

    if recos is None or recos.empty:                # cold start
        if item_type == "news":
            pop = POP.recommend(k, exclude=seen_ids)
            return {"algorithm": algo, "strategy": "popularity_ranker",
                    "items": pop.to_dict(orient="records")}
        return {"algorithm": algo, "strategy": "popularity_videos",
                "items": video_popularity(db, set(seen_ids), k)}

    if item_type == "news":
        items = (recos.rename(columns={"item_id": "id"})[["id", "category", "title", "score"]]
                      .to_dict(orient="records"))
    else:
        items = video_items(db, recos["item_id"].tolist(),
                            dict(zip(recos["item_id"], recos["score"].astype(float))))
    return {"algorithm": algo, "strategy": algo, "items": items}


@app.get("/recommendations")
def recommendations(k: int = 10, db: Session = Depends(get_db),
                    current: dict = Depends(get_current_user)):
    k = max(1, min(k, 50))
    return recommend_items(db, current["user_id"], "news", k)


@app.get("/news/{news_id}")
def get_news(news_id: str, db: Session = Depends(get_db)):
    n = db.get(News, news_id)
    if not n:
        raise HTTPException(404, "Article introuvable")
    return {"id": n.id, "category": n.category, "subcategory": n.subcategory,
            "title": n.title, "abstract": n.abstract, "url": n.url,
            "published_at": n.published_at}


WEIGHTS = {"click": 1, "read": 2, "scroll75": 1, "like": 3,
           "save": 3, "share": 4, "not_interested": -4, "bounce": -1}

class LoginIn(BaseModel):
    email: str
    password: str
class RegisterIn(BaseModel):
    email: str
    password: str    

class EventIn(BaseModel):
    news_id: str
    event_type: str


def open_session(user, db):
    s = UserSession(id=str(uuid.uuid4()), user_id=user.id)
    db.add(s); db.commit()
    token = create_token(user.id, user.role, s.id)
    return {"token": token, "role": user.role, "email": user.email}


@app.post("/register")
def register(data: RegisterIn, db: Session = Depends(get_db)):
    email = data.email.strip().lower()
    if len(data.password) < 6:
        raise HTTPException(400, "Mot de passe trop court (6 caractères minimum)")
    user = db.query(User).filter_by(email=email).first()
    if user and user.password_hash != "-":
        raise HTTPException(409, "Ce compte existe déjà")
    if user:                                   # ancien compte de test : on lui donne un mot de passe
        user.password_hash = hash_password(data.password)
    else:
        user = User(email=email, password_hash=hash_password(data.password), role="user")
        db.add(user)
    db.commit()
    return open_session(user, db)


@app.post("/login")
def login(data: LoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter_by(email=data.email.strip().lower()).first()
    if not user or not verify_password(data.password, user.password_hash):
        raise HTTPException(401, "Email ou mot de passe incorrect")
    return open_session(user, db)


@app.get("/me")
def me(current: dict = Depends(get_current_user)):
    return current

UNIQUE_EVENTS = {"like", "share", "save", "not_interested"}   # au niveau du module, près de WEIGHTS

@app.post("/events")
def add_event(e: EventIn, db: Session = Depends(get_db),
              current: dict = Depends(get_current_user)):
    user_id, session_id = current["user_id"], current["session_id"]
    if e.event_type not in WEIGHTS:
        raise HTTPException(400, "Type d'événement inconnu")

    if e.event_type in UNIQUE_EVENTS:
        exists = (db.query(Event)
                    .filter_by(user_id=user_id, news_id=e.news_id, event_type=e.event_type)
                    .first())
        if exists:
            return {"ok": True, "duplicate": True}

    db.add(Event(user_id=user_id, session_id=session_id, news_id=e.news_id,
                 event_type=e.event_type, weight=WEIGHTS[e.event_type],
                 ts=datetime.now(timezone.utc)))
    db.commit()
    return {"ok": True}

@app.get("/admin/interactions")
def admin_interactions(max_users: int = 15, max_items: int = 20,
                       db: Session = Depends(get_db),
                       admin: dict = Depends(require_admin)):
    score = func.sum(Event.weight)

    # 1. Chiffres clés
    n_users = db.query(func.count(distinct(Event.user_id))).scalar() or 0
    n_items = db.query(func.count(distinct(Event.news_id))).scalar() or 0
    n_events = db.query(func.count(Event.id)).scalar() or 0
    n_pairs = db.query(Event.user_id, Event.news_id).distinct().count()
    density = n_pairs / (n_users * n_items) if n_users and n_items else 0

    # 2. Répartition par type et par jour
    by_type = (db.query(Event.event_type, func.count(Event.id))
                 .group_by(Event.event_type)
                 .order_by(func.count(Event.id).desc()).all())
    day = func.date(Event.ts)
    by_day = db.query(day, func.count(Event.id)).group_by(day).order_by(day).all()

    # 3. Top articles et catégories (somme des poids)
    top_items = (db.query(News.id, News.title, News.category, score)
                   .join(Event, Event.news_id == News.id)
                   .group_by(News.id).order_by(score.desc()).limit(10).all())
    top_cats = (db.query(News.category, score)
                  .join(Event, Event.news_id == News.id)
                  .group_by(News.category).order_by(score.desc()).all())

    # 4. Matrice : users les plus actifs × articles touchés par le plus d'users
    u_rows = (db.query(User.id, User.email)
                .join(Event, Event.user_id == User.id)
                .group_by(User.id).order_by(func.count(Event.id).desc())
                .limit(max_users).all())
    i_rows = (db.query(News.id, News.title)
                .join(Event, Event.news_id == News.id)
                .group_by(News.id)
                .order_by(func.count(distinct(Event.user_id)).desc(), func.count(Event.id).desc())
                .limit(max_items).all())
    uids = [u.id for u in u_rows]
    iids = [i.id for i in i_rows]
    cells = (db.query(Event.user_id, Event.news_id, score)
               .filter(Event.user_id.in_(uids), Event.news_id.in_(iids))
               .group_by(Event.user_id, Event.news_id).all())
    lookup = {(u, i): float(s) for u, i, s in cells}

    return {
        "videos": video_dashboard(db, max_users, max_items),
        "kpis": {"users": n_users, "items": n_items, "events": n_events, "density": density},
        "by_type": [{"event_type": t, "count": c} for t, c in by_type],
        "by_day": [{"day": str(d), "count": c} for d, c in by_day],
        "top_items": [{"id": i, "title": t, "category": cat, "score": float(s)}
                      for i, t, cat, s in top_items],
        "top_categories": [{"category": cat, "score": float(s)} for cat, s in top_cats],
        "matrix": {
            "users": [{"id": u.id, "email": u.email} for u in u_rows],
            "items": [{"id": i.id, "title": i.title} for i in i_rows],
            "values": [[lookup.get((u, i), 0.0) for i in iids] for u in uids],
        },
    }

ALGORITHMS = set(RECOMMENDERS)               # lu dans le registre : tout algo @register est proposable
DEFAULT_ALGO = "tfidf"

def get_active_algorithm(db: Session) -> str:
    row = db.get(AppSetting, "active_algorithm")
    return row.value if row and row.value in ALGORITHMS else DEFAULT_ALGO


class SettingsIn(BaseModel):
    algorithm: str
    params: dict = {}

@app.put("/admin/settings")
def update_settings(s: SettingsIn, db: Session = Depends(get_db),
                    admin: dict = Depends(require_admin)):
    if s.algorithm not in ALGORITHMS:
        raise HTTPException(400, f"Algorithme non implémenté : {s.algorithm}")
    row = db.get(AppSetting, "active_algorithm")
    if row:
        row.value = s.algorithm
    else:
        db.add(AppSetting(key="active_algorithm", value=s.algorithm))
    db.commit()
    return {"ok": True, "algorithm": s.algorithm}


@app.get("/admin/algorithms")
def admin_algorithms(db: Session = Depends(get_db), admin: dict = Depends(require_admin)):
    """
    Catalogue RÉEL des algorithmes : chaque algorithme du registre se décrit lui-même
    (étapes, formule, limites, paramètres effectifs, état en direct, code source lu sur disque).
    """
    from Backend.app import reco_config as rc
    return {
        "active": {"algorithm": get_active_algorithm(db), "params": {}},
        "rules": {
            "half_life_days": rc.HALF_LIFE_DAYS, "score_cap": rc.SCORE_CAP,
            "type_weight": rc.TYPE_WEIGHT, "video_seen_completion": rc.VIDEO_SEEN_COMPLETION,
        },
        "families": ALGO_FAMILIES,
        "algorithms": [RECOMMENDERS[a].describe() for a in ordered_algorithms()],
    }


@app.get("/admin/algorithms/list")
def admin_algorithms_list(db: Session = Depends(get_db), admin: dict = Depends(require_admin)):
    """Version légère pour le sélecteur de l'accueil : même liste, même ordre."""
    return {"active": get_active_algorithm(db),
            "algorithms": [{"id": a, "name": RECOMMENDERS[a].label or a,
                            "family": RECOMMENDERS[a].family} for a in ordered_algorithms()]}

# ---------------------------------------------------------------- Vidéos
from typing import Optional
from Backend.app.Models import Video, VideoEvent

VIDEO_EVENT_TYPES = {"play", "pause", "heartbeat", "seek_forward", "seek_backward",
                     "progress_25", "progress_50", "progress_75", "ended", "like", "share"}
UNIQUE_VIDEO_EVENTS = {"like", "share"}


@app.get("/videos")
def list_videos(limit: int = 3, db: Session = Depends(get_db),
                current: dict = Depends(get_current_user)):
    limit = max(1, min(limit, 50))
    rows = (db.query(Video).order_by(Video.published_at.desc().nullslast())
              .limit(limit).all())
    return [{"id": v.id, "title": v.title, "category": v.category,
             "duration_s": v.duration_s, "thumbnail_url": v.thumbnail_url,
             "embed_url": v.embed_url, "published_at": v.published_at} for v in rows]


class VideoEventIn(BaseModel):
    video_id: str
    event_type: str
    position_s: Optional[float] = None
    from_s: Optional[float] = None
    to_s: Optional[float] = None
    watch_seconds: Optional[float] = None


@app.post("/video-events")
def add_video_event(e: VideoEventIn, db: Session = Depends(get_db),
                    current: dict = Depends(get_current_user)):
    if e.event_type not in VIDEO_EVENT_TYPES:
        raise HTTPException(400, "Type d'événement vidéo inconnu")
    if db.get(Video, e.video_id) is None:
        raise HTTPException(404, "Vidéo inconnue")

    user_id = current["user_id"]
    if e.event_type in UNIQUE_VIDEO_EVENTS:
        exists = (db.query(VideoEvent)
                    .filter_by(user_id=user_id, video_id=e.video_id, event_type=e.event_type)
                    .first())
        if exists:
            return {"ok": True, "duplicate": True}

    db.add(VideoEvent(user_id=user_id, session_id=current["session_id"],
                      video_id=e.video_id, event_type=e.event_type,
                      position_s=e.position_s, from_s=e.from_s, to_s=e.to_s,
                      watch_seconds=e.watch_seconds))
    db.commit()
    return {"ok": True}



def video_items(db: Session, ids, scores=None):
    """Détails complets des vidéos, dans l'ordre des ids donnés."""
    by_id = {v.id: v for v in db.query(Video).filter(Video.id.in_(ids)).all()}
    out = []
    for vid in ids:
        v = by_id.get(vid)
        if v:
            out.append({"id": v.id, "title": v.title, "category": v.category,
                        "duration_s": v.duration_s, "thumbnail_url": v.thumbnail_url,
                        "embed_url": v.embed_url, "published_at": v.published_at,
                        "score": (scores or {}).get(vid)})
    return out


FUNNEL_STEPS = ["play", "progress_25", "progress_50", "progress_75", "ended", "like", "share"]


def video_dashboard(db: Session, max_users: int = 15, max_items: int = 20, top_n: int = 5):
    """Bloc « vidéos » du tableau de bord admin, même forme que celui des articles."""
    engaged = VideoEvent.event_type != "heartbeat"   # les heartbeats noieraient les comptages

    # 1. Scores (user, vidéo) — même formule que la recommandation
    scores = video_scores(db)
    lookup = {(r["user_id"], r["video_id"]): r for r in scores}
    n_users = len({r["user_id"] for r in scores})
    n_items = len({r["video_id"] for r in scores})
    density = len(scores) / (n_users * n_items) if n_users and n_items else 0

    n_events = db.query(func.count(VideoEvent.id)).filter(engaged).scalar() or 0
    watch_s = db.query(func.coalesce(func.sum(VideoEvent.watch_seconds), 0)).scalar() or 0

    # 2. Répartition par type et par jour (hors heartbeat)
    by_type = (db.query(VideoEvent.event_type, func.count(VideoEvent.id))
                 .filter(engaged).group_by(VideoEvent.event_type)
                 .order_by(func.count(VideoEvent.id).desc()).all())
    day = func.date(VideoEvent.ts)
    by_day = (db.query(day, func.count(VideoEvent.id))
                .filter(engaged).group_by(day).order_by(day).all())

    # 3. Entonnoir : nombre de couples (user, vidéo) ayant atteint chaque étape
    reached = (db.query(VideoEvent.event_type, VideoEvent.user_id, VideoEvent.video_id)
                 .filter(VideoEvent.event_type.in_(FUNNEL_STEPS)).distinct().all())
    funnel_counts = {s: 0 for s in FUNNEL_STEPS}
    for t, _, _ in reached:
        funnel_counts[t] += 1

    # 4. Top vidéos : somme des scores de tous les spectateurs
    per_video = {}
    for r in scores:
        p = per_video.setdefault(r["video_id"], {"score": 0.0, "completion": [], "viewers": 0})
        p["score"] += r["score"]
        p["completion"].append(r["completion"])
        p["viewers"] += 1
    top_ids = sorted(per_video, key=lambda v: per_video[v]["score"], reverse=True)[:top_n]
    videos = {v.id: v for v in db.query(Video).filter(Video.id.in_(top_ids)).all()}
    top_items = [{
        "id": vid, "title": videos[vid].title, "category": videos[vid].category,
        "thumbnail_url": videos[vid].thumbnail_url,
        "score": round(per_video[vid]["score"], 2),
        "completion": round(sum(per_video[vid]["completion"]) / per_video[vid]["viewers"], 3),
        "viewers": per_video[vid]["viewers"],
    } for vid in top_ids if vid in videos]

    # 5. Matrice : spectateurs les plus actifs × vidéos vues par le plus de spectateurs
    u_rows = (db.query(User.id, User.email)
                .join(VideoEvent, VideoEvent.user_id == User.id).filter(engaged)
                .group_by(User.id).order_by(func.count(VideoEvent.id).desc())
                .limit(max_users).all())
    i_rows = (db.query(Video.id, Video.title)
                .join(VideoEvent, VideoEvent.video_id == Video.id).filter(engaged)
                .group_by(Video.id)
                .order_by(func.count(distinct(VideoEvent.user_id)).desc(),
                          func.count(VideoEvent.id).desc())
                .limit(max_items).all())

    def cell(u, i):
        r = lookup.get((u, i))
        return round(r["score"], 3) if r else 0.0

    return {
        "kpis": {"users": n_users, "items": n_items, "events": n_events,
                 "density": density, "watch_minutes": round(float(watch_s) / 60, 1)},
        "by_type": [{"event_type": t, "count": c} for t, c in by_type],
        "by_day": [{"day": str(d), "count": c} for d, c in by_day],
        "funnel": [{"step": s, "count": funnel_counts[s]} for s in FUNNEL_STEPS],
        "top_items": top_items,
        "matrix": {
            "users": [{"id": u.id, "email": u.email} for u in u_rows],
            "items": [{"id": i.id, "title": i.title} for i in i_rows],
            "values": [[cell(u.id, i.id) for i in i_rows] for u in u_rows],
        },
    }


def video_popularity(db: Session, exclude, k):
    """Cold start : somme des scores de TOUS les users, départage par date."""
    pop = {}
    for r in video_scores(db):                      # user_id=None -> tout le monde
        pop[r["video_id"]] = pop.get(r["video_id"], 0) + r["score"]
    videos = db.query(Video).all()
    videos.sort(key=lambda v: (pop.get(v.id, 0),
                               v.published_at or datetime.min.replace(tzinfo=timezone.utc)),
                reverse=True)
    ids = [v.id for v in videos if v.id not in exclude][:k]
    return video_items(db, ids, {i: round(pop.get(i, 0), 3) for i in ids})


@app.get("/recommendations/videos")
def recommendations_videos(k: int = 3, db: Session = Depends(get_db),
                           current: dict = Depends(get_current_user)):
    k = max(1, min(k, 10))
    return recommend_items(db, current["user_id"], "video", k)