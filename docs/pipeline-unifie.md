# Pipeline de recommandation unifié (articles + vidéos)

Objectif : l'algorithme choisi par l'admin (TF-IDF, Embedding, puis les suivants)
s'applique à **tous** les contenus, articles comme vidéos, à partir d'**une seule
base d'interactions**. Le tableau de bord admin reste séparé par type (affichage).

```
Couche DONNÉES      data_loader + reco_config  → catalogue, interactions fusionnées, matrice
Couche ALGORITHMES  Base.py (contrat commun)   → fit → build_profile → recommend(item_type)
Couche API          main.py                    → recommend_items(user, item_type)
```

| Étape | Sujet | État |
|---|---|---|
| 1 | Data loader : catalogue + interactions fusionnées | ✅ fait |
| 2 | `Base.py` : contrat commun du pipeline | ✅ fait |
| 3 | Embedding migré sur le contrat | ✅ fait |
| 4 | TF-IDF entraîné sur articles + vidéos, migré | ✅ fait |
| 5 | `main.py` : `RECOMMENDERS` + `recommend_items` | ✅ fait |
| 6 | Front (page Algorithmes) + validation + nettoyage | ⏳ à confirmer |

---

## Étape 1 — Data loader unifié  ✅ (30/11/2026)

### Ce qui change
**Nouveau `Backend/app/reco_config.py`**, seule source de vérité des règles :

| Constante | Valeur | Rôle |
|---|---|---|
| `HALF_LIFE_DAYS` | 7 | décroissance des signaux (articles **et** vidéos) |
| `SCORE_CAP` | 14 | plafond du score d'un couple (user, contenu) |
| `TYPE_WEIGHT` | news 1.0, video 1.0 | α : poids d'un type de contenu dans le profil |
| `VIDEO_SEEN_COMPLETION` | 0.5 | seuil « vidéo déjà vue » (ou score > 0) |
| `item_key(type, id)` | `news:N55528` / `video:Hd1-…` | identifiant unique tous contenus |

**`Backend/app/data_loader.py`** réécrit, nouvelles fonctions :

| Fonction | Sortie | Servira à |
|---|---|---|
| `load_catalog()` | 51 330 contenus : `item_type, item_id, item_key, category, title, text, published_at` | TF-IDF, futurs algos de contenu |
| `load_interactions(user_id=None)` | une ligne par couple (user, contenu) : `score, raw_score, last_ts, n_events, completion, seen` | profils, popularité, évaluation |
| `load_user_interactions(uid)` / `load_all_interactions()` | raccourcis | profil d'un user / tous les users |
| `load_raw_events(user_id=None)` | événements un par un, articles + vidéos, chronologiques | futurs modèles de séquence, dashboard |
| `interaction_matrix(df)` | `(R, user_ids, item_keys)` matrice creuse users × contenus | futurs algos de **voisinage** (KNN, ALS) |

Règles appliquées **une seule fois**, dans le loader :
- article : `clip(somme des poids, ±14) × 0.5^(âge/7)` ; déjà vu dès la 1re interaction ;
- vidéo : score de `score_videos.py` (décroissance déjà dans le SQL), plafonné ; vue si complétion ≥ 50 % ou score > 0 ;
- puis `× TYPE_WEIGHT[item_type]`.

**`score_videos.py`** : lit `HALF_LIFE_DAYS` depuis `reco_config` et renvoie en plus
`liked, shared, ended, last_ts` (colonnes ajoutées, rien de retiré).

### Ce qui ne change pas (volontairement)
`load_news()` et `load_user_events()` restent, marquées **[OBSOLÈTE]** : `main.py` les
utilise encore jusqu'à l'étape 5. L'application fonctionne à l'identique.

### Vérifications
- Catalogue : 51 282 articles + 48 vidéos, `item_key` unique.
- Interactions : 43 couples (38 articles, 5 vidéos), users 1, 3, 5.
- **Cohérence** : pour chaque user, poids articles = ancien calcul (somme × décroissance),
  scores vidéo = `video_scores()` → **OK**.
- Événements bruts : 139 (79 articles, 60 vidéos). Matrice : 3 × 34, 43 cases non nulles.
- Endpoints `/recommendations`, `/recommendations/videos`, `/admin/interactions` : 200.

