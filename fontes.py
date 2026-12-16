"""Coleta de graça (sem IA): notícias do Google, Hacker News e Reddit.

Cada função devolve uma lista de itens:
  {"fonte", "titulo", "texto", "url", "metricas": {...}, "data"}
Se uma fonte falhar (fora do ar, bloqueou), devolve lista vazia: a pesquisa segue com as outras.
"""
import html
import json
import re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

AGENTE = "linux:garimpo:1.1"


def _baixar(url, tempo=25):
    pedido = urllib.request.Request(url, headers={"User-Agent": AGENTE, "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
    with urllib.request.urlopen(pedido, timeout=tempo) as r:
        return r.read()


def _limpar(texto, limite=600):
    texto = re.sub(r"<[^>]+>", " ", html.unescape(texto or ""))
    return re.sub(r"\s+", " ", texto).strip()[:limite]


def noticias(termo, idioma="pt-BR", limite=40):
    """Google Notícias (RSS público)."""
    pais = "BR" if idioma.startswith("pt") else "US"
    lingua = "pt-419" if idioma.startswith("pt") else "en"
    url = ("https://news.google.com/rss/search?q=" + urllib.parse.quote(termo + " when:60d") +
           f"&hl={idioma}&gl={pais}&ceid={pais}:{lingua}")
    try:
        raiz = ET.fromstring(_baixar(url))
    except Exception:
        return []
    itens = []
    for it in raiz.iter("item"):
        fonte = it.findtext("source") or ""
        titulo = _limpar(it.findtext("title"), 260)
        if fonte and titulo.endswith(" - " + fonte):      # "Título - Jornal": tira o jornal (ajuda a achar repetidas)
            titulo = titulo[: -len(fonte) - 3]
        # O link do Google Notícias não abre fora do navegador: o item vem marcado como "só título"
        itens.append({"fonte": f"Notícias · {fonte}".strip(" ·"), "titulo": titulo[:200], "texto": "",
                      "url": it.findtext("link") or "", "metricas": {"_so_titulo": 1},
                      "data": it.findtext("pubDate") or ""})
        if len(itens) >= limite:
            break
    return itens


def noticias_bing(termo, idioma="pt-BR", limite=30):
    """Bing Notícias (RSS público): traz o link verdadeiro da matéria, então dá para ler o texto depois."""
    pais = "BR" if idioma.startswith("pt") else "US"
    url = ("https://www.bing.com/news/search?format=rss&q=" + urllib.parse.quote(termo) +
           f"&setlang={idioma.lower()}&cc={pais}")
    try:
        raiz = ET.fromstring(_baixar(url))
    except Exception:
        return []
    itens = []
    for it in raiz.iter("item"):
        link = it.findtext("link") or ""
        real = urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url", [link])[0]
        itens.append({"fonte": "Notícias (Bing)", "titulo": _limpar(it.findtext("title"), 200),
                      "texto": _limpar(it.findtext("description")), "url": real, "metricas": {},
                      "data": it.findtext("pubDate") or ""})
        if len(itens) >= limite:
            break
    return itens


def hackernews(termo, dias=120, limite=40):
    """Hacker News (API pública da Algolia): bom para startups, tecnologia e modelos de negócio."""
    desde = int(time.time() - dias * 86400)
    url = ("https://hn.algolia.com/api/v1/search?tags=story&hitsPerPage=" + str(limite) + "&query=" +
           urllib.parse.quote(termo) + f"&numericFilters=created_at_i>{desde}")
    try:
        dados = json.loads(_baixar(url))
    except Exception:
        return []
    itens = []
    for h in dados.get("hits", []):
        itens.append({"fonte": "Hacker News", "titulo": _limpar(h.get("title"), 200),
                      "texto": _limpar(h.get("story_text") or ""),
                      "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
                      "metricas": {"pontos": h.get("points") or 0, "comentarios": h.get("num_comments") or 0,
                                   "hn": h.get("objectID")},
                      "data": (h.get("created_at") or "")[:10]})
    return itens


ARQ_REDDIT = __import__("os").path.expanduser("~/.config/assistente/reddit.json")
_TOKEN_REDDIT = {"valor": None, "ate": 0}


def _token_reddit():
    """Acesso oficial e grátis do Reddit (app do tipo "script", só leitura). Sem a chave: None."""
    import base64
    import os
    if _TOKEN_REDDIT["valor"] and time.time() < _TOKEN_REDDIT["ate"]:
        return _TOKEN_REDDIT["valor"]
    if not os.path.exists(ARQ_REDDIT):
        return None
    try:
        with open(ARQ_REDDIT, encoding="utf-8") as f:
            c = json.load(f)
        pedido = urllib.request.Request(
            "https://www.reddit.com/api/v1/access_token", b"grant_type=client_credentials",
            {"Authorization": "Basic " + base64.b64encode(f"{c['id']}:{c['segredo']}".encode()).decode(),
             "User-Agent": AGENTE, "Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(pedido, timeout=20) as r:
            dados = json.load(r)
        _TOKEN_REDDIT.update(valor=dados["access_token"], ate=time.time() + int(dados.get("expires_in", 3600)) - 60)
        return _TOKEN_REDDIT["valor"]
    except Exception as e:
        print("Reddit: não consegui o acesso:", repr(e), flush=True)
        return None


def reddit_ligado():
    return __import__("os").path.exists(ARQ_REDDIT)


def reddit(termo, limite=40):
    """Reddit pela API oficial: os mais votados do último ano sobre o termo (opinião e feedback real)."""
    token = _token_reddit()
    if not token:
        return []                 # sem chave: pula na hora, sem perder tempo
    url = ("https://oauth.reddit.com/search?sort=top&t=year&limit=" + str(limite) + "&q=" + urllib.parse.quote(termo))
    try:
        pedido = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": AGENTE})
        with urllib.request.urlopen(pedido, timeout=25) as r:
            dados = json.load(r)
    except Exception as e:
        print("Reddit: busca falhou:", repr(e), flush=True)
        return []
    itens = []
    for c in dados.get("data", {}).get("children", []):
        d = c.get("data", {})
        itens.append({"fonte": f"Reddit · r/{d.get('subreddit', '')}", "titulo": _limpar(d.get("title"), 200),
                      "texto": _limpar(d.get("selftext") or ""),
                      "url": "https://www.reddit.com" + d.get("permalink", ""),
                      "metricas": {"votos": d.get("ups") or 0, "comentarios": d.get("num_comments") or 0},
                      "data": time.strftime("%Y-%m-%d", time.gmtime(d.get("created_utc") or 0))})
    return itens


def achados_web(texto, fontes):
    """Transforma a resposta da busca do Gemini ("- título | resumo | link") em itens."""
    itens = []
    for linha in texto.splitlines():
        linha = linha.strip().lstrip("-*•0123456789. ").strip()
        partes = [p.strip() for p in linha.split("|")]
        if len(partes) >= 2 and len(partes[0]) > 3:
            url = next((p for p in partes if p.startswith("http")), "")
            itens.append({"fonte": "Web", "titulo": partes[0][:200], "texto": partes[1][:600], "url": url,
                          "metricas": {}, "data": ""})
    # Links das fontes que o Google usou entram também (sem resumo, só o título)
    vistos = {i["url"] for i in itens}
    for titulo, url in fontes:
        if url and url not in vistos:
            itens.append({"fonte": "Web (fonte)", "titulo": titulo[:200], "texto": "", "url": url,
                          "metricas": {}, "data": ""})
    return itens


# ---------------------------------------------------------------- leitura do conteúdo (só dos melhores itens)

from html.parser import HTMLParser  # noqa: E402


class _Paragrafos(HTMLParser):
    """Junta o texto dos parágrafos da página, pulando menu, rodapé, scripts e propaganda."""
    PULAR = {"script", "style", "nav", "footer", "header", "aside", "form", "noscript", "svg", "figure"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pulando, self.dentro, self.atual, self.paragrafos = 0, 0, [], []

    def handle_starttag(self, tag, attrs):
        if tag in self.PULAR:
            self.pulando += 1
        elif tag in ("p", "li", "h2", "h3", "blockquote"):
            self.dentro += 1

    def handle_endtag(self, tag):
        if tag in self.PULAR:
            self.pulando = max(0, self.pulando - 1)
        elif tag in ("p", "li", "h2", "h3", "blockquote") and self.dentro:
            self.dentro -= 1
            texto = re.sub(r"\s+", " ", "".join(self.atual)).strip()
            if len(texto) > 60:                       # frases de verdade, não botões e rótulos
                self.paragrafos.append(texto)
            self.atual = []

    def handle_data(self, data):
        if self.dentro and not self.pulando:
            self.atual.append(data)


def ler_pagina(url, limite=3500):
    """Texto principal de uma matéria (até `limite` letras). Vazio se não der para ler."""
    if not url.startswith("http"):
        return ""
    try:
        pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux armv7l) garimpo-leitor/1.0",
                                                      "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
        with urllib.request.urlopen(pedido, timeout=12) as r:
            if "html" not in (r.headers.get("Content-Type") or ""):
                return ""
            bruto = r.read(800_000)
            final = r.geturl()
            codificacao = r.headers.get_content_charset()
        if "news.google.com" in final:               # a página de redirecionamento do Google Notícias
            alvo = re.search(rb'data-n-au="(https?://[^"]+)"', bruto)
            return ler_pagina(html.unescape(alvo.group(1).decode()), limite) if alvo else ""
        if not codificacao:                          # sem no cabeçalho: procura no <meta charset>
            meta = re.search(rb"charset=[\"']?([\w-]+)", bruto[:4000], re.I)
            codificacao = meta.group(1).decode() if meta else "utf-8"
        try:
            texto = bruto.decode(codificacao, "replace")
        except LookupError:
            texto = bruto.decode("utf-8", "replace")
        p = _Paragrafos()
        p.feed(texto)
        return " ".join(p.paragrafos)[:limite]
    except Exception:
        return ""


_META_RESUMO = [re.compile(p, re.I) for p in (
    r'<meta[^>]+property=["\']og:description["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:description',
    r'<meta[^>]+name=["\']description["\'][^>]+content=["\']([^"\']+)',
    r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+name=["\']description')]


def resumo_pagina(url, limite=600):
    """O resumo que a própria matéria publica para compartilhamento (og:description). Lê só o começo da página."""
    if not url.startswith("http") or "news.google.com" in url:
        return ""
    try:
        pedido = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (X11; Linux armv7l) garimpo-leitor/1.0",
                                                      "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8"})
        with urllib.request.urlopen(pedido, timeout=10) as r:
            if "html" not in (r.headers.get("Content-Type") or ""):
                return ""
            bruto, cod = r.read(150_000), r.headers.get_content_charset()
        texto = bruto.decode(cod or "utf-8", "replace")
        for padrao in _META_RESUMO:
            m = padrao.search(texto)
            if m and len(m.group(1).strip()) > 40:
                return _limpar(m.group(1), limite)
    except Exception:
        pass
    return ""


def reddit_comentarios(url, limite=8):
    """Os comentários mais votados de um post do Reddit (opinião real), pela API oficial."""
    token = _token_reddit()
    caminho = re.sub(r"^https?://(www\.)?reddit\.com", "", url).rstrip("/")
    if not token or not caminho.startswith("/r/"):
        return ""
    try:
        pedido = urllib.request.Request(f"https://oauth.reddit.com{caminho}.json?sort=top&limit={limite}&depth=1",
                                        headers={"Authorization": "Bearer " + token, "User-Agent": AGENTE})
        with urllib.request.urlopen(pedido, timeout=20) as r:
            dados = json.load(r)
        comentarios = [c.get("data", {}) for c in dados[1]["data"]["children"] if c.get("kind") == "t1"]
        return " | ".join(f"({c.get('ups', 0)} votos) {_limpar(c.get('body'), 400)}" for c in comentarios[:limite])
    except Exception:
        return ""


# ---------------------------------------------------------------- opinião pública (fontes abertas, sem chave)

SITES_STACKEXCHANGE = {        # nome que o plano usa -> site do Stack Exchange
    "workplace": "workplace", "startups": "startups", "freelancing": "freelancing", "money": "money",
    "ux": "ux", "pm": "pm", "softwareengineering": "softwareengineering", "expatriates": "expatriates",
}


def stackexchange(termo, site="workplace", limite=15):
    """Perguntas e respostas reais mais votadas (ex.: The Workplace = emprego e carreira). Sem chave: 300/dia."""
    site = SITES_STACKEXCHANGE.get(site, "workplace")
    url = ("https://api.stackexchange.com/2.3/search/advanced?order=desc&sort=votes&filter=withbody&pagesize="
           + str(limite) + "&site=" + site + "&q=" + urllib.parse.quote(termo))
    try:
        dados = json.loads(_baixar(url))
    except Exception:
        return []
    itens = []
    for i in dados.get("items", []):
        itens.append({"fonte": f"Stack Exchange · {site}", "titulo": _limpar(i.get("title"), 200),
                      "texto": _limpar(i.get("body")), "url": i.get("link", ""),
                      "metricas": {"votos": i.get("score") or 0, "respostas": i.get("answer_count") or 0},
                      "data": time.strftime("%Y-%m-%d", time.gmtime(i.get("creation_date") or 0))})
    return itens


def appstore(nome_app, pais="br", por_app=25):
    """Avaliações recentes da App Store de um app (o que os usuários elogiam e reclamam)."""
    try:
        busca = json.loads(_baixar("https://itunes.apple.com/search?entity=software&limit=1&country=" + pais
                                   + "&term=" + urllib.parse.quote(nome_app)))
        app = (busca.get("results") or [None])[0]
        if not app:
            return []
        rss = json.loads(_baixar(f"https://itunes.apple.com/{pais}/rss/customerreviews/id={app['trackId']}"
                                 "/sortby=mostrecent/json"))
    except Exception:
        return []
    itens = []
    for e in (rss.get("feed", {}).get("entry") or [])[:por_app]:
        if "im:rating" not in e:
            continue
        itens.append({"fonte": f"App Store · {app['trackName']}", "titulo": _limpar(e["title"]["label"], 200),
                      "texto": _limpar(e["content"]["label"]), "url": app.get("trackViewUrl", ""),
                      "metricas": {"estrelas": int(e["im:rating"]["label"])},
                      "data": (e.get("updated", {}).get("label") or "")[:10]})
    return itens


def hackernews_comentarios(id_hn, limite=8):
    """Os primeiros comentários de uma discussão do Hacker News (a ordem do site já é a dos melhores)."""
    try:
        item = json.loads(_baixar(f"https://hn.algolia.com/api/v1/items/{id_hn}"))
    except Exception:
        return ""
    textos = [_limpar(c.get("text"), 400) for c in item.get("children", []) if c.get("text")]
    return " | ".join(textos[:limite])


# ---------- Fontes com chave (cada uma liga sozinha quando o arquivo da chave existe) ----------
PASTA_CHAVES = __import__("os").path.expanduser("~/.config/assistente")


def _chave_arquivo(nome):
    caminho = __import__("os").path.join(PASTA_CHAVES, nome)
    try:
        with open(caminho, encoding="utf-8") as f:
            texto = f.read().strip()
        return json.loads(texto) if nome.endswith(".json") else texto
    except (OSError, ValueError):
        return None


def youtube_ligado():
    return bool(_chave_arquivo("youtube_key.txt"))


def youtube(termo, videos=8, comentarios=20):
    """YouTube Data API (grátis, 10 mil unidades/dia; ~110 por termo). Cada vídeo vira um item com os
    comentários mais relevantes: é onde aparece a voz do público brasileiro."""
    chave = _chave_arquivo("youtube_key.txt")
    if not chave:
        return []
    base = "https://www.googleapis.com/youtube/v3/"
    try:
        busca = json.loads(_baixar(base + "search?part=snippet&type=video&order=relevance&regionCode=BR"
                                   "&relevanceLanguage=pt&maxResults=" + str(videos)
                                   + "&q=" + urllib.parse.quote(termo) + "&key=" + chave))
        ids = [v["id"]["videoId"] for v in busca.get("items", []) if v.get("id", {}).get("videoId")]
        if not ids:
            return []
        stats = json.loads(_baixar(base + "videos?part=statistics&id=" + ",".join(ids) + "&key=" + chave))
        numeros = {v["id"]: v.get("statistics", {}) for v in stats.get("items", [])}
    except Exception as e:
        print("YouTube:", repr(e)[:200], flush=True)
        return []
    itens = []
    for v in busca.get("items", []):
        vid = v.get("id", {}).get("videoId")
        if not vid:
            continue
        sn, st = v.get("snippet", {}), numeros.get(vid, {})
        falas = []
        try:
            c = json.loads(_baixar(base + "commentThreads?part=snippet&order=relevance&textFormat=plainText"
                                   f"&maxResults={comentarios}&videoId={vid}&key={chave}"))
            dono = sn.get("channelId")
            lista = [t["snippet"]["topLevelComment"]["snippet"] for t in c.get("items", [])]
            lista = [t for t in lista if (t.get("authorChannelId") or {}).get("value") != dono]   # sem propaganda do canal
            for top in sorted(lista, key=lambda t: t.get("likeCount", 0), reverse=True):
                texto = re.sub(r"https?://\S+", "", _limpar(top.get("textDisplay"), 300)).strip()
                if len(texto) > 15:
                    falas.append(f"[{top.get('likeCount', 0)} curtidas] {texto}")
        except Exception:
            pass                                               # comentários desligados no vídeo
        itens.append({"fonte": f"YouTube · {_limpar(sn.get('channelTitle'), 60)}",
                      "titulo": _limpar(sn.get("title"), 200),
                      "texto": re.sub(r"https?://\S+", "", _limpar(sn.get("description"), 300)).strip() + (" | Comentários: " + " · ".join(falas)
                                                                      if falas else ""),
                      "url": "https://www.youtube.com/watch?v=" + vid,
                      "metricas": {"visualizacoes": int(st.get("viewCount") or 0),
                                   "votos": int(st.get("likeCount") or 0),
                                   "comentarios": int(st.get("commentCount") or 0)},
                      "data": (sn.get("publishedAt") or "")[:10]})
    return itens


def instagram_ligado():
    c = _chave_arquivo("instagram.json")
    return bool(c and c.get("token") and c.get("usuario"))


def instagram(hashtag, limite=25):
    """Instagram (API oficial da Meta, conta Business/Creator): posts e reels mais populares de uma hashtag,
    com a legenda e os números. Limite da Meta: 30 hashtags diferentes por semana."""
    c = _chave_arquivo("instagram.json")
    if not c:
        return []
    tag = re.sub(r"[^\w]", "", hashtag.lstrip("#").lower())
    base = "https://graph.facebook.com/v21.0/"
    try:
        h = json.loads(_baixar(base + f"ig_hashtag_search?user_id={c['usuario']}&q={urllib.parse.quote(tag)}"
                                      f"&access_token={c['token']}"))
        hid = (h.get("data") or [{}])[0].get("id")
        if not hid:
            return []
        m = json.loads(_baixar(base + f"{hid}/top_media?user_id={c['usuario']}&limit={limite}&fields=caption,"
                                      "media_type,media_product_type,like_count,comments_count,permalink,timestamp"
                                      f"&access_token={c['token']}"))
    except Exception as e:
        print("Instagram:", repr(e)[:200].replace(c.get("token", "?"), "***"), flush=True)
        return []
    itens = []
    for p in m.get("data", []):
        legenda = _limpar(p.get("caption"), 900)
        tipo = "Reel" if p.get("media_product_type") == "REELS" else "Post"
        itens.append({"fonte": f"Instagram · {tipo} #{tag}", "titulo": (legenda.split(". ")[0] or f"#{tag}")[:200],
                      "texto": legenda, "url": p.get("permalink", ""),
                      "metricas": {"votos": p.get("like_count") or 0, "comentarios": p.get("comments_count") or 0},
                      "data": (p.get("timestamp") or "")[:10]})
    return itens


def x_ligado():
    return bool(_chave_arquivo("x_token.txt"))


def x(termo, limite=20):
    """X (Twitter) pela API oficial, paga por uso: cerca de US$ 0,005 por post lido (20 posts = US$ 0,10).
    Busca dos últimos 7 dias, sem repost, os mais relevantes."""
    token = _chave_arquivo("x_token.txt")
    if not token:
        return []
    consulta = termo + " -is:retweet" + (" lang:pt" if any(ord(c) > 127 for c in termo) else "")
    url = ("https://api.x.com/2/tweets/search/recent?sort_order=relevancy&max_results="
           + str(max(10, min(limite, 100))) + "&tweet.fields=created_at,public_metrics&query="
           + urllib.parse.quote(consulta))
    try:
        pedido = urllib.request.Request(url, headers={"Authorization": "Bearer " + token, "User-Agent": AGENTE})
        with urllib.request.urlopen(pedido, timeout=25) as r:
            dados = json.load(r)
    except Exception as e:
        print("X:", repr(e)[:200], flush=True)
        return []
    itens = []
    for t in dados.get("data", []):
        pm = t.get("public_metrics", {})
        texto = _limpar(t.get("text"), 600)
        itens.append({"fonte": "X (Twitter)", "titulo": texto[:200], "texto": texto,
                      "url": f"https://x.com/i/status/{t['id']}",
                      "metricas": {"votos": pm.get("like_count", 0), "comentarios": pm.get("reply_count", 0),
                                   "pontos": pm.get("retweet_count", 0)},
                      "data": (t.get("created_at") or "")[:10]})
    return itens


# ---------- Fontes grátis sem chave: mundo (GDELT), ciência (arXiv), contexto (Wikipedia) ----------
import threading as _th
_VEZ = {"gdelt": [_th.Lock(), 0.0, 5.5], "arxiv": [_th.Lock(), 0.0, 3.2]}


def _na_vez(nome):
    """GDELT pede 1 pedido a cada 5 s e o arXiv a cada 3 s: com a coleta em paralelo, cada um espera a vez."""
    trava, _, intervalo = _VEZ[nome]
    with trava:
        falta = _VEZ[nome][1] + intervalo - time.time()
        if falta > 0:
            time.sleep(falta)
        _VEZ[nome][1] = time.time()


def gdelt(termo, meses=3, limite=50):
    """GDELT: notícias do mundo inteiro (100+ idiomas, atualizado a cada 15 min). Grátis, sem chave."""
    consulta = termo if " " not in termo.strip() else f'"{termo}"' if len(termo.split()) <= 2 else termo
    url = ("https://api.gdeltproject.org/api/v2/doc/doc?mode=artlist&format=json&sort=hybridrel"
           f"&maxrecords={limite}&timespan={meses * 30}d&query=" + urllib.parse.quote(consulta))
    for tentativa in range(2):
        _na_vez("gdelt")
        try:
            texto = _baixar(url, tempo=30).decode("utf-8", "replace")
            dados = json.loads(texto)
            break
        except Exception:
            dados = None
    if not dados:
        return []
    itens = []
    for a in dados.get("articles", []):
        d = a.get("seendate") or ""
        itens.append({"fonte": "Mundo (GDELT) · " + (a.get("domain") or "?"),
                      "titulo": _limpar(a.get("title"), 200), "texto": "",
                      "url": a.get("url") or "",
                      "metricas": {"pais": a.get("sourcecountry") or "", "idioma": a.get("language") or ""},
                      "data": f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) >= 8 else ""})
    return [i for i in itens if i["titulo"] and i["url"]]


def arxiv(termo, limite=20):
    """arXiv: artigos científicos (onde as novidades de IA, física, economia... aparecem primeiro)."""
    palavras = "+AND+".join("all:" + urllib.parse.quote(p) for p in termo.split()[:6])
    url = ("https://export.arxiv.org/api/query?sortBy=submittedDate&sortOrder=descending"
           f"&max_results={limite}&search_query=" + palavras)
    _na_vez("arxiv")
    try:
        raiz = ET.fromstring(_baixar(url, tempo=30))
    except Exception:
        return []
    ns = {"a": "http://www.w3.org/2005/Atom"}
    itens = []
    for e in raiz.findall("a:entry", ns):
        autores = [x.findtext("a:name", "", ns) for x in e.findall("a:author", ns)]
        itens.append({"fonte": "Ciência (arXiv)", "titulo": _limpar(e.findtext("a:title", "", ns), 200),
                      "texto": _limpar(e.findtext("a:summary", "", ns), 900),
                      "url": (e.findtext("a:id", "", ns) or "").strip(),
                      "metricas": {"autores": len(autores), "primeiro_autor": autores[0] if autores else ""},
                      "data": (e.findtext("a:published", "", ns) or "")[:10]})
    return [i for i in itens if i["titulo"] and i["url"]]


def wikipedia(termo, limite=4):
    """Wikipedia (pt e en): contexto e linha do tempo do assunto, com o resumo de cada página."""
    itens = []
    for lingua in ("pt", "en"):
        try:
            dados = json.loads(_baixar(f"https://{lingua}.wikipedia.org/w/rest.php/v1/search/page?limit={limite}&q="
                                       + urllib.parse.quote(termo)))
        except Exception:
            continue
        for p in dados.get("pages", []):
            itens.append({"fonte": f"Wikipedia ({lingua})", "titulo": _limpar(p.get("title"), 200),
                          "texto": _limpar((p.get("description") or "") + " — " + (p.get("excerpt") or ""), 600),
                          "url": f"https://{lingua}.wikipedia.org/wiki/" + urllib.parse.quote(p.get("key") or ""),
                          "metricas": {}, "data": ""})
    return itens
