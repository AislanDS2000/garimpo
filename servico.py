#!/usr/bin/env python3
"""garimpo: o Raspberry vira a "ponte" de pesquisa da IA da sua conversa (via MCP), ligado 24 h.

A IA da conversa (Claude Code, Claude Desktop/celular, Codex/ChatGPT) decide o que buscar e analisa;
o Raspberry faz o trabalho braçal, sem IA própria além do Jev:

  1. coletar   Bing e Google Notícias, Hacker News, Stack Exchange, App Store, Reddit (com chave)
  2. triar     Jev dá nota a cada item, com as perguntas do tipo de pesquisa (sem Jev: nota simples)
  3. pronto    a IA busca o resultado pelo MCP (títulos, resumos, links, notas) e o Raspberry apaga tudo

Ler as páginas inteiras é trabalho da IA da conversa (Claude/Codex), não do Raspberry: fica rápido e frio.

Uma pesquisa por vez. Nada fica guardado: os itens ficam na RAM e somem depois de entregues (ou em 2 h).
MCP na porta 8765 (mcp_servidor.py); a página/telinha leem a API local da porta 8080.

  python3 servico.py
"""
import hmac
import ipaddress
from concurrent.futures import ThreadPoolExecutor
import json
import os
import secrets
import shutil
import sqlite3
import subprocess
import sys
import queue
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import fontes
import guardiao
import filtros
import ia
import perguntas_jev as pj
import qualidade
import segunda_opiniao as so

PASTA = os.path.dirname(os.path.abspath(__file__))
PORTA = int(os.environ.get("PESQUISA_PORTA", "8080"))
BANCO = os.path.expanduser(os.environ.get("PESQUISA_BANCO", "~/.local/share/pesquisador/pesquisas.db"))
ARQUIVO_TOKEN = os.path.expanduser("~/.config/viko/token")
STATUS = "/dev/shm/pesquisador_status" if os.path.isdir("/dev/shm") else os.path.join(PASTA, "status.txt")
# Notícias coletadas: na memória RAM (não gasta o cartão; somem depois do relatório)
BANCO_RAM = os.environ.get("PESQUISA_BANCO_RAM", "/dev/shm/pesquisador_itens.db" if os.path.isdir("/dev/shm")
                           else os.path.join(PASTA, "itens_temp.db"))
DIAS_GUARDAR = float(os.environ.get("PESQUISA_DIAS", str(2 / 24)))   # resultado não buscado some em 2 h
LINKS_ACHAR = 15              # melhores itens "só título" que ganham o link real (busca no Bing)
COLETA_JUNTOS = 4             # buscas ao mesmo tempo na coleta
JEV_JUNTOS = 8                # perguntas ao Jev ao mesmo tempo (metade no modo econômico)
ETAPAS = ("na fila", "coletando", "triando", "pronto")
MAX_PARA_RESULTADO = 60
MAX_ITENS = 1500


# ---------------------------------------------------------------- banco (SQLite)