### Point d'attention relevé
La complétion vidéo reste sous-estimée (heartbeats seuls) : `video:dkQNf6kbtfU` a un score
de 7 mais une complétion de 0 %. Sans effet sur le « déjà vu » (score > 0), mais à corriger
avant la V2.

---

## Étape 2 — Contrat commun `Base.py`  ✅ (30/11/2026)

### Constat de départ
Les deux algorithmes n'étaient **pas** alignés sur le pipeline :

| | TF-IDF | Embedding |
|---|---|---|
| Hérite de | ancien `BaseRecommender` (`fit(news)`, `recommend(news_id)`) | rien |
| Contenus | articles seuls | 2 méthodes séparées : `recommend_for_user` (articles), `recommend_videos` |
| Profil | fonction `build_user_profile` **hors** classe, recalcule la décroissance | méthode, recalcule la décroissance des articles |
| Sortie | `News_id, Category, Title, score` (renommée dans `main.py`) | `id, category, title, score` |

### Nouveau contrat (`Backend/app/Recommenders/Base.py`)

| Méthode | Obligatoire | Rôle |
|---|---|---|
| `fit(catalog, interactions=None)` | oui | apprendre sur le catalogue et/ou les interactions de tous les users |
| `build_profile(user_interactions)` | oui | profil (forme libre, propre à l'algo) ; `None` = cold start |
| `recommend(profile, item_type, exclude, k)` | oui | top k du type demandé, hors `exclude` (item_key) |
| `similar(item_key, item_type, k)` | non | contenu → contenus proches (« voir aussi ») |
| `recommend_for(user_interactions, item_type, k)` | fournie | **pipeline** : `build_profile` → `recommend` en excluant le déjà-vu ; `None` si cold start |

Outils partagés : `positive_interactions()`, `seen_keys()` (règle du data_loader),
`_check_item_type()`, `_format()` (met toute sortie au format commun).

**Format de sortie commun** : `item_type, item_id, item_key, category, title, score`, trié.

**Registre** : `@register` + `available_algorithms()`. Ajouter un algorithme = une
sous-classe décorée ; `main.py` lira le registre à l'étape 5 (fin de la liste
`ALGORITHMS` écrite à la main).

### Transition
L'ancien contrat devient `LegacyBaseRecommender` ; `Tf_IDF.py` en hérite jusqu'à
l'étape 4 (seule ligne modifiée dans ce fichier). L'application fonctionne à l'identique.

### Vérifications (algo jouet « affinité par catégorie », hors dépôt)
- Pipeline complet loader → `fit` → `recommend_for` sur **news** et **video** : format
  de sortie conforme, aucun contenu déjà vu recommandé, type respecté.
- Profil construit **à partir des articles et des vidéos** (user 1 : `news` 20.8, `sports` 10.5…).
- Cold start → `None` ; type inconnu → erreur explicite ; algo incomplet → refusé à l'instanciation.
- Endpoints `/recommendations`, `/recommendations/videos`, `/admin/interactions` : 200.

---

## Étape 3 — Embedding migré sur le contrat  ✅ (30/11/2026)

### Ce qui change (`Backend/app/Recommenders/Embedding.py`)

| Avant | Après |
|---|---|
| Classe autonome | `@register class EmbeddingRecommender(BaseRecommender)`, nom `"embedding"` |
| Pas de `fit` | `fit()` : rien à entraîner (vecteurs en base), mesure la couverture : 51 282 articles, 48 vidéos |
| `build_user_profile(events, video_scores)` : 2 sources, décroissance articles recalculée | `build_profile(user_interactions)` : 1 source (data_loader), scores pris tels quels |
| `recommend_for_user` + `recommend_videos` (requête dupliquée) | **un seul** `recommend(profile, item_type, exclude, k)` ; table choisie dans la liste fermée `TABLES` |
| — | `similar(item_key, item_type=None, k)` : contenus proches, y compris **entre types** |
| Sortie `id, category, title, score` | format commun `OUTPUT_COLUMNS` via `_format()` |

Le calcul n'a pas changé : moyenne pondérée des vecteurs → normalisation → plus proches
voisins cosinus avec pgvector.

