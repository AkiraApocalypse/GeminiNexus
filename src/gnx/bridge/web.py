"""Веб-поиск и загрузка страниц."""

import re
import os
import tempfile
import base64
import json
import urllib.request
import urllib.parse
import ssl
import warnings
from gnx import net_security as gnx_net_security, safe_fs as gnx_safe_fs
from ..base import BeautifulSoup, _has_secret_shape, _scrub_secrets, logger
try:
    import bs4 as _bs4
except ImportError:
    _bs4 = None


class BridgeWebMixin:
    @staticmethod
    def _clean_web_url(url: str) -> str:
        raw = str(url or "").strip()
        if raw.startswith("//"):
            raw = f"https:{raw}"
        elif not raw.startswith("http://") and not raw.startswith("https://"):
            raw = f"https://{raw}"
        parts = urllib.parse.urlsplit(raw)
        raw_path = urllib.parse.unquote(parts.path)
        encoded_path = urllib.parse.quote(raw_path, safe="/:@&=+$,-_.!~*()")
        raw_query = urllib.parse.unquote(parts.query)
        encoded_query = urllib.parse.quote(raw_query, safe="/:@&=+$,-_.!~*()?")
        return urllib.parse.urlunsplit((parts.scheme, parts.netloc, encoded_path, encoded_query, parts.fragment))

    def _search_web_helper(self, query: str, limit: int = 5) -> list:
        limit = max(1, min(int(limit or 5), 20))
        query_str = str(query or "").strip()
        if not query_str:
            return []

        results = []

        clean_q = re.sub(
            r'^(существует ли|есть ли|правда ли|что такое|кто такой|расскажи( мне)? про|найди( в интернете)?|поищи( в интернете)?|загугли|поиск)\s+',
            '', query_str, flags=re.IGNORECASE
        ).strip()
        clean_q = re.sub(
            r'^(is there|does .* exist|what is|who is|search for|find)\s+',
            '', clean_q, flags=re.IGNORECASE
        ).strip()
        effective_query = clean_q or query_str

        ctx = gnx_net_security.build_ssl_context() if gnx_net_security else ssl.create_default_context()

        try:
            ddg_url = f"https://html.duckduckgo.com/html/?q={urllib.parse.quote(effective_query)}"
            ddg_headers = {
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "ru,en;q=0.9",
            }
            req_ddg = urllib.request.Request(ddg_url, headers=ddg_headers)
            with urllib.request.urlopen(req_ddg, context=ctx, timeout=8) as resp:
                content = resp.read().decode("utf-8", errors="ignore")
                if BeautifulSoup:
                    soup = BeautifulSoup(content, "html.parser")
                    for r in soup.select(".result"):
                        t_el = r.select_one(".result__title a")
                        s_el = r.select_one(".result__snippet")
                        if t_el:
                            t = t_el.get_text(strip=True)
                            raw_u = t_el.get("href", "")
                            parsed = urllib.parse.urlparse(raw_u)
                            qs = urllib.parse.parse_qs(parsed.query)
                            u = qs.get("uddg", [raw_u])[0]
                            s = s_el.get_text(strip=True) if s_el else ""
                            if t and u and not any(res.get("url") == u for res in results):
                                results.append({"title": t, "snippet": s, "url": u})
                        if len(results) >= limit:
                            break
        except Exception as exc:
            logger.debug("DuckDuckGo HTML search error: %s", exc)

        def _unwrap_bing_url(url: str) -> str:
            try:
                parsed = urllib.parse.urlparse(url)
                qs = urllib.parse.parse_qs(parsed.query)
                u_val = qs.get("u", [""])[0]
                if u_val and u_val.startswith("a1"):
                    b64 = u_val[2:]
                    b64 += "=" * ((4 - len(b64) % 4) % 4)
                    return base64.b64decode(b64).decode("utf-8", errors="ignore")
            except Exception:
                pass
            return url

        if len(results) < limit:
            for q_try in ([effective_query] if effective_query == query_str else [effective_query, query_str]):
                try:
                    bing_url = f"https://www.bing.com/search?q={urllib.parse.quote(q_try)}"
                    bing_headers = {
                        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                        "Accept-Language": "ru,en;q=0.9",
                    }
                    req_bing = urllib.request.Request(bing_url, headers=bing_headers)
                    with urllib.request.urlopen(req_bing, context=ctx, timeout=9) as resp:
                        content = resp.read().decode("utf-8", errors="replace")
                        if BeautifulSoup:
                            soup = BeautifulSoup(content, "html.parser")
                            for r in soup.select(".b_algo"):
                                h2 = r.select_one("h2")
                                snip = r.select_one(".b_caption p") or r.select_one("p")
                                a = h2.find("a") if h2 else None
                                if h2 and a:
                                    t = h2.get_text(strip=True)
                                    raw_href = a.get("href", "")
                                    u = _unwrap_bing_url(raw_href)
                                    s = snip.get_text(strip=True) if snip else ""
                                    if t and u and not any(res.get("url") == u for res in results):
                                        results.append({"title": t, "snippet": s, "url": u})
                                if len(results) >= limit:
                                    break
                    if results:
                        break
                except Exception as exc:
                    logger.debug("Bing search error: %s", exc)

        if len(results) < limit:
            try:
                ddg_api_url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(effective_query)}&format=json"
                req_ddg_api = urllib.request.Request(ddg_api_url, headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req_ddg_api, context=ctx, timeout=6) as resp_ddg:
                    data = json.loads(resp_ddg.read().decode("utf-8"))
                    abstract = str(data.get("Abstract") or "").strip()
                    abstract_url = str(data.get("AbstractURL") or "").strip()
                    heading = str(data.get("Heading") or effective_query).strip()
                    if abstract and abstract_url:
                        if not any(r.get("url") == abstract_url for r in results):
                            results.insert(0, {"title": heading, "snippet": abstract, "url": abstract_url})
                    for item in data.get("RelatedTopics", []):
                        if len(results) >= limit:
                            break
                        if isinstance(item, dict) and item.get("FirstURL") and item.get("Text"):
                            i_url = item["FirstURL"]
                            if not any(r.get("url") == i_url for r in results):
                                results.append({"title": item["Text"][:80], "snippet": item["Text"], "url": i_url})
            except Exception as exc:
                logger.debug("DuckDuckGo API search error: %s", exc)

        if not results:
            for lang in ("ru", "en"):
                try:
                    wiki_url = f"https://{lang}.wikipedia.org/w/api.php?action=opensearch&search={urllib.parse.quote(effective_query)}&limit={limit}&namespace=0&format=json"
                    req_w = urllib.request.Request(wiki_url, headers={"User-Agent": "Mozilla/5.0"})
                    with urllib.request.urlopen(req_w, context=ctx, timeout=6) as resp_w:
                        data = json.loads(resp_w.read().decode("utf-8"))
                        titles = data[1] if len(data) > 1 else []
                        urls = data[3] if len(data) > 3 else []
                        for t, u in zip(titles, urls):
                            if not any(r.get("url") == u for r in results):
                                results.append({"title": t, "snippet": f"Wikipedia ({lang.upper()})", "url": u})
                        if results:
                            break
                except Exception:
                    pass

        return results[:limit]

    def _fetch_url_helper(self, url: str, download: bool = False, workspace: str = None) -> dict:
        safe_url = self._clean_web_url(url)
        if _has_secret_shape(safe_url):
            raise ValueError("the address carries something shaped like an API key, token or session - not fetched")
        if gnx_net_security:
            safe_url = gnx_net_security.validate_public_http_url(safe_url, resolve_dns=True)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 (TelegramCodex/1.0)",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/*,*/*;q=0.8",
            "Accept-Language": "ru,en;q=0.9",
        }
        ctx = gnx_net_security.build_ssl_context() if gnx_net_security else ssl.create_default_context()

        def do_request(target_url):
            if gnx_net_security:
                return gnx_net_security.urlopen_public(target_url, headers=headers, timeout=15, context=ctx)
            req = urllib.request.Request(target_url, headers=headers)
            return urllib.request.urlopen(req, context=ctx, timeout=15)

        try:
            resp = do_request(safe_url)
        except urllib.error.HTTPError:
            if ("wikimedia.org" in safe_url or "wikipedia.org" in safe_url) and "/thumb/" in safe_url:
                orig_url = re.sub(r"/thumb(/[^/]+/[^/]+/[^/]+)/.*$", r"\1", safe_url)
                if orig_url != safe_url:
                    resp = do_request(orig_url)
                    safe_url = orig_url
                else:
                    raise
            else:
                raise

        content_type = resp.headers.get("Content-Type", "").lower()
        if download or any(ct in content_type for ct in ("image/", "video/", "audio/", "application/pdf")):
            data = resp.read()
            ws = workspace or tempfile.gettempdir()
            fname = os.path.basename(urllib.parse.urlsplit(safe_url).path) or "downloaded_file"
            fname = self._sanitize_attachment_filename(fname, fallback="downloaded_file")
            stem, ext = os.path.splitext(fname)
            _short_exts = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".pdf", ".mp4", ".mov", ".webm", ".mp3", ".m4a", ".ogg", ".wav", ".flac", ".txt", ".json", ".zip"}
            if not ext or len(ext) > 12 or ext.lower() not in _short_exts:
                ct_ext = ""
                if "image/jpeg" in content_type:
                    ct_ext = ".jpg"
                elif "image/png" in content_type:
                    ct_ext = ".png"
                elif "image/webp" in content_type:
                    ct_ext = ".webp"
                elif "image/gif" in content_type:
                    ct_ext = ".gif"
                elif "application/pdf" in content_type:
                    ct_ext = ".pdf"
                if ct_ext:
                    stem = fname
                    ext = ct_ext
                elif len(ext) > 12:
                    stem = fname
                    ext = ""
            fname = (stem[:max(1, 160 - len(ext))] or "downloaded_file") + ext
            save_path = os.path.join(ws, fname)
            if gnx_safe_fs:
                gnx_safe_fs.write_bytes(save_path, data, ws)
            else:
                with open(save_path, "wb") as f:
                    f.write(data)
            return {
                "url": safe_url,
                "saved_path": save_path,
                "size": len(data),
                "content_type": content_type,
                "downloaded": True,
            }

        raw_bytes = resp.read()
        charset = resp.headers.get_content_charset() or "utf-8"
        text = raw_bytes.decode(charset, errors="replace")
        mime = content_type.split(";", 1)[0].strip().lower()
        head = text.lstrip("\ufeff \t\r\n")[:5].lower()
        is_structured_text = mime != "application/xhtml+xml" and (
            mime in {
                "application/json",
                "text/plain",
                "application/xml",
                "text/xml",
                "application/rss+xml",
                "application/atom+xml",
            }
            or mime.endswith("+json")
            or mime.endswith("+xml")
            or (
                not mime
                and (head.startswith("{") or head.startswith("[") or head.startswith("<?xml"))
            )
        )
        title = ""
        images = []
        body_text = ""
        if is_structured_text:
            title = ""
            images = []
            full_text = _scrub_secrets(text.lstrip("\ufeff").strip())
            truncated = len(full_text) > 6000
            body_text = full_text[:6000]
        else:
            if BeautifulSoup:
                xml_warn = getattr(_bs4, "XMLParsedAsHTMLWarning", None)
                with warnings.catch_warnings():
                    if xml_warn is not None:
                        warnings.filterwarnings("ignore", category=xml_warn)
                    soup = BeautifulSoup(text, "html.parser")
                title_node = soup.find("title")
                if title_node:
                    title = title_node.get_text(strip=True)
                for s in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
                    s.decompose()
                for img in soup.find_all("img"):
                    src = img.get("src")
                    if src:
                        if src.startswith("//"): src = f"https:{src}"
                        elif src.startswith("/"): src = urllib.parse.urljoin(safe_url, src)
                        if src.startswith("http") and src not in images and not _has_secret_shape(src):
                            images.append(src)
                paragraphs = [p.get_text(separator=" ", strip=True) for p in soup.find_all(["p", "h1", "h2", "h3", "li"])]
                body_text = "\n\n".join(p for p in paragraphs if len(p) > 20)[:10000]
                if not body_text:
                    body_text = soup.get_text(separator="\n", strip=True)[:10000]
            else:
                title_m = re.search(r"<title>(.*?)</title>", text, re.IGNORECASE | re.DOTALL)
                title = title_m.group(1).strip() if title_m else ""
                body_text = re.sub(r"<[^>]+>", " ", text)[:10000]
            body_text = _scrub_secrets(body_text)
            truncated = len(body_text) > 6000

        return {
            "url": safe_url,
            "title": title,
            "text": body_text[:6000],
            "images": images[:8],
            "content_type": content_type,
            "downloaded": False,
            "truncated": truncated,
        }