def conectar():
    """Dois bancos: no cartão só os pedidos e relatórios (pequenos); as notícias coletadas (o grosso)
    ficam num banco na memória RAM, que some depois do relatório (e se o Raspberry reiniciar)."""
    os.makedirs(os.path.dirname(BANCO), exist_ok=True)
    db = sqlite3.connect(BANCO, timeout=30, check_same_thread=False)
    db.row_factory = sqlite3.Row
    db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA secure_delete=ON;
        CREATE TABLE IF NOT EXISTS pesquisas (
            id INTEGER PRIMARY KEY, pedido TEXT, etapa TEXT, progresso TEXT, plano TEXT,
            relatorio TEXT, erro TEXT, criado REAL, atualizado REAL, cancelar INTEGER DEFAULT 0);
        DROP TABLE IF EXISTS main.itens;
    """)
    for coluna in ("n_itens INTEGER", "chat INTEGER", "msg_status INTEGER", "entregue INTEGER DEFAULT 0", "numeros TEXT"):
        try:
            db.execute(f"ALTER TABLE pesquisas ADD COLUMN {coluna}")
        except sqlite3.OperationalError:
            pass                                   # já existe
    db.execute("ATTACH DATABASE ? AS ram", (BANCO_RAM,))
    db.executescript("""
        CREATE TABLE IF NOT EXISTS ram.itens (
            id INTEGER PRIMARY KEY, pesquisa INTEGER, fonte TEXT, titulo TEXT, texto TEXT, url TEXT,
            metricas TEXT, data TEXT, nota REAL, repeticoes INTEGER DEFAULT 1, conteudo TEXT);
        CREATE INDEX IF NOT EXISTS ram.itens_pesquisa ON itens(pesquisa);
    """)
    for coluna in ("repeticoes INTEGER DEFAULT 1", "conteudo TEXT", "extras TEXT"):   # RAM de versão antiga
        try:
            db.execute(f"ALTER TABLE ram.itens ADD COLUMN {coluna}")
        except sqlite3.OperationalError:
            pass
    db.execute("PRAGMA ram.secure_delete=ON")
    db.commit()
    return db


def limpar_antigas():
    """Apaga do cartão as pesquisas terminadas há mais de DIAS_GUARDAR dias (o Telegram já tem a cópia)."""
    limite = time.time() - DIAS_GUARDAR * 86400
    antigas = [r[0] for r in sql("SELECT id FROM pesquisas WHERE etapa IN ('pronto', 'erro', 'cancelada') "
                                 "AND atualizado < ?", limite)]          # pronto e ninguém buscou em 2 h
    for pid in antigas:
        esquecer(pid)
    if antigas:
        print(f"Limpeza: {len(antigas)} pesquisa(s) antiga(s) apagada(s)", flush=True)
    with TRAVA:                                   # zera o rascunho do banco (nada de sobra no cartão)
        DB.execute("PRAGMA main.wal_checkpoint(TRUNCATE)")


DB = None
TRAVA = threading.Lock()


def sql(consulta, *valores):
    with TRAVA:
        cur = DB.execute(consulta, valores)
        DB.commit()
        return cur.fetchall()


def atualizar(pid, **campos):
    campos["atualizado"] = time.time()
    sql(f"UPDATE pesquisas SET {', '.join(f'{k}=?' for k in campos)} WHERE id=?", *campos.values(), pid)
    escrever_status()


def resumo(linha, completo=False):
    d = {k: linha[k] for k in ("id", "pedido", "etapa", "progresso", "erro", "criado", "atualizado")}
    if completo:
        d["relatorio"] = linha["relatorio"]
        d["plano"] = json.loads(linha["plano"]) if linha["plano"] else None
        d["n_itens"] = linha["n_itens"] or sql("SELECT COUNT(*) FROM itens WHERE pesquisa=?", linha["id"])[0][0]
        d["numeros"] = json.loads(linha["numeros"]) if linha["numeros"] else None
    return d


# ---------------------------------------------------------------- o agente

class Pesquisa:
    def __init__(self, pid):
        self.pid = pid
        self.jev = ia.Jev(deve_parar=self.cancelada, aviso=self.progresso)

    def cancelada(self):
        return bool(sql("SELECT cancelar FROM pesquisas WHERE id=?", self.pid)[0][0])

    def progresso(self, texto):
        try:
            t = guardiao.leitura()["temp"]
            if t is not None:
                self.temp_max = max(getattr(self, "temp_max", 0.0), t)
        except Exception:
            pass
        atualizar(self.pid, progresso=texto)
        print(f"[{self.pid}] {texto[:60]}", flush=True)

    def rodar(self):
        linha = sql("SELECT * FROM pesquisas WHERE id=?", self.pid)[0]
        plano = json.loads(linha["plano"] or "{}")
        if linha["etapa"] in ("na fila", "coletando") or self.total() == 0:   # reiniciou no meio: coleta de novo
            atualizar(self.pid, etapa="coletando")
            sql("DELETE FROM itens WHERE pesquisa=?", self.pid)
            self.coletar(plano)
            atualizar(self.pid, n_itens=self.total())
        atualizar(self.pid, etapa="triando")
        self.conferente = Conferente(self)          # o Decision confere ao mesmo tempo que o Jev tria
        self.conferente.start()
        argumentos = (plano.get("objetivo") or linha["pedido"], linha["pedido"], plano.get("tipo", "geral"),
                      plano.get("criterios") or [], pj.preparar_temas(plano.get("temas")),
                      pj.preparar_proprias(plano.get("perguntas_jev")))
        self.triar(*argumentos)
        rodada2 = self.segunda_rodada(plano, argumentos)
        self.achar_links(argumentos)
        segunda = self.conferente.terminar()
        j = self.jev.tokens
        numeros = {"segundos": round(time.time() - linha["criado"]), "jev": j,
                   "temp_max": getattr(self, "temp_max", None),
                   "custo_jev_usd": round(j["entrada"] * 42 / 1e9, 6),           # US$ 42 por bilhão (entrada)
                   "tipo": plano.get("tipo", "geral"),
                   "links_reais_achados": getattr(self, "links_achados", "0/0"),
                   "triagem": "jev" if self.jev.ligado else "simples", "segunda_opiniao": segunda,
                   "segunda_rodada": rodada2}
        atualizar(self.pid, etapa="pronto", progresso="Pronto: a IA já pode buscar o resultado",
                  numeros=json.dumps(numeros))
        anotar_painel(numeros, self.total(), ordenar(self.pid))
        # os itens ficam na RAM até a IA buscar (agente_resultado) ou até 2 h

    def segunda_rodada(self, plano, argumentos):
        """Cobertura fraca de vozes reais: coleta mais uma vez (YouTube e Hacker News) antes de dizer 'pronto'.
        Só uma vez por missão, e só com o que ainda não foi usado nela."""
        tipo = plano.get("tipo", "geral")
        bons = [l for l in ordenar(self.pid) if nota_final(l) >= NOTA_BOA]
        vozes = sum(1 for l in bons if eh_voz(l))
        precisa = (tipo in ("opiniao", "pessoas", "tendencias") and vozes < 3) or len(bons) < 3
        if not precisa:
            return {"feita": False, "motivo": f"cobertura ok ({len(bons)} bons, {vozes} vozes reais)"}
        termos = [t for t in plano.get("noticias") or [] if t]
        pt = [t for t in termos if any(ord(c) > 127 for c in t) or " de " in f" {t} "][:2] or termos[:1]
        en = [t for t in termos if t not in pt][:1]
        extra = {}
        if fontes.youtube_ligado() and not plano.get("youtube") and pt:
            extra["youtube"] = pt
        if not plano.get("hackernews") and en:
            extra["hackernews"] = en
        if not extra:
            return {"feita": False, "motivo": "cobertura fraca, mas não há fonte nova para tentar"}
        antes = self.total()
        self.progresso("Cobertura fraca: segunda rodada de coleta (" + ", ".join(extra) + ")")
        atualizar(self.pid, etapa="coletando")
        self.coletar(extra)
        atualizar(self.pid, etapa="triando", n_itens=self.total())
        self.triar(*argumentos)
        bons2 = [l for l in ordenar(self.pid) if nota_final(l) >= NOTA_BOA]
        return {"feita": True, "fontes": extra, "itens_novos": self.total() - antes,
                "vozes_antes": vozes, "vozes_depois": sum(1 for l in bons2 if eh_voz(l))}

    def guardar(self, itens):
        """Guarda na RAM sem repetir: mesmo link, ou a mesma notícia em outro site (essa só soma +1 em repeticoes)."""
        linhas = sql("SELECT id, url, titulo FROM itens WHERE pesquisa=?", self.pid)
        urls = {r["url"] for r in linhas}
        ids, palavras = [r["id"] for r in linhas], [filtros.palavras(r["titulo"]) for r in linhas]
        n = 0
        for i in itens:
            if not i["titulo"] or (i["url"] and i["url"] in urls):
                continue
            igual = filtros.repetida(i["titulo"], palavras)
            if igual is not None:
                sql("UPDATE itens SET repeticoes = repeticoes + 1 WHERE id=?", ids[igual])
                continue
            with TRAVA:
                cur = DB.execute("INSERT INTO itens (pesquisa, fonte, titulo, texto, url, metricas, data) "
                                 "VALUES (?,?,?,?,?,?,?)", (self.pid, i["fonte"], i["titulo"], i["texto"], i["url"],
                                                           json.dumps(i["metricas"], ensure_ascii=False), i["data"]))
                DB.commit()
            urls.add(i["url"])
            ids.append(cur.lastrowid)
            palavras.append(filtros.palavras(i["titulo"]))
            n += 1
        return n

    def total(self):
        return sql("SELECT COUNT(*) FROM itens WHERE pesquisa=?", self.pid)[0][0]

    def coletar(self, plano):
        tarefas = ([("noticias", t) for t in plano.get("noticias", [])] +
                   [("hackernews", t) for t in plano.get("hackernews", [])] +
                   [("gdelt", t) for t in plano.get("gdelt", [])] +
                   [("arxiv", t) for t in plano.get("arxiv", [])] +
                   [("wikipedia", t) for t in plano.get("wikipedia", [])] +
                   [("stackexchange", b) for b in plano.get("stackexchange", [])] +
                   [("appstore", t) for t in plano.get("appstore", [])] +
                   [("reddit", t) for t in plano.get("reddit", [])] +
                   [("youtube", t) for t in plano.get("youtube", [])] +
                   [("instagram", t) for t in plano.get("instagram", [])] +
                   [("x", t) for t in plano.get("x", [])])
        def buscar(tarefa):
            fonte, termo = tarefa
            achados = []
            if self.cancelada():
                return achados
            try:
                if fonte == "noticias":
                    ingles = not any(ord(c) > 127 for c in termo)
                    # O Bing primeiro: ele traz o link real (dá para ler a matéria); se o Google Notícias trouxer a
                    # mesma notícia depois, ela conta como repetida e fica a versão do Bing
                    # Primeiro os sites de referência (imprensa de mercado e dados oficiais), depois a busca geral
                    if ingles:
                        achados.append(fontes.noticias_bing(qualidade.termo_com_sites(termo, qualidade.BUSCA_MUNDO),
                                                          idioma="en-US"))
                    else:
                        achados.append(fontes.noticias_bing(qualidade.termo_com_sites(termo, qualidade.BUSCA_BR)))
                        achados.append(fontes.noticias_bing(qualidade.termo_com_sites(termo, qualidade.BUSCA_BR_DADOS)))
                    achados.append(fontes.noticias_bing(termo))
                    achados.append(fontes.noticias(termo))
                    if ingles:                                           # termo em inglês: busca também lá fora
                        achados.append(fontes.noticias_bing(termo, idioma="en-US"))
                        achados.append(fontes.noticias(termo, idioma="en-US"))
                elif fonte == "hackernews":
                    achados.append(fontes.hackernews(termo))
                elif fonte == "gdelt":
                    achados.append(fontes.gdelt(termo))
                elif fonte == "arxiv":
                    achados.append(fontes.arxiv(termo))
                elif fonte == "wikipedia":
                    achados.append(fontes.wikipedia(termo))
                elif fonte == "stackexchange":
                    achados.append(fontes.stackexchange(termo["termo"], termo["site"]))
                elif fonte == "appstore":
                    achados.append(fontes.appstore(termo))
                elif fonte == "youtube":
                    achados.append(fontes.youtube(termo))
                elif fonte == "instagram":
                    achados.append(fontes.instagram(termo))
                elif fonte == "x":
                    achados.append(fontes.x(termo))
                elif fonte == "reddit" and fontes.reddit_ligado():
                    achados.append(fontes.reddit(termo))
            except Exception as e:
                print('coleta falhou', fonte, e)
            return achados

        # 4 buscas ao mesmo tempo (é só espera de rede); grava na mesma ordem de antes, então as
        # repetidas são descartadas igualzinho e a qualidade não muda
        guardiao.aguardar(self.cancelada, self.progresso, ia.Cancelado)
        with ThreadPoolExecutor(COLETA_JUNTOS) as grupo:
            for n, ((fonte, termo), achados) in enumerate(zip(tarefas, grupo.map(buscar, tarefas)), 1):
                if self.cancelada():
                    raise ia.Cancelado()
                rotulo = f"{termo['site']}: {termo['termo']}" if isinstance(termo, dict) else termo
                self.progresso(f"Coletando {n}/{len(tarefas)} · {fonte}: {rotulo[:50]} · {self.total()} itens")
                for lista in achados:
                    if self.total() >= MAX_ITENS:
                        break
                    self.guardar(lista)
        self.progresso(f"Coleta pronta: {self.total()} itens")

    def achar_links(self, argumentos=None, quantos=LINKS_ACHAR):
        """Os melhores itens que vieram sem resumo ganham um: os do Google Notícias (só título) procuram a mesma
        matéria no Bing; os que já têm o link real leem o resumo público da própria página (og:description).
        Depois o Jev tria de novo só esses, agora com o resumo (julgar pelo título sozinho é chute)."""
        alvos = [l for l in ordenar(self.pid)[:MAX_PARA_RESULTADO] if not (l["texto"] or "").strip()]
        alvos = alvos[:quantos]
        if not alvos:
            return

        def procurar(l):
            if self.cancelada():
                raise ia.Cancelado()
            if "_so_titulo" not in (l["metricas"] or ""):          # já tem o link real: só falta o resumo
                texto = fontes.resumo_pagina(l["url"])
                return l, ({"url": l["url"], "texto": texto} if texto else None)
            veiculo = l["fonte"].split("·", 1)[-1].strip()
            ingles = not any(ord(c) > 127 for c in l["titulo"])
            for consulta in (f'"{l["titulo"]}"', f'{l["titulo"]} {veiculo}', l["titulo"]):
                achados = fontes.noticias_bing(consulta, idioma="en-US" if ingles else "pt-BR", limite=10)
                indice = filtros.repetida(l["titulo"], [filtros.palavras(a["titulo"]) for a in achados], 0.45)
                if indice is not None and achados[indice]["url"]:
                    a = dict(achados[indice])
                    if len(a["texto"] or "") < 40:
                        a["texto"] = fontes.resumo_pagina(a["url"]) or a["texto"]
                    return l, a
            return l, None

        achou, com_resumo = 0, []
        with ThreadPoolExecutor(4) as grupo:
            for k, (l, a) in enumerate(grupo.map(procurar, alvos), 1):
                self.progresso(f"Completando o resumo das melhores: {k}/{len(alvos)}")
                if not a:
                    continue
                metricas = json.loads(l["metricas"] or "{}")
                metricas.pop("_so_titulo", None)
                sql("UPDATE itens SET url=?, texto=?, metricas=? WHERE id=?", a["url"], a["texto"],
                    json.dumps(metricas, ensure_ascii=False), l["id"])
                achou += 1
                if (a["texto"] or "").strip():
                    com_resumo.append(l["id"])
        self.links_achados = f"{achou}/{len(alvos)}"
        if com_resumo and argumentos and self.jev.ligado:
            # tria de novo só os que ganharam resumo; o Decision confere de novo se já tinha conferido
            for iid in com_resumo:
                sql("UPDATE itens SET nota=NULL, extras=NULL WHERE id=?", iid)
                if getattr(self, "conferente", None):
                    self.conferente.vistos.discard(iid)
            self.progresso(f"Triando de novo {len(com_resumo)} itens, agora com resumo")
            self.triar(*argumentos)

    def triar(self, objetivo, pedido="", tipo="geral", criterios=(), temas=None, proprias=None):
        itens = sql("SELECT * FROM itens WHERE pesquisa=? AND nota IS NULL", self.pid)
        total = len(itens)
        if self.jev.ligado:
            try:
                # várias perguntas ao mesmo tempo: o tempo é quase todo espera de rede, não CPU do Raspberry
                perguntas = pj.perguntas(tipo, criterios, temas, proprias,
                                         sem_pesquisa=pj._norm(objetivo) == pj._norm(pedido))
                n_crit = min(len(criterios), pj.MAX_CRITERIOS)

                def avaliar(linha):
                    metricas = json.loads(linha["metricas"] or "{}")
                    estado = pj.estado(pedido, objetivo, linha, metricas)
                    respostas = self.jev.perguntar(estado, perguntas, pj.MODELO)
                    return (linha["id"], pj.nota(respostas, metricas, tipo, n_crit, proprias),
                            pj.extras(respostas, criterios, temas))
                self.progresso(f"Triando com o Jev: 0/{total}")
                with ThreadPoolExecutor(JEV_JUNTOS if not guardiao.economico() else JEV_JUNTOS // 2) as grupo:
                    for n, (iid, nota, extra) in enumerate(grupo.map(avaliar, itens), 1):
                        sql("UPDATE itens SET nota=?, extras=? WHERE id=?", nota,
                            json.dumps(extra, ensure_ascii=False), iid)
                        if getattr(self, "conferente", None) and (
                                nota >= so.NOTA_MINIMA or (extra.get("forca_incerta") and nota >= so.NOTA_INCERTA)):
                            self.conferente.por(iid)
                        if n % 10 == 0 or n == total:
                            self.progresso(f"Triando com o Jev: {n}/{total}")
                return
            except ia.Cancelado:
                raise
            except Exception as e:      # Jev fora do ar ou formato mudou: nota simples no que faltou
                self.progresso(f"Jev falhou ({e.__class__.__name__}); nota simples no resto")
                itens = sql("SELECT * FROM itens WHERE pesquisa=? AND nota IS NULL", self.pid)
        # Sem Jev: nota simples (palavras da pergunta no título/resumo + tração), sem IA nenhuma
        alvo = filtros.palavras(pedido + " " + objetivo)
        for linha in itens:
            metricas = json.loads(linha["metricas"] or "{}")
            texto = filtros.palavras(linha["titulo"] + " " + (linha["texto"] or ""))
            casou = len(alvo & texto) / max(1, min(len(alvo), 8))
            sql("UPDATE itens SET nota=? WHERE id=?", round(min(10.0, 8 * casou + 2 * pj.tracao(metricas)), 2),
                linha["id"])


class Conferente(threading.Thread):
    """O Decision 2 conferindo ao mesmo tempo que o Jev tria: cada item bom entra na fila na hora.
    No fim, completa os melhores que faltaram. Nunca derruba a missão."""

    def __init__(self, pesquisa):
        super().__init__(daemon=True)
        self.p, self.fila, self.vistos = pesquisa, queue.Queue(), set()
        self.dec = so.Decision(deve_parar=pesquisa.cancelada)
        self.estado = "ligada" if self.dec.ligado else "desligada (falta a chave do Gemini)"
        self.conferidos = self.divergem = self.desempates = 0

    def por(self, iid):
        if self.dec.ligado and iid not in self.vistos and len(self.vistos) < so.MAXIMO and self.estado == "ligada":
            self.vistos.add(iid)
            self.fila.put(iid)

    def run(self):
        while True:
            try:
                iid = self.fila.get(timeout=900)      # missão cancelada no meio: a fila para sozinha
            except queue.Empty:
                return
            if iid is None:
                return
            if self.estado != "ligada":
                continue
            try:
                self.conferir(iid)
            except so.Parar as e:
                self.estado = f"parou no meio: {e}"
            except ia.Cancelado:
                self.estado = "cancelada"
            except Exception as e:          # qualquer surpresa: a missão segue só com o Jev
                self.estado = f"parou no meio: {e.__class__.__name__}"

    def conferir(self, iid):
        linhas = sql("SELECT * FROM itens WHERE id=?", iid)
        if not linhas:
            return
        l = linhas[0]
        r = self.dec.avaliar(l)
        if not r:
            return
        linhas = sql("SELECT * FROM itens WHERE id=?", iid)     # relê: o item pode ter sido triado de novo
        if not linhas or linhas[0]["nota"] is None or linhas[0]["texto"] != l["texto"]:
            return
        l = linhas[0]
        try:
            extras = json.loads(l["extras"] or "{}")
        except ValueError:
            extras = {}
        if "segunda" in extras:
            return
        nota, extras = so.juntar(l["nota"] or 0, extras, r)
        sql("UPDATE itens SET nota=?, extras=? WHERE id=?", nota, json.dumps(extras, ensure_ascii=False), iid)
        self.conferidos += 1
        self.divergem += extras["segunda"].get("concordam") is False
        self.desempates += extras.get("desempate") == "decision"

    def terminar(self):
        """Completa os melhores que ainda não foram conferidos e espera a fila acabar."""
        if not self.dec.ligado:
            self.fila.put(None)
            return {"estado": self.estado}
        for l in ordenar(self.p.pid)[:so.QUANTOS]:
            self.por(l["id"])
        faltam = self.fila.qsize()
        if faltam:
            self.p.progresso(f"Segunda opinião (Decision): terminando {faltam} itens")
        self.fila.put(None)
        self.join()
        return {"estado": self.estado, "modelo": so.MODELO, "conferidos": self.conferidos,
                "divergem": self.divergem, "desempates": self.desempates,
                "incertos": sum(1 for l in sql("SELECT extras FROM itens WHERE pesquisa=?", self.p.pid)
                                if '"forca_incerta": true' in (l["extras"] or "")),
                **self.dec.tokens}


NOTA_BOA = 3.0         # igual ao "bom" do resultado
VOZES = ("Reddit", "Hacker News", "Stack Exchange", "App Store", "YouTube", "Instagram", "X (Twitter)")


def eh_voz(l):
    """Pessoa falando: pela fonte (fórum, comentários, avaliações) ou porque o Decision viu um relato em 1ª pessoa."""
    if (l["fonte"] or "").startswith(VOZES):
        return True
    try:
        return (json.loads(l["extras"] or "{}").get("segunda") or {}).get("relato_real", 0) > 0.7
    except ValueError:
        return False


PAINEL = os.path.join(os.path.dirname(BANCO), "painel.jsonl")


def anotar_painel(numeros, coletados, itens):
    """Só números (nunca a pergunta nem os itens): para mostrar como a orquestração está se saindo."""
    try:
        seg = numeros.get("segunda_opiniao") or {}
        r2 = numeros.get("segunda_rodada") or {}
        linha = {"quando": time.strftime("%Y-%m-%d %H:%M"), "tipo": numeros.get("tipo"),
                 "segundos": numeros.get("segundos"), "coletados": coletados,
                 "bons": sum(1 for l in itens if nota_final(l) >= NOTA_BOA),
                 "vozes": sum(1 for l in itens if nota_final(l) >= NOTA_BOA and eh_voz(l)),
                 "jev_itens": (numeros.get("jev") or {}).get("chamadas", 0), "jev_usd": numeros.get("custo_jev_usd", 0),
                 "decision_itens": seg.get("conferidos", 0), "divergem": seg.get("divergem", 0),
                 "decision_tokens": seg.get("entrada", 0), "segunda_rodada": bool(r2.get("feita")),
                 "temp_max": numeros.get("temp_max")}
        linhas = []
        if os.path.exists(PAINEL):
            with open(PAINEL, encoding="utf-8") as f:
                linhas = f.read().splitlines()[-199:]
        linhas.append(json.dumps(linha, ensure_ascii=False))
        with open(PAINEL, "w", encoding="utf-8") as f:
            f.write("\n".join(linhas) + "\n")
    except Exception:
        traceback.print_exc()


SO_TITULO = 0.6        # item cujo link não abre (Google Notícias): vale menos, a IA não consegue conferir


def nota_final(l):
    so_titulo = "_so_titulo" in (l["metricas"] or "")
    return ((l["nota"] or 0) * filtros.peso_idade(l["data"]) * filtros.peso_repeticao(l["repeticoes"] or 1)
            * (SO_TITULO if so_titulo else 1.0) * qualidade.PESOS[qualidade.nivel(l["url"], l["fonte"])])


def ordenar(pid):
    """Itens com nota > 0, do melhor para o pior: nota da triagem x idade x repetição x dá para abrir."""
    todos = sql("SELECT * FROM itens WHERE pesquisa=? AND nota > 0", pid)
    return sorted(todos, key=nota_final, reverse=True)


def melhores_itens(pid, quantos=25):
    """O que vai para a IA da conversa: os melhores itens, já prontos para citar."""
    saida = []
    for l in ordenar(pid)[:max(1, min(quantos, MAX_PARA_RESULTADO))]:
        item = {"nota": round(nota_final(l), 2),
                "qualidade": qualidade.ROTULOS[qualidade.nivel(l["url"], l["fonte"])], "fonte": l["fonte"], "titulo": l["titulo"], "url": l["url"],
                "data": l["data"], "resumo": (l["texto"] or "")[:500]}
        metricas = json.loads(l["metricas"] or "{}")
        metricas.pop("hn", None)
        if metricas.pop("_so_titulo", None):
            item["abre"] = False
            item["dica"] = "link do Google Notícias não abre: busque o título se precisar do texto"
        if metricas:
            item["numeros"] = metricas
        if (l["repeticoes"] or 1) > 1:
            item["noticiado_por"] = l["repeticoes"]
        if l["conteudo"]:
            item["conteudo"] = l["conteudo"][:2500]
        item.update(_extras_legiveis(l))
        saida.append(item)
    return saida


def _extras_legiveis(l):
    """Força da evidência, critérios atendidos e tema, do jeito que a IA lê."""
    try:
        e = json.loads(l["extras"] or "{}")
    except (ValueError, IndexError, KeyError):
        return {}
    saida = {}
    if "forca" in e:
        nivel = min(4, max(0, round(e["forca"])))
        saida["evidencia"] = f"{nivel}/4 · {pj.NIVEIS_FORCA[nivel]}"
    if "criterios" in e:
        saida["criterios_atendidos"] = e["criterios"]
    if "tema" in e:
        saida["tema"] = e["tema"] or "nenhum dos temas"
    seg = e.get("segunda")
    if seg:
        nivel = min(4, max(0, round(seg["forca"])))
        saida["segunda_opiniao"] = {"evidencia": f"{nivel}/4 · {pj.NIVEIS_FORCA[nivel]}", "tom": seg["tom"],
                                    "relato_em_primeira_pessoa": seg["relato_real"] > 0.7,
                                    "traz_fato_concreto": seg["concreto"] > 0.7,
                                    "propaganda": seg["propaganda"] >= so.PROPAGANDA}
        if seg.get("concordam") is False:
            saida["confira"] = "Jev e Decision discordam na força da evidência: abra o link antes de usar"
    if e.get("desempate") == "decision":
        saida["evidencia_desempatada"] = "o Jev ficou dividido; vale a força dada pelo Decision"
    elif e.get("forca_incerta") and "confira" not in saida:
        saida["confira"] = "força da evidência dividida (entre fraca e forte): abra o link antes de usar"
    return saida


def por_tema(pid, temas):
    """Conta os itens bons de cada tema (sobre TODOS os triados, não só os entregues) e diz os melhores."""
    temas = pj.preparar_temas(temas)
    if not temas:
        return None
    grupos = {nome: {"descricao": desc, "itens": 0, "melhores": []} for nome, desc in temas.items()}
    fora = 0
    for l in ordenar(pid):
        if nota_final(l) < 2:
            continue
        try:
            tema = json.loads(l["extras"] or "{}").get("tema")
        except ValueError:
            tema = None
        if tema not in grupos:
            fora += 1
            continue
        g = grupos[tema]
        g["itens"] += 1
        if len(g["melhores"]) < 3:
            g["melhores"].append({"titulo": l["titulo"], "url": l["url"], "nota": round(nota_final(l), 2)})
    return {"temas": dict(sorted(grupos.items(), key=lambda kv: -kv[1]["itens"])),
            "itens_sem_tema": fora,
            "como_ler": "contagem de itens com nota >= 2 em cada tema; é um sinal de frequência nas fontes, "
                        "não uma pesquisa de mercado"}


def trabalhador():
    """Uma pesquisa por vez, na ordem em que chegaram."""
    while True:
        linha = sql("SELECT id FROM pesquisas WHERE etapa NOT IN ('pronto', 'erro', 'cancelada') "
                    "AND cancelar=0 ORDER BY id LIMIT 1")
        if not linha:
            time.sleep(3)
            continue
        pid = linha[0][0]
        try:
            Pesquisa(pid).rodar()
        except ia.Cancelado:
            atualizar(pid, etapa="cancelada", progresso="Cancelada")
            sql("DELETE FROM itens WHERE pesquisa=?", pid)
        except Exception as e:
            traceback.print_exc()
            atualizar(pid, etapa="erro", erro=f"{e.__class__.__name__}: {e}"[:300], progresso="Deu erro")
            sql("DELETE FROM itens WHERE pesquisa=?", pid)       # deu erro: libera a memória
        # canceladas enquanto estavam na fila
        sql("UPDATE pesquisas SET etapa='cancelada' WHERE cancelar=1 AND etapa NOT IN ('pronto','erro','cancelada')")


RECENTES = []          # últimas pesquisas terminadas, só na memória (para a telinha); somem ao reiniciar


def esquecer(pid):
    """Relatório entregue: apaga do cartão (pedido, plano, relatório) e da RAM. Fica só na lista curta da memória."""
    linhas = sql("SELECT id, pedido, etapa, atualizado, n_itens FROM pesquisas WHERE id=?", pid)
    if linhas:
        l = dict(linhas[0])
        RECENTES.insert(0, {**l, "pedido": l["pedido"].strip().split("\n")[0][:120], "progresso": "",
                            "erro": None, "criado": l["atualizado"]})
        del RECENTES[8:]
    sql("DELETE FROM itens WHERE pesquisa=?", pid)
    sql("DELETE FROM pesquisas WHERE id=?", pid)
    try:
        sql("DELETE FROM tg_msgs WHERE pesquisa=?", pid)
    except sqlite3.OperationalError:
        pass
    escrever_status()


def criar_pesquisa(pedido, plano):
    """Põe um pedido na fila (vindo do MCP, com o plano feito pela IA da conversa). Devolve o número."""
    agora = time.time()
    with TRAVA:
        cur = DB.execute("INSERT INTO pesquisas (pedido, etapa, progresso, criado, atualizado, plano) "
                         "VALUES (?, 'na fila', 'Esperando a vez', ?, ?, ?)",
                         (pedido[:2000], agora, agora, json.dumps(plano, ensure_ascii=False)))
        DB.commit()
    escrever_status()
    return cur.lastrowid


# ---------------------------------------------------------------- saúde do Raspberry e tela de texto

def saude():
    def ler(caminho, padrao=""):
        try:
            with open(caminho) as f:
                return f.read().strip()
        except OSError:
            return padrao
    temp = ler("/sys/class/thermal/thermal_zone0/temp")
    mem = {l.split(":")[0]: int(l.split()[1]) for l in ler("/proc/meminfo").splitlines() if l.split()[1:]}
    estrangulado = ""
    if shutil.which("vcgencmd"):
        try:
            estrangulado = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True,
                                          timeout=3).stdout.strip().split("=")[-1]
        except Exception:
            pass
    return {"temp": round(int(temp) / 1000, 1) if temp.isdigit() else None,
            "carga": ler("/proc/loadavg").split()[:3],
            "memoria_livre_mb": mem.get("MemAvailable", 0) // 1024,
            "energia": estrangulado,       # 0x0 = tudo certo; outro valor = fonte fraca ou calor
            "jev": bool(ia.chave("typesafe_key.txt")), "mcp": True,
            "decision": bool(ia.chave("decision_key.txt") or ia.chave("gemini_key.txt")),
            "modo": "econômico" if guardiao.economico() else "normal",
            "tema": ler("/home/pi/.config/viko/tema", "roxo") or "roxo",
            "aviso": AVISO_TELA["texto"] if time.time() < AVISO_TELA["ate"] else "",
            "reddit": fontes.reddit_ligado(), "youtube": fontes.youtube_ligado(),
            "instagram": fontes.instagram_ligado(), "x": fontes.x_ligado(),
            "fila": sql("SELECT COUNT(*) FROM pesquisas WHERE etapa NOT IN ('pronto','erro','cancelada')")[0][0]}


def escrever_status():
    """Texto para a telinha (tty1) e para conferir pelo SSH: o que está rodando e o código de pareamento."""
    try:
        s = saude()
        linhas = [f"PESQUISADOR  {time.strftime('%d/%m %H:%M')}   temp {s['temp']}°C   "
                  f"livre {s['memoria_livre_mb']} MB   fila {s['fila']}   modo {s['modo']}", ""]
        if PAREAMENTO["codigo"] and time.time() < PAREAMENTO["ate"]:
            linhas += [f"  >>> CÓDIGO PARA O CELULAR: {PAREAMENTO['codigo']} <<<", ""]
        if AVISO_TELA["texto"] and time.time() < AVISO_TELA["ate"]:
            linhas += [f"  >>> {AVISO_TELA['texto']} <<<", ""]
        for l in sql("SELECT id, pedido, etapa, progresso FROM pesquisas ORDER BY id DESC LIMIT 8"):
            linhas.append(f"#{l['id']:<4} {l['etapa']:<11} {l['pedido'][:44]:<44}  {(l['progresso'] or '')[:50]}")
        with open(STATUS, "w", encoding="utf-8") as f:
            f.write("\n".join(linhas) + "\n")
    except Exception:
        pass


AVISO_TELA = {"texto": "", "ate": 0}     # recado na telinha (ex.: código do Telegram)


def desligar_ou_reiniciar(acao):
    """Desliga ou reinicia com segurança (o sistema fecha tudo direitinho, sem estragar o cartão).
    Espera 3 s para dar tempo de responder ao celular / Telegram."""
    comando = {"desligar": "poweroff", "reiniciar": "reboot"}[acao]
    AVISO_TELA.update(texto="DESLIGANDO..." if acao == "desligar" else "REINICIANDO...", ate=time.time() + 60)
    escrever_status()
    print(f"Energia: {acao} pedido", flush=True)
    threading.Timer(3, lambda: os.system(f"sudo -n /usr/bin/systemctl {comando}")).start()


def vigia_status():
    proxima_limpeza = 0
    while True:
        escrever_status()
        if time.time() > proxima_limpeza:
            proxima_limpeza = time.time() + 3600
            try:
                limpar_antigas()
            except Exception as e:
                print("Limpeza falhou:", e, flush=True)
        time.sleep(15)


# ---------------------------------------------------------------- API para o celular

def ler_token():
    if not os.path.exists(ARQUIVO_TOKEN):
        os.makedirs(os.path.dirname(ARQUIVO_TOKEN), exist_ok=True)
        with open(os.open(ARQUIVO_TOKEN, os.O_WRONLY | os.O_CREAT, 0o600), "w") as f:
            f.write(secrets.token_urlsafe(24))
    with open(ARQUIVO_TOKEN) as f:
        return f.read().strip()


TOKEN = None
PAREAMENTO = {"codigo": None, "ate": 0, "erros": 0}
# Endereços que o Tailscale dá aos aparelhos (IPv4 e IPv6)
REDES_TAILSCALE = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))


class API(BaseHTTPRequestHandler):
    def _responder(self, codigo, dados):
        corpo = json.dumps(dados, ensure_ascii=False).encode("utf-8")
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corpo)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def _confiavel(self):
        """O próprio Raspberry, ou um aparelho da conta do Tailscale do dono (rede privada dele:
        só os aparelhos dele chegam por ela, então não precisa do código de pareamento)."""
        ip = self.client_address[0].removeprefix("::ffff:")
        if ip == "127.0.0.1":
            return True
        try:
            endereco = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(endereco in rede for rede in REDES_TAILSCALE)

    def _autorizado(self):
        if self._confiavel():
            return True
        if hmac.compare_digest(self.headers.get("X-Viko-Token", ""), TOKEN):
            return True
        self._responder(401, {"erro": "token inválido"})
        return False

    def _corpo(self):
        try:
            return json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
        except ValueError:
            return {}

    def do_GET(self):
        caminho = self.path.split("?")[0]
        if caminho in ("/", "/index.html"):
            try:
                with open(os.path.join(PASTA, "app", "index.html"), "rb") as f:
                    corpo = f.read()
            except OSError:
                return self._responder(404, {"erro": "app não instalado"})
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return self.wfile.write(corpo)
        if caminho == "/painel":
            corpo = pagina_painel().encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(corpo)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            return self.wfile.write(corpo)
        if not self._autorizado():
            return
        if caminho == "/api/pesquisas":
            linhas = [resumo(l) for l in sql("SELECT * FROM pesquisas ORDER BY id DESC LIMIT 50")]
            ids = {l["id"] for l in linhas}
            extra = [{k: r.get(k) for k in ("id", "pedido", "etapa", "progresso", "erro", "criado", "atualizado")}
                     for r in RECENTES if r["id"] not in ids]
            return self._responder(200, sorted(linhas + extra, key=lambda l: l["id"], reverse=True))
        if caminho.startswith("/api/pesquisas/"):
            linhas = sql("SELECT * FROM pesquisas WHERE id=?", caminho.rsplit("/", 1)[-1])
            if not linhas:
                return self._responder(404, {"erro": "pesquisa não encontrada"})
            return self._responder(200, resumo(linhas[0], completo=True))
        if caminho == "/api/saude":
            return self._responder(200, saude())
        self._responder(404, {"erro": "não encontrado"})

    def do_POST(self):
        caminho = self.path.split("?")[0]
        dados = self._corpo()
        if caminho == "/api/parear":
            agora = time.time()
            codigo = str(dados.get("codigo", "")).strip()
            if not codigo:
                PAREAMENTO.update(codigo=f"{secrets.randbelow(10000):04d}", ate=agora + 120, erros=0)
                print(f"CÓDIGO DE PAREAMENTO: {PAREAMENTO['codigo']}", flush=True)
                escrever_status()
                return self._responder(200, {"ok": True})
            valido = PAREAMENTO["codigo"] and agora < PAREAMENTO["ate"] and PAREAMENTO["erros"] < 5
            if valido and hmac.compare_digest(codigo, PAREAMENTO["codigo"]):
                PAREAMENTO.update(codigo=None, ate=0)
                escrever_status()
                return self._responder(200, {"ok": True, "token": TOKEN})
            PAREAMENTO["erros"] += 1
            return self._responder(403, {"erro": "código errado ou vencido"})
        if not self._autorizado():
            return
        if caminho == "/api/pesquisas":
            pedido = str(dados.get("pedido", "")).strip()[:2000]
            if len(pedido) < 4:
                return self._responder(400, {"erro": "escreva o que pesquisar"})
            return self._responder(410, {"erro": "agora as pesquisas são feitas pela IA da conversa (MCP do garimpo)"})
        if caminho.startswith("/api/pesquisas/") and caminho.endswith("/cancelar"):
            pid = caminho.split("/")[3]
            sql("UPDATE pesquisas SET cancelar=1 WHERE id=?", pid)
            return self._responder(200, {"ok": True})
        if caminho == "/api/energia":
            if dados.get("acao") not in ("desligar", "reiniciar"):
                return self._responder(400, {"erro": "ação desconhecida"})
            desligar_ou_reiniciar(dados["acao"])
            return self._responder(200, {"ok": True})
        self._responder(404, {"erro": "não encontrado"})

    def log_message(self, *args):
        pass


def pagina_painel():
    import painel
    try:
        with open(PAINEL, encoding="utf-8") as f:
            linhas = [json.loads(x) for x in f if x.strip()]
    except OSError:
        linhas = []
    return painel.html(linhas, saude())


def main():
    global DB, TOKEN
    DB = conectar()
    TOKEN = ler_token()
    threading.Thread(target=trabalhador, daemon=True).start()
    threading.Thread(target=vigia_status, daemon=True).start()
    import mcp_servidor
    servidor_mcp, _ = mcp_servidor.criar_servidor(sys.modules[__name__])
    threading.Thread(target=servidor_mcp.serve_forever, daemon=True).start()
    print(f"MCP no ar na porta {mcp_servidor.PORTA_MCP}", flush=True)
    print(f"Pesquisador no ar na porta {PORTA}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORTA), API).serve_forever()


if __name__ == "__main__":
    main()
