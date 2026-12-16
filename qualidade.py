"""Qualidade da fonte: quem publicou pesa na nota (sem IA, só listas visíveis e fáceis de ajustar).

Níveis (peso na nota final):
  oficial      1.35  dado primário: governo, institutos, bancos centrais, organismos e pesquisas de referência
  referencia   1.25  imprensa de mercado e grandes jornais (Valor, InfoMoney, Reuters, NYT, FT...)
  comum        1.00  qualquer outro site, fórum ou rede (YouTube, Reddit, App Store etc. entram aqui)
  patrocinado  0.45  conteúdo pago ou press release, MESMO dentro de um site grande (valor.globo.com/patrocinado)

A coleta também faz uma busca extra só nos sites de referência (BUSCA_BR e BUSCA_MUNDO), para eles
aparecerem mesmo quando a busca geral traz só blogs.
"""
import urllib.parse

OFICIAL = {
    # Brasil
    "ibge.gov.br", "bcb.gov.br", "ipea.gov.br", "sebrae.com.br", "cetic.br", "nic.br", "gov.br", "fgv.br",
    "portal.fgv.br", "ibre.fgv.br", "cni.com.br", "cnc.org.br", "abstartups.com.br", "anpd.gov.br", "b3.com.br",
    "cvm.gov.br", "dieese.org.br", "embrapa.br", "conab.gov.br", "cepea.esalq.usp.br", "abecs.org.br",
    "febraban.org.br", "abcomm.org",
    # Mundo
    "oecd.org", "worldbank.org", "imf.org", "un.org", "ilo.org", "wto.org", "census.gov", "bls.gov",
    "federalreserve.gov", "newyorkfed.org", "europa.eu", "ec.europa.eu", "ons.gov.uk", "pewresearch.org",
    "nber.org", "weforum.org", "mckinsey.com", "bcg.com", "bain.com", "deloitte.com", "pwc.com", "kpmg.com",
    "ey.com", "gartner.com", "accenture.com", "statista.com", "cbinsights.com", "gallup.com", "nielsen.com",
}

REFERENCIA = {
    # Brasil: economia, mercado, negócios
    "valor.globo.com", "valorinternational.globo.com", "infomoney.com.br", "exame.com", "estadao.com.br",
    "folha.uol.com.br", "oglobo.globo.com", "g1.globo.com", "neofeed.com.br", "braziljournal.com",
    "br.investing.com", "investing.com", "moneytimes.com.br", "bloomberglinea.com.br", "bloomberglinea.com",
    "cnnbrasil.com.br", "veja.abril.com.br", "epocanegocios.globo.com", "revistapegn.globo.com",
    "istoedinheiro.com.br", "seudinheiro.com", "einvestidor.estadao.com.br", "startse.com", "meioemensagem.com.br",
    "convergenciadigital.com.br", "itforum.com.br", "agazeta.com.br", "uol.com.br", "bbc.com", "poder360.com.br",
    "jota.info", "nexojornal.com.br", "piaui.folha.uol.com.br", "forbes.com.br", "mobiletime.com.br",
    # Mundo
    "reuters.com", "bloomberg.com", "nytimes.com", "wsj.com", "ft.com", "economist.com", "cnbc.com",
    "apnews.com", "theguardian.com", "washingtonpost.com", "hbr.org", "sloanreview.mit.edu", "axios.com",
    "techcrunch.com", "theverge.com", "wired.com", "technologyreview.com", "businessinsider.com",
    "fortune.com", "forbes.com", "barrons.com", "marketwatch.com", "theinformation.com", "lemonde.fr",
    "elpais.com", "nikkei.com", "asia.nikkei.com", "scmp.com",
}

