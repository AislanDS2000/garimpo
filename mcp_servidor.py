"""Code Agente (MCP): o Claude (Code, Desktop, app do celular) e o Codex/ChatGPT pesquisam pelo Raspberry.

A IA da conversa decide O QUE buscar e analisa o resultado; o Raspberry só faz o trabalho braçal:
coleta nas fontes abertas, junta repetidas, faz a triagem com o Jev e lê as melhores matérias.

Protocolo: MCP "Streamable HTTP" (JSON-RPC por POST, respostas em JSON), só com a biblioteca padrão.
Endereço: http(s)://<raspberry>/mcp/<segredo>  — o segredo (longo, aleatório) fica em
~/.config/viko/mcp_segredo e é o que protege o acesso quando o endereço é público (Tailscale Funnel).

Ferramentas (só pesquisam e devolvem dados; não mexem em nada do Raspberry):
  agente_fontes      quais fontes existem, o que cada uma é boa em achar, e o que está ligado
  agente_pesquisar   começa uma pesquisa (a IA passa os termos de cada fonte); devolve o número dela
  agente_andamento   como está (pode esperar até 50 s pela conclusão)
  agente_resultado   os melhores itens, já triados e com o texto lido; depois apaga tudo do Raspberry
"""
import hmac
import json
import os
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORTA_MCP = int(os.environ.get("AGENTE_MCP_PORTA", "8765"))
ARQ_SEGREDO = os.path.expanduser("~/.config/viko/mcp_segredo")
VERSOES = ("2025-06-18", "2025-03-26", "2024-11-05")

INSTRUCOES = (
    "Code Agente é um pesquisador que roda num Raspberry Pi do usuário. Use quando a conversa "
    "precisar de dados de fora: tendências, opinião real de pessoas, concorrentes, mercado, avaliações de apps. "
    "Antes da primeira pesquisa da conversa, leia agente_guia (como transformar a pergunta simples num "
    "plano com critérios, temas e perguntas para o Jev). "
    "Fluxo: (1) agente_fontes para ver o que existe; (2) agente_pesquisar com a pergunta e termos curtos para cada "
    "fonte que fizer sentido (português e inglês nas notícias); (3) agente_andamento com esperar=50 até a etapa "
    "'pronto' (leva de 30 s a 2 minutos); (4) agente_resultado: vêm título, resumo, link e nota de cada item; abra você "
    "mesmo os links que valerem a leitura completa, analise e cite os links. Leia o campo 'cobertura': se vier "
    "'fraca', não tire conclusão só com isso; complete com a sua busca na web ou rode outra pesquisa. "
    "Para tirar o máximo do Jev, mande em agente_pesquisar 2 a 4 'criterios' do que importa nessa pergunta "
    "e, quando a pergunta for sobre motivos, tipos ou categorias, 'temas' para agrupar (o resultado vem contado "
    "por tema em 'por_tema'). "
    "Instagram, X e TikTok não passam pelo Raspberry: quando a conversa precisar deles, busque você mesmo na web "
    "(ex.: site:instagram.com/reel tema). "
    "O Raspberry não guarda nada: depois do agente_resultado os dados são apagados.")