### Transition
`build_user_profile`, `recommend_for_user`, `recommend_videos` existent encore, marquées
**[OBSOLÈTE]** : elles traduisent les anciennes entrées vers le nouveau pipeline et rendent
l'ancien format. `main.py` n'a pas changé ; suppression à l'étape 5.

### Vérifications (référence capturée sur l'ancienne version, algo actif = embedding)
**A. Endpoints (anciens noms → nouveau code)** : users 1, 3, 5 × articles / vidéos →
**6/6 identiques** (ids et scores). L'application se comporte exactement comme avant.

**B. Nouveau pipeline `recommend_for`** :

| User | Vidéos | Articles |
|---|---|---|
| 3 (articles seuls) | identique | identique |
| 5 (articles + vidéos) | identique | différent (0/10 en commun) — **voulu** : ses vidéos entrent dans le profil |
| 1 (articles + vidéos) | différent (7/10 en commun) | différent (0/10) — **voulu** |

Écart vidéos du user 1 expliqué : l'article `N27074` a un score brut de **64** (clics répétés),
qui dominait l'ancien profil. Le data_loader le plafonne à `SCORE_CAP = 14` (décision A).
Contre-épreuve : avec le plafond désactivé, le nouveau pipeline redonne **exactement** l'ancien
résultat → la migration est fidèle, seul le plafond (voulu) change le classement.

**C. `similar()`** sur `video:Q2J_6e492xo` (« FIFA rankings… ») → 5 articles `sports` sur 6
(Euro 2020, ligues européennes, ATP…) : la recherche **vidéo → articles** fonctionne.

Aucun contenu déjà vu recommandé, format de sortie conforme, type respecté.

---

## Étape 4 — TF-IDF entraîné sur articles + vidéos, migré  ✅ (30/11/2026)

### Ce qui change (`Backend/app/Recommenders/Tf_IDF.py`)

| Avant | Après |
|---|---|
| hérite de `LegacyBaseRecommender` | `@register class TfidfRecommender(BaseRecommender)`, nom `"tfidf"` |
| `fit(load_news())` : 51 282 articles | `fit(load_catalog())` : **51 330 contenus**, un seul vocabulaire (32 778 mots) |
| — | lignes et sous-matrice **par type** (`rows`, `X_by_type`) : la recherche ne parcourt que le type demandé |
| `build_user_profile(events, X, INDEX)` hors classe, articles seuls | `build_profile(user_interactions)` : lignes des articles **et** des vidéos aimés |
| `recommend_for_user` articles seuls | `recommend(profile, item_type, exclude, k)` |
| `recommend(news_id)` article → articles | `similar(item_key, item_type=None, k)` tous types |
| sortie `News_id, Category, Title` | format commun |

Texte vidéo = titre + description + tags (en anglais comme MIND) : **95 %** des mots des
vidéos sont dans le vocabulaire commun.

`main.py` : **une ligne** — `REC = TfidfRecommender().fit(load_catalog())` (+ import).

