"""Filtros sem IA (custo zero): repetidas e idade da notícia.

  repetida(titulo, vistos)  a mesma notícia em vários sites conta uma vez só (e a repetição vira sinal
                            de importância: quantos sites deram a mesma coisa)
  peso_idade(data)          o recente pesa mais: até 30 dias 1.0 · até 90 dias 0.9 · até 1 ano 0.75 ·
                            mais velho 0.55 · sem data 0.85
"""
import email.utils
import re
import time
import unicodedata

PALAVRAS_VAZIAS = set("""a o as os de da do das dos e em no na nos nas um uma para por com que se ao à é the of and
to in for on is are with how what why new""".split())


def palavras(titulo):
    t = unicodedata.normalize("NFKD", (titulo or "").lower())
    t = "".join(c for c in t if not unicodedata.combining(c))
    t = re.sub(r"\s[-–|·]\s[^-–|·]{2,40}$", "", t)          # tira " - Nome do Site" do fim
    return {w for w in re.findall(r"[a-z0-9]+", t) if len(w) > 2 and w not in PALAVRAS_VAZIAS}


def repetida(titulo, vistos, limiar=0.6):
    """Devolve o índice da notícia igual já vista (ou None). `vistos` é uma lista de conjuntos de palavras."""
    p = palavras(titulo)
    if len(p) < 3:
        return None
    for i, outro in enumerate(vistos):
        if outro and len(p & outro) / len(p | outro) >= limiar:
            return i
    return None


def idade_dias(data):
    if not data:
        return None
    try:
        if re.match(r"\d{4}-\d{2}-\d{2}", data):
            quando = time.mktime(time.strptime(data[:10], "%Y-%m-%d"))
        else:
            quando = email.utils.parsedate_to_datetime(data).timestamp()
        return max(0.0, (time.time() - quando) / 86400)
    except Exception:
        return None


def peso_idade(data):
    dias = idade_dias(data)
    if dias is None:
        return 0.85
    return 1.0 if dias <= 30 else 0.9 if dias <= 90 else 0.75 if dias <= 365 else 0.55


def peso_repeticao(vezes):
    """Mesma notícia em vários sites: +5% por site extra, até +20%."""
    return 1.0 + min(0.2, 0.05 * max(0, vezes - 1))
