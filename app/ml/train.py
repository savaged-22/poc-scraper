import json
import logging
from pathlib import Path
from typing import Any, Dict

import joblib
from pymongo import MongoClient
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, accuracy_score, f1_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline

logger = logging.getLogger("ml.train")

MODELS_DIR = Path(__file__).resolve().parent / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
MODEL_FILE = MODELS_DIR / "cti_classifier.joblib"
METRICS_FILE = MODELS_DIR / "training_metrics.json"


def train_threat_classifier(db, min_samples_per_class: int = 3) -> Dict[str, Any]:
    """
    Entrena un clasificador multiclase CTI utilizando TF-IDF y Regresión Logística balanceada.
    Serializa el modelo para inferencia en tiempo real sin sobrecargar CPU/GPU.
    """
    col = db["unified_threat_posts"]
    
    docs = list(col.find({}, {"title": 1, "content.clean_text": 1, "content.translated_es": 1, "ml_features.rule_based_category": 1}))
    if not docs:
        raise ValueError("No se encontraron documentos en 'unified_threat_posts' para entrenar.")

    texts = []
    labels = []

    for d in docs:
        title = d.get("title") or ""
        body = d.get("content", {}).get("translated_es") or d.get("content", {}).get("clean_text") or ""
        full_text = f"{title}\n{body}".strip()
        cat = d.get("ml_features", {}).get("rule_based_category", "GENERAL_UNDERGROUND")
        
        if full_text:
            texts.append(full_text)
            labels.append(cat)

    # Filtrar clases con muy pocos ejemplos para estratificación
    from collections import Counter
    class_counts = Counter(labels)
    valid_indices = [i for i, lbl in enumerate(labels) if class_counts[lbl] >= min_samples_per_class]
    
    X = [texts[i] for i in valid_indices]
    y = [labels[i] for i in valid_indices]

    # División 80% entrenamiento / 20% prueba estratificada
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.2, random_state=42, stratify=y
    )

    # Pipeline: TF-IDF n-gramas (1,2) + Clasificador Logístico Ponderado
    pipeline = Pipeline([
        (
            "tfidf",
            TfidfVectorizer(
                max_features=2500,
                ngram_range=(1, 2),
                sublinear_tf=True,
                token_pattern=r"(?u)\b\w+\b",
            ),
        ),
        (
            "clf",
            LogisticRegression(
                class_weight="balanced",
                max_iter=600,
                C=1.5,
                solver="lbfgs",
                random_state=42,
            ),
        ),
    ])

    # Entrenamiento
    pipeline.fit(X_train, y_train)

    # Evaluación
    y_pred = pipeline.predict(X_test)
    accuracy = round(accuracy_score(y_test, y_pred), 4)
    weighted_f1 = round(f1_score(y_test, y_pred, average="weighted"), 4)
    report_dict = classification_report(y_test, y_pred, output_dict=True, zero_division=0)

    # Guardar modelo serializado
    joblib.dump(pipeline, MODEL_FILE)

    metrics = {
        "status": "trained",
        "model_file": str(MODEL_FILE),
        "total_samples": len(X),
        "train_samples": len(X_train),
        "test_samples": len(X_test),
        "classes": list(pipeline.classes_),
        "accuracy": accuracy,
        "weighted_f1": weighted_f1,
        "detailed_metrics": report_dict,
    }

    with open(METRICS_FILE, "w", encoding="utf-8") as f:
        json.dump(metrics, f, indent=2)

    logger.info(f"Modelo CTI entrenado con éxito. Accuracy: {accuracy}, F1: {weighted_f1}")
    return metrics


if __name__ == "__main__":
    client = MongoClient("mongodb://localhost:27019/")
    res = train_threat_classifier(client["scraper_db"])
    print(json.dumps(res, indent=2))

