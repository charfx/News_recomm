"""
Contrat commun de tous les algorithmes de recommandation (la « place de marché »).

Pipeline, identique pour tous les algorithmes et tous les contenus :

    catalog      = load_catalog()             # data_loader
    interactions = load_all_interactions()    # data_loader
    algo.fit(catalog, interactions)           # au démarrage
    ...
    user  = load_user_interactions(user_id)
    recos = algo.recommend_for(user, item_type="news" | "video", k=10)
            # = build_profile(user) -> recommend(profile, item_type, exclude=déjà vus, k)
            # None si l'utilisateur est inconnu de l'algo (cold start : l'API décide du repli)

Ajouter un algorithme = écrire une sous-classe décorée par @register et implémenter
fit / build_profile / recommend. Il s'applique alors aux articles ET aux vidéos.
"""
import inspect
from abc import ABC, abstractmethod
from pathlib import Path

import pandas as pd

from Backend.app.reco_config import ITEM_TYPES

# Format de sortie commun à tous les algorithmes
OUTPUT_COLUMNS = ["item_type", "item_id", "item_key", "category", "title", "score"]

# ------------------------------------------------------------------ Registre
REGISTRY: dict[str, type["BaseRecommender"]] = {}


def register(cls):
    """Décorateur : rend l'algorithme disponible sous son `name` (choix de l'admin)."""
    if not cls.name or cls.name == "base":
        raise ValueError(f"{cls.__name__} doit définir un attribut `name`")
    REGISTRY[cls.name] = cls
    return cls


def available_algorithms() -> list[str]:
    return sorted(REGISTRY)


def param(value, label: str, help: str = "") -> dict:
    """Une entrée de BaseRecommender.parameters() : valeur réellement utilisée par l'algo."""
    if hasattr(value, "item"):                       # numpy -> Python (sérialisable en JSON)
        value = value.item()
    return {"value": value, "label": label, "help": help}


