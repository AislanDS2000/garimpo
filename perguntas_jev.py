"""Triagem com o Jev: TODAS as perguntas, critérios e pesos ficam aqui (para revisar e ajustar fácil).

Seguindo o guia da TypeSafe: o Jev só faz julgamentos pequenos, e a nota de cada item é decidida AQUI
no código, com pesos visíveis. Num único pedido por item (o texto do item é lido e cobrado uma vez só):

  sobre_o_tema    noul    portão: < 0,3 descarta · 0,3 a 0,7 entra com metade da nota · > 0,7 nota cheia
  responde        noul    o item ajuda a responder a pergunta exata?
  forca           score   força da evidência, 0 a 4 (opinião solta ... pesquisa ou dado oficial original)
  <do tipo>       noul    1 a 3 perguntas que mudam com o TIPO da pesquisa (abaixo), OU até 5 perguntas
                          escritas pela própria IA da conversa para esta pesquisa (perguntas_jev)
  crit_1..4       noul    critérios que a IA da conversa mandou para ESTA pesquisa (opcional)
  tema + algum    choice  em qual tema o item se encaixa (temas mandados pela IA, opcional), e um noul
                          separado dizendo se ele fala de algum deles (o choice sempre escolhe um)

Tipos: tendencias, opiniao, pessoas, concorrentes, negocio, geral.

Estado enviado ao Jev (campos com nome):
  {"pedido": "<pergunta>", "pesquisa": "<objetivo>",
   "item": {"fonte", "titulo", "resumo", "data", "numeros"?}}
"""
import json
import math
import random
import re
import unicodedata

MODELO = "jev-1.14.0"         # versão fixa: "jev-latest" muda sozinho e mexe nas notas sem aviso
LIMIAR_SIM, LIMIAR_NAO = 0.7, 0.3
BASE = 1.0                    # nota mínima de um item que é do tema
PESO_RESPONDE = 2.0
PESO_FORCA = 2.5              # força da evidência (score 0 a 4 vira 0 a 2,5)
PESO_CRITERIO = 1.5           # cada critério da própria pesquisa
PESO_TRACAO = 1.0             # votos, comentários e pontos que a própria fonte mostra
MAX_CRITERIOS, MAX_TEMAS, MAX_PROPRIAS = 4, 8, 5


def _noul(pergunta, sim, nao):
    return {"type": "noul", "instructions": pergunta, "criteria": {"true": sim, "false": nao}}


FIXAS = {
    "sobre_o_tema": _noul("Is `item` about the subject described in `pesquisa`?",
                          "The item discusses the subject of the research directly.",
                          "The item is about a different subject that only shares a few words with the research."),
    "responde": _noul("Does `item` help answer the question in `pedido`?",
                      "The item gives facts, examples or opinions that someone could use to answer `pedido`.",
                      "The item is related to the topic but does not help answer `pedido`."),
    "forca": {"type": "score", "instructions": "How strong is the evidence behind the main claim of `item`?",
              "criteria": ["The main claim is an opinion, a tip or a prediction by the writer, with no data behind it.",
                           "The main claim is a personal experience that the writer or a quoted person lived through.",
                           "The item gives specific numbers or facts but does not say where they come from.",
                           "The item reports numbers or facts from a named outside source, such as a company, a research "
                           "firm or a report it cites. A forecast credited to a named firm counts here.",
                           "The item is the original study, survey or official statistic, published by the "
                           "organization that produced the data."]},
}
NIVEIS_FORCA = ("opinião solta", "relato de experiência", "número sem origem", "número com fonte citada",
                "pesquisa ou dado oficial original")

_CASO = _noul("Does `item` name a specific product, brand, post, campaign or company that did well?",
              "The item names a specific example that succeeded, such as a best-selling piece or a viral post.",
              "The item talks in general terms without a named example of success.")

