import re
from collections import Counter
from typing import Any, Dict, List, Optional

# Lista combinada de Stopwords (Inglés, Ruso, Español, Francés y ruido de interfaz)
COMMON_STOPWORDS = {
    # Inglés
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "not", "have", "has",
    "you", "all", "can", "will", "one", "more", "your", "they", "been", "were", "what", "which",
    "how", "who", "when", "into", "some", "them", "then", "its", "their", "here", "also", "about",
    "just", "like", "any", "get", "got", "over", "after", "only", "other", "than", "out",
    # Español
    "de", "la", "el", "los", "las", "en", "un", "una", "unos", "unas", "por", "para", "con", "sin",
    "como", "que", "del", "este", "esta", "estos", "estas", "pero", "mas", "más", "todo", "toda",
    # Ruso
    "что", "это", "как", "для", "или", "все", "всё", "его", "они", "при", "уже", "если", "нет",
    "так", "только", "под", "над", "без", "где", "кто", "был", "была", "были", "быть", "есть",
    # Francés
    "les", "des", "une", "dans", "pour", "par", "sur", "avec", "est", "sont", "cette", "mais",
    # Ruido típico de foros / web
    "http", "https", "com", "www", "file", "link", "download", "threads", "thread", "post", "posts",
    "page", "reply", "view", "hidden", "content", "click", "registered", "users", "user", "quote",
    "said", "said:", "thank", "thanks", "pm", "please", "good", "nice", "find", "bro", "work",
    "working", "cannot", "must", "see", "upgrade", "account", "need", "contact", "write", "message",
    "telegram", "discord", "net", "org", "info", "id", "date", "format", "code", "example",
    "sample", "added", "lines", "new", "time", "october", "november", "september", "december",
    "august", "july", "june", "may", "ago", "hours", "minutes", "days", "yesterday", "today",
    "last", "modified", "vouch", "free", "url", "redirect", "href", "target", "blank", "nofollow"
}

CTI_CATEGORIES = {
    "STREAMING_VPN": {
        "nordvpn", "vpn", "netflix", "ipvanish", "prime", "dazn", "disney", "spotify",
        "hulu", "crunchyroll", "expressvpn", "surfshark", "cyberghost", "mullvad", "steam",
        "fortnite", "gaming"
    },
    "DATA_LEAK": {
        "data", "leak", "database", "dump", "breach", "records", "million", "billion",
        "customers", "users", "table", "schema", "sliv", "baza", "france", "saudi",
        "germany", "usa", "brazil", "corse", "toulouse"
    },
    "CREDENTIALS_COMBO": {
        "combo", "combolist", "mailpass", "userpass", "hotmail", "gmail", "yahoo",
        "password", "pass", "login", "accounts", "emails", "valid", "mix", "zabugor"
    },
    "TOOL_OR_EXPLOIT": {
        "checker", "crack", "brute", "stealer", "rat", "botnet", "config", "script",
        "apk", "loader", "exploit", "fud", "kript", "dedik", "rdp", "proxy", "proxies"
    }
}


def categorize_term(word: str) -> str:
    """Clasifica un término en una categoría CTI para visualización por colores."""
    w = word.lower()
    for cat, terms in CTI_CATEGORIES.items():
        if w in terms or any(t in w for t in terms):
            return cat
    return "GENERAL"


def analyze_posts_vocabulary(
    db,
    collection_name: str = "unified_threat_posts",
    portal: Optional[str] = None,
    post_type: Optional[str] = None,
    min_freq: int = 3,
    top_n: int = 80,
) -> Dict[str, Any]:
    """
    Realiza minería de texto y análisis de frecuencia de términos sobre la colección normalizada.
    Retorna frecuencias, categorías CTI y pesos normalizados para Word Clouds.
    """
    col = db[collection_name]
    query = {}
    if portal:
        query["portal"] = portal
    if post_type:
        query["post_type"] = post_type

    word_counts = Counter()
    total_words_analyzed = 0
    analyzed_documents = 0

    for doc in col.find(query, {"title": 1, "content.clean_text": 1, "content_text": 1}):
        analyzed_documents += 1
        title = doc.get("title") or ""
        body = doc.get("content", {}).get("clean_text") or doc.get("content_text") or ""
        full_text = f"{title} {body}".lower()

        # Extraer palabras de 3 o más letras
        tokens = re.findall(r"\b[a-zA-Zа-яА-ЯёЁ]{3,}\b", full_text)
        for token in tokens:
            total_words_analyzed += 1
            if token not in COMMON_STOPWORDS and not token.isdigit():
                word_counts[token] += 1

    # Filtrar por frecuencia mínima y ordenar
    filtered = [(w, c) for w, c in word_counts.most_common() if c >= min_freq][:top_n]
    max_count = filtered[0][1] if filtered else 1

    items = []
    category_distribution = Counter()

    for word, count in filtered:
        cat = categorize_term(word)
        category_distribution[cat] += count
        # Peso normalizado entre 12px y 64px para rendering de Word Cloud
        weight = int(14 + (count / max_count) ** 0.5 * 52)
        items.append({
            "text": word,
            "count": count,
            "weight": weight,
            "category": cat,
        })

    return {
        "portal_filter": portal or "TODOS",
        "post_type_filter": post_type or "TODOS",
        "documents_analyzed": analyzed_documents,
        "total_tokens_scanned": total_words_analyzed,
        "unique_keywords_found": len(items),
        "category_distribution": dict(category_distribution),
        "words": items,
    }