### Transition
`recommend_for_user`, `REC.index` (→ `INDEX`) et la fonction `build_user_profile` du module
restent, marqués **[OBSOLÈTE]**, branchés sur la matrice commune. Suppression à l'étape 5.
`LegacyBaseRecommender` n'a plus d'utilisateur (suppression à l'étape 6).
Les scripts de test à la racine (`test.py`, `testidf.py`) utilisent l'ancienne API
`fit(load_news())` / `recommend(news_id)` et ne fonctionnent plus en l'état.

### Vérifications (référence capturée en mode TF-IDF, puis algo remis sur `embedding`)
**A. Endpoint `/recommendations` (ancien chemin, nouvelle matrice)** : users 1, 3, 5 →
**3/3 identiques**. Ajouter 48 vidéos au corpus ne déplace pas le top 10 des articles.

**B. Nouveau pipeline `recommend_for`** :

| User | Articles vs ancien endpoint | Même profil, ancienne matrice | Lecture |
|---|---|---|---|
| 3 (articles seuls) | 10/10 | 10/10 | aucun changement |
| 1 (articles + 2 vidéos) | 2/10 | 8/10 | le changement vient du **profil** (vidéos + plafond), pas de la matrice |
| 5 (articles + 3 vidéos) | 0/10 | 0/10 | idem : ses vidéos réorientent le profil |

Vidéos : **TF-IDF recommande des vidéos pour la première fois** (ex. user 1, qui aime la
vidéo « Crimea bridge strike » → APEC, Xi/Trump/Putin, Ukraine).

**C. `similar()`** :
- `video:Q2J_6e492xo` « FIFA rankings… » → 1 vidéo + 4 articles FIFA ✔
- `video:Hd1-u8WjDWI` « WHO sounds alarm over antibiotic **resistance** » → articles politiques
  sur la « **resistance** » à Trump ✘ — limite connue du TF-IDF (mots identiques, sens différent),
  que l'embedding n'a pas (il comprend le sens). Bon exemple pédagogique pour la page Algorithmes.

**Démarrage** : catalogue 0,4 s + TF-IDF 1,3 s. Endpoints : 200.

### À noter pour la suite
Les scores TF-IDF des vidéos sont faibles (0,01–0,07) : un profil moyenné sur beaucoup de
contenus dilue les mots. C'est normal pour le classement (seul l'ordre compte), mais à garder
en tête si on mélange un jour les scores de plusieurs algorithmes (hybride → normaliser).

---

## Étape 5 — `main.py` passe au pipeline  ✅ (30/11/2026)

**C'est l'étape visible : le choix de l'admin s'applique aux articles ET aux vidéos, et les
vidéos regardées influencent les recommandations d'articles.**

### Ce qui change (`Backend/app/main.py`)

| Avant | Après |
|---|---|
| `REC`, `EMB`, `INDEX` créés à la main | `RECOMMENDERS = {nom: cls().fit(catalogue, interactions)}` **construit depuis le registre** au démarrage |
| `ALGORITHMS = {"tfidf", "embedding"}` écrit à la main | `ALGORITHMS = set(RECOMMENDERS)` : tout algo `@register` devient sélectionnable par l'admin |
| `/recommendations` : if/else par algo, articles seuls | `recommend_items(db, user, "news", k)` |
| `/recommendations/videos` : **embedding imposé** | `recommend_items(db, user, "video", k)` → **suit le choix de l'admin** |
| cold start décidé par type | décidé sur **tout** l'historique (articles + vidéos) ; repli : ranker `POP` (articles), `video_popularity` (vidéos) |

`recommend_items` = interactions fusionnées → algo actif → `recommend_for` → mise en forme
(articles : `id, category, title, score` ; vidéos : détails via `video_items`). Format de
réponse **inchangé** `{algorithm, strategy, items}` : aucun changement côté front.

### Supprimé
- `main.py` : imports `load_user_events`, `build_user_profile`, `TfidfRecommender`,
  `EmbeddingRecommender` ; objets `REC`, `EMB`, `INDEX` ; le libellé provisoire
  « embedding (tfidf vidéo à venir) ».
- `Embedding.py` : `build_user_profile`, `recommend_for_user`, `recommend_videos`, `_legacy`.
- `Tf_IDF.py` : `recommend_for_user`, l'attribut `index`, la fonction `build_user_profile` du module.

Restent pour l'étape 6 : `load_news` / `load_user_events` (data_loader) et `LegacyBaseRecommender`.

### Vérifications (backend reconstruit)
**Les endpoints renvoient exactement le pipeline** — users 1, 3, 5 × articles / vidéos, dans
les deux modes : **12/12 identiques** au résultat de `recommend_for` calculé hors API.
`strategy` = `tfidf` puis `embedding` sur **les deux** endpoints.

**Cold start** (user 2, aucune interaction) : `popularity_ranker` (articles), `popularity_videos` (vidéos).

**User « vidéos seulement »** (user 4, 2 vidéos FIFA aimées — événements de test insérés puis supprimés) :

| Mode | Articles recommandés | Avant l'étape 5 |
|---|---|---|
| TF-IDF | FIFA / Wenger, FIFA / Burga, Coupe du monde, sanctions FIFA… | popularité (vidéos ignorées) |
| Embedding | Euro 2020, ATP, ligues européennes, Next Gen… | popularité |