def ler_segredo():
    if not os.path.exists(ARQ_SEGREDO):
        os.makedirs(os.path.dirname(ARQ_SEGREDO), exist_ok=True)
        with open(os.open(ARQ_SEGREDO, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(32))
    with open(ARQ_SEGREDO) as f:
        return f.read().strip()


def _ferramentas(s):
    """Definições das ferramentas (s = módulo servico, para listar tipos e sites)."""
    lista_termos = {"type": "array", "items": {"type": "string"}}
    return [
        {"name": "agente_guia",
         "description": ("LEIA ANTES da primeira pesquisa da conversa: o guia (agente.md) de como transformar a "
                         "pergunta simples do usuário num plano afiado, com critérios, temas e perguntas para o Jev."),
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "agente_fontes",
         "description": "Lista as fontes de pesquisa do Code Agente, para que cada uma serve e quais estão ligadas.",
         "inputSchema": {"type": "object", "properties": {}}},
        {"name": "agente_pesquisar",
         "description": ("Começa uma pesquisa no Raspberry e devolve o id. Passe a pergunta exata e termos CURTOS "
                         "por fonte (só as fontes que fazem sentido para o assunto). Depois use agente_andamento."),
         "inputSchema": {"type": "object", "required": ["pergunta"], "properties": {
             "pergunta": {"type": "string", "description": "A pergunta que a pesquisa deve ajudar a responder."},
             "objetivo": {"type": "string", "description": "Uma frase com o que descobrir (opcional)."},
             "tipo": {"type": "string", "enum": list(s.pj.TIPOS),
                      "description": "Muda as perguntas da triagem: tendencias, opiniao, pessoas, concorrentes, "
                                     "negocio ou geral."},
             "noticias": {**lista_termos, "description": "2 a 4 termos para notícias (pt e/ou en). Busca primeiro na "
                          "imprensa de referência (Valor, InfoMoney, Exame, Reuters, NYT, FT...) e em dados "
                          "oficiais (IBGE, Sebrae, FGV, Banco Central), depois na web em geral."},
             "hackernews": {**lista_termos, "description": "0 a 3 termos em inglês (tecnologia, startups, trabalho)."},
             "gdelt": {**lista_termos, "description": "0 a 3 termos em inglês: notícias do mundo inteiro (GDELT)."},
             "arxiv": {**lista_termos, "description": "0 a 2 termos em inglês: artigos científicos (arXiv)."},
             "wikipedia": {**lista_termos, "description": "0 a 2 termos: contexto do assunto (Wikipedia pt e en)."},
             "stackexchange": {"type": "array", "description": "0 a 2 buscas em inglês com o site certo.",
                               "items": {"type": "object", "required": ["site", "termo"], "properties": {
                                   "site": {"type": "string", "enum": list(s.fontes.SITES_STACKEXCHANGE)},
                                   "termo": {"type": "string"}}}},
             "appstore": {**lista_termos, "description": "0 a 3 nomes de apps para ler as avaliações."},
             "reddit": {**lista_termos, "description": "0 a 3 termos em inglês (só funciona com a chave do Reddit)."},
             "criterios": {**lista_termos, "description": "0 a 4 critérios do que torna um item útil PARA ESTA "
                           "pergunta, em frases curtas (ex.: 'fala de pequenas empresas no Brasil', 'traz dado de "
                           "2025 ou 2026', 'é relato de quem usa, não de quem vende'). O Jev avalia cada item "
                           "contra eles."},
             "temas": {**lista_termos, "description": "0 a 8 temas para agrupar os itens, no formato 'nome: o que "
                       "é' (ex.: 'custo: o preço é o obstáculo', 'nao_sabe_usar: não sabe aplicar no negócio'). "
                       "O resultado vem contado por tema. Use quando a pergunta pede 'quais são os motivos/tipos'."},
             "perguntas_jev": {"type": "array", "description": "0 a 5 perguntas sim/não escritas por você para "
                               "esta pesquisa (substituem as genéricas do tipo). Veja as regras em agente_guia.",
                               "items": {"type": "object", "required": ["pergunta"], "properties": {
                                   "nome": {"type": "string"}, "pergunta": {"type": "string"},
                                   "sim": {"type": "string"}, "nao": {"type": "string"},
                                   "peso": {"type": "number", "minimum": 0.5, "maximum": 3}}}},
             "youtube": {**lista_termos, "description": "0 a 3 termos em português: vídeos do Brasil com os "
                                                        "comentários mais relevantes (voz do público)."},
         }}},
        {"name": "agente_andamento",
         "description": "Mostra a etapa da pesquisa. Com esperar (até 50 s), espera ficar pronta antes de responder.",
         "inputSchema": {"type": "object", "required": ["id"], "properties": {
             "id": {"type": "integer"}, "esperar": {"type": "integer", "minimum": 0, "maximum": 50}}}},
        {"name": "agente_resultado",
         "description": ("Devolve os melhores itens (nota do Jev, fonte, data, link, resumo e o texto lido ou os "
                         "comentários) e números da pesquisa. Depois APAGA tudo do Raspberry, salvo manter=true."),
         "inputSchema": {"type": "object", "required": ["id"], "properties": {
             "id": {"type": "integer"}, "quantos": {"type": "integer", "minimum": 1, "maximum": 60},
             "manter": {"type": "boolean"}}}},
    ]


BOM = 3.0          # nota a partir da qual um item conta como "bom" (escala com critérios e força da evidência)
VOZES = ("Reddit", "Hacker News", "Stack Exchange", "App Store", "YouTube", "Instagram", "X (Twitter)")


def planejar_sozinho(pergunta, s):
    """Quando a pergunta chega sem plano, o Gemini leve monta as buscas (curtas, por fonte)."""
    reserva = {"noticias": [pergunta[:80]]}
    try:
        import ia
        esquema = {"type": "object", "properties": {
            "tipo": {"type": "string", "enum": list(s.pj.TIPOS)},
            "noticias": {"type": "array", "items": {"type": "string"}},
            "hackernews": {"type": "array", "items": {"type": "string"}},
            "youtube": {"type": "array", "items": {"type": "string"}},
            "gdelt": {"type": "array", "items": {"type": "string"}},
            "arxiv": {"type": "array", "items": {"type": "string"}},
            "wikipedia": {"type": "array", "items": {"type": "string"}},
            "temas": {"type": "array", "items": {"type": "string"}}},
            "required": ["tipo", "noticias", "hackernews", "youtube", "gdelt", "arxiv", "wikipedia", "temas"]}
        r = ia.Gemini().json(
            "Hoje e " + time.strftime("%d/%m/%Y") + " (use este ano e o proximo nos termos com data, nunca anos passados). "
            "Monte buscas para esta pesquisa, cobrindo o maximo de angulos (Brasil e mundo). Regras: termos "
            "CURTOS (2 a 6 palavras), como alguem digitaria num buscador; 'noticias': 6 termos, cada um num "
            "angulo diferente, metade em ingles se o assunto e global (noticias internacionais, relatorios, "
            "artigos, analises); 'hackernews': 4 termos em ingles; 'youtube': 3 termos misturando "
            "documentario, palestra/entrevista e analise; 'gdelt': 3 termos em ingles de 2 a 4 palavras (noticias do mundo todo); 'arxiv': 0 a 2 termos tecnicos em ingles, so se o assunto tem pesquisa cientifica; 'wikipedia': 1 a 2 nomes de assunto (como titulo de verbete); 'temas': 3 a 6 aspectos que a pergunta quer cobrir; "
            "'tipo': o tipo que melhor descreve a pesquisa.\n\nPergunta: " + pergunta, esquema,
            temperatura=0.2, max_tokens=1500)
        def limpo(v, n, t):
            return [str(x).strip()[:t] for x in (v or []) if str(x).strip()][:n]
        plano = {"noticias": limpo(r.get("noticias"), 6, 80), "hackernews": limpo(r.get("hackernews"), 4, 80),
                 "youtube": limpo(r.get("youtube"), 3, 80), "temas": limpo(r.get("temas"), 6, 200),
                 "gdelt": limpo(r.get("gdelt"), 3, 80), "arxiv": limpo(r.get("arxiv"), 2, 80),
                 "wikipedia": limpo(r.get("wikipedia"), 2, 80)}
        if r.get("tipo") in s.pj.TIPOS:
            plano["tipo"] = r["tipo"]
        return plano if plano["noticias"] else reserva
    except Exception as e:
        print("plano automatico falhou:", e)
        return reserva


def avaliar_cobertura(itens, plano):
    """Diz à IA se a pesquisa é forte o bastante para decidir, ou o que falta (sem IA: regras simples)."""
    melhor = max((i["nota"] for i in itens), default=0)
    bons = [i for i in itens if i["nota"] >= BOM]
    abriveis = [i for i in bons if i.get("abre", True)]
    vozes = [i for i in bons if i["fonte"].startswith(VOZES)          # fórum, comentários, avaliações...
             or (i.get("segunda_opiniao") or {}).get("relato_em_primeira_pessoa")]   # ...ou relato real (Decision)
    confiaveis = [i for i in bons if i.get("qualidade", "").startswith(("dado oficial", "imprensa de referência"))]
    com_fonte = [i for i in bons if i.get("evidencia", "0")[0] in "34"]
    pagos = [i for i in itens[:10] if i.get("qualidade", "").startswith("conteúdo pago")]
    faltas = []
    if not confiaveis:
        faltas.append("nenhum item bom vem de dado oficial ou imprensa de referência")
    if len(pagos) >= 3:
        faltas.append(f"{len(pagos)} dos 10 primeiros são conteúdo pago ou press release")
    if melhor < BOM + 1:
        faltas.append(f"a melhor nota foi {melhor:.1f}/10: nenhum item responde bem à pergunta")
    if len(abriveis) < 4:
        faltas.append(f"só {len(abriveis)} itens bons têm link que abre")
    if plano.get("tipo") in ("opiniao", "pessoas", "tendencias") and len(vozes) < 3:
        faltas.append(f"só {len(vozes)} itens bons são de pessoas falando (fórum, comentários, avaliações)")
    nivel = "fraca" if len(faltas) >= 2 or melhor < BOM else ("media" if faltas else "forte")
    o_que_fazer = {
        "forte": "dá para analisar; confira os números nas fontes originais antes de decidir.",
        "media": "analise, mas diga ao usuário o que falta e complete com a sua busca na web.",
        "fraca": ("NÃO conclua só com isto: procure a fonte original (pesquisa, relatório) com a sua busca na "
                  "web, ou rode outra pesquisa com termos diferentes ou outras fontes (YouTube, Reddit, App Store)."),
    }[nivel]
    return {"nivel": nivel, "melhor_nota": round(melhor, 2), "itens_bons": len(bons),
            "bons_que_abrem": len(abriveis), "vozes_reais": len(vozes), "de_fonte_confiavel": len(confiaveis),
            "com_dado_de_fonte_citada": len(com_fonte),
            "faltas": faltas,
            "o_que_fazer": o_que_fazer}


def busque_voce(plano, cobertura, reddit_ligado):
    """O que o Raspberry NÃO consultou nesta missão, com as buscas prontas para a IA da conversa fazer.
    Assim a IA não depende de lembrar: o aviso vem em todo resultado."""
    termos = [t for t in (plano.get("noticias") or []) if t][:2] or [plano.get("objetivo") or ""]
    ingles = [t for t in (plano.get("reddit") or plano.get("hackernews") or []) if t][:2]
    fora = []
    if not reddit_ligado or not plano.get("reddit"):
        fora.append({"fonte": "Reddit", "por_que": "falta a chave do Reddit no Raspberry" if not reddit_ligado
                     else "esta missão não pediu Reddit",
                     "buscas": [f"site:reddit.com {t}" for t in (ingles or termos)]})
    fora.append({"fonte": "X (Twitter)", "por_que": "não passa pelo Raspberry (API paga)",
                 "buscas": [f"site:x.com {t}" for t in termos]})
    if plano.get("tipo") in ("opiniao", "pessoas", "tendencias"):
        fora.append({"fonte": "Instagram e TikTok", "por_que": "não passam pelo Raspberry",
                     "buscas": [f"site:instagram.com/reel {termos[0]}", f"site:tiktok.com {termos[0]}"]})
    fora.append({"fonte": "Web aberta (sua busca)", "por_que": "artigos, relatórios e sites que as fontes "
                 "do Raspberry não pegam", "buscas": termos})
    obrigatorio = True        # combinado com o usuário: a IA da conversa completa SEMPRE com a própria busca
    return {"obrigatorio": obrigatorio, "fontes_de_fora": fora,
            "instrucao": "ANTES de concluir, faça estas buscas na web e junte o que achar à análise, citando os links."}


def quem(texto):
    """'codex' para Codex/ChatGPT/OpenAI; o resto (Claude Code, Claude.ai, Claude Desktop) é 'claude'."""
    texto = (texto or "").lower()
    return "codex" if any(p in texto for p in ("codex", "openai", "chatgpt", "gpt")) else "claude"


GUIA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "AGENTE.md")


