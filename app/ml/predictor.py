import logging
from pathlib import Path
from typing import Any, Dict, Optional
import joblib

from ..normalizer.cleaner import extract_threat_metrics
from ..normalizer.glossary import extract_slang

logger = logging.getLogger("ml.predictor")

MODEL_FILE = Path(__file__).resolve().parent / "models" / "cti_classifier.joblib"


class CTIThreatPredictor:
    """
    Motor de Inferencia de Inteligencia de Amenazas.
    Carga el modelo en memoria y realiza predicciones en ~1ms por post sin requerir GPU.
    """

    def __init__(self, model_path: Optional[Path] = None):
        self.model_path = model_path or MODEL_FILE
        self._pipeline = None
        self._load_model()

    def _load_model(self):
        if self.model_path.exists():
            try:
                self._pipeline = joblib.load(self.model_path)
                logger.info(f"Modelo CTI cargado exitosamente desde {self.model_path}")
            except Exception as e:
                logger.warning(f"Error cargando modelo CTI: {e}")
        else:
            logger.warning(f"Archivo de modelo no encontrado en {self.model_path}. Entrene el modelo primero.")

    @property
    def is_ready(self) -> bool:
        return self._pipeline is not None

    def predict(self, text: str, title: str = "") -> Dict[str, Any]:
        """
        Clasifica una publicación o texto libre en categorías CTI, estimando
        confianza porcentual, severidad y recomendación de respuesta.
        """
        combined = f"{title}\n{text}".strip()
        if not combined:
            return {"error": "El texto está vacío."}

        # Extracción heurística complementaria
        heuristics = extract_threat_metrics(text, title=title)
        slang_tags = extract_slang(combined)

        if not self._pipeline:
            self._load_model()

        if self._pipeline:
            # Predicción con modelo supervisado
            pred_class = self._pipeline.predict([combined])[0]
            classes = list(self._pipeline.classes_)
            
            # Probabilidades calibradas si el estimador las soporta
            if hasattr(self._pipeline.named_steps["clf"], "predict_proba"):
                probs = self._pipeline.predict_proba([combined])[0]
                prob_dict = {cls: round(float(probs[i]), 4) for i, cls in enumerate(classes)}
                confidence = round(float(max(probs)), 4)
            else:
                prob_dict = {pred_class: 1.0}
                confidence = 1.0
        else:
            # Fallback a heurísticas de reglas si el modelo no está entrenado
            pred_class = heuristics["rule_based_category"]
            confidence = 0.70
            prob_dict = {pred_class: 0.70}

        # Calcular severidad contextual ponderada
        base_severity = heuristics["preliminary_severity"]
        if pred_class == "DATABASE_LEAK":
            severity = max(base_severity, 85)
            action = "ALERT_CRITICAL_DATABASE_BREACH"
        elif pred_class == "CREDENTIAL_COMBO":
            severity = max(base_severity, 75)
            action = "ALERT_CREDENTIAL_STUFFING_RISK"
        elif pred_class == "TOOL_OR_EXPLOIT":
            severity = max(base_severity, 70)
            action = "INVESTIGATE_MALWARE_OR_EXPLOIT"
        elif pred_class == "COMMUNITY_REPLY":
            severity = 15
            action = "IGNORE_COMMUNITY_CHATTER"
        else:
            severity = 40
            action = "MONITOR_UNDERGROUND_ACTIVITY"

        # Si hay gran volumen de registros, elevar severidad
        recs = heuristics.get("estimated_record_count")
        if recs and recs > 100000:
            severity = min(100, severity + 10)

        return {
            "predicted_category": pred_class,
            "confidence": confidence,
            "severity_score": severity,
            "action_recommendation": action,
            "class_probabilities": prob_dict,
            "extracted_features": {
                "detected_slang": slang_tags,
                "detected_formats": heuristics["detected_file_formats"],
                "estimated_records": heuristics["estimated_record_count"],
                "has_credentials_pattern": heuristics["has_credentials_pattern"],
            },
        }


# Instancia global del predictor
cti_predictor = CTIThreatPredictor()