# tipo -> {pergunta: (definição, peso)}. Números e fonte agora ficam na "forca" (vale para todos os tipos).
POR_TIPO = {
    "tendencias": {
        "caso_concreto": (_CASO, 2.0),
        "tendencia": (_noul("Does `item` describe something that is becoming more popular or is new?",
                            "The item describes a style, product, behavior or model that is growing or newly launched.",
                            "The item describes something stable, declining, or unrelated to change over time."), 2.0),
    },
    "opiniao": {
        "relato_real": (_noul("Is `item` a first-hand opinion or experience from a customer, user or worker?",
                              "The item is written by, or directly quotes, someone describing their own experience.",
                              "The item is a press release, an ad or an outside summary with no first-hand voice."), 2.5),
        "dor_ou_desejo": (_noul("Does `item` describe a concrete problem, complaint or wish that people have?",
                                "The item names something people struggle with, dislike or wish existed.",
                                "The item describes things without any problem, complaint or wish."), 2.0),
    },
    "pessoas": {
        "motivacao": (_noul("Does `item` explain what makes people want to join, stay at or leave a job or a city?",
                            "The item names reasons such as pay, flexibility, career growth, quality of life or culture.",
                            "The item talks about jobs or workers without saying what motivates them."), 2.5),
        "dado_local": (_noul("Does `item` give facts about jobs, salaries or workers in a specific city or region?",
                             "The item mentions a specific place together with job openings, salaries or workforce data.",
                             "The item is about jobs or workers in general, with no specific place."), 1.5),
        "caso_concreto": (_noul("Does `item` name a company or initiative that managed to attract or keep people?",
                                "The item names a company, city or program and what it did to attract or retain people.",
                                "The item has no named example of attracting or retaining people."), 1.5),
    },
    "concorrentes": {
        "empresa_nomeada": (_noul("Does `item` name a specific company and what it is doing?",
                                  "The item names a company and describes an action, product or result of it.",
                                  "The item talks about the market in general without naming a company."), 2.0),
        "estrategia": (_noul("Does `item` describe a strategy or decision a company made, such as pricing, a launch "
                             "or a campaign?", "The item explains a concrete move a company made.",
                             "The item does not describe any concrete company move."), 2.0),
    },
    "negocio": {
        "modelo": (_noul("Does `item` explain how a business makes money or wins customers?",
                         "The item explains pricing, revenue sources, sales channels or how customers are acquired.",
                         "The item does not explain how the business earns money or gets customers."), 2.5),
        "caso_concreto": (_CASO, 1.5),
    },
    "geral": {
        "caso_concreto": (_CASO, 2.0),
    },
}
TIPOS = tuple(POR_TIPO)


def _nome(texto):
    """'Não sabe usar: falta de conhecimento' -> 'nao_sabe_usar' (o nome da opção vai para o Jev)."""
    curto = texto.split(":", 1)[0]
    curto = unicodedata.normalize("NFKD", curto).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", curto).strip("_")[:40] or "tema"


def preparar_temas(temas):
    """Lista de textos da IA -> {nome: descrição}, sem nomes repetidos."""
    saida = {}
    for t in (temas or [])[:MAX_TEMAS]:
        t = str(t).strip()
        if not t:
            continue
        nome = _nome(t)
        while nome in saida:
            nome += "_"
        saida[nome] = t
    return saida


def preparar_proprias(lista):
    """Perguntas escritas pela IA da conversa: [{nome, pergunta, sim, nao, peso}] -> {nome: (definição, peso)}.
    Viram nouls; o peso vai de 0,5 a 3. Inválidas são ignoradas (o núcleo fixo continua valendo)."""
    saida = {}
    for p in (lista or [])[:MAX_PROPRIAS]:
        if not isinstance(p, dict) or not str(p.get("pergunta", "")).strip():
            continue
        nome = "ia_" + _nome(str(p.get("nome") or p["pergunta"]))[:30]
        while nome in saida or nome in FIXAS:
            nome += "_"
        try:
            peso = min(3.0, max(0.5, float(p.get("peso", 2))))
        except (TypeError, ValueError):
            peso = 2.0
        sim = str(p.get("sim") or "The statement in the question is clearly true for the item.")[:300]
        nao = str(p.get("nao") or "The item is on the topic but the statement is not true for it.")[:300]
        saida[nome] = (_noul(str(p["pergunta"])[:400], sim, nao), peso)
    return saida


def _especificas(tipo, proprias=None):
    """As perguntas da IA, quando vêm, substituem as genéricas do tipo."""
    return proprias if proprias else POR_TIPO.get(tipo, POR_TIPO["geral"])


