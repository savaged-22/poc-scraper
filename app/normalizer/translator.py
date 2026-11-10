import hashlib
import logging
import os
import re
from abc import ABC, abstractmethod
from typing import Dict, Optional, Tuple

import httpx

from .glossary import (
    CYBER_GLOSSARY,
    extract_slang,
    mask_slang_with_placeholders,
    unmask_slang_placeholders,
)

logger = logging.getLogger("translator")


def detect_language(text: str) -> str:
    """
    Detección determinista y ultrarrápida del idioma principal:
    - 'ru' si contiene caracteres cirílicos significativos.
    - 'fr' si contiene palabras y diacríticos franceses clave.
    - 'es' si ya está en español.
    - 'en' por defecto para texto latino.
    """
    if not text:
        return "unknown"

    cyrillic_chars = len(re.findall(r"[\u0400-\u04FF]", text))
    total_letters = len(re.findall(r"[a-zA-Z\u0400-\u04FF]", text))

    if total_letters > 0 and (cyrillic_chars / total_letters) > 0.15:
        return "ru"

    text_lower = text.lower()

    # Detección de francés (común en darknetarmy)
    french_markers = ["format csv", "dernière visite", "adresse e-mail", "ventes", "prénom", "merci", "bonjour", "toulouse"]
    if any(m in text_lower for m in french_markers):
        return "fr"

    # Detección de español
    spanish_markers = ["base de datos", "contraseña", "gracias", "saludos", "enlace", "correo", "filtración"]
    if any(m in text_lower for m in spanish_markers):
        return "es"

    return "en"


class BaseTranslator(ABC):
    @abstractmethod
    async def translate_to_es(self, text: str, source_lang: str = "ru") -> Tuple[str, str]:
        """
        Retorna (texto_traducido, nombre_del_proveedor)
        """
        pass


class GeminiTranslator(BaseTranslator):
    """
    Traductor en la nube vía Google Gemini 1.5 Flash (REST API directa con httpx).
    Zero overhead de CPU/VRAM en el servidor local.
    Preserva jerga CTI, URLs y fragmentos de código.
    """

    def __init__(self, api_key: str, model: str = "gemini-1.5-flash"):
        self.api_key = api_key
        self.model = model
        self.endpoint = (
            f"https://generativelanguage.googleapis.com/v1beta/models/{self.model}:generateContent"
        )
        self._cache: Dict[str, str] = {}

    def _hash_text(self, text: str) -> str:
        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    async def translate_to_es(self, text: str, source_lang: str = "ru") -> Tuple[str, str]:
        if not text or source_lang == "es":
            return text, "none"

        cache_key = self._hash_text(text)
        if cache_key in self._cache:
            return self._cache[cache_key], f"gemini-cache"

        system_instruction = (
            "Eres un analista experto en Inteligencia de Amenazas Cibernéticas (CTI) y traductor técnico. "
            "Traduce al español publicaciones de foros underground y cibercrimen (ruso, inglés, francés). "
            "REGLAS OBLIGATORIAS:\n"
            "1. Preserva íntegramente la terminología técnica y jerga operativa (ej. пробив -> doxxing/probiv, "
            "обнал -> cashout/obnal, дроп -> mula/drop, забугор -> no-CIS/zabugor, слив -> leak/sliv).\n"
            "2. NUNCA alteres URLs, nombres de archivo, hashes, código o muestras de bases de datos delimitadas por punto y coma o comas.\n"
            "3. Devuelve únicamente el texto traducido sin preámbulos, saludos ni notas explicativas."
        )

        payload = {
            "contents": [
                {
                    "parts": [
                        {"text": f"{system_instruction}\n\nTexto a traducir ({source_lang}):\n{text}"}
                    ]
                }
            ],
            "generationConfig": {
                "temperature": 0.1,
                "maxOutputTokens": 2048,
            },
        }

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                resp = await client.post(
                    f"{self.endpoint}?key={self.api_key}",
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )

                if resp.status_code == 200:
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        if parts:
                            translated = parts[0].get("text", "").strip()
                            self._cache[cache_key] = translated
                            return translated, "gemini-1.5-flash"
                else:
                    logger.warning(
                        f"Gemini API returned status {resp.status_code}: {resp.text[:200]}"
                    )
        except Exception as exc:
            logger.error(f"Error invocando Gemini API para traducción: {exc}")

        # Si falla Gemini, fallback al traductor local por glosario
        fallback = LocalGlossaryTranslator()
        return await fallback.translate_to_es(text, source_lang)


class LocalGlossaryTranslator(BaseTranslator):
    """
    Traductor local ligero basado en glosario con enmascaramiento por placeholders.
    No requiere GPU, no satura CPU y protege los términos clave de CTI.
    """

    async def translate_to_es(self, text: str, source_lang: str = "ru") -> Tuple[str, str]:
        if not text or source_lang == "es":
            return text, "none"

        # Aplicar enmascaramiento y reemplazo semántico del glosario
        masked_text, placeholder_map = mask_slang_with_placeholders(text)
        translated = unmask_slang_placeholders(masked_text, placeholder_map)

        return translated, "local-glossary"


def get_translator() -> BaseTranslator:
    """
    Factoría de traductores: si hay GEMINI_API_KEY configurada, usa Gemini;
    de lo contrario usa LocalGlossaryTranslator (100% seguro para el servidor).
    """
    gemini_key = os.getenv("GEMINI_API_KEY", "").strip() or os.getenv("GOOGLE_API_KEY", "").strip()
    if gemini_key:
        return GeminiTranslator(api_key=gemini_key)
    return LocalGlossaryTranslator()

