import logging
from typing import Any, Dict, List, Optional
from pymongo import UpdateOne
from .pipeline import PostNormalizer, normalizer

logger = logging.getLogger("normalizer.migration")

PORTAL_COLLECTIONS = [
    "portal_hard_tm",
    "portal_cracked_st",
    "portal_darknetarmy_st",
    "portal_niflheim",
]


async def run_full_normalization(
    db,
    target_collection_name: str = "unified_threat_posts",
    limit_per_portal: Optional[int] = None,
    custom_normalizer: Optional[PostNormalizer] = None,
) -> Dict[str, Any]:
    """
    Ejecuta la migración y normalización de todos los posts existentes en las colecciones
    'portal_*' hacia la colección canónica 'unified_threat_posts'.
    """
    norm = custom_normalizer or normalizer
    target_col = db[target_collection_name]

    # Crear índices útiles para consultas analíticas y ML
    target_col.create_index("canonical_id", unique=True)
    target_col.create_index("portal")
    target_col.create_index("post_type")
    target_col.create_index("temporal.published_at")
    target_col.create_index("ml_features.rule_based_category")
    target_col.create_index("ml_features.has_download_link")

    stats = {
        "total_scanned": 0,
        "total_upserted": 0,
        "errors": 0,
        "by_portal": {},
        "by_post_type": {"ORIGINAL_POST": 0, "REPLY": 0},
        "by_category": {},
        "by_language": {},
    }

    for col_name in PORTAL_COLLECTIONS:
        if col_name not in db.list_collection_names():
            continue

        raw_col = db[col_name]
        query = raw_col.find()
        if limit_per_portal:
            query = query.limit(limit_per_portal)

        portal_count = 0
        operations = []

        for doc in query:
            stats["total_scanned"] += 1
            portal_count += 1

            try:
                # Normalizar documento
                norm_doc = await norm.normalize(doc, portal_fallback=col_name.replace("portal_", ""))

                p_type = norm_doc.get("post_type", "REPLY")
                stats["by_post_type"][p_type] = stats["by_post_type"].get(p_type, 0) + 1

                cat = norm_doc.get("ml_features", {}).get("rule_based_category", "UNKNOWN")
                stats["by_category"][cat] = stats["by_category"].get(cat, 0) + 1

                lang = norm_doc.get("content", {}).get("language", "unknown")
                stats["by_language"][lang] = stats["by_language"].get(lang, 0) + 1

                # Upsert idempotente por canonical_id
                operations.append(
                    UpdateOne(
                        {"_id": norm_doc["_id"]},
                        {"$set": norm_doc},
                        upsert=True,
                    )
                )

                # Procesar en lotes de 100 para no saturar memoria
                if len(operations) >= 100:
                    res = target_col.bulk_write(operations, ordered=False)
                    stats["total_upserted"] += (res.upserted_count + res.modified_count)
                    operations = []

            except Exception as exc:
                logger.error(f"Error normalizando doc {doc.get('_id')} de {col_name}: {exc}")
                stats["errors"] += 1

        # Vaciar lote restante
        if operations:
            res = target_col.bulk_write(operations, ordered=False)
            stats["total_upserted"] += (res.upserted_count + res.modified_count)

        stats["by_portal"][col_name] = portal_count

    return stats

