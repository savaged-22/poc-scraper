import re
from urllib.parse import urlparse
from typing import Dict, List, Tuple, Any

FILE_HOST_DOMAINS = {
    "mega.nz": "MEGA",
    "mega.co.nz": "MEGA",
    "anonfiles.com": "AnonFiles",
    "anonfilesnew.com": "AnonFiles",
    "pixeldrain.com": "PixelDrain",
    "mediafire.com": "MediaFire",
    "gofile.io": "Gofile",
    "drive.google.com": "Google Drive",
    "dropbox.com": "Dropbox",
    "catbox.moe": "Catbox",
    "workupload.com": "Workupload",
    "rapidgator.net": "Rapidgator",
    "krakenfiles.com": "KrakenFiles",
    "upload.ee": "UploadEE",
    "send.cm": "SendCM",
    "qiwi.gg": "Qiwi",
}

COMMUNICATION_DOMAINS = {
    "t.me": "Telegram",
    "telegram.me": "Telegram",
    "discord.gg": "Discord",
    "discord.com": "Discord",
}


def clean_forum_noise(text: str, portal: str = "") -> str:
    """
    Elimina artefactos de interfaz de usuario de foros (botones, cabeceras, menús).
    Conserva saltos de línea y estructura tabular del cuerpo.
    """
    if not text:
        return ""

    cleaned = text

    # Limpieza específica para Cracked.st (MyBB)
    # Ej: "Add Vouch 0 #1 OP 11 hours ago (This post was last modified: ... by user . ) Reply"
    cleaned = re.sub(
        r"^(?:Add\s+Vouch\s+\d+\s+)?(?:#\d+\s+)?(?:OP\s+)?(?:\d+\s+(?:hours?|days?|minutes?|months?)\s+ago\s+)?(?:\(This\s+post\s+was\s+last\s+modified:[^)]+\)\s+)?(?:Reply\s+)?",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )

    # Limpieza específica para Niflheim (PoC menú inicial)
    # Ej: "Menu\nFAQ\nAdvertising\nUpgrade\nMembers\nCurrent..."
    if "Menu\nFAQ" in cleaned or "FAQ\nAdvertising" in cleaned:
        cleaned = re.sub(
            r"^(?:.*?\n)?(?:Menu\s*\n)?(?:FAQ\s*\n)?(?:Advertising\s*\n)?(?:Upgrade\s*\n)?(?:Members\s*\n)?(?:Current\s+visitors\s*\n)?",
            "",
            cleaned,
            flags=re.IGNORECASE,
        )

    # Normalizar espacios repetidos pero preservando saltos de línea individuales
    lineas = []
    for line in cleaned.split("\n"):
        line_stripped = line.strip()
        # Omitir líneas vacías consecutivas
        if line_stripped or (lineas and lineas[-1] != ""):
            lineas.append(line_stripped)

    resultado = "\n".join(lineas).strip()
    return resultado if resultado else text.strip()


def classify_links(links: List[str], rich_links: List[Dict[str, Any]] = None) -> Tuple[List[Dict[str, str]], List[Dict[str, str]], List[str]]:
    """
    Clasifica los enlaces en:
    1. download_links (Servicios de descarga / Cloud Storage)
    2. contact_channels (Telegram, Discord, Jabber)
    3. other_links (Resto de URLs legítimas)
    """
    download_links = []
    contact_channels = []
    other_links = []

    # Crear mapa de anchor_text si existe rich_links
    anchor_map = {}
    if rich_links:
        for rl in rich_links:
            u = rl.get("url")
            t = rl.get("text")
            if u:
                anchor_map[u.strip()] = t

    vistos = set()

    for url in links or []:
        url_clean = url.strip()
        if not url_clean or url_clean in vistos:
            continue
        vistos.add(url_clean)

        try:
            parsed = urlparse(url_clean)
            domain = parsed.netloc.lower()
            if domain.startswith("www."):
                domain = domain[4:]

            anchor = anchor_map.get(url_clean)

            if domain in FILE_HOST_DOMAINS:
                download_links.append({
                    "url": url_clean,
                    "service": FILE_HOST_DOMAINS[domain],
                    "anchor_text": anchor,
                })
            elif domain in COMMUNICATION_DOMAINS:
                contact_channels.append({
                    "url": url_clean,
                    "platform": COMMUNICATION_DOMAINS[domain],
                    "anchor_text": anchor,
                })
            elif "mailto:" in url_clean:
                contact_channels.append({
                    "url": url_clean,
                    "platform": "Email",
                    "anchor_text": anchor,
                })
            else:
                other_links.append(url_clean)
        except Exception:
            other_links.append(url_clean)

    return download_links, contact_channels, other_links


def extract_threat_metrics(text: str, title: str = "") -> Dict[str, Any]:
    """
    Extrae heurísticas y métricas de inteligencia sobre la publicación:
    - Cantidad estimada de registros/líneas (ej. 234.939, 6348, 1.1k)
    - Formatos de archivo mencionados (csv, sql, txt, rar, zip)
    - Patrones de credenciales detectados (user:pass, mail:pass)
    - Estimación de severidad preliminar (0 a 100)
    """
    combined = f"{title}\n{text}".lower()

    # Formatos detectados
    formatos = set()
    for fmt in ["csv", "sql", "txt", "rar", "zip", "7z", "json", "xlsx", "log", "combo"]:
        if re.search(rf"\b{fmt}\b", combined):
            formatos.add(fmt)

    # Estimación de cantidad de registros
    estimated_records = None
    # Buscar patrones como "234.939 mixed", "6348 customers", "1.1k", "100k lines"
    records_match = re.search(
        r"\b(?:(\d{1,3}(?:[.,]\d{3})+)|(\d+(?:\.\d+)?)\s*k|(\d{3,}))\s*(?:customers|users|records|lines|mixed|mails|validity|строк|аккаунтов|база)?\b",
        combined,
        re.IGNORECASE,
    )
    if records_match:
        if records_match.group(1):  # ej 234.939 o 234,939
            clean_num = re.sub(r"[.,]", "", records_match.group(1))
            try:
                estimated_records = int(clean_num)
            except ValueError:
                pass
        elif records_match.group(2):  # ej 1.1k -> 1100
            try:
                estimated_records = int(float(records_match.group(2)) * 1000)
            except ValueError:
                pass
        elif records_match.group(3):  # ej 6348
            try:
                estimated_records = int(records_match.group(3))
            except ValueError:
                pass

    # Patrón de credenciales
    has_credentials_pattern = bool(
        re.search(r"\b(mail:pass|mail;pass|user:pass|login:pass|email:hash)\b", combined)
    )

    # Categoría basada en reglas
    if "database" in combined or "sql" in formatos or "база" in combined:
        rule_category = "DATABASE_LEAK"
        severity = 80
    elif has_credentials_pattern or "combo" in combined or "combolist" in combined or "log:pass" in combined:
        rule_category = "CREDENTIAL_COMBO"
        severity = 75
    elif any(t in combined for t in ["exploit", "stealer", "rat", "botnet", "checker", "script"]):
        rule_category = "TOOL_OR_EXPLOIT"
        severity = 70
    elif any(t in combined for t in ["vouch", "thanks", "link dead", "not working", "reup", "update link"]):
        rule_category = "COMMUNITY_REPLY"
        severity = 20
    else:
        rule_category = "GENERAL_UNDERGROUND"
        severity = 50

    return {
        "detected_file_formats": sorted(list(formatos)),
        "estimated_record_count": estimated_records,
        "has_credentials_pattern": has_credentials_pattern,
        "rule_based_category": rule_category,
        "preliminary_severity": severity,
    }

