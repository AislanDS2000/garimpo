"""Segunda opinião: o Gemini Decision 2 (Google) confere os melhores itens que o Jev já triou.

Por que só perguntas genéricas: no plano grátis o Google pode usar o que recebe para melhorar os
produtos dele. Então o Decision vê SÓ o item (público): fonte, título, resumo e data. A pergunta e o
objetivo da pesquisa (a estratégia do usuário) nunca vão para ele.

O que ele responde de cada item, num pedido só:
  forca          score   a mesma régua de força da evidência do Jev (0 a 4): dá para comparar os dois
  relato_real    noul    é a experiência de alguém, contada por ela mesma?
  propaganda     noul    é anúncio, release ou texto para vender?
  concreto       noul    traz um fato, número ou exemplo com nome?
  tom            choice  elogio, reclamação, dúvida, notícia ou outro

Como entra na nota (simples e visível):
  - a força passa a ser a média dos dois quando eles concordam (diferença menor que 2 níveis);
  - se discordam (2 níveis ou mais), a nota não muda e o item vai marcado para a IA conferir;
  - propaganda provável (>= 0,8) tira 25% da nota.

Leve e sem travar a missão: um pedido a cada 1,2 s (cabe na cota grátis: 200/min, 50 mil tokens/min,
10 mil/dia). Se o Google recusar, faltar crédito ou cair a internet, ele desiste rápido e a missão
segue só com o Jev.
"""
import json
import time
import urllib.error

import guardiao
import ia

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
MODELO = "gemini-decision-2"
QUANTOS = 40                  # no fim, garante que os 40 melhores foram conferidos
NOTA_MINIMA = 2.5             # durante a triagem, cada item do Jev com nota a partir daqui já vai sendo conferido
MAXIMO = 70                   # no máximo 70 itens por missão (cabe folgado na cota grátis)
INTERVALO = 1.2               # segundos entre pedidos
NOTA_INCERTA = 1.5            # item com força dividida no Jev vai para conferência a partir desta nota
DIVERGE = 2.0                 # níveis de diferença na força para marcar "confira"
PROPAGANDA, CORTE_PROPAGANDA = 0.8, 0.75


def _noul(pergunta, sim, nao):
    return {"type": "noul", "instructions": pergunta, "criteria": {"true_description": sim, "false_description": nao}}


PERGUNTAS = {
    "forca": {"type": "score", "instructions": "How strong is the evidence behind the main claim of this item?",
              "criteria": ["The main claim is an opinion, a tip or a prediction by the writer, with no data behind it.",
                           "The main claim is a personal experience that the writer or a quoted person lived through.",
                           "The item gives specific numbers or facts but does not say where they come from.",
                           "The item reports numbers or facts from a named outside source, such as a company, a research "
                           "firm or a report it cites. A forecast credited to a named firm counts here.",
                           "The item is the original study, survey or official statistic, published by the "
                           "organization that produced the data."]},
    "relato_real": _noul("Is this item a first-hand opinion or experience from a real person (customer, user or worker)?",
                         "Written by, or directly quoting, someone describing their own experience.",
                         "A press release, an ad, a news summary or a text with no first-hand voice."),
    "propaganda": _noul("Is this item mainly advertising, a press release or a text written to sell something?",
                        "Its main purpose is to promote or sell a product, service or company.",
                        "It informs, reports, discusses or reviews without trying to sell."),
    "concreto": _noul("Does this item give at least one concrete fact, number or named example?",
                      "It contains a specific number, date, named company or product, or a specific case.",
                      "It stays general, with no specific fact, number or named example."),
    "tom": {"type": "choice", "instructions": "What is the main tone of this item?",
            "criteria": {"elogio": "praise or a positive experience",
                         "reclamacao": "a complaint, problem or negative experience",
                         "duvida": "a question or a request for help",
                         "noticia": "neutral news or information",
                         "outro": "a tutorial, a product listing, an event announcement or another kind of text"}},
}


