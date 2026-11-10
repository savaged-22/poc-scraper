import re
from typing import Dict, List, Tuple

# Glosario especializado de cibercrimen / underground ruso -> Español con términos técnicos
# Usamos expresiones regulares tolerantes a declinaciones rusas (casos gramaticales y sufijos)
CYBER_GLOSSARY_PATTERNS: Dict[str, Tuple[str, str]] = {
    # Patrón Regex : (Término Español / CTI, Nombre clave del IOC)
    r"\b(клад|закладк)[а-яё]*\b": ("alijo clandestino (dead drop)", "dead_drop"),
    r"\bпроби[в|т][а-яё]*\b": ("doxxing / consulta en bases confidenciales (probiv)", "probiv"),
    r"\bобнал[а-яё]*\b": ("blanqueo / retiro de fondos ilícitos (obnal)", "cashout_obnal"),
    r"\bдроп[а-яё]*\b": ("mula de dinero o paquetería (drop)", "drop_mule"),
    r"\bзабугор[а-яё]*\b": ("bases internacionales no pertenecientes a la CEI (zabugor)", "zabugor_targets"),
    r"\bслив[а-яё]*\b": ("filtración de datos / data leak (sliv)", "data_leak"),
    r"\bотработк[а-яё]*\b": ("procesamiento y explotación de logs/credenciales (otrabotka)", "otrabotka"),
    r"\bкрипт[а-яё]*\b": ("ofuscación y evasión de antivirus / crypting (kript)", "fud_crypting"),
    r"\bдедик[а-яё]*\b": ("servidor dedicado comprometido (dedik)", "dedicated_server"),
    r"\bдамп[а-яё]*\b": ("volcado de base de datos o memoria (dump)", "database_dump"),
    r"\bстрок[а-яё]*\b": ("líneas de credenciales o registros (stroki)", "record_lines"),
    r"\bбаз[а-яё]*\b": ("base de datos de credenciales o empresas (baza)", "database"),
    r"\bраздач[а-яё]*\b": ("distribución pública gratuita de combolists o accesos (razdacha)", "giveaway_leak"),
    r"\bчек[а-яё]*\b": ("verificador / checker automatizado de cuentas (cheker)", "account_checker"),
    r"\bинсталл[а-яё]*\b": ("instalaciones por pago de malware (pay-per-install)", "pay_per_install"),
    r"\bстиллер[а-яё]*\b": ("malware infostealer / ladrón de credenciales (stealer)", "infostealer"),
    r"\bкук[а-яё]*\b": ("cookies de sesión robadas (cookies)", "stolen_cookies"),
    r"\bпасс[а-яё]*\b": ("contraseñas / passwords (pass)", "passwords"),
    r"\bакк[а-яё]*\b": ("cuentas comprometidas (accounts)", "accounts"),
}

# Diccionario simplificado de reemplazo
CYBER_GLOSSARY: Dict[str, str] = {
    pattern: val[0] for pattern, val in CYBER_GLOSSARY_PATTERNS.items()
}


def extract_slang(text: str) -> List[str]:
    """
    Identifica y extrae las etiquetas de jerga cibercriminal presentes en el texto.
    Retorna una lista única de etiquetas clave (ej. ['probiv', 'drop_mule']).
    """
    if not text:
        return []

    text_lower = text.lower()
    found_tags = set()

    for pattern, (_, tag) in CYBER_GLOSSARY_PATTERNS.items():
        if re.search(pattern, text_lower, re.IGNORECASE):
            found_tags.add(tag)

    return sorted(list(found_tags))


def mask_slang_with_placeholders(text: str) -> Tuple[str, Dict[str, str]]:
    """
    Enmascara la jerga con marcadores seguros (__SLANG_X__) antes de pasar
    por traducción para evitar corrupción fonética o transliteración errónea.
    """
    if not text:
        return "", {}

    text_masked = text
    placeholder_map: Dict[str, str] = {}
    counter = 0

    for pattern, (es_term, _) in CYBER_GLOSSARY_PATTERNS.items():
        matches = list(re.finditer(pattern, text_masked, re.IGNORECASE))
        if matches:
            placeholder = f"__SLANG_{counter}__"
            placeholder_map[placeholder] = es_term
            # Reemplazar todas las coincidencias de este patrón
            text_masked = re.sub(pattern, placeholder, text_masked, flags=re.IGNORECASE)
            counter += 1

    return text_masked, placeholder_map


def unmask_slang_placeholders(text: str, placeholder_map: Dict[str, str]) -> str:
    """
    Restaura los marcadores de jerga en el texto traducido con su significado exacto.
    """
    if not text or not placeholder_map:
        return text

    result = text
    for placeholder, es_term in placeholder_map.items():
        result = result.replace(placeholder, es_term)

    return result

