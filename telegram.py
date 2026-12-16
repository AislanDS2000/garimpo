"""Robô do Telegram: você pede a pesquisa numa mensagem e o relatório chega no chat.

  - qualquer texto      vira uma pesquisa ("Missão #N aceita!")
  - responder a um relatório   nova pesquisa que aprofunda aquela
  - /fila   o que está rodando   ·   /lista   as últimas   ·   /ver N   reenvia o relatório N
  - /cancelar [N]   cancela a que está rodando (ou a N)   ·   /ajuda

Só o dono usa: na primeira mensagem o robô pede um código de 4 dígitos, que aparece na telinha
do Raspberry e no rodapé do app. Depois disso, mensagens de outras pessoas são ignoradas.

O Raspberry só BUSCA as mensagens (conexão de saída, "long polling"): nada fica aberto para a
internet. Os relatórios ficam no Telegram (texto + arquivo .md); no cartão do Raspberry são
apagados depois de uns dias.

Chave do robô (do @BotFather): ~/.config/assistente/telegram_token.txt (enviar-chave-telegram.ps1).
Sem a chave, o robô fica esperando e liga sozinho quando ela chegar.
"""
import html
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid

PASTA = os.path.expanduser("~/.config/assistente")
ARQ_TOKEN = os.path.join(PASTA, "telegram_token.txt")
ARQ_DONO = os.path.join(PASTA, "telegram_dono.txt")
API = "https://api.telegram.org/bot{}/{}"
NOMES_FASE = {"na fila": "NA FILA", "planejando": "1/5 PLANO", "coletando": "2/5 COLETA",
              "triando": "3/5 TRIAGEM", "escrevendo": "4/5 RELATÓRIO", "pronto": "5/5 FIM"}
AJUDA = ("🕹️ <b>GARIMPO · agente de pesquisa</b>\n\n"
         "Me mande o que pesquisar, do jeito que você falaria (pode usar o 🎤 do teclado).\n"
         "Ex.: <i>tendências de joias de prata para o Natal: o que está vendendo e ideias de post</i>\n\n"
         "Responda a um relatório meu para aprofundar aquele assunto.\n\n"
         "/fila · o que está rodando\n/lista · últimas pesquisas\n"
         "/cancelar · cancela a atual (ou /cancelar N)\n/desligar · /reiniciar · o Raspberry")
LIMITE_MSG = 3800
NOME = "garimpo"