def _nivel(r):
    return ia._resposta(r)          # média ponderada, com .incerto quando veio dividida


class Parar(Exception):
    """O Decision não está disponível agora (chave, crédito ou cota): segue só com o Jev."""


class Decision:
    def __init__(self, deve_parar=lambda: False):
        self.deve_parar = deve_parar
        self.k = ia.chave("decision_key.txt") or ia.chave("gemini_key.txt")   # chave paga só do Decision; sem ela, a grátis
        self.ultima = 0.0
        self.tokens = {"entrada": 0, "chamadas": 0, "falhas": 0}

    @property
    def ligado(self):
        return bool(self.k)

    def avaliar(self, item):
        """Um pedido por item. Devolve as respostas, ou None se este item falhou (os outros seguem)."""
        texto = (f"Source: {item['fonte']}\nTitle: {item['titulo']}\nDate: {item['data'] or 'unknown'}\n\n"
                 f"{(item['texto'] or '')[:1500]}")
        corpo = {"model": MODELO, "input": texto, "questions": PERGUNTAS}
        for espera in (0, 15, 45):
            if self.deve_parar():
                raise ia.Cancelado()
            if espera:
                time.sleep(espera)
            guardiao.aguardar(self.deve_parar, print, ia.Cancelado)
            time.sleep(max(0.0, self.ultima + INTERVALO * (2 if guardiao.economico() else 1) - time.time()))
            self.ultima = time.time()
            try:
                r = ia._post(URL, corpo, {"x-goog-api-key": self.k}, tempo=30)
                self.tokens["entrada"] += int((r.get("usage") or {}).get("total_input_tokens") or 0)
                self.tokens["chamadas"] += 1
                a = r["answers"]
                forca = _nivel(a["forca"])
                return {"forca": float(forca), "forca_incerta": forca.incerto, "relato_real": float(a["relato_real"]["noul"]),
                        "propaganda": float(a["propaganda"]["noul"]), "concreto": float(a["concreto"]["noul"]),
                        "tom": a["tom"]["choice"]}
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise Parar("chave recusada")
                if e.code == 402:
                    raise Parar("sem crédito")
                if e.code == 400:                   # bloqueio de segurança ou item estranho: pula só este
                    break
                if e.code not in (429, 500, 503):
                    break
            except (urllib.error.URLError, TimeoutError, OSError, KeyError, ValueError, TypeError):
                pass
        self.tokens["falhas"] += 1
        if self.tokens["falhas"] >= 5 and self.tokens["falhas"] > self.tokens["chamadas"]:
            raise Parar("muitas falhas seguidas (cota ou internet)")
        return None


def juntar(nota, extras, dec):
    """Nota e extras do Jev + respostas do Decision -> nova nota e extras."""
    jev = extras.get("forca")
    seg = {"forca": round(dec["forca"], 2), "relato_real": round(dec["relato_real"], 2),
           "propaganda": round(dec["propaganda"], 2), "concreto": round(dec["concreto"], 2), "tom": dec["tom"]}
    if dec.get("forca_incerta"):
        seg["incerta"] = True
    if jev is not None:
        seg["concordam"] = abs(jev - dec["forca"]) < DIVERGE
        if extras.get("forca_incerta") and not dec.get("forca_incerta"):
            # o Jev ficou dividido e o Decision está firme: o Decision desempata
            extras["forca_jev"] = jev
            extras["forca"] = round(dec["forca"], 2)
            extras["desempate"] = "decision"
            seg["concordam"] = True
        elif seg["concordam"]:
            extras["forca_jev"] = jev
            extras["forca"] = round((jev + dec["forca"]) / 2, 2)
    if dec["propaganda"] >= PROPAGANDA:
        nota = round(nota * CORTE_PROPAGANDA, 2)
    extras["segunda"] = seg
    return nota, extras