Vidéos recommandées à ce user : actualité française (élections, Comté…). Le catalogue ne
compte qu'**une** vidéo `sports` (déjà aimée) : le lien « France » de « FIFA rankings: France
finish… » ressort. Limite du catalogue, pas du pipeline.

Algo remis sur `embedding` ; `/admin/interactions` : 200.

---

## Étape 7 — Premier algorithme ajouté sur le pipeline : `embedding_mmr`  ✅ (30/11/2026)

Premier test réel de la promesse « ajouter un algorithme = une classe `@register` » :
**aucune modification** du data_loader, de `recommend_items` ni des endpoints.

### Principe
Embeddings + **MMR** (Maximal Marginal Relevance) : même profil que `embedding`, puis
re-classement pour éviter des listes où tous les contenus se ressemblent.

`MMR(c) = λ · sim(c, profil) − (1 − λ) · max_{s ∈ S} sim(c, s)` avec **λ = 0,7**.

### Ce qui change
| Fichier | Changement |
|---|---|
| `Recommenders/Embedding_MMR.py` (nouveau) | `@register class EmbeddingMMRRecommender(EmbeddingRecommender)` : hérite de `fit`, `build_profile`, `similar` ; seul `recommend` change (pool de max(30, 3k) candidats pgvector → sélection MMR gloutonne `mmr_order`) |
| `Recommenders/Embedding.py` | `_nearest(..., with_vectors=False)` : option pour renvoyer aussi les vecteurs des candidats (ajout, comportement par défaut inchangé) |
| `Recommenders/Base.py` | `_format(df, sort=True)` : `sort=False` garde l'ordre MMR (ajout, défaut inchangé) |
| `main.py` | `Embedding_MMR` ajouté à l'import qui alimente le registre |
| `Frontend/index.html` | option « Embeddings + MMR » dans le sélecteur admin |
| `Frontend/app.js` | libellé « Selon vos lectures (sémantique, diversifié) » |
| `Frontend/mock-algorithms.json` | carte `embedding_mmr` (principe, étapes, formule, limites, λ, code source) |

Le score renvoyé reste la **pertinence** `sim(c, profil)` ; l'**ordre** est celui du MMR.

### Vérifications
- **λ = 1 ⇒ identique à `embedding`** : 6/6 (users 1, 3, 5 × articles / vidéos).
- **λ = 0,7** (pertinence moyenne, ressemblance interne de la liste, catégories) :

| User · type | Pertinence emb → MMR | Ressemblance interne emb → MMR | En commun |
|---|---|---|---|
| 1 · articles | 0,548 → 0,533 | 0,612 → **0,466** | 5/10 |
| 1 · vidéos | 0,294 → 0,282 | 0,235 → **0,136** | 3/5 |
| 3 · articles | 0,620 → 0,606 | 0,529 → **0,457** | 8/10 |
| 3 · vidéos | 0,205 → 0,192 | 0,204 → **0,118** | 4/5 |
| 5 · articles | 0,443 → 0,432 | 0,283 → **0,259** | 7/10 |
| 5 · vidéos | 0,424 → 0,389 | 0,567 → **0,190** | 2/5 |

  Perte de pertinence de 2 à 8 %, ressemblance interne divisée jusqu'à 3. Exemples :
  user 5 recevait **4 vidéos sur le sommet APEC / Chine** sur 5 → MMR n'en garde que 2
  et ajoute Limoges, Ukraine, Gaza ; user 3 recevait **2 vidéos sur la mairie de Limoges** →
  MMR remplace la seconde par une vidéo cuisine.
- **API** : `PUT /admin/settings {"algorithm":"embedding_mmr"}` accepté (registre) ; les deux
  endpoints renvoient exactement le pipeline MMR (6/6), `strategy = embedding_mmr` ;
  user sans historique → popularité ; `knn` refusé (« non implémenté »). Algo remis sur `embedding`.

### Limite
λ est fixé côté serveur (0,7) : le curseur « λ MMR » de la page Algorithmes est affiché mais
pas encore enregistré (même limite que les autres paramètres, voir README).

---

## Étape 8 — Filtrage collaboratif : kNN utilisateurs, corrélation de Pearson (`knn`)  ✅ (30/11/2026)