def _ler(caminho):
    try:
        with open(caminho, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


class Robo:
    def __init__(self, s, token):
        self.s, self.token = s, token
        self.dono = _ler(ARQ_DONO)
        self.codigo, self.codigo_ate, self.erros = None, 0, 0
        self.offset = 0
        self.ultima_edicao = {}      # pesquisa -> (texto mostrado, quando)
        s.sql("CREATE TABLE IF NOT EXISTS tg_msgs (msg INTEGER PRIMARY KEY, pesquisa INTEGER)")
        # O que já tinha terminado antes do robô existir não é reenviado
        s.sql("UPDATE pesquisas SET entregue=1 WHERE etapa IN ('pronto','erro','cancelada') AND entregue=0 "
              "AND chat IS NULL")

    # ------------------------------------------------------------ chamadas à API do Telegram

    def chamar(self, metodo, tempo=30, **dados):
        pedido = urllib.request.Request(API.format(self.token, metodo), json.dumps(dados).encode(),
                                        {"Content-Type": "application/json"})
        with urllib.request.urlopen(pedido, timeout=tempo) as r:
            return json.load(r)["result"]

    def enviar(self, chat, texto, responder_a=None):
        extra = {"reply_parameters": {"message_id": responder_a, "allow_sending_without_reply": True}} \
            if responder_a else {}
        return self.chamar("sendMessage", chat_id=chat, text=texto, parse_mode="HTML",
                           link_preview_options={"is_disabled": True}, **extra)

    def enviar_arquivo(self, chat, nome, conteudo, legenda=""):
        """sendDocument (multipart feito à mão, só com a biblioteca padrão)."""
        fronteira = uuid.uuid4().hex
        partes = []
        for campo, valor in (("chat_id", str(chat)), ("caption", legenda)):
            partes.append(f'--{fronteira}\r\nContent-Disposition: form-data; name="{campo}"\r\n\r\n{valor}\r\n'.encode())
        partes.append((f'--{fronteira}\r\nContent-Disposition: form-data; name="document"; filename="{nome}"\r\n'
                       "Content-Type: text/markdown; charset=utf-8\r\n\r\n").encode() + conteudo.encode() + b"\r\n")
        partes.append(f"--{fronteira}--\r\n".encode())
        pedido = urllib.request.Request(API.format(self.token, "sendDocument"), b"".join(partes),
                                        {"Content-Type": f"multipart/form-data; boundary={fronteira}"})
        with urllib.request.urlopen(pedido, timeout=60) as r:
            return json.load(r)["result"]

    # ------------------------------------------------------------ dono (pareamento)

    def _novo_codigo(self):
        self.codigo, self.codigo_ate, self.erros = f"{secrets.randbelow(10000):04d}", time.time() + 300, 0
        self.s.AVISO_TELA.update(texto=f"CÓDIGO DO TELEGRAM: {self.codigo}", ate=self.codigo_ate)
        self.s.escrever_status()
        print(f"Telegram: código de pareamento {self.codigo}", flush=True)

    def _parear(self, chat, texto):
        texto = texto.strip()
        if self.codigo and time.time() < self.codigo_ate and self.erros < 5 and texto == self.codigo:
            os.makedirs(PASTA, exist_ok=True)
            with open(os.open(ARQ_DONO, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
                f.write(str(chat))
            self.dono, self.codigo = str(chat), None
            self.s.AVISO_TELA.update(texto="", ate=0)
            self.s.escrever_status()
            self.enviar(chat, "✅ Pareado! Agora este robô é só seu.\n\n" + AJUDA)
            return
        if self.codigo and re.fullmatch(r"\d{4}", texto):
            self.erros += 1
        if not self.codigo or time.time() > self.codigo_ate or self.erros >= 5:
            self._novo_codigo()
        self.enviar(chat, "🔒 Este robô é particular.\nMande o <b>código de 4 dígitos</b> que apareceu na "
                          "telinha do Raspberry e no rodapé do app (vale 5 minutos).")

    # ------------------------------------------------------------ mensagens recebidas

    def receber(self):
        atualizacoes = self.chamar("getUpdates", tempo=40, offset=self.offset, timeout=25,
                                   allowed_updates=["message"])
        for a in atualizacoes:
            self.offset = a["update_id"] + 1
            m = a.get("message") or {}
            chat, texto = (m.get("chat") or {}).get("id"), (m.get("text") or "").strip()
            if not chat or not texto or (m.get("chat") or {}).get("type") != "private":
                continue
            try:
                if not self.dono:
                    self._parear(chat, texto)
                elif str(chat) != self.dono:
                    continue                                     # outra pessoa: ignora
                else:
                    self._comando(chat, texto, m)
            except Exception as e:
                print("Telegram: erro ao tratar mensagem:", repr(e), flush=True)
                self.enviar(chat, "😵 Deu um erro aqui. Tenta de novo?")

    def confirmar_leitura(self):
        """Avisa o Telegram que as mensagens até aqui já foram lidas (antes de desligar)."""
        try:
            self.chamar("getUpdates", tempo=15, offset=self.offset, timeout=0)
        except Exception:
            pass

    def _comando(self, chat, texto, m):
        s = self.s
        cmd, _, resto = texto.partition(" ")
        cmd = cmd.split("@")[0].lower()
        if cmd in ("/start", "/ajuda", "/help"):
            return self.enviar(chat, AJUDA)
        if cmd in ("/fila", "/status"):
            linhas = s.sql("SELECT id, pedido, etapa, progresso FROM pesquisas WHERE etapa NOT IN "
                           "('pronto','erro','cancelada') ORDER BY id")
            saude = s.saude()
            topo = f"🌡️ {saude['temp']}°C · {saude['memoria_livre_mb']} MB livres · modo {saude['modo']}\n\n"
            if not linhas:
                return self.enviar(chat, topo + "Nenhuma missão rodando. Manda uma! 🕹️")
            return self.enviar(chat, topo + "\n\n".join(
                f"<b>#{l['id']}</b> {NOMES_FASE.get(l['etapa'], l['etapa'])}\n{html.escape(primeira_linha(l['pedido'])[:120])}\n"
                f"<i>{html.escape(l['progresso'] or '')}</i>" for l in linhas))
        if cmd == "/lista":
            linhas = s.sql("SELECT id, pedido, etapa FROM pesquisas ORDER BY id DESC LIMIT 10") + [
                r for r in s.RECENTES]
            if not linhas:
                return self.enviar(chat, "Nenhuma pesquisa desde que o Raspberry ligou. "
                                         "Os relatórios ficam só aqui no chat.")
            icone = {"pronto": "✅", "erro": "💀", "cancelada": "⛔"}
            return self.enviar(chat, "\n".join(f"{icone.get(l['etapa'], '⏳')} <b>#{l['id']}</b> "
                                               f"{html.escape(primeira_linha(l['pedido'])[:70])}" for l in linhas)
                               + "\n\nOs relatórios ficam só aqui no chat (o Raspberry apaga depois de entregar).")
        if cmd == "/ver":
            return self.enviar(chat, "Por privacidade o Raspberry não guarda os relatórios: depois de entregues, "
                                     "eles ficam só aqui no chat. Use a busca do Telegram (🔍) para achar um antigo.")
        if cmd == "/cancelar":
            alvo = resto.strip().lstrip("#")
            if not alvo:
                atual = s.sql("SELECT id FROM pesquisas WHERE etapa NOT IN ('pronto','erro','cancelada') "
                              "ORDER BY id LIMIT 1")
                if not atual:
                    return self.enviar(chat, "Nada rodando para cancelar.")
                alvo = atual[0][0]
            s.sql("UPDATE pesquisas SET cancelar=1 WHERE id=?", alvo)
            return self.enviar(chat, f"⛔ Cancelando a missão #{alvo}…")
        if cmd in ("/desligar", "/reiniciar"):
            acao = cmd[1:]
            if resto.strip().lower() != "sim":
                rodando = s.sql("SELECT COUNT(*) FROM pesquisas WHERE etapa NOT IN ('pronto','erro','cancelada')")[0][0]
                extra = f"\n⚠️ Tem {rodando} pesquisa(s) na fila: continuam quando ele ligar de novo." if rodando else ""
                volta = ("Para ligar de novo, tire da tomada e coloque de volta." if acao == "desligar"
                         else "Ele volta sozinho em cerca de 1 minuto.")
                return self.enviar(chat, f"Tem certeza? {volta}{extra}\n\nPara confirmar, mande: <b>/{acao} sim</b>")
            self.enviar(chat, "🛑 Desligando com segurança… até mais!" if acao == "desligar"
                        else "🔄 Reiniciando… já volto!")
            self.confirmar_leitura()          # senão o Telegram reentrega o comando quando ele voltar
            s.desligar_ou_reiniciar(acao)
            return
        if cmd.startswith("/"):
            return self.enviar(chat, "Não conheço esse comando. /ajuda")
        if len(texto) < 4:
            return self.enviar(chat, "Me conta um pouco mais do que pesquisar 🙂")
        # Respondeu a um relatório: nova pesquisa aprofundando aquela
        pedido = texto
        respondida = m.get("reply_to_message") or {}
        anterior = pedido_da_mensagem(respondida)
        if anterior:
            pedido = (f"{texto}\n\n(Continuação da pesquisa anterior: \"{anterior[:400]}\". "
                      "Aprofunde a partir dela.)")
        pid = s.criar_pesquisa(pedido, chat=int(chat))
        na_frente = s.sql("SELECT COUNT(*) FROM pesquisas WHERE etapa NOT IN ('pronto','erro','cancelada') "
                          "AND id < ?", pid)[0][0]
        fila = f"\nTem {na_frente} na frente; entra na sequência." if na_frente else ""
        msg = self.enviar(chat, f"🕹️ <b>Missão #{pid} aceita!</b>\nVou atualizando esta mensagem.{fila}",
                          responder_a=m.get("message_id"))
        s.sql("UPDATE pesquisas SET msg_status=? WHERE id=?", msg["message_id"], pid)

    # ------------------------------------------------------------ andamento e entrega

    def acompanhar(self):
        s = self.s
        for p in s.sql("SELECT * FROM pesquisas WHERE entregue=0 AND (chat IS NOT NULL OR ?)", bool(self.dono)):
            chat = p["chat"] or (int(self.dono) if self.dono else None)
            if not chat:
                continue
            if p["etapa"] in ("pronto", "erro", "cancelada"):
                self._editar(p, chat, final=True)
                if p["etapa"] == "pronto":
                    self.entregar(p, chat)
                elif p["etapa"] == "erro":
                    self.enviar(chat, f"💀 <b>GAME OVER na missão #{p['id']}</b>\n{html.escape(p['erro'] or '')}")
                s.sql("UPDATE pesquisas SET entregue=1 WHERE id=?", p["id"])
                s.esquecer(p["id"])           # entregue: nada fica no Raspberry (a cópia é a do Telegram)
            else:
                self._editar(p, chat)

    def _editar(self, p, chat, final=False):
        """Atualiza a mensagem "Missão aceita" com a fase atual (no máximo a cada 20 s)."""
        if not p["msg_status"]:
            return
        barra = {"na fila": 0, "planejando": 1, "coletando": 2, "triando": 3, "escrevendo": 4, "pronto": 5}
        n = barra.get(p["etapa"], 5 if final else 0)
        texto = (f"🕹️ <b>Missão #{p['id']}</b> · {NOMES_FASE.get(p['etapa'], p['etapa'].upper())}\n"
                 f"{'▰' * n}{'▱' * (5 - n)}\n<i>{html.escape((p['progresso'] or '')[:200])}</i>")
        antes, quando = self.ultima_edicao.get(p["id"], ("", 0))
        if texto == antes or (not final and time.time() - quando < 20):
            return
        try:
            self.chamar("editMessageText", chat_id=chat, message_id=p["msg_status"], text=texto, parse_mode="HTML")
        except urllib.error.HTTPError:
            pass                                      # mensagem apagada ou igual: tudo bem
        self.ultima_edicao[p["id"]] = (texto, time.time())

    def entregar(self, p, chat):
        cabeca = (f"✅ <b>MISSÃO #{p['id']} CONCLUÍDA</b>\n<i>{html.escape(primeira_linha(p['pedido'])[:300])}</i>\n"
                  f"{p['n_itens'] or 0} fontes analisadas\n\n")
        # Na mensagem vai o relatório sem a lista de links (que é enorme); ela fica no arquivo .md
        corpo = re.split(r"\n#{1,4}\s*Fontes\b", p["relatorio"] or "", maxsplit=1, flags=re.IGNORECASE)[0]
        pedacos = dividir(cabeca + markdown_para_html(corpo) + "\n\n📎 <i>Fontes com links no arquivo abaixo.</i>"
                          + numeros_da_pesquisa(p))
        for k, pedaco in enumerate(pedacos):
            msg = self.enviar(chat, pedaco, responder_a=p["msg_status"] if k == 0 else None)
            self.s.sql("INSERT OR REPLACE INTO tg_msgs (msg, pesquisa) VALUES (?, ?)", msg["message_id"], p["id"])
        try:
            nome = re.sub(r"[^\w]+", "-", p["pedido"][:40].lower()).strip("-") or "relatorio"
            doc = self.enviar_arquivo(chat, f"garimpo-{p['id']}-{nome}.md", f"# {p['pedido']}\n\n{p['relatorio']}",
                                      legenda="📄 Relatório completo (responda a ele para aprofundar)")
            self.s.sql("INSERT OR REPLACE INTO tg_msgs (msg, pesquisa) VALUES (?, ?)", doc["message_id"], p["id"])
        except Exception as e:
            print("Telegram: não enviou o arquivo:", repr(e), flush=True)


def _mil(n):
    return f"{n / 1000:.1f} mil".replace(".", ",") if n >= 1000 else str(n)


def numeros_da_pesquisa(p):
    """Rodapé do relatório: quanto tempo levou, a temperatura máxima e os tokens gastos."""
    try:
        n = json.loads(p["numeros"]) if p["numeros"] else None
    except (KeyError, ValueError, TypeError):
        n = None
    if not n:
        return ""
    s = n.get("segundos") or 0
    tempo = f"{s // 60} min {s % 60:02d} s" if s >= 60 else f"{s} s"
    g, j = n.get("gemini") or {}, n.get("jev") or {}
    linhas = [f"⏱️ {tempo}"]
    if n.get("temp_max"):
        linhas.append(f"🌡️ máx {n['temp_max']:.0f} °C")
    if g.get("chamadas"):
        linhas.append(f"🧠 Gemini {_mil(g['entrada'] + g['saida'])} tokens (grátis)")
    if j.get("chamadas"):
        usd = n.get("custo_jev_usd") or 0
        dolar, real = f"{usd:.4f}".replace(".", ","), f"{usd * 5.5:.2f}".replace(".", ",")
        linhas.append(f"⚖️ Jev {_mil(j['entrada'])} tokens (US$ {dolar} ≈ R$ {real})")
    return "\n\n<i>" + " · ".join(linhas) + "</i>"


def pedido_da_mensagem(m):
    """Pega o pedido original de um relatório do garimpo (2ª linha da mensagem, ou o título do arquivo .md)."""
    texto = m.get("text") or ""
    linhas = [l.strip() for l in texto.split("\n") if l.strip()]
    if len(linhas) >= 2 and "CONCLUÍDA" in linhas[0]:
        return linhas[1]
    nome = (m.get("document") or {}).get("file_name") or ""
    if nome.startswith("garimpo-") and nome.endswith(".md"):
        return nome[5:-3].split("-", 1)[-1].replace("-", " ")
    return ""


def primeira_linha(texto):
    return (texto or "").strip().split("\n")[0]


def markdown_para_html(md):
    """O Markdown do relatório no HTML do Telegram, arejado: linha em branco entre itens e em volta dos títulos,
    sem as referências numéricas [7, 12] (os links completos ficam no arquivo .md)."""
    saida = []
    for linha in md.splitlines():
        t = html.escape(linha.rstrip())
        t = re.sub(r"\s*\[\d+(?:\s*[,–-]\s*\d+)*\]", "", t)          # tira [7], [7, 12], [3-5]
        t = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r'<a href="\2">\1</a>', t)
        t = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", t)
        t = re.sub(r"(?<![\w*])\*(\S[^*]*?)\*(?![\w*])", r"<i>\1</i>", t)
        if not t.strip():
            continue                                             # o espaçamento é decidido aqui embaixo
        cab = re.match(r"^#{1,4}\s+(.*)", t)
        if cab:
            saida += ["", "", f"<b>▶ {cab.group(1).upper()}</b>", ""]
            continue
        item = re.match(r"^(\s*)(?:[-*]|\d+\.)\s+(.*)", t)
        if item:
            saida += [("    ◦ " if item.group(1) else "• ") + item.group(2), ""]
            continue
        saida += [t, ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(saida)).strip()


def dividir(texto):
    """Mensagens do Telegram têm limite de tamanho: corta nas quebras de linha."""
    pedacos, atual = [], ""
    for linha in texto.split("\n"):
        while len(linha) > LIMITE_MSG:                      # linha enorme (raro): corta no meio
            if atual:
                pedacos.append(atual)
                atual = ""
            pedacos.append(linha[:LIMITE_MSG])
            linha = linha[LIMITE_MSG:]
        if len(atual) + len(linha) + 1 > LIMITE_MSG:
            pedacos.append(atual)
            atual = ""
        atual += linha + "\n"
    if atual.strip():
        pedacos.append(atual)
    return [p.strip() for p in pedacos if p.strip()]


def robo(s):
    """Thread do pesquisador: espera a chave, depois fica buscando mensagens e entregando relatórios."""
    robo_ = None
    espera = 5
    while True:
        try:
            if robo_ is None:
                token = _ler(ARQ_TOKEN)
                if not token:
                    time.sleep(60)            # sem chave ainda: confere de novo daqui a 1 minuto
                    continue
                robo_ = Robo(s, token)
                eu = robo_.chamar("getMe")
                s.BOT["usuario"] = eu.get("username") or ""
                print(f"Telegram: robô @{eu.get('username')} ligado", flush=True)
                if eu.get("first_name") != NOME:          # nome que aparece no Telegram
                    try:
                        robo_.chamar("setMyName", name=NOME)
                        robo_.chamar("setMyShortDescription", short_description="Agente de pesquisa 🕹️")
                    except Exception as e:
                        print("Telegram: não trocou o nome do robô:", repr(e), flush=True)
            robo_.receber()                   # espera até 25 s por mensagens novas
            robo_.acompanhar()
            espera = 5
        except urllib.error.HTTPError as e:
            if e.code == 401:                 # chave errada ou revogada: espera trocarem
                print("Telegram: chave recusada; esperando uma nova", flush=True)
                robo_ = None
                time.sleep(300)
            else:
                time.sleep(espera)
                espera = min(espera * 2, 300)
        except Exception as e:                # sem internet etc.: tenta de novo com calma
            print("Telegram:", repr(e), flush=True)
            time.sleep(espera)
            espera = min(espera * 2, 300)
