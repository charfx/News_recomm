# Le Quotidien : plateforme d'actualités avec moteur de recommandation

Projet pédagogique, pensé comme un projet professionnel : un site d'actualités (**Le Quotidien**) qui recommande des **articles et des vidéos** à chaque lecteur à partir de ses propres interactions (clics, « J'aime », partages, lecture et progression des vidéos).

Le site distingue deux rôles :

- **Lecteur** (`user`) : crée un compte, lit les articles, regarde les vidéos, interagit avec eux et reçoit la colonne « Pour vous » ainsi qu'une sélection de vidéos recommandées.
- **Administrateur** (`admin`) : authentifié, il **contrôle l'algorithme de recommandation** utilisé pour tous les lecteurs — **sur les articles comme sur les vidéos** — et dispose d'un espace d'administration avec deux parties, **Interactions** et **Algorithmes**, depuis lesquelles il gère l'ensemble du moteur.

Algorithmes disponibles aujourd'hui :

| Stratégie | Rôle | Technique | Contenus |
|---|---|---|---|
| `popularity` | Popularité, **activable** par l'admin | Articles : ranker **LightGBM (LambdaRank)** entraîné sur l'historique MIND ; vidéos : somme des scores de tous les spectateurs | articles + vidéos |
| `popularity_ranker` | Démarrage à froid articles (repli automatique) | Le même ranker LightGBM | articles |
| `popularity_videos` | Démarrage à froid vidéos (repli automatique) | Somme des scores implicites de tous les spectateurs | vidéos |
| `tfidf` | Recommandation par le contenu | **TF-IDF** (scikit-learn) entraîné sur articles **et** vidéos (vocabulaire commun) + cosinus avec le profil | articles + vidéos |
| `embedding` | Recommandation sémantique | Embeddings **all-MiniLM-L6-v2** (384 dim.) dans **pgvector**, même espace pour articles et vidéos | articles + vidéos |
| `embedding_mmr` | Sémantique **diversifiée** | Même profil que `embedding`, puis re-classement **MMR** (λ = 0,7) pour éviter les contenus redondants | articles + vidéos |
| `knn` | **Collaboratif** par voisinage | k plus proches voisins **utilisateurs**, corrélation de **Pearson**, prédiction de Resnick | articles + vidéos |
| `mf_sgd` | **Collaboratif** par facteurs latents | **Factorisation matricielle avec biais** (μ + b_u + b_i + p_u·q_i), apprise par **SGD** régularisé, échantillonnage négatif, fold-in en temps réel | articles + vidéos |

> Les documents de conception sont à la racine : [`cahier-des-charges-actualites.md`](cahier-des-charges-actualites.md) (besoins, algorithmes, données, plan) et [`architecture-conteneurs.md`](architecture-conteneurs.md) (architecture cible en conteneurs). Les règles de travail sont dans [`Instruction.md`](Instruction.md). Le journal détaillé de l'unification articles + vidéos (étapes, choix, vérifications) est dans [`docs/pipeline-unifie.md`](docs/pipeline-unifie.md).

---

## Sommaire

