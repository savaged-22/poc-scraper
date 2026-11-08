import logging
import re
from datetime import datetime, timezone
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup

try:
    from dateutil import parser as date_parser
except ImportError:
    date_parser = None

from ..models import ScrapedItem
from ..security import CookieManager
from .base import BasePortalAdapter

logger = logging.getLogger(__name__)


class DarknetArmyAdapter(BasePortalAdapter):
    """
    Adaptador específico para el foro DarkNetArmy (XenForo 2 con prefijo xf2_).
    Soporta sesiones autenticadas, detección de usuario activo,
    extracción de posts, autor, enlaces de descarga (Anonfiles, Mega, etc.)
    e indicadores de inteligencia de amenazas (CTI).
    """

    name = "darknetarmy_st"
    base_url = "https://darknetarmy.st"

    def __init__(self, timeout: float = 30.0):
        self.timeout = timeout
        self.headers = {
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/140.0.0.0 Safari/537.36"
            ),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9,es;q=0.8,ru;q=0.7",
            "Referer": "https://darknetarmy.st/",
        }

    async def _fetch_html(self, url: str) -> tuple[str, str, int, dict]:
        """
        Descarga el HTML usando httpx.AsyncClient con las cookies del CookieManager.
        """
        cookies = CookieManager.load_cookies_for_portal(self.name)

        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers=self.headers,
            cookies=cookies,
        ) as client:
            response = await client.get(url)
            response.raise_for_status()

            return (
                response.text,
                str(response.url),
                response.status_code,
                dict(response.headers),
            )

    async def scrape_url(self, url: str) -> list[ScrapedItem]:
        """
        Scrapea un hilo o URL de DarkNetArmy extrayendo publicaciones e inteligencia forense.
        """
        html, final_url, status_code, headers = await self._fetch_html(url)
        return self.parse_thread_html(html, initial_url=url, final_url=final_url, status_code=status_code)

    async def scrape_thread(self, thread_id: str) -> list[ScrapedItem]:
        """
        Scrapea un hilo por su identificador numérico o slug.
        """
        target_url = f"{self.base_url.rstrip('/')}/threads/{thread_id}/"
        return await self.scrape_url(target_url)

    def parse_thread_html(
        self,
        html: str,
        initial_url: str,
        final_url: str,
        status_code: int = 200,
    ) -> list[ScrapedItem]:
        """
        Parsea la estructura de XenForo 2 de DarkNetArmy.
        """
        soup = BeautifulSoup(html, "html.parser")

        # 1. Estado de sesión y claves de XenForo
        html_tag = soup.find("html")
        is_logged_in = bool(html_tag and html_tag.get("data-logged-in") == "true")
        thread_id = None
        if html_tag and html_tag.get("data-content-key"):
            thread_id = html_tag.get("data-content-key").replace("thread-", "")
        else:
            match_tid = re.search(r"threads/.*?\.(\d+)", final_url)
            if match_tid:
                thread_id = match_tid.group(1)

        node_id = html_tag.get("data-container-key") if html_tag else None

        user_nav = soup.select_one(".p-navgroup-link--user .p-navgroup-linkText")
        logged_in_user = user_nav.get_text(" ", strip=True) if user_nav else None

        # 2. Metadatos a nivel de hilo
        h1_el = soup.select_one("h1.p-title-value")
        thread_prefix = None
        thread_title = None

        if h1_el:
            h1_clone = BeautifulSoup(str(h1_el), "html.parser")
            for label_in_h1 in h1_clone.select(".label, .labelLink"):
                if not thread_prefix:
                    thread_prefix = label_in_h1.get_text(" ", strip=True)
                label_in_h1.decompose()
            thread_title = h1_clone.get_text(" ", strip=True)

        if not thread_prefix:
            prefix_el = soup.select_one(".p-body-header a.labelLink, .p-body-header .label")
            if prefix_el:
                thread_prefix = prefix_el.get_text(" ", strip=True)

        if not thread_title and soup.title:
            thread_title = soup.title.string.strip()

        # Breadcrumbs / Categorías
        breadcrumbs_ul = soup.select_one(
            "ul.p-breadcrumbs:not(.p-breadcrumbs--bottom)"
        ) or soup.select_one("ul.p-breadcrumbs")
        categories = []
        if breadcrumbs_ul:
            for li in breadcrumbs_ul.select("li"):
                cat_text = li.get_text(" ", strip=True)
                if cat_text:
                    categories.append(cat_text)

        tags = [
            t.get_text(" ", strip=True)
            for t in soup.select(".js-tagList a.tagItem")
            if t.get_text(strip=True)
        ]

        # 3. Identificar mensajes
        articles = soup.select("article.message")
        if not articles:
            # Fallback a texto limpio
            clean_soup = BeautifulSoup(html, "html.parser")
            for el in clean_soup(["script", "style", "noscript"]):
                el.decompose()
            text_fallback = clean_soup.get_text("\n", strip=True)

            return [
                ScrapedItem(
                    portal=self.name,
                    title=thread_title,
                    url=initial_url,
                    final_url=final_url,
                    thread_id=thread_id,
                    content_text=text_fallback,
                    content=text_fallback,
                    content_html=html,
                    metadata={"status_code": status_code, "is_logged_in": is_logged_in},
                )
            ]

        items: list[ScrapedItem] = []

        for idx, article in enumerate(articles):
            post_id = article.get("data-content") or article.get("id") or f"post_{idx}"

            # Autor y detalles de perfil
            autor_elem = article.select_one(".message-name a.username") or article.select_one("a.username")
            autor = article.get("data-author") or (
                autor_elem.get_text(" ", strip=True) if autor_elem else None
            )

            autor_id = None
            autor_url = None
            if autor_elem and autor_elem.has_attr("href"):
                autor_url = urljoin(final_url, autor_elem["href"])
                match_uid = re.search(r"members/.*?\.(\d+)", autor_elem["href"])
                if match_uid:
                    autor_id = match_uid.group(1)

            title_el = article.select_one(".userTitle")
            autor_title = title_el.get_text(" ", strip=True) if title_el else None

            # Banners y estadísticas de usuario (Joined, Messages, Reaction score, Points)
            user_cell = article.select_one(".message-cell--user")
            banners = []
            user_stats = {}
            if user_cell:
                for b in user_cell.select(".userBanner, .message-userBanner"):
                    btxt = b.get_text(strip=True)
                    if btxt and btxt not in banners:
                        banners.append(btxt)

                for dl in user_cell.select("dl.pairs"):
                    dt = dl.find("dt")
                    dd = dl.find("dd")
                    if dt and dd:
                        key = dt.get_text(strip=True).lower().replace(" ", "_")
                        user_stats[key] = dd.get_text(strip=True)

            attribution = article.select_one(".message-attribution")
            attr_text = attribution.get_text(" ", strip=True).lower() if attribution else ""
            is_thread_author = bool(
                article.select_one(".message-attribution-user--author, .is-author, .badge--highlighted")
                or "thread author" in attr_text
                or "автор темы" in attr_text
                or (idx == 0)
            )

            # Fecha
            fecha_dt = None
            time_el = article.select_one("time.u-dt")
            if time_el:
                if dt_str := time_el.get("datetime"):
                    try:
                        if date_parser:
                            fecha_dt = date_parser.parse(dt_str)
                        else:
                            fecha_dt = datetime.fromisoformat(dt_str.replace("Z", "+00:00"))
                    except Exception:
                        pass
                elif ts := time_el.get("data-time"):
                    try:
                        fecha_dt = datetime.fromtimestamp(int(ts), tz=timezone.utc)
                    except Exception:
                        pass

            # Número de post (#1, #2...)
            numero_post = None
            for a_op in reversed(article.select(".message-attribution-opposite a")):
                txt = a_op.get_text(" ", strip=True)
                if txt.startswith("#"):
                    numero_post = txt
                    break

            # Bloques de Código dedicados (muestras de bases de datos, dumps, ejemplos)
            code_blocks = []
            for cb in article.select(".bbCodeBlock--code"):
                code_el = cb.select_one(".bbCodeCode") or cb.select_one("pre, code")
                if code_el:
                    c_txt = code_el.get_text().strip()
                    if c_txt and c_txt not in code_blocks:
                        code_blocks.append(c_txt)

            # Citas
            quotes = []
            for qb in article.select(".bbCodeBlock--quote"):
                q_el = qb.select_one(".bbCodeBlock-content") or qb
                q_txt = q_el.get_text().strip()
                if q_txt and q_txt not in quotes:
                    quotes.append(q_txt)

            # Cuerpo y Firma
            cuerpo = article.select_one(".message-body") or article.select_one(".message-cell--main")
            firma = article.select_one(".message-signature, aside.message-signature")

            bloques_hide = article.select(".messageHide, .bbCodeBlock--hide, .xfCustom_hide, .mh_hide")
            has_hidden_content = bool(bloques_hide)

            componentes = [comp for comp in (cuerpo, firma) if comp is not None]
            html_post = "\n".join(str(comp) for comp in componentes)

            raw_soup = BeautifulSoup(html_post, "html.parser")
            for elemento in raw_soup.select("script, style, noscript"):
                elemento.decompose()

            # Texto preservando saltos de línea para tablas, CSV y bloques de código
            clean_multiline_text = raw_soup.get_text("\n", strip=True)
            texto_normalizado = re.sub(r"\s+", " ", clean_multiline_text).strip()

            # Enlaces descubiertos (filtrando botones de interfaz y capturando texto de enlace)
            enlaces_vistos = []
            rich_links = []
            for a in raw_soup.find_all("a", href=True):
                href = a["href"].strip()
                txt = a.get_text(strip=True)
                if not href or href.startswith(("javascript:", "#")):
                    continue
                # Descartar botones internos de reporte, marcadores o reacciones
                if any(p in href for p in ["/bookmark", "/report", "/warn", "/history", "/reaction"]):
                    continue

                full_href = urljoin(final_url, href)
                if full_href not in enlaces_vistos:
                    enlaces_vistos.append(full_href)
                    rich_links.append({"url": full_href, "text": txt or None})

            # Extraer URLs en texto plano
            url_regex = r'https?://[^\s<>"]+|www\.[^\s<>"]+'
            for url_txt in re.findall(url_regex, clean_multiline_text):
                u_clean = url_txt.strip()
                if u_clean and u_clean not in enlaces_vistos:
                    enlaces_vistos.append(u_clean)
                    rich_links.append({"url": u_clean, "text": None})

            # Indicadores de CTI (Cyber Threat Intelligence)
            contexto = " ".join(
                filter(
                    None,
                    [
                        thread_title,
                        thread_prefix,
                        " ".join(tags),
                        " ".join(categories),
                        texto_normalizado,
                        " ".join(enlaces_vistos),
                    ],
                )
            ).lower()

            mentions_telegram = (
                any(term in contexto for term in ["telegram", "t.me/", "телеграм"])
                or bool(re.search(r"(?<!\w)@[a-zA-Z0-9_]{5,}", contexto))
            )
            mentions_email = any(
                term in contexto for term in ["email", "e-mail", "mail", "mails", "почт"]
            )
            mentions_database = any(
                term in contexto
                for term in [
                    "database",
                    "base de datos",
                    "combo",
                    "combolist",
                    "баз",
                    "дамп",
                    "dump",
                    "customers",
                    "csv",
                    "lines",
                ]
            )
            mentions_credentials = any(
                term in contexto
                for term in [
                    "credential",
                    "credentials",
                    "password",
                    "login",
                    "account",
                    "mail:pass",
                    "mail;pass",
                    "log:pass",
                    "парол",
                    "аккаунт",
                ]
            )
            mentions_data_leak = any(
                term in contexto
                for term in ["data leak", "dataleak", "leak", "breach", "access", "слив", "раздач", "repost"]
            )

            post_url = f"{final_url}#{post_id}" if idx > 0 else final_url

            item = ScrapedItem(
                portal=self.name,
                title=thread_title,
                url=post_url,
                final_url=final_url,
                author=autor,
                published_at=fecha_dt,
                category=" > ".join(categories) if categories else None,
                thread_id=thread_id,
                post_id=post_id,
                content_text=clean_multiline_text,
                content=clean_multiline_text,
                content_html=html_post,
                metadata={
                    "is_op": (idx == 0),
                    "is_thread_author": is_thread_author,
                    "post_number": numero_post,
                    "is_logged_in": is_logged_in,
                    "logged_in_user": logged_in_user,
                    "thread_prefix": thread_prefix,
                    "node_id": node_id,
                    "categories": categories,
                    "tags": tags,
                    "author_id": autor_id,
                    "author_url": autor_url,
                    "author_title": autor_title,
                    "author_banners": banners,
                    "author_stats": user_stats,
                    "code_blocks": code_blocks,
                    "quotes": quotes,
                    "has_hidden_content": has_hidden_content,
                    "rich_links": rich_links,
                    "links": enlaces_vistos,
                    "link_count": len(enlaces_vistos),
                    "text_length": len(clean_multiline_text),
                    "word_count": len(clean_multiline_text.split()),
                    "mentions_telegram": mentions_telegram,
                    "mentions_email": mentions_email,
                    "mentions_database": mentions_database,
                    "mentions_credentials": mentions_credentials,
                    "mentions_data_leak": mentions_data_leak,
                    "status_code": status_code,
                },
            )
            items.append(item)

        return items

    async def search(self, query: str) -> list[ScrapedItem]:
        """
        Búsqueda por palabra clave en DarkNetArmy.
        """
        search_url = f"{self.base_url}/search/search"
        cookies = CookieManager.load_cookies_for_portal(self.name)

        async with httpx.AsyncClient(
            timeout=self.timeout,
            follow_redirects=True,
            headers=self.headers,
            cookies=cookies,
        ) as client:
            response = await client.get(search_url, params={"keywords": query})
            response.raise_for_status()

            soup = BeautifulSoup(response.text, "html.parser")
            items: list[ScrapedItem] = []

            for link in soup.select("h3.contentRow-title a"):
                href = link.get("href")
                if href and "/threads/" in href:
                    thread_url = (
                        href if href.startswith("http") else f"{self.base_url.rstrip('/')}{href}"
                    )
                    items.append(
                        ScrapedItem(
                            portal=self.name,
                            title=link.get_text(strip=True),
                            url=thread_url,
                            metadata={"search_query": query},
                        )
                    )

            if not items:
                items.append(
                    ScrapedItem(
                        portal=self.name,
                        title=f"Resultados de búsqueda DarkNetArmy: {query}",
                        url=str(response.url),
                        content_text=response.text,
                        metadata={"search_query": query, "status_code": response.status_code},
                    )
                )

            return items

