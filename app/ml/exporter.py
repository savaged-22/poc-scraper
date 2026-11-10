import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
import pandas as pd

logger = logging.getLogger("ml.exporter")

DEFAULT_OUTPUT_DIR = Path(__file__).resolve().parent.parent / "datasets"


def safe_int(val: Any, default: int = 0) -> int:
    """Convierte de forma segura valores mixtos (cadenas con signos, nulos) a int."""
    if val is None:
        return default
    if isinstance(val, (int, float)):
        return int(val)
    if isinstance(val, str):
        clean = re.sub(r"[^\d\-+]", "", val.strip())
        try:
            return int(clean)
        except ValueError:
            return default
    return default


def flatten_post_for_ml(doc: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convierte el documento canónico anidado en un registro plano optimizado
    para Data Science, entrenamiento tabular y modelos de NLP.
    """
    actor = doc.get("actor") or {}
    temporal = doc.get("temporal") or {}
    content = doc.get("content") or {}
    artifacts = doc.get("artifacts") or {}
    ml = doc.get("ml_features") or {}

    download_links = artifacts.get("download_links") or []
    download_services = list(set(dl.get("service") for dl in download_links if dl.get("service")))

    return {
        "id": doc.get("canonical_id") or str(doc.get("_id")),
        "portal": doc.get("portal", ""),
        "post_type": doc.get("post_type", "REPLY"),
        "title": doc.get("title", ""),
        "author": actor.get("username", "Anónimo"),
        "author_reputation": safe_int(actor.get("reputation"), 0),
        "author_is_op": bool(actor.get("is_thread_author", False)),
        "published_at": temporal.get("published_at_iso", ""),
        "language": content.get("language", "unknown"),
        "text_clean": content.get("clean_text", ""),
        "text_translated_es": content.get("translated_es") or content.get("clean_text", ""),
        "has_code_block": bool(ml.get("has_code_block", False)),
        "has_download_link": bool(ml.get("has_download_link", False)),
        "download_links_count": len(download_links),
        "download_services": ", ".join(download_services),
        "has_credentials_pattern": bool(ml.get("has_credentials_pattern", False)),
        "detected_slang": ", ".join(ml.get("detected_slang", [])),
        "detected_file_formats": ", ".join(ml.get("detected_file_formats", [])),
        "estimated_record_count": safe_int(ml.get("estimated_record_count"), 0),
        "label_category": ml.get("rule_based_category", "GENERAL_UNDERGROUND"),
        "severity_score": safe_int(ml.get("preliminary_severity"), 50),
    }



def export_dataset(
    db,
    format_type: str = "jsonl",
    post_type: Optional[str] = None,
    portal: Optional[str] = None,
    output_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    """
    Exporta la colección 'unified_threat_posts' a archivos estándar (JSONL, Parquet, CSV).
    """
    col = db["unified_threat_posts"]
    query = {}
    if post_type and post_type != "ALL":
        query["post_type"] = post_type
    if portal and portal != "ALL":
        query["portal"] = portal

    docs = list(col.find(query))
    if not docs:
        return {"status": "empty", "message": "No hay documentos para los filtros seleccionados."}

    flattened = [flatten_post_for_ml(d) for d in docs]
    df = pd.DataFrame(flattened)

    out_dir = output_dir or DEFAULT_OUTPUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)

    fmt = format_type.lower().strip()
    file_name = f"dataset_threats_{post_type or 'all'}_{portal or 'all'}.{fmt}".lower()
    file_path = out_dir / file_name

    if fmt == "jsonl":
        with open(file_path, "w", encoding="utf-8") as f:
            for item in flattened:
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
    elif fmt == "parquet":
        df.to_parquet(file_path, index=False, engine="pyarrow")
    elif fmt == "csv":
        df.to_csv(file_path, index=False, encoding="utf-8")
    else:
        raise ValueError(f"Formato no soportado: '{fmt}'. Use 'jsonl', 'parquet' o 'csv'.")

    file_size_kb = round(file_path.stat().st_size / 1024, 2)

    return {
        "status": "success",
        "format": fmt,
        "file_name": file_name,
        "file_path": str(file_path),
        "size_kb": file_size_kb,
        "total_records": len(flattened),
        "columns": list(df.columns),
        "category_distribution": df["label_category"].value_counts().to_dict(),
    }