Premier algorithme **collaboratif** : il n'utilise pas le texte des contenus, seulement la
matrice utilisateurs × contenus fournie par `interaction_matrix(load_all_interactions())`
— articles **et** vidéos. Ajouté, comme `embedding_mmr`, sans toucher au data_loader,
à `recommend_items` ni aux endpoints.

### Algorithme (`Recommenders/KNN.py`, `@register class UserKNNRecommender`, nom `"knn"`)

| Étape | Méthode | Détail |
|---|---|---|
| `fit(catalog, interactions)` | matrice users × contenus, « noté » (booléen), moyenne r̄ de chaque user, métadonnées du catalogue |
| `build_profile(user)` | Pearson avec chaque autre user sur les contenus **communs** (≥ `MIN_COMMON` = 2), centrage sur la moyenne **globale** de chacun, pondération de signifiance `× min(n, 5)/5` ; voisins = les `K` = 20 corrélations **positives** les plus fortes ; `None` si aucun |
| `recommend(profile, type)` | prédiction de **Resnick** `r̂ = r̄_u + Σ sim·(r_v − r̄_v) / Σ|sim|` sur les contenus du type notés par ≥ 1 voisin ; seuls `r̂ > 0` sont recommandés |

- Le profil est calculé avec les interactions **à jour** de l'utilisateur ; la matrice des
  **autres** utilisateurs est rechargée au plus toutes les 60 s (`REFRESH_SECONDS`) : leurs
  nouvelles interactions sont prises en compte sans redémarrer le backend.
- `Base._format(sort=False)` réutilisé (tri par prédiction puis nombre de voisins).

### Correction en cours de route
Première version : recommandait aussi des contenus à prédiction **négative** (que le voisin
avait moins aimés que sa moyenne). Ajout du seuil `MIN_PREDICTION = 0` : on ne recommande
que ce qui devrait plaire.

### Vérifications
**Exemple jouet calculé à la main** (4 users) : sim(1,2) = 1,000 ✔, sim(1,3) = −0,806 → écarté ✔,
u1/u4 : 1 seul contenu commun → écarté ✔, prédictions Resnick exactes (news:d = 5,0 ; video:x = 4,0) ✔,
video:y prédite à 0 → écartée ✔, user sans voisin → `None` ✔.

**Données réelles** (3 users actifs, 3 à 5 contenus communs par paire) :