1. [Évolution du projet](#évolution-du-projet)
2. [Architecture](#architecture)
3. [Arborescence](#arborescence)
4. [Données](#données)
5. [Modèle de données](#modèle-de-données)
6. [Authentification et rôles](#authentification-et-rôles)
7. [Espace administrateur](#espace-administrateur)
8. [API](#api)
9. [Vidéos](#vidéos)
10. [Pipeline de recommandation unifié](#pipeline-de-recommandation-unifié)
11. [Algorithmes de recommandation](#algorithmes-de-recommandation)
12. [Installation et lancement](#installation-et-lancement)
13. [Pipeline de données et d'entraînement](#pipeline-de-données-et-dentraînement)
14. [Scripts de test](#scripts-de-test)
15. [Limites connues](#limites-connues)
16. [Perspectives](#perspectives)

---

## Évolution du projet

| Étape | Contenu |
|---|---|
| **1. Socle** | Modèle de données (SQLAlchemy + Alembic), import du catalogue MIND dans PostgreSQL, première API FastAPI (`/news`). |
| **2. Dockerisation + TF-IDF** | Trois services fonctionnels (frontend nginx, backend FastAPI, PostgreSQL + pgvector) orchestrés par Docker Compose. Premier recommandeur par le contenu : **TF-IDF** avec profil utilisateur pondéré et décroissance temporelle. Suivi des interactions du site (table `events`, poids par type d'événement). |
| **3. Popularité, démarrage à froid, embeddings** | Import de `behaviors.tsv` dans `hist_impressions`, construction de features de popularité sans fuite temporelle, entraînement et évaluation d'un **ranker LightGBM (LambdaRank)** pour les nouveaux utilisateurs. Ajout des **embeddings sémantiques** (all-MiniLM-L6-v2) stockés dans pgvector. |
| **4. Authentification et administration** | Vraie **authentification** : inscription / connexion par email + mot de passe (hash **bcrypt**), jeton **JWT** (8 h) portant le rôle et la session. Rôle **admin** créé par script (`create_admin.py`). **L'algorithme n'est plus choisi par le client** : il est fixé par l'admin et stocké en base (`app_settings`), puis appliqué à tous les lecteurs. Espace d'administration avec les pages **Interactions** (statistiques et matrice utilisateurs × articles) et **Algorithmes** (description, formules, code, paramètres et activation de chaque algorithme). |
| **5. Vidéos** | Catalogue de vidéos YouTube (chaîne FRANCE 24 English) importé via l'API YouTube Data, embeddings calculés avec le même modèle que les articles, catégorie déduite par proximité avec les catégories d'articles. Lecteur intégré avec **suivi fin** (lecture, pause, sauts, paliers 25/50/75 %, fin, heartbeats, « J'aime », partage) dans `video_events`. **Score implicite** par (utilisateur, vidéo). Section « Vidéos » de l'accueil alimentée par les **recommandations**, rafraîchies après chaque visionnage. Page admin **Interactions** à deux onglets **Articles / Vidéos** (top 5 vidéos, entonnoir de visionnage, matrice utilisateurs × vidéos). |
| **6. Pipeline unifié** | Une seule base d'interactions pour tous les algorithmes : le `data_loader` **fusionne** articles et vidéos, `reco_config.py` centralise les règles (demi-vie, plafond, poids par type, « déjà vu »), `Base.py` définit un **contrat commun** (`fit → build_profile → recommend(item_type)`) avec **registre** d'algorithmes. TF-IDF est entraîné sur articles + vidéos, les embeddings partagent le même espace : **l'algorithme choisi par l'admin s'applique à tous les contenus**, et les vidéos regardées influencent les articles recommandés (et inversement). Détail : [`docs/pipeline-unifie.md`](docs/pipeline-unifie.md). |
| **7. Embeddings + MMR** | Premier algorithme ajouté sur le pipeline, **sans toucher** ni aux données ni aux endpoints : `embedding_mmr` hérite du profil sémantique et re-classe les candidats par **Maximal Marginal Relevance** pour diversifier les listes, sur les articles comme sur les vidéos. Activable par l'admin (sélecteur de l'accueil, page Algorithmes). |
| **8. kNN collaboratif** | Premier algorithme **collaboratif** : `knn` cherche les lecteurs dont les goûts sont **corrélés** (Pearson, sur la matrice utilisateurs × contenus fournie par le pipeline) et prédit l'intérêt par la formule de Resnick. Les voisins trouvés sur les articles peuvent faire découvrir des vidéos, et inversement. |
| **9. Factorisation matricielle** | `mf_sgd` : modèle à **biais** (moyenne globale, biais lecteur, biais contenu) + **vecteurs latents**, appris par **SGD** avec régularisation L2, pas décroissant, arrêt anticipé et **échantillonnage négatif** (données implicites). Apprentissage en continu : ré-entraînement automatique + **fold-in** exact du lecteur à chaque requête. Hyperparamètres réglés sur données synthétiques à goûts connus (HitRate@10 = 2× la popularité). |
| **10. Page Algorithmes réelle** (état actuel) | Chaque algorithme du registre **se décrit lui-même** (étapes, formule, limites, paramètres effectifs, état en direct, code source lu sur disque) ; `GET /admin/algorithms` alimente la page, `GET /admin/algorithms/list` le sélecteur de l'accueil : **même liste, même réglage**. La popularité devient un algorithme activable (`popularity`). |

---

## Architecture

Trois services orchestrés par Docker Compose :

```
 Navigateur ──► frontend (nginx, :5500) ── HTML/CSS/JS statique
     │            login.html · index.html (+ videos.js) · algorithms.html · interactions.html
     │
     └── fetch + Authorization: Bearer <JWT> ──► backend (FastAPI + Uvicorn, :8000)
                       │   - authentification (bcrypt + JWT), contrôle du rôle admin
                       │   - registre d'algorithmes (TF-IDF articles + vidéos en mémoire, embeddings)
                       │   - ranker de popularité en mémoire
                       ▼
                  db (PostgreSQL 17 + pgvector, :5432)
                       - articles, vidéos, utilisateurs, sessions
                       - événements articles (events) et vidéos (video_events)
                       - réglages de l'application (algorithme actif)
                       - embeddings 384 dim. (articles et vidéos)
                       - historique d'impressions (hist_impressions)
```

Le backend est organisé en **trois couches** :

```
Couche DONNÉES      data_loader.py + reco_config.py → catalogue, interactions fusionnées, matrice
Couche ALGORITHMES  Recommenders/Base.py (contrat)  → fit → build_profile → recommend(item_type)
Couche API          main.py                         → recommend_items(user, "news" | "video")
```

| Service | Image / build | Port | Détails |
|---|---|---|---|
| `db` | `pgvector/pgvector:pg17` | 5432 | Volume persistant `pgdata`, healthcheck `pg_isready` |
| `backend` | `Backend/Dockerfile` (Python 3.12-slim) | 8000 | Démarre après que `db` soit *healthy* |
| `frontend` | `Frontend/Dockerfile` (nginx:alpine) | 5500 → 80 | Dossier `Frontend/` monté en lecture seule |

Au démarrage, le backend :
1. charge le modèle LightGBM (`ranker.joblib`), calcule les features de popularité en SQL et garde en mémoire le top 100 des articles ;
2. charge le **catalogue complet** (`load_catalog()` : 51 282 articles + 48 vidéos) et les **interactions fusionnées** de tous les utilisateurs ;
3. instancie et entraîne **chaque algorithme du registre** (`fit(catalogue, interactions)`) : TF-IDF construit sa matrice articles + vidéos (≈ 1,7 s), l'embedding vérifie la couverture des vecteurs (les calculs se font ensuite dans PostgreSQL).

> Le code du backend est **copié dans l'image** : après une modification du code Python, relancer `docker compose up -d --build backend`. Le frontend est **monté** dans le conteneur : un rechargement du navigateur (Ctrl+F5) suffit. Après un **import de vidéos**, `docker compose restart backend` suffit pour ré-entraîner TF-IDF.

---

## Arborescence

```
News_recomm/
├── docker-compose.yml          # db + backend + frontend
├── alembic.ini                 # configuration des migrations (script_location = Backend/alembic)
├── .env.example                # variables d'environnement à copier dans .env
├── cahier-des-charges-actualites.md
├── architecture-conteneurs.md
├── Instruction.md
├── docs/
│   └── pipeline-unifie.md      # journal de l'unification articles + vidéos (étapes, vérifications)
├── data/                       # (ignoré par git) jeux de données MIND et fichiers dérivés
│   ├── news.tsv / news.xlsx / news_clean.csv
│   ├── behaviors.tsv
│   ├── videos_clean.csv        # généré par import_videos.py
│   └── features.parquet        # généré par build_features.py
├── Backend/
│   ├── Dockerfile
│   ├── requirement.txt
│   ├── create_admin.py         # crée ou promeut un compte administrateur
│   ├── alembic/                # migrations de schéma
│   │   └── versions/
│   ├── DB_execution/           # scripts ponctuels d'alimentation de la base
│   │   ├── seed_news.py        # import des articles
│   │   ├── compute_embedding.py# calcul des embeddings des articles
│   │   ├── seed_videos.py      # import de videos_clean.csv → videos
│   │   └── compute_embedding_videos.py  # embeddings des vidéos + catégorie par proximité
│   └── app/
│       ├── main.py             # API FastAPI (public, lecteur, admin) + recommend_items
│       ├── auth.py             # bcrypt, JWT, dépendances get_current_user / require_admin
│       ├── DB.py               # moteur SQLAlchemy + session
│       ├── Models.py           # modèles ORM (dont Video, VideoEvent)
│       ├── reco_config.py      # règles communes : demi-vie, plafond, poids par type, « déjà vu »
│       ├── data_loader.py      # couche DONNÉES : catalogue, interactions fusionnées, matrice
│       ├── import_videos.py    # API YouTube Data → data/videos_clean.csv
│       ├── import_behavior.py  # import de behaviors.tsv → hist_impressions
│       ├── build_features.py   # features de popularité → features.parquet
│       ├── train_ranker.py     # entraînement + évaluation du ranker LightGBM
│       ├── ML_ranker_saved/ranker.joblib
│       └── Recommenders/
│           ├── Base.py                   # contrat commun + registre (@register)
│           ├── Tf_IDF.py                 # TF-IDF articles + vidéos
│           ├── Embedding.py              # embeddings + pgvector, articles + vidéos
│           ├── Embedding_MMR.py          # embeddings + re-classement MMR (diversité)
│           ├── score_videos.py           # score implicite (utilisateur, vidéo) en SQL
│           ├── Popularity_cold_start.py  # ranker de popularité (articles)
│           ├── KNN.py                    # collaboratif : kNN utilisateurs, Pearson
│           ├── MF_SGD.py                 # collaboratif : factorisation matricielle avec biais, SGD
│           ├── Popularity.py             # popularité activable (ranker articles + tendances vidéo)
├── Frontend/
│   ├── Dockerfile
│   ├── common.js               # API, authFetch (jeton), requireAdmin, en-tête, toasts
│   ├── login.html / login.css / login.js      # connexion et inscription
│   ├── index.html / app.js     # page « Le Quotidien » (À la une + Pour vous)
│   ├── videos.js               # section Vidéos : recommandations, lecteur YouTube, suivi de lecture
│   ├── interactions.html / interactions.js    # admin : interactions (onglets Articles / Vidéos)
│   ├── algorithms.html / algorithms.js        # admin : algorithmes de recommandation
│   ├── mock-interactions.json, mock-algorithms.json  # données de démonstration (repli)
│   └── style.css
└── test.py, testdb.py, testidf.py, test_embedding.py, test_video_scores.py, testapi_yt.py   # scripts de vérification
```

---

## Données

Le corpus provient du jeu de données public **MIND** (Microsoft News Dataset), placé dans `data/` (non versionné) :

- **`news.tsv`** → nettoyé en **`news_clean.csv`** (séparateur `;`, colonnes `News_id`, `Category`, `Subcategory`, `Title`, `Abstract`, `URL`) : le catalogue d'articles.
- **`behaviors.tsv`** : historique d'impressions (quels articles ont été affichés à un utilisateur, lesquels ont été cliqués). Il sert **uniquement** à entraîner le ranker de popularité pour le démarrage à froid.

- **Vidéos** : ~50 dernières vidéos de la chaîne YouTube **FRANCE 24 English** (en anglais, comme MIND), lues par `import_videos.py` via l'API YouTube Data (Shorts de moins de 60 s exclus, descriptions nettoyées) → `data/videos_clean.csv` → table `videos` (48 vidéos). Leur catégorie est déduite de l'embedding : la catégorie d'articles dont le centroïde est le plus proche, `news` par défaut.

> Règle du projet : les interactions utilisées pour personnaliser les recommandations proviennent **uniquement des écouteurs du site** (tables `events` et `video_events`), jamais de logs importés.

Les dates de publication des articles sont simulées (aléatoires sur 180 jours, graine fixe) au moment de l'import.

---

## Modèle de données

Schéma géré par **Alembic** (`Backend/alembic/versions/`) :

| Table | Contenu |
|---|---|
| `users` | `id`, `email` (unique), `password_hash` (bcrypt), `role` (`user`/`admin`), `created_at` |
| `news` | `id` (ex. `N55528`), `category`, `subcategory`, `title`, `abstract`, `url`, `published_at`, `embedding vector(384)` |
| `user_sessions` | `id` (UUID), `user_id`, `started_at`, `ended_at` — une session est ouverte à chaque connexion |
| `events` | `user_id`, `session_id`, `news_id`, `event_type`, `weight`, `ts` (index sur `user_id` et `news_id`) |
| `videos` | `id` (ID YouTube), `title`, `description`, `tags` (séparés par `\|`), `category`, `duration_s`, `thumbnail_url`, `embed_url`, `published_at`, `embedding vector(384)` |
| `video_events` | `user_id`, `session_id`, `video_id`, `event_type`, `position_s`, `from_s`, `to_s`, `watch_seconds`, `ts` (index sur `user_id`, `video_id`, `ts` et `(user_id, video_id)`) |
| `user_item_scores` | score agrégé utilisateur × article (prévu, pas encore alimenté — les scores sont calculés à la volée par le `data_loader`) |
| `app_settings` | `key`, `value` — réglages globaux, dont `active_algorithm` choisi par l'admin |
| `hist_impressions` | historique MIND éclaté : `impression_id`, `user_id`, `ts`, `news_id`, `position`, `clicked`. Créée et indexée par `import_behavior.py` (hors modèles ORM) |

Ordre des migrations :

```
7c9caa97c69b  create initial tables
  └─ b963a70c81ea  add news embedding (extension vector + colonne)
       └─ 9a12e814ef60  add hnsw index on news embedding (vector_cosine_ops)
            └─ 14efaefa3476  create hist_impressions
                 └─ ebc5c46065f0  app_settings
                      └─ f45e65c16679  add videos and video_events
```

---

## Authentification et rôles

- **Inscription** (`POST /register`) et **connexion** (`POST /login`) par email + mot de passe (6 caractères minimum). Le mot de passe est stocké haché avec **bcrypt**.
- Chaque connexion ouvre une ligne dans `user_sessions` et renvoie un **jeton JWT** (HS256, valable 8 h) contenant `user_id`, `role` et `session_id`. Le secret est lu dans la variable `JWT_SECRET`.
- Le frontend garde le jeton dans le `localStorage` et l'envoie dans l'en-tête `Authorization: Bearer …` (`authFetch` dans `common.js`). Un 401 renvoie automatiquement vers `login.html`.
- Les routes lecteur (`/me`, `/events`, `/recommendations`) exigent un jeton valide ; l'identité vient **du jeton**, jamais du corps de la requête.
- Les routes `/admin/*` exigent le rôle **admin** (`require_admin`, sinon 403). Masquer les menus côté navigateur n'est qu'un confort : la protection réelle est côté serveur.
- Un compte administrateur se crée (ou un compte existant est promu) avec :

  ```bash
  python -m Backend.create_admin admin@exemple.fr   # le mot de passe est demandé au clavier
  ```

---

## Espace administrateur

Une fois connecté, l'admin voit une barre de navigation **Articles · Algorithmes · Interactions** ainsi qu'un sélecteur d'algorithme sur la page d'accueil. C'est lui seul qui **contrôle l'algorithme de recommandation** : son choix est enregistré dans `app_settings` et s'applique immédiatement à **tous** les lecteurs, **à la colonne « Pour vous » comme à la section Vidéos**.

### Partie « Interactions » (`interactions.html`)

Vue d'ensemble de ce que font les lecteurs, alimentée par `GET /admin/interactions` (graphiques dessinés en HTML/SVG, sans librairie). La page a **deux onglets**, **Articles** et **Vidéos**, qui partagent les mêmes composants graphiques ; chaque onglet affiche son nombre d'événements, l'onglet choisi est mémorisé et `interactions.html#videos` ouvre directement les vidéos.

**Onglet Articles** :
- **chiffres clés** : nombre d'utilisateurs, d'articles touchés, d'événements, et densité de la matrice utilisateurs × articles ;
- répartition **par type d'événement** et **par jour** ;
- **top 10 des articles** et **top catégories** (somme des poids) ;
- **matrice utilisateurs × articles** (utilisateurs les plus actifs × articles touchés par le plus de lecteurs), colorée selon le score : bleu = positif, rouge = négatif.

**Onglet Vidéos** :
- **chiffres clés** : spectateurs, vidéos vues, événements, **temps de visionnage**, densité ;
- répartition **par type d'événement** (heartbeats exclus) et **par jour** ;
- **top 5 des vidéos** (miniature, nombre de spectateurs, complétion moyenne, score cumulé) ;
- **entonnoir de visionnage** : lancée → 25 % → 50 % → 75 % → terminée → aimée → partagée (couples utilisateur × vidéo) ;
- **matrice utilisateurs × vidéos**, dont chaque case est le score implicite utilisé par la recommandation.

> L'affichage reste **séparé par type** (signaux propres à chaque contenu), alors que la recommandation lit les interactions **fusionnées** — voir [Pipeline de recommandation unifié](#pipeline-de-recommandation-unifié).

### Partie « Algorithmes » (`algorithms.html`)

Catalogue des **algorithmes réellement utilisés** par la plateforme, fourni par `GET /admin/algorithms` et rangé par famille (popularité, contenu, collaboratif, hybride) : `popularity`, `tfidf`, `embedding`, `embedding_mmr`, `knn`, `mf_sgd`. Chaque algorithme du registre **se décrit lui-même** (`describe()` dans `Base.py`).

En tête de page, un bloc **Règles communes** rappelle l'algorithme actif et les règles du pipeline (demi-vie, plafond du score, poids par type de contenu, seuil « vidéo vue »). Chaque carte présente :

- le principe, les étapes, la **formule** et les **limites** ;
- les types de contenu couverts (**Articles**, **Vidéos**) ;
- les **paramètres effectivement utilisés**, en lecture seule ;
- l'**état en direct** du modèle (taille du vocabulaire, vecteurs, lecteurs de la matrice, époques retenues, RMSE de validation, âge du modèle…) ;
- une **visionneuse du code source réel**, lu sur disque (fichier de la classe et de ses parents) ;
- un bouton **Activer pour tous les lecteurs** qui envoie `PUT /admin/settings` : même effet que le sélecteur « Algorithme » de l'accueil, dont la liste vient de `GET /admin/algorithms/list` (même liste, même ordre). Changer d'algorithme depuis l'accueil recharge « Pour vous » **et** la section Vidéos.

Seuls les algorithmes réellement implémentés peuvent être activés ; les autres apparaissent « Non disponible ». Côté serveur, la liste des algorithmes activables est lue dans le **registre** (`ALGORITHMS = set(RECOMMENDERS)`) : aujourd'hui `popularity`, `tfidf`, `embedding`, `embedding_mmr`, `knn` et `mf_sgd`, et tout nouvel algorithme déclaré avec `@register` le deviendra automatiquement.

> Si une route d'administration n'existe pas côté serveur (404), la page se rabat sur un fichier JSON local (`mock-*.json`) et affiche le bandeau « Données de démonstration ». `GET /admin/algorithms` existe désormais : `mock-algorithms.json` ne sert plus qu'en secours.

---

## API

Base : `http://127.0.0.1:8000` — documentation interactive sur **`/docs`** (Swagger) et `/redoc`.

| Accès | Méthode | Route | Description |
|---|---|---|---|
| Public | `GET` | `/news?limit=20&offset=0` | Derniers articles (tri par `published_at` décroissant) |
| Public | `GET` | `/news/{news_id}` | Détail d'un article (404 si inconnu) |
| Public | `POST` | `/register` | `{email, password}` → crée le compte (409 s'il existe déjà) et renvoie `{token, role, email}` |
| Public | `POST` | `/login` | `{email, password}` → ouvre une session et renvoie `{token, role, email}` (401 si identifiants faux) |
| Connecté | `GET` | `/me` | `{user_id, role, session_id}` lus dans le jeton |
| Connecté | `POST` | `/events` | `{news_id, event_type}` → enregistre une interaction pour l'utilisateur et la session du jeton |
| Connecté | `GET` | `/recommendations?k=10` | **Articles** recommandés avec l'algorithme actif choisi par l'admin (profil construit sur les articles **et** les vidéos). Renvoie `{algorithm, strategy, items: [{id, category, title, score}]}` |
| Connecté | `GET` | `/videos?limit=3` | Dernières vidéos publiées (secours) |
| Connecté | `GET` | `/recommendations/videos?k=3` | **Vidéos** recommandées avec **le même algorithme actif** (k ≤ 10). Renvoie `{algorithm, strategy, items: [{id, title, category, duration_s, thumbnail_url, embed_url, published_at, score}]}` |
| Connecté | `POST` | `/video-events` | `{video_id, event_type, position_s?, from_s?, to_s?, watch_seconds?}` → enregistre un événement de lecture |
| Admin | `GET` | `/admin/interactions?max_users=15&max_items=20` | Statistiques et matrice utilisateurs × articles ; clé `videos` : statistiques, entonnoir, top 5 et matrice utilisateurs × vidéos |
| Admin | `PUT` | `/admin/settings` | `{algorithm, params}` → change l'algorithme actif, pour les articles et les vidéos (400 si l'algorithme n'est pas dans le registre) |
| Admin | `GET` | `/admin/algorithms` | Catalogue réel : `{active, rules, families, algorithms: [{id, name, family, version, summary, steps, formula, limitations, item_types, parameters, status, sources}]}` |
| Admin | `GET` | `/admin/algorithms/list` | Version légère pour le sélecteur de l'accueil : `{active, algorithms: [{id, name, family}]}` |

### Types d'événements et poids

| Événement | `click` | `read` | `scroll75` | `like` | `save` | `share` | `not_interested` | `bounce` |
|---|---|---|---|---|---|---|---|---|
| Poids | 1 | 2 | 1 | 3 | 3 | 4 | −4 | −1 |

`like`, `save`, `share` et `not_interested` sont **uniques** par couple (utilisateur, article) : un doublon renvoie `{"ok": true, "duplicate": true}` sans être réenregistré. Un type inconnu renvoie une erreur 400.

CORS autorisé pour `http://localhost:5500` et `http://127.0.0.1:5500`.

---

## Vidéos

### Suivi de lecture (`Frontend/videos.js`)

Les vidéos s'ouvrent dans une fenêtre avec le lecteur **YouTube IFrame API**. Le script envoie à `POST /video-events` (sans jamais bloquer la lecture) :

| Événement | Quand |
|---|---|
| `play` / `pause` | changement d'état du lecteur |
| `heartbeat` | toutes les 10 s de lecture (`watch_seconds = 10`) |
| `seek_forward` / `seek_backward` | saut de plus de 2 s par rapport à la position attendue (`from_s`, `to_s`) |
| `progress_25` / `progress_50` / `progress_75` | premier passage de chaque palier |
| `ended` | fin de la vidéo |
| `like` / `share` | boutons de la fenêtre (uniques par couple utilisateur × vidéo) |

À la fermeture du lecteur, si au moins un événement a été envoyé, la section Vidéos **recharge ses recommandations** (après 400 ms, le temps que le dernier événement arrive en base).

### Score implicite (`Recommenders/score_videos.py`)

Pour chaque couple (utilisateur, vidéo), en SQL :

```
complétion = min(Σ watch_seconds / durée, 1)
score = ( 2 si complétion ≥ 50 %
        + 3 si terminée
        + min(retours en arrière, 2)
        + 3 si aimée
        + 4 si partagée
        − 1 si lancée mais abandonnée avant 10 % sans like ni partage )
        × 0.5^(âge / 7 jours)
```

Une vidéo est considérée comme **déjà vue** (plus recommandée) si sa complétion atteint 50 % **ou** si son score est positif.

---

## Pipeline de recommandation unifié

Objectif : l'algorithme choisi par l'admin s'applique à **tous** les contenus, à partir d'**une seule base d'interactions**, et un nouvel algorithme s'ajoute sans toucher ni aux données ni aux endpoints. Journal complet : [`docs/pipeline-unifie.md`](docs/pipeline-unifie.md).

### 1. Règles communes (`Backend/app/reco_config.py`)

| Constante | Valeur | Rôle |
|---|---|---|
| `HALF_LIFE_DAYS` | 7 | demi-vie des signaux, articles **et** vidéos |
| `SCORE_CAP` | 14 | plafond du score d'un couple (utilisateur, contenu) : ≈ maximum d'un article (1+2+1+3+3+4) et d'une vidéo (2+3+2+3+4), évite qu'un contenu cliqué en boucle écrase le profil |
| `TYPE_WEIGHT` | `news` 1.0, `video` 1.0 | poids relatif d'un type de contenu dans le profil (α) |
| `VIDEO_SEEN_COMPLETION` | 0.5 | seuil « vidéo déjà vue » |
| `item_key(type, id)` | `news:N55528`, `video:Hd1-u8WjDWI` | identifiant unique tous contenus confondus |

### 2. Couche données (`Backend/app/data_loader.py`)

| Fonction | Sortie | Usage |
|---|---|---|
| `load_catalog()` | tous les contenus : `item_type, item_id, item_key, category, title, text, published_at` (texte vidéo = titre + description + tags) | entraînement des algorithmes de contenu |
| `load_interactions(user_id=None)` | **une ligne par couple (utilisateur, contenu), articles + vidéos fusionnés** : `score` (plafonné × décru × α), `raw_score`, `last_ts`, `n_events`, `completion`, `seen` | profils, popularité, évaluation |
| `load_user_interactions(uid)` / `load_all_interactions()` | raccourcis | profil d'un lecteur / tous les lecteurs |
| `load_raw_events(user_id=None)` | tous les événements bruts, chronologiques | futurs modèles de séquence |
| `interaction_matrix(df)` | `(R, user_ids, item_keys)` : matrice creuse utilisateurs × contenus | futurs algorithmes de **voisinage** (KNN, ALS) |

Les règles sont appliquées **une seule fois**, ici : les algorithmes reçoivent des scores prêts à l'emploi et ne les recalculent pas.

### 3. Contrat commun des algorithmes (`Recommenders/Base.py`)

| Méthode | Rôle |
|---|---|
| `fit(catalog, interactions)` | apprendre sur le catalogue et/ou les interactions de tous les lecteurs |
| `build_profile(user_interactions)` | profil du lecteur (forme libre : vecteur TF-IDF, vecteur d'embedding, voisins…) ; `None` = démarrage à froid |
| `recommend(profile, item_type, exclude, k)` | top k du type demandé (`"news"` ou `"video"`), hors contenus exclus |
| `similar(item_key, item_type=None, k)` | *(facultatif)* contenus proches d'un contenu, y compris d'un type à l'autre |
| `recommend_for(user_interactions, item_type, k)` | **fourni** : `build_profile` → `recommend` en excluant le déjà-vu |

Sortie commune à tous les algorithmes : `item_type, item_id, item_key, category, title, score`. Un algorithme se déclare avec le décorateur **`@register`** ; `main.py` instancie et entraîne tout le registre au démarrage.

**Ajouter un algorithme** = écrire une sous-classe de `BaseRecommender` décorée par `@register`, et l'importer dans `main.py`. Il s'applique alors aux articles et aux vidéos et devient sélectionnable par l'admin.

### 4. Couche API (`main.py`)

```
recommend_items(db, user_id, item_type, k)
  1. algo   = algorithme actif (app_settings)
  2. user   = load_user_interactions(user_id)          # articles + vidéos
  3. recos  = RECOMMENDERS[algo].recommend_for(user, item_type, k)
  4. vide ou None → popularité (popularity_ranker pour les articles, popularity_videos pour les vidéos)
```

`/recommendations` et `/recommendations/videos` appellent cette même fonction ; seul `item_type` change. Le démarrage à froid se décide sur **tout** l'historique : un lecteur qui n'a regardé que des vidéos reçoit des articles personnalisés.

### Vérifications réalisées

- Scores fusionnés identiques à l'ancien calcul (articles et vidéos), utilisateurs 1, 3 et 5.
- Migration fidèle des deux algorithmes : à règles égales, résultats identiques à l'ancienne version ; seul le plafond `SCORE_CAP` (voulu) change un classement.
- Endpoints = pipeline : 12/12 identiques (3 utilisateurs × 2 types × 2 algorithmes) ; la stratégie suit le choix de l'admin sur **les deux** endpoints.
- Lecteur sans historique → popularité ; lecteur ayant aimé **uniquement** deux vidéos FIFA → articles de sport (FIFA, Coupe du monde, Euro 2020…) en TF-IDF **et** en embedding.

---

## Algorithmes de recommandation

### Profil utilisateur (commun à TF-IDF et embeddings)

1. Le `data_loader` fournit un score par contenu consulté, **articles et vidéos** :
   - article : `score(u, a) = min(Σ poids, 14) × 0.5^(âge_en_jours / 7)` ;
   - vidéo : score implicite (voir [Vidéos](#vidéos)), déjà décru, plafonné à 14 ;
   - puis multiplié par le poids du type `TYPE_WEIGHT` (1 pour les deux aujourd'hui).
2. On ne garde que les contenus à score **positif** : `w(c) = score(u, c)`.
3. Le profil est la **moyenne pondérée** des vecteurs des contenus : `profil = Σ w(c)·v(c) / Σ w(c)`.
4. Les contenus déjà vus (articles touchés, vidéos vues) sont exclus des résultats.

Si l'utilisateur n'a aucune interaction positive, **ni sur les articles ni sur les vidéos** → **démarrage à froid**, quel que soit l'algorithme activé par l'admin (`popularity_ranker` pour les articles, `popularity_videos` pour les vidéos). La réponse indique alors `algorithm` (celui de l'admin) et `strategy` (celui réellement utilisé).

### TF-IDF (`Recommenders/Tf_IDF.py`)

- Entraîné sur le **catalogue complet** : texte d'un article = titre + résumé, texte d'une vidéo = titre + description + tags ; `TfidfVectorizer(stop_words="english", max_features=50000, min_df=2)`.
- **Un seul vocabulaire** (≈ 32 800 mots, 95 % des mots des vidéos y figurent) : un article et une vidéo sur le même sujet partagent leurs mots.
- Matrice contenus × mots gardée en mémoire, avec une sous-matrice **par type** ; score = produit scalaire profil · contenu (cosinus, vecteurs normalisés L2), calculé uniquement sur le type demandé.
- `similar(item_key)` : contenus proches d'un contenu, articles et vidéos confondus.
- Limite : TF-IDF compare des **mots**, pas un sens — la vidéo « antibiotic *resistance* » rapproche des articles politiques sur la « *resistance* » à Trump.

### Embeddings sémantiques (`Recommenders/Embedding.py`)

- Vecteurs de 384 dimensions produits par `sentence-transformers/all-MiniLM-L6-v2` (normalisés), stockés dans `news.embedding` **et** `videos.embedding` : articles et vidéos sont dans **le même espace**.
- Le profil est normalisé puis la recherche se fait **dans PostgreSQL** avec l'opérateur de distance cosinus `<=>` de pgvector, dans la table du type demandé. Score renvoyé = `1 − distance`.
- `similar(item_key)` : contenus proches, y compris d'un type à l'autre (une vidéo FIFA → articles de sport).

### Embeddings + MMR (`Recommenders/Embedding_MMR.py`)

Les contenus les plus proches du profil se ressemblent souvent entre eux (plusieurs vidéos sur le même sommet, plusieurs articles sur le même procès). `embedding_mmr` garde le **même profil** que `embedding` (il en hérite : `fit`, `build_profile`, `similar`) et ne change que `recommend` :

1. **pool** : les max(30, 3k) contenus du type demandé les plus proches du profil (pgvector), avec leurs vecteurs ;
2. **sélection gloutonne** : le plus pertinent d'abord, puis à chaque tour le candidat qui maximise

   `MMR(c) = λ · sim(c, profil) − (1 − λ) · max_{s ∈ S} sim(c, s)` avec **λ = 0,7**.

Le score renvoyé reste la pertinence `sim(c, profil)` ; l'ordre est celui du MMR. Avec λ = 1, le résultat est identique à `embedding` (vérifié).

Sur les données actuelles, la ressemblance moyenne entre les contenus d'une liste baisse de 9 à 66 % pour une perte de pertinence de 2 à 8 % ; par exemple, un lecteur qui recevait 4 vidéos sur 5 consacrées au sommet APEC n'en reçoit plus que 2, complétées par d'autres sujets.

### Collaboratif : kNN utilisateurs, Pearson (`Recommenders/KNN.py`)

Approche **collaborative** : « les lecteurs qui vous ressemblent ont aimé… ». L'algorithme n'utilise pas le texte des contenus, seulement la matrice utilisateurs × contenus (articles **et** vidéos) fournie par `interaction_matrix(load_all_interactions())`.

1. **Similarité de Pearson** entre deux lecteurs, sur les contenus qu'ils ont **tous les deux** notés (au moins 2), chaque score étant centré sur la moyenne du lecteur :

   `sim(u,v) = Σᵢ (r_ui − r̄_u)(r_vi − r̄_v) / (√Σᵢ(r_ui − r̄_u)² · √Σᵢ(r_vi − r̄_v)²)`

   puis **pondération de signifiance** `sim × min(n_communs, 5) / 5`.
2. **Voisins** : les 20 lecteurs de corrélation **positive** la plus forte.
3. **Prédiction de Resnick** pour chaque contenu noté par un voisin :

   `r̂_ui = r̄_u + Σ_v sim(u,v) · (r_vi − r̄_v) / Σ_v |sim(u,v)|`

   seuls les contenus à intérêt prédit **positif** sont recommandés.

Le profil utilise les interactions **à jour** du lecteur ; la matrice des autres lecteurs est rechargée au plus toutes les 60 s. Sans voisin fiable (aucune corrélation positive sur au moins 2 contenus communs), l'API se replie sur la popularité.

Propriété notable : les voisins trouvés grâce aux **articles** peuvent faire découvrir des **vidéos** (et inversement) — un lecteur qui n'a jamais regardé de vidéo reçoit celles qu'ont aimées ses voisins.

### Collaboratif : factorisation matricielle avec biais, SGD (`Recommenders/MF_SGD.py`)

Chaque lecteur et chaque contenu (article **ou** vidéo, même espace) est représenté par un vecteur latent de dimension f = 8, appris à partir des seules interactions :

```
r̂_ui = μ + b_u + b_i + p_u · q_i
       moyenne globale + biais lecteur + biais contenu + affinité latente
```

Objectif régularisé, minimisé par **descente de gradient stochastique** :

```
min Σ w_ui (r_ui − r̂_ui)² + λ_b (b_u² + b_i²) + λ_f (‖p_u‖² + ‖q_i‖²)

e = r_ui − r̂_ui
b_u ← b_u + η (w·e − λ_b b_u)        p_u ← p_u + η (w·e·q_i − λ_f p_u)
b_i ← b_i + η (w·e − λ_b b_i)        q_i ← q_i + η (w·e·p_u − λ_f q_i)
```

- **Données implicites → échantillonnage négatif** : nos scores observés sont presque tous positifs ; sans négatifs, le modèle apprendrait « tout plaît ». Pour chaque couple observé, 4 contenus non vus sont appris comme « score 0 » avec un poids 0,3 (non vu ≠ détesté).
- **Optimisation** : scores ramenés dans [−1, 1] (`/ SCORE_CAP`), initialisation N(0, 0,1), mélange à chaque époque, pas décroissant `η_t = η₀ / (1 + 0,01·t)`, erreur écrêtée, **arrêt anticipé** sur la dernière interaction de chaque lecteur puis ré-entraînement sur tout.
- **Hyperparamètres** (f = 8, η₀ = 0,1, λ_f = λ_b = 0,01) réglés sur des **données synthétiques à goûts connus** (200 lecteurs × 300 contenus) : HitRate@10 = 0,375 contre 0,180 pour la popularité. Un premier réglage (λ_f = 0,05) écrasait les vecteurs vers 0 — seuls les biais apprenaient, et le modèle ne faisait pas mieux que la popularité.
- **Apprentissage en continu** : entraînement complet au démarrage puis automatiquement toutes les 10 min ; à chaque requête, **fold-in** : les contenus sont figés et le biais + le vecteur du lecteur sont résolus exactement (régression ridge) à partir de ses interactions **à jour**. Un nouveau lecteur est servi dès sa première interaction ; un lecteur sans voisin pour le kNN reçoit quand même des recommandations personnalisées.
- `similar(item_key)` : contenus dont les vecteurs latents sont proches — « aimés par les mêmes lecteurs ».

### Popularité / démarrage à froid (`Recommenders/Popularity_cold_start.py`)

Un **LightGBM `LGBMRanker`** (objectif `lambdarank`) apprend à classer les articles d'une liste d'impressions à partir de features de popularité calculées **avant** l'instant de l'affichage (pas de fuite d'information) :

| Feature | Définition |
|---|---|
| `clicks_1h` | Clics sur l'article dans l'heure précédente |
| `clicks_24h` | Clics sur les 24 h précédentes |
| `imps_24h` | Affichages sur les 24 h précédentes |
| `ctr_smooth_24h` | CTR lissé : `(clics + 0.04 × 20) / (affichages + 20)` |
| `age_hours` | Heures depuis la première apparition de l'article |
| `cat_ctr_24h` | CTR lissé de la catégorie sur 24 h |

- Découpage **temporel** : jour 13 = validation, jour 14 = test, le reste = entraînement ; early stopping sur NDCG@10.
- Évaluation sur le test (AUC, MRR, NDCG@10) contre trois références : hasard, plus cliqués 24 h, CTR lissé 24 h.
- En production, les mêmes features sont recalculées en SQL à la fin de l'historique, et le top 100 est gardé en mémoire.

---

## Installation et lancement

### Prérequis

- Docker et Docker Compose
- Python 3.12 (pour les migrations et les scripts d'alimentation lancés en local)
- Les fichiers MIND dans `data/`

### 1. Variables d'environnement

```bash
cp .env.example .env
```

```env
POSTGRES_USER=news
POSTGRES_PASSWORD=news_pwd
POSTGRES_DB=news_reco
DATABASE_URL=postgresql+psycopg://news:news_pwd@localhost:5432/news_reco
JWT_SECRET=change-moi-par-une-longue-phrase-secrete
YOUTUBE_API_KEY=votre-cle-api-youtube
```

- `DATABASE_URL` (avec `localhost`) sert aux scripts lancés depuis la machine hôte ; dans Docker, le backend utilise `db:5432` (surchargé dans `docker-compose.yml`).
- `JWT_SECRET` est **obligatoire** : l'API refuse de démarrer sans lui. Remplacez la valeur d'exemple par une longue chaîne aléatoire.
- `YOUTUBE_API_KEY` n'est nécessaire que pour `import_videos.py` (clé de l'API YouTube Data v3). Attention : `.env.example` la nomme encore `YOUTUBEAPI`, alors que le script lit `YOUTUBE_API_KEY`.

### 2. Démarrer la base

```bash
docker compose up -d db
```

### 3. Environnement Python local

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows  (Linux/macOS : source .venv/bin/activate)
pip install -r Backend/requirement.txt
pip install sentence-transformers torch   # uniquement pour compute_embedding.py
```

### 4. Créer le schéma

Depuis la racine du projet :

```bash
alembic upgrade head
```

### 5. Alimenter la base, entraîner le ranker, créer l'admin

Voir [la section suivante](#pipeline-de-données-et-dentraînement). Tous les scripts se lancent **depuis la racine** en tant que modules (`python -m ...`) car les imports sont de la forme `Backend.app...`.

### 6. Lancer toute l'application

```bash
docker compose up -d --build
```

- Site : <http://localhost:5500> (redirige vers `login.html` sans jeton)
- API : <http://localhost:8000> — Swagger : <http://localhost:8000/docs>

Côté **lecteur** :
- création de compte ou connexion sur `login.html` ;
- la colonne **« À la une »** affiche les derniers articles ;
- la colonne **« Pour vous »** affiche les recommandations (badge « Tendances » en démarrage à froid) ;
- un clic, « J'aime » ou « Partager » envoie un événement, et un bouton propose de rafraîchir les recommandations ;
- la section **« Vidéos »** affiche les vidéos recommandées ; elles s'ouvrent dans un lecteur intégré, et la sélection se met à jour à la fermeture du lecteur.

Côté **admin** (compte créé avec `create_admin.py`) :
- sélecteur **Algorithme** en haut de la page d'accueil, appliqué à tous les lecteurs, sur les articles et les vidéos ;
- pages **Algorithmes** et **Interactions** (voir [Espace administrateur](#espace-administrateur)).

Lancement du backend hors Docker (développement) :

```bash
uvicorn Backend.app.main:app --reload --port 8000
```

---

## Pipeline de données et d'entraînement

À exécuter dans l'ordre, depuis la racine, une fois la base migrée :

| # | Commande | Effet |
|---|---|---|
| 1 | `python -m Backend.DB_execution.seed_news` | Importe `data/news_clean.csv` dans `news` (rejouable : vide la table d'abord) |
| 2 | `python -m Backend.DB_execution.compute_embedding` | Calcule les embeddings des articles qui n'en ont pas (GPU si disponible, par paquets de 2000 ; rejouable) |
| 3 | `python -m Backend.app.import_behavior` | Crée `hist_impressions` si besoin, importe `data/behaviors.tsv` via `COPY` (rejouable : `TRUNCATE` d'abord) puis crée les index |
| 4 | `python -m Backend.app.build_features` | Construit les features de popularité → `data/features.parquet` |
| 5 | `python -m Backend.app.train_ranker` | Entraîne et évalue le ranker LightGBM, puis le sauvegarde dans `Backend/app/ML_ranker_saved/ranker.joblib` |
| 6 | `python -m Backend.create_admin <email>` | Crée le compte administrateur (ou promeut un compte existant) |
| 7 | `python -m Backend.app.import_videos` | Lit les dernières vidéos de la chaîne via l'API YouTube Data → `data/videos_clean.csv` (nécessite `YOUTUBE_API_KEY`) |
| 8 | `python -m Backend.DB_execution.seed_videos` | Importe `data/videos_clean.csv` dans `videos` |
| 9 | `python -m Backend.DB_execution.compute_embedding_videos` | Calcule les embeddings des vidéos (même modèle que les articles) et leur catégorie par proximité |

Les étapes 1 à 3 sont nécessaires au démarrage de l'API : le backend lit les articles (TF-IDF) et `hist_impressions` (popularité) au lancement. Les étapes 7 à 9 ajoutent les vidéos ; ensuite, `docker compose restart backend` pour que TF-IDF les apprenne.

---

## Scripts de test

Scripts de vérification manuelle, à lancer depuis la racine (`python -m test`, etc.) :

| Script | Vérifie |
|---|---|
| `testdb.py` | Connexion à PostgreSQL (base et utilisateur courants) |
| `test.py` | Entraînement TF-IDF et articles similaires à `N55528` |
| `testidf.py` | Profil TF-IDF de l'utilisateur 1 (mots dominants) et ses recommandations |
| `test_embedding.py` | Recommandations par embeddings pour l'utilisateur 1 |
| `test_video_scores.py` | Scores implicites des vidéos (tous les utilisateurs, puis l'utilisateur 5) |
| `testapi_yt.py` | Accès à l'API YouTube Data |

> `test.py`, `testidf.py` et `test_embedding.py` utilisent l'**ancienne API** (`fit(load_news())`, `recommend(news_id)`, `build_user_profile`) et ne fonctionnent plus depuis le pipeline unifié. Ils sont conservés en l'état ; leur remplacement par un test du pipeline est prévu.

---

## Limites connues

- **Migration `ebc5c46065f0`** : générée automatiquement, elle supprime aussi `hist_impressions` et l'index HNSW sur `news.embedding` (tables/index absents des modèles ORM). `import_behavior.py` recrée `hist_impressions`, mais l'index HNSW doit être recréé à la main ou ces lignes retirées de la migration.
- **Paramètres des algorithmes** : la page Algorithmes affiche les paramètres réellement utilisés, en lecture seule ; ils se changent dans le code (`Recommenders/*.py`), pas encore depuis l'interface.
- **TF-IDF en mémoire** : entraîné au démarrage ; un nouvel article ou une nouvelle vidéo n'est pris en compte qu'après redémarrage de l'API. Même chose pour le classement de popularité, figé à la fin de l'historique MIND.
- **Complétion vidéo sous-estimée** : elle ne compte que les heartbeats (toutes les 10 s). Une lecture courte ou faite d'avances rapides reste proche de 0 %, même quand les paliers 25/50/75 % sont atteints. Sans effet sur le « déjà vu » (un score positif suffit), mais le critère « complétion ≥ 50 % » ne se déclenche presque jamais.
- **Factorisation (`mf_sgd`)** : seuls les contenus déjà vus par au moins un lecteur ont un vecteur ; l'entraînement est en Python pur (~40 s pour 3 000 interactions) et le ré-entraînement se fait dans la requête qui le déclenche — à passer en tâche de fond et à accélérer quand la base grandit.
- **kNN sur peu de lecteurs** : avec 3 lecteurs actifs (3 à 5 contenus communs par paire), beaucoup n'ont aucun voisin fiable (repli sur la popularité) et la liste peut contenir moins de k contenus.
- **Catalogue vidéo restreint** : 48 vidéos d'une seule chaîne, dont 40 classées `news` ; les recommandations vidéo varient donc peu.
- **Scores TF-IDF faibles** (≈ 0,01 à 0,07 pour les vidéos) : seul l'ordre compte, mais il faudra normaliser avant de mélanger les scores de plusieurs algorithmes (hybride).
- **Code de transition conservé** : `load_news()` et `load_user_events()` (data_loader) et `LegacyBaseRecommender` (Base.py) ne sont plus utilisés par l'application mais restent dans le code.
- **Fichiers `__pycache__` suivis par git** : ils apparaissent dans chaque `git status`.
- L'image backend n'embarque pas `sentence-transformers`/`torch` : les embeddings sont calculés hors conteneur.
- Dans `Frontend/Dockerfile`, le chemin `/Usr/share/nginx/html` contient une majuscule ; cela fonctionne grâce au volume monté par Compose, mais le `COPY` ne sert à rien en l'état.
- L'URL de l'API est codée en dur dans `Frontend/common.js` et `Frontend/login.js`.

---

## Perspectives

Les prochaines étapes du moteur de recommandation, qui viendront s'ajouter au catalogue de la page **Algorithmes** et seront activables par l'admin. Grâce au pipeline unifié, chacune s'écrit comme une sous-classe `@register` de `BaseRecommender` et s'appliquera d'office aux articles **et** aux vidéos :

1. ~~**Embeddings + MMR (Maximal Marginal Relevance)**~~ : **réalisé** (`embedding_mmr`, voir [Algorithmes de recommandation](#algorithmes-de-recommandation)). Reste à faire : enregistrer côté serveur le λ choisi par l'admin (aujourd'hui fixé à 0,7).

2. ~~**Filtrage collaboratif par voisinage (KNN)**~~ : **réalisé** (`knn`, utilisateurs, Pearson). Restent à faire : compléter la liste quand le kNN renvoie moins de k contenus, passer à une matrice creuse / pré-calculée quand le nombre de lecteurs grandit, et une variante **kNN contenus** (item-based), plus stable quand il y a beaucoup de lecteurs.
3. **Hybride** : combiner les scores du contenu (TF-IDF / embeddings), du collaboratif et de la popularité pour cumuler leurs forces et couvrir à la fois les nouveaux et les anciens lecteurs.