def _chamar(s, nome, args, cliente="claude"):
    if nome == "agente_guia":
        with open(GUIA, encoding="utf-8") as f:
            return {"guia": f.read()}
    if nome == "agente_fontes":
        saude = s.saude()
        return {"fontes": {
                    "noticias": ("imprensa de referência e dados oficiais primeiro, depois Bing e Google Notícias. "
                                 "Cada item vem com 'qualidade' (dado oficial, imprensa de referência, comum ou "
                                 "conteúdo pago); conteúdo pago e press release perdem nota."),
                    "hackernews": "Hacker News: discussões de tecnologia/startups/trabalho, com os comentários.",
                    "gdelt": "GDELT: notícias do mundo inteiro, 100+ idiomas (termos em inglês).",
                    "arxiv": "arXiv: artigos científicos (termos técnicos em inglês).",
                    "wikipedia": "Wikipedia pt e en: contexto e linha do tempo do assunto.",
                    "stackexchange": {"para": "perguntas e respostas reais, por votos",
                                      "sites": list(s.fontes.SITES_STACKEXCHANGE)},
                    "appstore": "avaliações recentes da App Store (Brasil) de um app: elogios e reclamações.",
                    "reddit": "discussões e comentários reais" + ("" if saude.get("reddit") else
                                                                  " — DESLIGADO (falta a chave do Reddit)"),
                    "youtube": "vídeos do Brasil + comentários mais relevantes" + (
                        "" if saude.get("youtube") else " — DESLIGADO (falta a chave do YouTube)"),
                    "instagram_x_tiktok": "não passam pelo Raspberry: busque você mesmo na web "
                                          "(ex.: site:instagram.com/reel tema) e junte à análise"},
                "triagem": "Jev (TypeSafe)" if saude.get("jev") else "simples, sem IA (falta a chave do Jev)",
                "segunda_opiniao": "Gemini Decision 2 nos melhores itens" if saude.get("decision") else "desligada",
                "tipos": list(s.pj.TIPOS),
                "raspberry": {k: saude.get(k) for k in ("temp", "memoria_livre_mb", "modo", "fila")}}
    if nome == "agente_pesquisar":
        pergunta = str(args.get("pergunta", "")).strip()[:1000]
        if len(pergunta) < 4:
            raise ValueError("falta a pergunta")
        plano = {"objetivo": str(args.get("objetivo") or pergunta)[:500],
                 "tipo": args.get("tipo") if args.get("tipo") in s.pj.TIPOS else "geral",
                 "noticias": [str(t)[:80] for t in args.get("noticias") or []][:6],
                 "hackernews": [str(t)[:80] for t in args.get("hackernews") or []][:4],
                 "gdelt": [str(t)[:80] for t in args.get("gdelt") or []][:4],
                 "arxiv": [str(t)[:80] for t in args.get("arxiv") or []][:3],
                 "wikipedia": [str(t)[:80] for t in args.get("wikipedia") or []][:3],
                 "stackexchange": [{"site": str(b.get("site")), "termo": str(b.get("termo"))[:80]}
                                   for b in args.get("stackexchange") or [] if isinstance(b, dict)][:3],
                 "appstore": [str(t)[:60] for t in args.get("appstore") or []][:3],
                 "reddit": [str(t)[:80] for t in args.get("reddit") or []][:4],
                 "youtube": [str(t)[:80] for t in args.get("youtube") or []][:3],
                 "criterios": [str(t)[:200] for t in args.get("criterios") or [] if str(t).strip()][:4],
                 "temas": [str(t)[:200] for t in args.get("temas") or [] if str(t).strip()][:8],
                 "perguntas_jev": [p for p in args.get("perguntas_jev") or [] if isinstance(p, dict)][:5],
                 "instagram": [str(t)[:60] for t in args.get("instagram") or []][:3],
                 "x": [str(t)[:120] for t in args.get("x") or []][:2]}
        if not any(plano[k] for k in ("noticias", "hackernews", "gdelt", "arxiv", "wikipedia", "stackexchange", "appstore", "reddit",
                                      "youtube", "instagram", "x")):
            plano.update(planejar_sozinho(pergunta, s))
            plano["plano_automatico"] = True
        plano["cliente"] = cliente                      # a telinha mostra o mascote de quem pediu
        pid = s.criar_pesquisa(pergunta, plano=plano)
        na_frente = s.sql("SELECT COUNT(*) FROM pesquisas WHERE etapa NOT IN ('pronto','erro','cancelada') "
                          "AND id < ?", pid)[0][0]
        return {"id": pid, "na_frente": na_frente,
                "proximo": "chame agente_andamento com esperar=50 até a etapa ser 'pronto' (30 s a 2 minutos)"}
    if nome == "agente_andamento":
        pid, fim = int(args["id"]), time.time() + min(50, max(0, int(args.get("esperar") or 0)))
        while True:
            linha = s.sql("SELECT id, etapa, progresso, erro, criado, n_itens FROM pesquisas WHERE id=?", pid)
            if not linha:
                return {"id": pid, "etapa": "nao_encontrada",
                        "nota": "já foi entregue e apagada, ou o id está errado"}
            l = dict(linha[0])
            if l["etapa"] in ("pronto", "erro", "cancelada") or time.time() >= fim:
                return {**l, "segundos": round(time.time() - (l["criado"] or time.time())),
                        "proximo": "agente_resultado" if l["etapa"] == "pronto" else "agente_andamento"}
            time.sleep(2)
    if nome == "agente_resultado":
        pid = int(args["id"])
        linha = s.sql("SELECT * FROM pesquisas WHERE id=?", pid)
        if not linha:
            raise ValueError("pesquisa não encontrada (já entregue e apagada?)")
        linha = linha[0]
        if linha["etapa"] != "pronto":
            raise ValueError(f"ainda não está pronta (etapa: {linha['etapa']}); use agente_andamento")
        itens = s.melhores_itens(pid, int(args.get("quantos") or 25))
        plano = json.loads(linha["plano"] or "{}")
        cobertura = avaliar_cobertura(itens, plano)
        fora = busque_voce(plano, cobertura, s.fontes.reddit_ligado())
        agrupado = s.por_tema(pid, plano.get("temas"))
        resposta = {"pergunta": linha["pedido"], "plano": json.loads(linha["plano"] or "{}"),
                    "numeros": json.loads(linha["numeros"] or "{}"), "coletados": linha["n_itens"],
                    "cobertura": cobertura, "busque_voce": fora, **({"por_tema": agrupado} if agrupado else {}), "itens": itens,
                    "como_ler": "nota 0-10 da triagem (já com peso de idade, repetição e qualidade da fonte); 'evidencia' vai de 0 "
                                "(opinião solta) a 4 (pesquisa ou dado oficial original); 'criterios_atendidos' "
                                "e 'tema' vêm dos critérios e temas que você mandou. 'segunda_opiniao' vem do Gemini Decision 2, "
                                "que confere os melhores itens sem ver a pergunta (tom, relato em primeira pessoa, "
                                "fato concreto, propaganda); 'confira' marca onde ele e o Jev discordam. O Raspberry só tria, não "
                                "abre as páginas: se precisar do texto inteiro de algum item, abra o link você "
                                "mesmo (os mais bem avaliados primeiro). Cite os links na análise."}
        if not args.get("manter"):
            s.esquecer(pid)
            resposta["apagado_do_raspberry"] = True
        return resposta
    raise ValueError(f"ferramenta desconhecida: {nome}")