def perguntas(tipo, criterios=(), temas=None, proprias=None, sem_pesquisa=False):
    """Todas as perguntas de um item num pedido só."""
    especificas = _especificas(tipo, proprias)
    q = {**FIXAS, **{nome: definicao for nome, (definicao, _) in especificas.items()}}
    if sem_pesquisa:
        q = json.loads(json.dumps(q).replace("`pesquisa`", "`pedido`"))
    for k, c in enumerate(list(criterios or [])[:MAX_CRITERIOS], 1):
        q[f"crit_{k}"] = _noul(f"Does `item` meet this requirement of the researcher: \"{c}\"?",
                               "The item clearly meets the requirement.",
                               "The item is on the topic but does not meet this specific requirement.")
    if temas:
        lista = "; ".join(temas.values())
        q["algum_tema"] = _noul(f"Does `item` talk about at least one of these themes: {lista}?",
                                "The item discusses one or more of these themes.",
                                "The item is about the research subject but none of these themes.")
        q["tema"] = {"type": "choice", "instructions": "Which of these themes does `item` talk about the most?",
                     "criteria": dict(random.sample(list(temas.items()), len(temas)))}
        # o Jev tende a escolher a primeira opção: a ordem sorteada tira a vantagem do 1º tema da lista
    return q


def _norm(t):
    return re.sub(r"\s+", " ", str(t or "")).strip().lower()


def estado(pedido, objetivo, item, metricas):
    """O que o Jev vê: a pergunta, o objetivo e o item em campos com nome."""
    metricas = {k: v for k, v in metricas.items() if not k.startswith("_")}
    base = {"pedido": pedido}
    if _norm(objetivo) and _norm(objetivo) != _norm(pedido):     # campo repetido piora a precisão do Jev
        base["pesquisa"] = objetivo
    return {**base,
            "item": {"fonte": item["fonte"], "titulo": item["titulo"],
                     **({"resumo": item["texto"][:1500]} if (item["texto"] or "").strip() else {}),
                     "data": item["data"] or "desconhecida", **({"numeros": metricas} if metricas else {})}}


def tracao(metricas):
    """0 a 1 a partir dos números que a própria fonte dá (sem IA)."""
    total = sum(max(0.0, float(v)) for k, v in metricas.items() if k in ("pontos", "votos", "comentarios"))
    return min(1.0, math.log10(1 + total) / 3)          # ~1000 interações = 1


def nota(respostas, metricas, tipo, n_criterios=0, proprias=None):
    """Tabela de decisão: portão do tema, depois os pesos (0 a 10)."""
    tema = respostas["sobre_o_tema"]
    if tema < LIMIAR_NAO:
        return 0.0
    especificas = _especificas(tipo, proprias)
    forca = (respostas.get("forca") or 0) / 4
    crit = [respostas.get(f"crit_{k}", 0) for k in range(1, n_criterios + 1)]
    cheia = (BASE + PESO_RESPONDE * respostas["responde"] + PESO_FORCA * forca
             + sum(peso * respostas[nome] for nome, (_, peso) in especificas.items())
             + PESO_CRITERIO * sum(crit) + PESO_TRACAO * tracao(metricas))
    maximo = (BASE + PESO_RESPONDE + PESO_FORCA + sum(p for _, p in especificas.values())
              + PESO_CRITERIO * n_criterios + PESO_TRACAO)
    return round(10 * cheia / maximo * (1.0 if tema > LIMIAR_SIM else 0.5), 2)


def extras(respostas, criterios, temas):
    """O que vai junto com o item para a IA: força, critérios atendidos e tema."""
    forca = respostas.get("forca")
    saida = {}
    if forca is not None:
        saida["forca"] = round(forca, 2)
        if getattr(forca, "incerto", False):
            saida["forca_incerta"] = True
    if criterios:
        saida["criterios"] = [c for k, c in enumerate(list(criterios)[:MAX_CRITERIOS], 1)
                              if respostas.get(f"crit_{k}", 0) > LIMIAR_SIM]
    if temas and isinstance(respostas.get("tema"), dict):
        if respostas.get("algum_tema", 0) > 0.5:
            saida["tema"] = respostas["tema"]["choice"]
            saida["tema_certeza"] = round(respostas["tema"]["probabilities"].get(saida["tema"], 0), 2)
        else:
            saida["tema"] = None
    return saida