def generate_comprehensive_cti_report(db, collection_name: str = "unified_threat_posts") -> Dict[str, Any]:
    """
    Genera el análisis profundo de Inteligencia de Amenazas (CTI) cubriendo las 6 dimensiones clave.
    """
    from collections import defaultdict

    col = db[collection_name]

    actors = defaultdict(lambda: {
        "total_posts": 0, "op_posts": 0, "replies": 0, 
        "portals": set(), "badges": set(), "categories": Counter(),
        "download_links": 0, "total_records_estimated": 0
    })

    storage_services = Counter()
    storage_domains = Counter()
    contact_channels = Counter()

    geo_keywords = {
        "Estados Unidos": ["usa", "united states", "zoominfo", "america"],
        "Rusia / CEI": ["russia", "россия", "мвд", "забугор", "снг"],
        "Brasil": ["brazil", "brasil"],
        "Francia": ["france", "toulouse", "paris", "corse"],
        "Alemania": ["germany", "deutschland", "berlin"],
        "Ucrania": ["ukraine", "украина"],
        "Italia": ["italy", "italia", "roma", "milan"],
        "Arabia Saudita / MENA": ["saudi", "arabia", "kafiil"],
        "España": ["spain", "españa", "madrid", "barcelona"]
    }
    countries = Counter()
    victims = []

    format_distribution = Counter()
    category_distribution = Counter()
    total_records = 0
    record_breakdown = []
    severity_distribution = Counter()

    link_lifecycle = {
        "total_replies": 0,
        "validation_vouches_count": 0,
        "dead_link_reports_count": 0,
        "commercial_inquiries_count": 0,
        "neutral_replies_count": 0,
        "sample_dead_links": [],
    }

    portal_correlation = defaultdict(lambda: {
        "total_posts": 0, "ops": 0, "replies": 0,
        "categories": Counter(), "storage_services": Counter(),
        "languages": Counter(), "unique_authors": set()
    })

    for doc in col.find():
        portal = doc.get("portal", "unknown")
        author = doc.get("actor", {}).get("username") or "Anónimo"
        is_op = doc.get("is_op", False)
        post_type = doc.get("post_type", "REPLY")
        title = doc.get("title") or ""
        clean_text = doc.get("content", {}).get("clean_text") or ""
        full_text = f"{title} {clean_text}".lower()

        # 1. Actores
        if author != "Anónimo":
            actors[author]["total_posts"] += 1
            if is_op:
                actors[author]["op_posts"] += 1
            else:
                actors[author]["replies"] += 1
            actors[author]["portals"].add(portal)
            for b in doc.get("actor", {}).get("banners", []):
                if b:
                    actors[author]["badges"].add(b)
            cat = doc.get("ml_features", {}).get("rule_based_category")
            if cat:
                actors[author]["categories"][cat] += 1
            dls = len(doc.get("artifacts", {}).get("download_links", []))
            actors[author]["download_links"] += dls
            recs = doc.get("ml_features", {}).get("estimated_record_count")
            if recs and is_op:
                actors[author]["total_records_estimated"] += recs

        # 2. Infraestructura
        for dl in doc.get("artifacts", {}).get("download_links", []):
            srv = dl.get("service") or "Otro"
            storage_services[srv] += 1
            u = dl.get("url", "")
            try:
                dom = u.split("/")[2].lower()
                storage_domains[dom] += 1
            except Exception:
                pass

        for ch in doc.get("artifacts", {}).get("contact_channels", []):
            plt = ch.get("platform") or "Otro"
            u = ch.get("url", "")
            contact_channels[f"{plt}: {u}"] += 1

        # 3. Geografía y Víctimas
        for country, kw_list in geo_keywords.items():
            if any(kw in full_text for kw in kw_list):
                countries[country] += 1

        if "cigarette-electronique-toulouse" in full_text:
            victims.append({
                "entity": "cigarette-electronique-toulouse.fr",
                "country": "Francia",
                "records": 6348,
                "format": "CSV",
                "author": author,
                "portal": portal,
                "post_url": doc.get("url")
            })
        if "zoominfo" in full_text:
            victims.append({
                "entity": "ZoomInfo B2B Platform",
                "country": "Estados Unidos",
                "records": 30000000,
                "format": "Scraped API",
                "author": author,
                "portal": portal,
                "post_url": doc.get("url")
            })
        if "kafiil" in full_text:
            victims.append({
                "entity": "Kafiil.com Freelance Marketplace",
                "country": "Arabia Saudita / MENA",
                "records": 323000,
                "format": "CSV/SQL",
                "author": author,
                "portal": portal,
                "post_url": doc.get("url")
            })

        # 4. Dimensiones e Impacto
        cat = doc.get("ml_features", {}).get("rule_based_category")
        if cat:
            category_distribution[cat] += 1

        sev = doc.get("ml_features", {}).get("preliminary_severity")
        if sev:
            severity_distribution[str(sev)] += 1

        for fmt in doc.get("ml_features", {}).get("detected_file_formats", []):
            format_distribution[fmt] += 1

        rec_cnt = doc.get("ml_features", {}).get("estimated_record_count")
        if rec_cnt and is_op:
            total_records += rec_cnt
            record_breakdown.append({
                "title": title[:70],
                "records": rec_cnt,
                "portal": portal,
                "author": author
            })

        # 5. Ciclo de vida y respuestas
        if not is_op and post_type == "REPLY":
            link_lifecycle["total_replies"] += 1
            txt_low = clean_text.lower()
            if any(w in txt_low for w in ["dead", "broken", "not work", "reup", "link down", "update link"]):
                link_lifecycle["dead_link_reports_count"] += 1
                if len(link_lifecycle["sample_dead_links"]) < 5:
                    link_lifecycle["sample_dead_links"].append({
                        "author": author,
                        "portal": portal,
                        "text": clean_text[:120],
                        "thread_title": title[:60]
                    })
            elif any(w in txt_low for w in ["thank", "thx", "tks", "nice", "good work", "merci", "спасибо", "vouch", "+1"]):
                link_lifecycle["validation_vouches_count"] += 1
            elif any(w in txt_low for w in ["pm", "contact", "telegram", "write to", "discord", "glws", "price"]):
                link_lifecycle["commercial_inquiries_count"] += 1
            else:
                link_lifecycle["neutral_replies_count"] += 1

        # 6. Correlación cruzada
        portal_correlation[portal]["total_posts"] += 1
        if is_op:
            portal_correlation[portal]["ops"] += 1
        else:
            portal_correlation[portal]["replies"] += 1
        if cat:
            portal_correlation[portal]["categories"][cat] += 1
        for dl in doc.get("artifacts", {}).get("download_links", []):
            srv = dl.get("service") or "Otro"
            portal_correlation[portal]["storage_services"][srv] += 1
        lang = doc.get("content", {}).get("language") or "unknown"
        portal_correlation[portal]["languages"][lang] += 1
        portal_correlation[portal]["unique_authors"].add(author)

    # Formatear top actores
    sorted_actors = sorted(
        actors.items(),
        key=lambda x: (x[1]["op_posts"], x[1]["total_records_estimated"]),
        reverse=True,
    )
    top_actors_list = []
    for act, info in sorted_actors[:15]:
        top_actors_list.append({
            "author": act,
            "op_posts": info["op_posts"],
            "total_posts": info["total_posts"],
            "portals": list(info["portals"]),
            "badges": list(info["badges"]),
            "download_links_shared": info["download_links"],
            "total_records_estimated": info["total_records_estimated"],
            "top_categories": dict(info["categories"].most_common(2)),
        })

    # Formatear correlación cruzada
    correlation_out = {}
    for p, pinfo in portal_correlation.items():
        correlation_out[p] = {
            "total_posts": pinfo["total_posts"],
            "original_posts": pinfo["ops"],
            "replies": pinfo["replies"],
            "unique_authors_count": len(pinfo["unique_authors"]),
            "languages": dict(pinfo["languages"]),
            "categories": dict(pinfo["categories"]),
            "storage_services": dict(pinfo["storage_services"]),
        }

    return {
        "status": "success",
        "total_posts_analyzed": col.count_documents({}),
        "threat_actor_profiling": {
            "total_unique_actors": len(actors),
            "top_threat_actors": top_actors_list,
        },
        "infrastructure_and_exfiltration": {
            "total_download_links": sum(storage_services.values()),
            "storage_services": dict(storage_services.most_common()),
            "top_contact_channels": [
                {"channel": k, "mentions": v}
                for k, v in contact_channels.most_common(10)
            ],
        },
        "geography_and_victimology": {
            "target_countries": dict(countries.most_common()),
            "identified_victims": victims,
        },
        "impact_and_formats": {
            "total_estimated_records": total_records,
            "posts_with_quantified_records": len(record_breakdown),
            "top_record_leaks": sorted(record_breakdown, key=lambda x: x["records"], reverse=True)[:5],
            "file_formats": dict(format_distribution.most_common()),
            "categories": dict(category_distribution),
            "severity_distribution": dict(severity_distribution),
        },
        "link_lifecycle": link_lifecycle,
        "cross_portal_correlation": correlation_out,
    }