| User | Voisins (sim, contenus communs) | Articles | Vidéos |
|---|---|---|---|
| 1 | aucun : sim(1,3) = −0,17, sim(1,5) = −0,52 | popularité | popularité |
| 3 | user 5 (0,30 ; 3) | 1 article (N24570, Haïti) | 5 vidéos aimées par user 5 |
| 5 | user 3 (0,30 ; 3) | 5 articles aimés par user 3 | popularité (user 3 n'a vu aucune vidéo) |

À noter : **user 3 n'a jamais regardé de vidéo** et reçoit pourtant des vidéos — celles de
son voisin, trouvé grâce aux **articles** : le collaboratif traverse les types de contenu.

**API** : `knn` activable (`PUT /admin/settings`), `strategy = knn` sur les deux endpoints quand
un voisin existe, `popularity_*` sinon. Algo remis sur `embedding`.

### Front
Carte `knn` du catalogue réécrite pour Pearson (était « non disponible », cosinus) avec code
source, option « Voisins (kNN, Pearson) » dans le sélecteur, libellé « Les lecteurs qui vous
ressemblent ont aimé ».

### Limites
- Avec 3 lecteurs actifs, le kNN est surtout démonstratif : il faudra plus d'utilisateurs.
- Peut renvoyer **moins de k** contenus (user 3 : 1 article) ; pas encore de complément par
  la popularité ou un autre algorithme (→ hybride).
- Calcul en O(users × contenus) par requête, matrice dense : à passer en creux / pré-calcul
  quand la base grandit.

---

## Étape 9 — Factorisation matricielle avec biais, SGD (`mf_sgd`)  ✅ (30/11/2026)

Deuxième algorithme **collaboratif**, ajouté sans toucher au data_loader, à `recommend_items`
ni aux endpoints. Articles et vidéos partagent **le même espace latent**.

### Modèle (`Recommenders/MF_SGD.py`, `@register class MatrixFactorizationRecommender`)
```
r̂_ui = μ + b_u + b_i + p_u · q_i                     (f = 8 dimensions latentes)
min Σ w_ui (r_ui − r̂_ui)² + λ_b (b_u² + b_i²) + λ_f (‖p_u‖² + ‖q_i‖²)
SGD : b_u += η(w·e − λ_b b_u) ; b_i += η(w·e − λ_b b_i) ;
      p_u += η(w·e·q_i − λ_f p_u) ; q_i += η(w·e·p_u − λ_f q_i)   (anciens p_u, q_i)
```

| Choix | Valeur / méthode |
|---|---|
| Données implicites | **échantillonnage négatif (option A)** : 4 contenus non vus par couple observé, cible 0, poids 0,3 ; les scores négatifs réels gardent le poids 1 |
| Mise à l'échelle | `r / SCORE_CAP` ∈ [−1, 1] |
| Optimisation | init N(0, 0,1), mélange à chaque époque, `η_t = η₀ / (1 + 0,01·t)`, erreur écrêtée à ±3 |
| Arrêt anticipé | validation = dernière interaction des lecteurs ayant ≥ 3 interactions ; patience 10 ; puis ré-entraînement sur **tout** avec le meilleur nombre d'époques |
| Apprentissage en continu | (1) entraînement complet au démarrage puis dès que le modèle a > 10 min (vérifié à la requête) ; (2) **fold-in** à chaque requête : b_i, q_i figés, `[b_u, p_u]` résolus **exactement** (ridge pondérée, négatifs = tous les non vus avec le même poids total qu'à l'entraînement, λ × nb d'échantillons) |
| `similar()` | cosinus entre vecteurs q_i (« aimés par les mêmes lecteurs ») |

### Réglage des hyperparamètres (données synthétiques à goûts connus)
200 lecteurs × 300 contenus (240 articles, 60 vidéos), vrais biais et vrais vecteurs (f = 4),
15 interactions par lecteur tirées selon ses goûts, 1 contenu caché par lecteur pour le test.

**Premier essai (λ_f = 0,05, η₀ = 0,02) : échec instructif.** HitRate@10 = 0,180, exactement
celui de la popularité ; fold-in d'un nouvel utilisateur = hasard (rang moyen 150/300).
Cause : cibles mises à l'échelle → erreurs ≈ 0,2 → la régularisation écrasait les vecteurs
(|p| moyen ≈ 0,02) ; seuls les biais apprenaient.

| λ_f | η₀ | Époques | HR@10 | NDCG@10 | Rang fold-in | \|p\| moyen |
|---|---|---|---|---|---|---|
| 0,05 | 0,02 | 20 | 0,180 | 0,100 | 93 | 0,023 |
| 0,01 | 0,05 | 141 | 0,360 | 0,211 | 30 | 0,150 |
| **0,01** | **0,10** | **66** | **0,375** | **0,221** | **30** | 0,151 |
| 0,005 | 0,10 | 66 | 0,335 | 0,206 | 29 | 0,171 |
| 0,02 | 0,10 | 100 | 0,345 | 0,190 | 36 | 0,112 |

**Retenu : λ_f = 0,01, λ_b = 0,01, η₀ = 0,1, 200 époques max.** Résultat final :

| | HitRate@10 | NDCG@10 |
|---|---|---|
| **mf_sgd** | **0,375** | **0,221** |
| popularité | 0,180 | 0,098 |
| hasard | 0,040 | 0,018 |

- Perte d'entraînement 0,146 → 0,050 ; RMSE de validation 0,234 → 0,183 (min à l'époque 66,
  arrêt à 76).
- Biais contenu appris ↔ vrai : Spearman 0,69.
- Fold-in d'un utilisateur **inconnu du modèle** (8 contenus aimés) : rang vrai moyen de ses
  10 recommandations = 38 / 300 (hasard ≈ 150).

### Données réelles et API
- Entraînement : 0,8 s (3 lecteurs × 41 contenus), 20 époques ; ré-entraînement automatique vérifié.
- `mf_sgd` activable ; `strategy = mf_sgd` sur les deux endpoints pour les users 1, 3, 5 ;
  user 2 (aucune interaction) → popularité. **User 1, sans voisin pour le kNN, reçoit ici des
  recommandations personnalisées** (biais + vecteurs).
- Algo remis sur `embedding`.

### Front
Carte `mf_sgd` (formules SGD, paramètres f, η₀, λ_f, négatifs, code source), option
« Factorisation (SGD) » dans le sélecteur, libellé « D'après vos goûts (factorisation) ».

### Limites
- Couverture : seuls les contenus vus par au moins un lecteur ont un vecteur (user 5 : 2 vidéos).
- Python pur : ~40 s pour 3 000 interactions ; le ré-entraînement est **synchrone** (dans la
  requête qui le déclenche) → à passer en tâche de fond et à accélérer (Numba / mini-lots)
  quand la base grandit.
- Hyperparamètres réglés sur données synthétiques ; à revalider sur données réelles quand il y
  aura plus de lecteurs.

---

## Étape 10 — Page « Algorithmes » branchée sur les algorithmes réels  ✅ (30/11/2026)

La page n'affiche plus le fichier de démonstration : **chaque algorithme du registre se décrit
lui-même** et la page est construite à partir du serveur.

### Backend
| Élément | Rôle |
|---|---|
| `Base.py` : attributs `label, family, version, summary, steps, formula, limitations` | fiche descriptive, renseignée dans chaque classe |
| `Base.parameters()` + helper `param(value, label, help)` | paramètres **effectivement utilisés** (ex. `mf_sgd` : f = 8, η₀ = 0,1, λ_f = 0,01…) |
| `Base.status()` | **état en direct** après `fit` (vocabulaire TF-IDF, vecteurs, lecteurs de la matrice, époques retenues, RMSE de validation, âge du modèle…) |
| `Base.sources()` | **code source lu sur disque** : fichier de la classe et de ses parents (MMR → `Embedding_MMR.py` + `Embedding.py`) |
| `Base.describe()` | fiche complète au format de la page |
| `Recommenders/Popularity.py` (nouveau, était vide) | `@register class PopularityAlgorithm`, nom **`popularity`** : ranker LightGBM pour les articles, somme des scores de tous les spectateurs pour les vidéos ; **activable** comme les autres. Le ranker est entraîné une seule fois (`main.POP` le réutilise pour le démarrage à froid) |
| `GET /admin/algorithms` | `{active, rules, families, algorithms[]}` : règles de `reco_config`, familles, fiches réelles dans l'ordre `popularity, tfidf, embedding, embedding_mmr, knn, mf_sgd` (un nouvel algo du registre s'ajoute à la fin) |
| `GET /admin/algorithms/list` | version légère `{active, algorithms: [{id, name, family}]}` pour le sélecteur de l'accueil |