def criar_servidor(s):
    segredo = ler_segredo()
    caminho_certo = "/mcp/" + segredo

    class MCP(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _enviar(self, codigo, corpo=None, extra=None):
            dados = b"" if corpo is None else json.dumps(corpo, ensure_ascii=False).encode("utf-8")
            self.send_response(codigo)
            if corpo is not None:
                self.send_header("Content-Type", "application/json; charset=utf-8")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(dados)))
            self.end_headers()
            self.wfile.write(dados)

        def _autorizado(self):
            caminho = self.path.split("?")[0].rstrip("/")
            return hmac.compare_digest(caminho, caminho_certo)

        def do_GET(self):
            if not self._autorizado():
                return self._enviar(404, {"erro": "não encontrado"})
            self._enviar(405, {"erro": "use POST (MCP Streamable HTTP, sem SSE)"}, {"Allow": "POST"})

        def do_DELETE(self):
            self._enviar(405 if self._autorizado() else 404)

        def do_POST(self):
            # lê o corpo sempre: se sobrar na conexão (o Funnel reaproveita), o próximo pedido chega corrompido
            try:
                corpo = self.rfile.read(min(int(self.headers.get("Content-Length", 0) or 0), 1_000_000))
            except ValueError:
                corpo, self.close_connection = b"", True
            if not self._autorizado():
                return self._enviar(404, {"erro": "não encontrado"})
            try:
                pedido = json.loads(corpo or b"null")
            except ValueError:
                return self._enviar(400, {"jsonrpc": "2.0", "id": None,
                                          "error": {"code": -32700, "message": "JSON inválido"}})
            lote = pedido if isinstance(pedido, list) else [pedido]
            # Quem é o cliente: no initialize vem o nome (clientInfo); depois ele volta no Mcp-Session-Id
            sessao = self.headers.get("Mcp-Session-Id") or ""
            self.cliente = sessao.split("-")[0] if sessao.startswith(("claude-", "codex-")) else \
                quem(self.headers.get("User-Agent"))
            extra = None
            for m in lote:
                if isinstance(m, dict) and m.get("method") == "initialize":
                    info = (m.get("params") or {}).get("clientInfo") or {}
                    self.cliente = quem(f"{info.get('name', '')} {info.get('title', '')} "
                                        f"{self.headers.get('User-Agent', '')}")
                    extra = {"Mcp-Session-Id": f"{self.cliente}-{secrets.token_hex(8)}"}
            respostas = [r for r in (self._responder(m) for m in lote) if r is not None]
            if not respostas:
                return self._enviar(202, None, extra)
            self._enviar(200, respostas if isinstance(pedido, list) else respostas[0], extra)

        def _responder(self, m):
            if not isinstance(m, dict) or "method" not in m:
                return None if isinstance(m, dict) else {"jsonrpc": "2.0", "id": None,
                                                         "error": {"code": -32600, "message": "pedido inválido"}}
            metodo, mid, params = m["method"], m.get("id"), m.get("params") or {}
            if mid is None:                       # notificação (ex.: notifications/initialized): sem resposta
                return None
            try:
                if metodo == "initialize":
                    versao = params.get("protocolVersion")
                    resultado = {"protocolVersion": versao if versao in VERSOES else VERSOES[0],
                                 "capabilities": {"tools": {"listChanged": False}},
                                 "serverInfo": {"name": "code-agente", "title": "Code Agente · pesquisador", "version": "2.1"},
                                 "instructions": INSTRUCOES}
                elif metodo == "ping":
                    resultado = {}
                elif metodo == "tools/list":
                    resultado = {"tools": _ferramentas(s)}
                elif metodo == "tools/call":
                    try:
                        dados = _chamar(s, params.get("name"), params.get("arguments") or {},
                                        getattr(self, "cliente", "claude"))
                        texto, erro = json.dumps(dados, ensure_ascii=False), False
                    except Exception as e:             # erro da ferramenta: a IA vê a mensagem e se ajusta
                        texto, erro = f"Erro: {e}", True
                    resultado = {"content": [{"type": "text", "text": texto}], "isError": erro}
                else:
                    return {"jsonrpc": "2.0", "id": mid,
                            "error": {"code": -32601, "message": f"método não suportado: {metodo}"}}
                return {"jsonrpc": "2.0", "id": mid, "result": resultado}
            except Exception as e:
                return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer(("0.0.0.0", PORTA_MCP), MCP), segredo