# ------------------------------------------------------------------ Contrat
class BaseRecommender(ABC):
    name = "base"
    item_types = ITEM_TYPES          # types de contenu que l'algo sait recommander

    # ---- fiche descriptive (page admin « Algorithmes ») : à renseigner par chaque algo ----
    label = ""                       # nom affiché
    family = "other"                 # popularity | content | collaborative | hybrid
    version = "1.0.0"
    summary = ""
    steps: list[str] = []
    formula = ""
    limitations: list[str] = []

    # ---- à implémenter par chaque algorithme ----
    @abstractmethod
    def fit(self, catalog: pd.DataFrame, interactions: pd.DataFrame | None = None):
        """
        Apprend sur le catalogue (load_catalog) et/ou les interactions de TOUS les
        utilisateurs (load_all_interactions). Renvoie self.
        Un algo de contenu (TF-IDF) utilise surtout le catalogue ; un algo de
        voisinage (KNN, ALS) surtout les interactions.
        """

    @abstractmethod
    def build_profile(self, user_interactions: pd.DataFrame):
        """
        Profil d'un utilisateur à partir de SES interactions fusionnées
        (load_user_interactions). La forme est libre et propre à l'algo :
        vecteur TF-IDF, vecteur d'embedding, liste de voisins...
        Renvoie None si l'algo ne peut rien en tirer (cold start).
        Les scores reçus sont déjà décrus / plafonnés / pondérés : ne pas les recalculer.
        """

    @abstractmethod
    def recommend(self, profile, item_type: str, exclude=(), k: int = 10) -> pd.DataFrame:
        """
        Les k meilleurs contenus du type demandé pour ce profil, hors `exclude`
        (ensemble d'item_key). Sortie : DataFrame aux colonnes OUTPUT_COLUMNS,
        triée par score décroissant (utiliser self._format).
        """

    # ---- optionnel ----
    def similar(self, item_key: str, item_type: str | None = None, k: int = 10) -> pd.DataFrame:
        """Contenus proches d'un contenu (« voir aussi »). Facultatif."""
        raise NotImplementedError(f"{self.name} ne propose pas de contenus similaires")

    # ---- description RÉELLE de l'algorithme (page admin) ----
    def parameters(self) -> dict:
        """Paramètres EFFECTIFS : {nom: {"value", "label", "help"}}. À surcharger."""
        return {}

    def status(self) -> dict:
        """État en direct après fit (taille de l'index, époques...) : {libellé: valeur}. À surcharger."""
        return {}

    def sources(self) -> list[dict]:
        """Code source réel : le fichier de la classe et de ses parents (hors Base.py)."""
        files, out = [], []
        for cls in type(self).__mro__:
            if cls in (BaseRecommender, ABC, object) or not cls.__module__.startswith("Backend.app.Recommenders"):
                continue
            path = Path(inspect.getsourcefile(cls))
            if path not in files:
                files.append(path)
                out.append({"path": f"app/Recommenders/{path.name}",
                            "content": path.read_text(encoding="utf-8")})
        return out

    def describe(self) -> dict:
        """Fiche complète, au format attendu par la page Algorithmes."""
        return {
            "id": self.name, "name": self.label or self.name, "family": self.family,
            "version": self.version, "summary": self.summary, "steps": list(self.steps),
            "formula": self.formula, "limitations": list(self.limitations),
            "item_types": list(self.item_types), "parameters": self.parameters(),
            "status": self.status(), "available": True, "sources": self.sources(),
        }

    # ---- pipeline commun (ne pas surcharger sans raison) ----
    def recommend_for(self, user_interactions: pd.DataFrame, item_type: str, k: int = 10):
        """build_profile -> recommend en excluant le déjà-vu. None si cold start."""
        self._check_item_type(item_type)
        profile = self.build_profile(user_interactions)
        if profile is None:
            return None
        return self.recommend(profile, item_type, exclude=self.seen_keys(user_interactions), k=k)

    # ---- outils partagés ----
    @staticmethod
    def positive_interactions(user_interactions: pd.DataFrame) -> pd.DataFrame:
        """Les interactions qui disent « intéressé » (score > 0), base de la plupart des profils."""
        if user_interactions is None or user_interactions.empty:
            return pd.DataFrame(columns=["item_type", "item_id", "item_key", "score"])
        return user_interactions[user_interactions["score"] > 0]

    @staticmethod
    def seen_keys(user_interactions: pd.DataFrame) -> set:
        """item_key à ne plus recommander (règle « déjà vu » décidée par le data_loader)."""
        if user_interactions is None or user_interactions.empty:
            return set()
        return set(user_interactions.loc[user_interactions["seen"], "item_key"])

    def _check_item_type(self, item_type: str):
        if item_type not in self.item_types:
            raise ValueError(f"{self.name} ne recommande pas le type '{item_type}' "
                             f"(types gérés : {', '.join(self.item_types)})")

    @staticmethod
    def _format(df: pd.DataFrame, sort: bool = True) -> pd.DataFrame:
        """
        Met n'importe quel résultat au format commun OUTPUT_COLUMNS.
        sort=False garde l'ordre reçu (ex. MMR : l'ordre n'est pas celui du score).
        """
        if df is None or df.empty:
            return pd.DataFrame(columns=OUTPUT_COLUMNS)
        out = df.copy()
        if "item_key" not in out:
            out["item_key"] = out["item_type"] + ":" + out["item_id"]
        for col in ("category", "title"):
            if col not in out:
                out[col] = None
        out["score"] = out["score"].astype(float).round(3)
        out = out[OUTPUT_COLUMNS]
        if sort:
            out = out.sort_values("score", ascending=False)
        return out.reset_index(drop=True)


# ------------------------------------------------------- Ancien contrat (transition)
class LegacyBaseRecommender(ABC):
    """[OBSOLÈTE] Ancien contrat articles seuls, gardé pour TF-IDF jusqu'à sa migration (étape 4)."""
    name = "base"

    @abstractmethod
    def fit(self, news): ...                          # apprendre sur le corpus

    @abstractmethod
    def recommend(self, news_id, k=10): ...           # k articles proches