### Frontend
- **Page Algorithmes** : bloc « Règles communes » (algorithme actif, demi-vie, plafond, poids
  par type, seuil « vidéo vue ») ; par carte : puces **Articles / Vidéos**, paramètres réels en
  **lecture seule**, bloc **État en direct**, code source réel. Bouton « Activer pour tous les
  lecteurs » → `PUT /admin/settings` (désactivé et libellé « Algorithme actif » sur la carte active).
  Le fichier `mock-algorithms.json` reste en repli si l'API répond 404.
- **Accueil** : le sélecteur « Algorithme » est construit depuis `/admin/algorithms/list` —
  **même liste, même ordre, même réglage** que la page Algorithmes ; changer d'algorithme
  recharge « Pour vous » **et** la section Vidéos (événement `algorithm-changed`).

### Vérifications
- `/admin/algorithms` : 6 algorithmes, 4 familles (hybride vide → « À implémenter »), paramètres
  et états réels, sources réelles (82 Ko) ; lecteur non admin → 403.
- `popularity` activé : même liste pour tous, hors déjà-vu (user 3 : articles différents car
  déjà lus), `strategy = popularity` sur les deux endpoints ; algorithme remis sur `mf_sgd`
  (réglage de l'admin au moment du test).
- Rendu des cartes avec les vraies données (DOM simulé) : 6 cartes, 1 active avec bouton
  désactivé, 29 paramètres en lecture seule, 0 curseur, 6 blocs « État en direct », règles affichées.