# Nomes como aparecem no Google Notícias (lá não vem o domínio, só o nome do veículo)
NOMES_REFERENCIA = {
    "valor econômico", "valor", "infomoney", "exame", "estadão", "folha de s.paulo", "folha de s. paulo", "o globo",
    "g1", "neofeed", "brazil journal", "investing.com", "investing.com brasil", "money times", "bloomberg línea",
    "cnn brasil", "veja", "época negócios", "pequenas empresas & grandes negócios", "pegn", "istoé dinheiro",
    "seu dinheiro", "e-investidor", "startse", "meio & mensagem", "it forum", "bbc", "bbc news brasil", "poder360",
    "jota", "nexo jornal", "forbes brasil", "mobile time", "reuters", "bloomberg", "the new york times",
    "new york times", "the wall street journal", "wall street journal", "financial times", "the economist",
    "cnbc", "associated press", "ap news", "the guardian", "the washington post", "harvard business review",
    "mit sloan management review", "axios", "techcrunch", "the verge", "wired", "mit technology review",
    "business insider", "fortune", "forbes", "barron's", "marketwatch", "the information",
}
NOMES_OFICIAL = {
    "ibge", "agência ibge", "agência de notícias ibge", "banco central do brasil", "ipea", "sebrae",
    "agência sebrae de notícias", "cetic.br", "fgv", "fgv ibre", "gov.br", "oecd", "world bank", "banco mundial",
    "imf", "fmi", "pew research center", "mckinsey & company", "mckinsey", "bcg", "deloitte", "pwc", "kpmg",
    "gartner", "statista", "gallup", "liberty street economics", "federal reserve", "u.s. census bureau",
}

# Conteúdo pago / press release, mesmo dentro de domínio grande
PATROCINADO_CAMINHOS = (
    "/patrocinado/", "/conteudo-patrocinado", "/publieditorial", "/branded", "/especial-publicitario",
    "/bussola/", "/dino/", "/pressworks/", "/press-release", "/releases/", "/data/announce/", "/sponsored",
    "/partner-content", "/brandvoice", "/paid-post", "/conteudo-de-marca", "/informe-publicitario",
    "/mercado-financeiro/conteudo-patrocinado",
)
PATROCINADO_DOMINIOS = {
    "bluestudio.estadao.com.br", "segs.com.br", "dino.com.br", "terra.com.br/noticias/dino", "prnewswire.com",
    "businesswire.com", "globenewswire.com", "einpresswire.com", "accesswire.com", "newswire.com",
    "portal-edicase", "edicase", "estudio.folha.uol.com.br", "globo.com/patrocinado",
}
NOMES_PATROCINADO = {"dino", "pr newswire", "business wire", "globenewswire", "ein presswire", "edicase", "segs"}

PESOS = {"oficial": 1.35, "referencia": 1.25, "comum": 1.0, "patrocinado": 0.45}
ROTULOS = {"oficial": "dado oficial / pesquisa de referência", "referencia": "imprensa de referência",
           "comum": "fonte comum", "patrocinado": "conteúdo pago ou press release (desconfie)"}

# Busca extra só nos sites de referência (operador site: do Bing; até ~8 sites por busca)
BUSCA_BR = ("valor.globo.com", "infomoney.com.br", "exame.com", "estadao.com.br", "folha.uol.com.br",
            "neofeed.com.br", "braziljournal.com", "br.investing.com")
BUSCA_BR_DADOS = ("ibge.gov.br", "sebrae.com.br", "fgv.br", "cetic.br", "bcb.gov.br", "ipea.gov.br",
                  "gov.br", "bloomberglinea.com.br")
BUSCA_MUNDO = ("reuters.com", "bloomberg.com", "nytimes.com", "wsj.com", "ft.com", "cnbc.com", "economist.com",
               "hbr.org")


def _dominio(url):
    try:
        return urllib.parse.urlparse(url or "").netloc.lower().removeprefix("www.")
    except ValueError:
        return ""


def _no_conjunto(dominio, conjunto):
    partes = dominio.split(".")
    return any(".".join(partes[i:]) in conjunto for i in range(len(partes) - 1))


def nivel(url, fonte=""):
    """Classifica pelo link (e pelo nome do veículo, quando o link é do Google Notícias)."""
    url_baixa = (url or "").lower()
    dominio = _dominio(url)
    nome = fonte.split("·", 1)[-1].strip().lower() if "·" in fonte else ""
    if (any(c in url_baixa for c in PATROCINADO_CAMINHOS) or any(d in url_baixa for d in PATROCINADO_DOMINIOS)
            or nome in NOMES_PATROCINADO):
        return "patrocinado"
    if "news.google.com" in dominio:                  # só temos o nome do veículo
        if nome in NOMES_OFICIAL:
            return "oficial"
        return "referencia" if nome in NOMES_REFERENCIA else "comum"
    if _no_conjunto(dominio, OFICIAL) or dominio.endswith(".gov") or dominio.endswith(".gov.br"):
        return "oficial"
    if _no_conjunto(dominio, REFERENCIA):
        return "referencia"
    return "comum"


def termo_com_sites(termo, sites):
    return f"{termo} (" + " OR ".join(f"site:{s}" for s in sites) + ")"
