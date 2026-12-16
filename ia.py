"""Chamadas às IAs, só com a biblioteca padrão do Python (leve no Raspberry).

  Gemini Flash-Lite  planeja, pesquisa na web (busca do Google) e escreve o relatório
  Jev (TypeSafe)     triagem em volume: relevância e potencial de engajamento de cada item

As chaves ficam em arquivos (enviadas pelo enviar-chave.ps1, nunca pelo chat):
  ~/.config/assistente/gemini_key.txt
  ~/.config/assistente/typesafe_key.txt   (opcional: sem ela a triagem usa o próprio Gemini)

Tudo respeita as cotas grátis: se a API disser "limite" (429) ou "lotado" (503), espera e tenta
de novo, por horas se precisar. A pesquisa demora mais, mas não custa nada.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.request

import guardiao

PASTA_CHAVES = os.path.expanduser("~/.config/assistente")
URL_GEMINI = "https://generativelanguage.googleapis.com/v1beta/models/{}:generateContent"
URL_JEV = "https://api.typesafe.ai/v1/systemone"
# Leves primeiro (cota grátis maior); o Flash só se os leves não estiverem liberados para a chave
MODELOS_LEVES = ("gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3.5-flash", "gemini-flash-latest")
PAUSA = float(os.environ.get("PESQUISA_PAUSA", "4"))      # segundos entre chamadas ao Gemini
ESPERA_MAX = 30 * 60                                       # maior espera seguida por causa de limite


class SemChave(Exception):
    pass


class Cancelado(Exception):
    pass


def chave(nome):
    try:
        with open(os.path.join(PASTA_CHAVES, nome), encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


_conexoes = threading.local()


def _post(url, corpo, cabecalhos, tempo=60):
    """POST que reaproveita a conexão segura (uma por linha de trabalho e por site). Abrir uma conexão nova
    a cada pedido é o que mais pesa no processador do Raspberry; reaproveitando, o mesmo trabalho gasta bem menos.
    Erros saem iguais aos do urllib (HTTPError com o código; OSError quando a rede falha)."""
    import http.client
    import io
    from urllib.parse import urlsplit
    partes = urlsplit(url)
    caminho = partes.path + ("?" + partes.query if partes.query else "")
    dados = json.dumps(corpo).encode()
    cab = {"Content-Type": "application/json", "Connection": "keep-alive", **cabecalhos}
    abertas = getattr(_conexoes, "d", None)
    if abertas is None:
        abertas = _conexoes.d = {}
    for tentativa in (0, 1):
        con = abertas.get(partes.netloc)
        nova = con is None
        if nova:
            con = abertas[partes.netloc] = http.client.HTTPSConnection(partes.netloc, timeout=tempo)
        try:
            con.timeout = tempo
            if con.sock is not None:
                con.sock.settimeout(tempo)
            con.request("POST", caminho, dados, cab)
            r = con.getresponse()
            texto = r.read()
        except (http.client.HTTPException, OSError) as e:
            con.close()
            abertas.pop(partes.netloc, None)
            if nova or tentativa:       # conexão nova que falhou é falha de rede de verdade
                raise OSError(f"falha de rede: {e.__class__.__name__}") from e
            continue                    # conexão velha que o servidor fechou: abre outra e repete
        if r.getheader("Connection", "").lower() == "close":
            con.close()
            abertas.pop(partes.netloc, None)
        if r.status >= 400:
            raise urllib.error.HTTPError(url, r.status, r.reason, r.headers, io.BytesIO(texto))
        return json.loads(texto)


class Gemini:
    def __init__(self, deve_parar=lambda: False, aviso=print):
        self.deve_parar, self.aviso = deve_parar, aviso
        self.modelo_bom = None       # o primeiro que respondeu: os próximos pedidos vão direto nele
        self.ultima = 0.0
        self.tokens = {"entrada": 0, "saida": 0, "chamadas": 0}

    def _contar(self, dados):
        uso = dados.get("usageMetadata") or {}
        self.tokens["entrada"] += int(uso.get("promptTokenCount") or 0)
        self.tokens["saida"] += int(uso.get("candidatesTokenCount") or 0) + int(uso.get("thoughtsTokenCount") or 0)
        self.tokens["chamadas"] += 1

    def _esperar(self, segundos):
        fim = time.time() + segundos
        while time.time() < fim:
            if self.deve_parar():
                raise Cancelado()
            time.sleep(min(5, fim - time.time()))

    def chamar(self, corpo):
        """Manda o pedido; troca de modelo se um não existir para a chave; espera se bater limite."""
        k = chave("gemini_key.txt")
        if not k:
            raise SemChave("falta a chave do Gemini (gemini_key.txt)")
        espera = 30
        while True:
            guardiao.aguardar(self.deve_parar, self.aviso, Cancelado)       # quente ou travando: espera
            pausa = PAUSA * (3 if guardiao.economico() else 1)               # morno: vai mais devagar
            self._esperar(max(0.0, self.ultima + pausa - time.time()))
            modelos = ([self.modelo_bom] if self.modelo_bom else []) + [m for m in MODELOS_LEVES if m != self.modelo_bom]
            lotado = False
            for modelo in modelos:
                self.ultima = time.time()
                try:
                    dados = _post(URL_GEMINI.format(modelo), corpo, {"x-goog-api-key": k}, tempo=120)
                    self.modelo_bom = modelo
                    self._contar(dados)
                    return dados
                except urllib.error.HTTPError as e:
                    if e.code in (401, 403):
                        raise SemChave("a chave do Gemini foi recusada")
                    if e.code in (429, 503, 500):
                        lotado = True
                        continue            # tenta o próximo modelo; se todos lotados, espera
                    if e.code in (400, 404):
                        continue            # modelo indisponível para a chave ou não aceita o pedido
                    raise
                except (urllib.error.URLError, TimeoutError, OSError):
                    lotado = True           # sem internet: espera e tenta de novo
                    break
            if not lotado:
                raise RuntimeError("nenhum modelo do Gemini aceitou o pedido")
            self.aviso(f"limite ou sem internet: esperando {espera // 60 or 1} min")
            self._esperar(espera)
            espera = min(espera * 2, ESPERA_MAX)

    @staticmethod
    def _texto(dados):
        partes = dados.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        return "".join(p.get("text", "") for p in partes)

    def texto(self, prompt, sistema=None, temperatura=0.4, max_tokens=8000):
        corpo = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"temperature": temperatura, "maxOutputTokens": max_tokens}}
        if sistema:
            corpo["system_instruction"] = {"parts": [{"text": sistema}]}
        return self._texto(self.chamar(corpo))

    def json(self, prompt, esquema, sistema=None, temperatura=0.2, max_tokens=8000):
        corpo = {"contents": [{"role": "user", "parts": [{"text": prompt}]}],
                 "generationConfig": {"temperature": temperatura, "maxOutputTokens": max_tokens,
                                      "responseMimeType": "application/json", "responseSchema": esquema}}
        if sistema:
            corpo["system_instruction"] = {"parts": [{"text": sistema}]}
        return json.loads(self._texto(self.chamar(corpo)))

    def buscar_web(self, pergunta):
        """Pesquisa no Google pelo Gemini. Devolve (texto, [(título, link)]) das fontes usadas."""
        corpo = {"contents": [{"role": "user", "parts": [{"text": pergunta}]}],
                 "tools": [{"google_search": {}}],
                 "generationConfig": {"temperature": 0.3, "maxOutputTokens": 6000}}
        # Diferente do resto: poucas tentativas e desiste rápido. Na camada grátis dos modelos 3.x a
        # busca não existe, e a recusa pode vir como "limite" (429), que não melhora esperando.
        k = chave("gemini_key.txt")
        if not k:
            raise SemChave("falta a chave do Gemini (gemini_key.txt)")
        dados = None
        for tentativa in range(3):
            guardiao.aguardar(self.deve_parar, self.aviso, Cancelado)
            self._esperar(max(0.0, self.ultima + PAUSA - time.time()))
            for modelo in ([self.modelo_bom] if self.modelo_bom else []) + list(MODELOS_LEVES):
                self.ultima = time.time()
                try:
                    dados = _post(URL_GEMINI.format(modelo), corpo, {"x-goog-api-key": k}, tempo=120)
                    self._contar(dados)
                    break
                except urllib.error.HTTPError as e:
                    if e.code in (401, 403) and "search" not in e.read().decode("utf-8", "replace").lower():
                        raise SemChave("a chave do Gemini foi recusada")
                except (urllib.error.URLError, TimeoutError, OSError):
                    break
            if dados:
                break
            self._esperar(60)
        if not dados:
            raise RuntimeError("busca no Google recusada")
        meta = dados.get("candidates", [{}])[0].get("groundingMetadata", {})
        fontes = [(c.get("web", {}).get("title", ""), c.get("web", {}).get("uri", ""))
                  for c in meta.get("groundingChunks", []) if c.get("web")]
        return self._texto(dados), fontes


class Nota(float):
    """Um score (a média ponderada dos níveis) que também diz se a resposta veio dividida."""
    incerto = False


PICO_MINIMO = 0.30      # cada pico precisa ter pelo menos 30% de chance
PICO_DISTANCIA = 2      # os dois picos a 2 níveis ou mais um do outro (ex.: "fraca" e "forte")
VALE = 0.6              # e o meio entre eles bem mais baixo que os dois (senão é só espalhado, não dividido)


def dividida(prob):
    """True só quando há dois picos distantes com um vale no meio: aí a média esconderia uma dúvida real."""
    try:
        p = {int(k): float(v) for k, v in (prob or {}).items()}
    except (TypeError, ValueError):
        return False
    if not p:
        return False
    niveis = range(min(p), max(p) + 1)
    v = [p.get(n, 0.0) for n in niveis]
    picos = [i for i in range(len(v)) if v[i] >= PICO_MINIMO
             and (i == 0 or v[i] >= v[i - 1]) and (i == len(v) - 1 or v[i] >= v[i + 1])]
    for a in picos:
        for b in picos:
            if b - a >= PICO_DISTANCIA and max(v[a + 1:b]) < VALE * min(v[a], v[b]):
                return True
    return False


def _resposta(r):
    """noul -> probabilidade do sim · score -> Nota (média, com .incerto) · choice -> {choice, probabilities}."""
    if "noul" in r:
        return float(r["noul"])
    if "score" in r:
        # a média mantém a nuance para ordenar e comparar; o alerta pega quando ela esconderia dois picos
        n = Nota(float(r["score"]))
        n.incerto = dividida(r.get("probabilities"))
        return n
    if "choice" in r:
        return {"choice": r["choice"], "probabilities": r.get("probabilities") or {}}
    raise RuntimeError(f"resposta do Jev em formato desconhecido: {list(r)}")


class Jev:
    """Triagem barata em volume. Cada item é um "estado"; as perguntas são fixas por pesquisa."""

    def __init__(self, deve_parar=lambda: False, aviso=print):
        self.deve_parar, self.aviso = deve_parar, aviso
        self.k = chave("typesafe_key.txt")
        self.tokens = {"entrada": 0, "saida": 0, "chamadas": 0}
        self._trava = threading.Lock()          # várias perguntas ao mesmo tempo (triagem em paralelo)

    @property
    def ligado(self):
        return bool(self.k)

    def perguntar(self, estado, perguntas, modelo):
        """Um pedido ao Jev (formato da API oficial: /v1/systemone). Devolve {nome: probabilidade do sim}.

        Uma chamada que falha vira erro, nunca resposta (um erro não pode virar "não").
        """
        if not self.k:
            raise SemChave("falta a chave da TypeSafe (typesafe_key.txt)")
        corpo = {"model": modelo, "state": estado, "questions": perguntas}
        espera = 10
        while True:
            if self.deve_parar():
                raise Cancelado()
            guardiao.aguardar(self.deve_parar, self.aviso, Cancelado)
            try:
                r = _post(URL_JEV, corpo, {"Authorization": f"Bearer {self.k}"}, tempo=30)
                respostas = r["answers"]
                uso = r.get("usage") or {}
                with self._trava:
                    self.tokens["entrada"] += int(uso.get("input_tokens") or 0)
                    self.tokens["saida"] += int(uso.get("output_tokens") or 0)
                    self.tokens["chamadas"] += 1
                return {nome: _resposta(respostas[nome]) for nome in perguntas}
            except urllib.error.HTTPError as e:
                if e.code in (401, 403):
                    raise SemChave("a chave da TypeSafe (Jev) foi recusada")
                if e.code not in (429, 500, 502, 503):
                    detalhe = e.read().decode("utf-8", "replace")[:300]
                    raise RuntimeError(f"Jev recusou o pedido ({e.code}): {detalhe}")
            except (urllib.error.URLError, TimeoutError, OSError):
                pass
            time.sleep(espera)
            espera = min(espera * 2, 600)
