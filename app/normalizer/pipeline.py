import logging
import re
from datetime import datetime, timezone, timedelta
from typing import Any, Dict, List, Optional, Tuple

try:
    from dateutil import parser as date_parser
except ImportError:
    date_parser = None

from .cleaner import clean_forum_noise, classify_links, extract_threat_metrics
from .glossary import extract_slang
from .translator import BaseTranslator, detect_language, get_translator

logger = logging.getLogger("normalizer")


def parse_flexible_date(raw_val: Any, date_str: Optional[str] = None) -> Tuple[Optional[datetime], Optional[str]]:
    """
    Convierte cualquier formato de fecha (objeto datetime, ISO str, fecha relativa como
    '11 hours ago', 'Yesterday, 04:15 PM') a un datetime UTC estandarizado.
    """
    now = datetime.now(timezone.utc)

    # Caso 1: Ya es datetime
    if isinstance(raw_val, datetime):
        if raw_val.tzinfo is None:
            return raw_val.replace(tzinfo=timezone.utc), raw_val.isoformat()
        return raw_val.astimezone(timezone.utc), raw_val.isoformat()

    # Caso 2: Es cadena ISO
    if isinstance(raw_val, str) and raw_val.strip():
        val = raw_val.strip()
        try:
            if date_parser:
                dt = date_parser.parse(val)
            else:
                dt = datetime.fromisoformat(val.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            else:
                dt = dt.astimezone(timezone.utc)
            return dt, dt.isoformat()
        except Exception:
            pass

    # Caso 3: Analizar date_str relativo si existe
    if date_str and isinstance(date_str, str):
        ds = date_str.lower().strip()
        try:
            # "11 hours ago"
            if m := re.search(r"(\d+)\s+hours?\s+ago", ds):
                dt = now - timedelta(hours=int(m.group(1)))
                return dt, dt.isoformat()
            # "30 minutes ago"
            if m := re.search(r"(\d+)\s+minutes?\s+ago", ds):
                dt = now - timedelta(minutes=int(m.group(1)))
                return dt, dt.isoformat()
            # "2 days ago"
            if m := re.search(r"(\d+)\s+days?\s+ago", ds):
                dt = now - timedelta(days=int(m.group(1)))
                return dt, dt.isoformat()
            # "Yesterday"
            if "yesterday" in ds:
                dt = now - timedelta(days=1)
                return dt, dt.isoformat()

            # Fecha parseable en date_str (limpiando guiones que confunden a dateutil)
            if date_parser:
                ds_clean = ds.replace("-", " ").strip()
                dt = date_parser.parse(ds_clean, fuzzy=True)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                else:
                    dt = dt.astimezone(timezone.utc)
                return dt, dt.isoformat()
        except Exception:
            pass

    return None, None


class PostNormalizer:
    """
    Pipeline que transforma publicaciones heterogéneas de cualquier portal en
    un documento canónico homologado y enriquecido para análisis y modelos de ML.
    """

    def __init__(self, translator: Optional[BaseTranslator] = None):
        self.translator = translator or get_translator()

    async def normalize(self, raw_doc: Dict[str, Any], portal_fallback: str = "") -> Dict[str, Any]:
        portal = raw_doc.get("portal") or portal_fallback or "unknown"
        post_id = str(raw_doc.get("post_id") or raw_doc.get("_id") or "unknown")
        thread_id = str(raw_doc.get("thread_id") or "")

        # 1. Identificador canónico único
        canonical_id = f"{portal}_{post_id}".replace("#", "_").replace(" ", "_")

        metadata = raw_doc.get("metadata") or {}

        # 2. Clasificación de Rol (OP vs REPLY vs THREAD_OVERVIEW)
        is_overview = metadata.get("type") == "thread_overview"
        is_op = bool(
            metadata.get("is_op")
            or metadata.get("is_thread_author")
            or metadata.get("post_number") in ["#1", "1"]
            or post_id in ["1", "post_1", "post-1", "post-425263"]
        )
        if is_overview:
            post_type = "THREAD_OVERVIEW"
        elif is_op:
            post_type = "ORIGINAL_POST"
        else:
            post_type = "REPLY"

        # 3. Estandarización Temporal
        raw_pub = raw_doc.get("published_at")
        date_str = metadata.get("date_str")
        dt_utc, iso_str = parse_flexible_date(raw_pub, date_str)

        # 4. Limpieza del Texto
        raw_text = raw_doc.get("content_text") or raw_doc.get("content") or ""
        clean_text = clean_forum_noise(raw_text, portal=portal)

        # 5. Detección de Idioma y Traducción Asíncrona CTI
        detected_lang = detect_language(clean_text)
        translated_text, trans_source = await self.translator.translate_to_es(
            clean_text, source_lang=detected_lang
        )

        # 6. Normalización del Actor / Autor
        author = raw_doc.get("author") or "Anónimo"
        author_id = metadata.get("author_id") or metadata.get("author_uid")
        banners = metadata.get("author_banners") or []
        if isinstance(banners, str):
            banners = [banners]

        # Consolidar métricas de reputación
        author_stats = metadata.get("author_stats") or {}
        reputation = metadata.get("reputation") or author_stats.get("реакции") or author_stats.get("reaction_score") or 0
        messages_count = metadata.get("messages") or author_stats.get("сообщения") or author_stats.get("messages") or 0

        # 7. Clasificación de Artefactos y Enlaces
        raw_links = metadata.get("links") or []
        rich_links = metadata.get("rich_links") or []
        download_links, contact_channels, other_links = classify_links(raw_links, rich_links)

        # 8. Extracción de Features para ML
        threat_metrics = extract_threat_metrics(clean_text, title=raw_doc.get("title") or "")
        slang_tags = extract_slang(f"{clean_text} {raw_text}")

        code_snippets = metadata.get("code_blocks") or []
        quotes = metadata.get("quotes") or []

        # Documento canónico resultante
        normalized = {
            "_id": canonical_id,
            "canonical_id": canonical_id,
            "portal": portal,
            "post_type": post_type,
            "is_op": is_op,
            "thread_id": thread_id,
            "post_id": post_id,
            "url": raw_doc.get("url") or "",
            "final_url": raw_doc.get("final_url"),
            "title": raw_doc.get("title") or "Sin Título",
            "category": raw_doc.get("category"),

            "temporal": {
                "published_at": dt_utc,
                "published_at_iso": iso_str,
                "scraped_at": raw_doc.get("scraped_at"),
                "raw_date_str": date_str,
            },

            "actor": {
                "username": author,
                "user_id": str(author_id) if author_id else None,
                "is_thread_author": bool(metadata.get("is_thread_author") or is_op),
                "banners": banners,
                "reputation": reputation,
                "messages_count": messages_count,
                "raw_stats": author_stats,
            },

            "content": {
                "language": detected_lang,
                "clean_text": clean_text,
                "translated_es": translated_text if detected_lang != "es" else None,
                "translation_source": trans_source,
                "raw_html": raw_doc.get("content_html"),
                "code_snippets": code_snippets,
                "quotes": quotes,
                "text_length": len(clean_text),
                "word_count": len(clean_text.split()),
            },

            "artifacts": {
                "download_links": download_links,
                "contact_channels": contact_channels,
                "other_links": other_links,
                "total_links_count": len(raw_links),
            },

            "ml_features": {
                "has_download_link": bool(download_links),
                "has_code_block": bool(code_snippets),
                "has_credentials_pattern": threat_metrics["has_credentials_pattern"],
                "detected_slang": slang_tags,
                "detected_file_formats": threat_metrics["detected_file_formats"],
                "estimated_record_count": threat_metrics["estimated_record_count"],
                "rule_based_category": threat_metrics["rule_based_category"],
                "preliminary_severity": threat_metrics["preliminary_severity"],
            },

            "metadata_raw": {
                "status_code": metadata.get("status_code"),
                "tags": metadata.get("tags", []),
            },
        }

        return normalized


# Instancia singleton del normalizador
normalizer = PostNormalizer()
