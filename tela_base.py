#!/usr/bin/env python3
"""Utilitários das telas do garimpo: fontes, cores, framebuffer e leitura do status da missão."""
import json
import os
import sys
import threading
import time
import urllib.request

from PIL import Image, ImageDraw, ImageFont

PASTA = os.path.dirname(os.path.abspath(__file__))
W, H = 800, 480
FPS = 6
FUNDO = (20, 20, 22)
LARANJA = (217, 119, 87)
LARANJA_CLARO = (255, 190, 155)
CORES = {"padrao": (LARANJA, LARANJA_CLARO)}
BRANCO = (236, 236, 236)
CINZA = (150, 150, 158)
CINZA_ESCURO = (84, 84, 92)
VERDE = (78, 201, 120)
AZUL = (110, 170, 255)
VERMELHO = (235, 90, 90)
FAIXA = (38, 38, 42)

FONTE_TEXTO = os.path.join(PASTA, "fontes", "VT323-Regular.ttf")
FONTE_TITULO = os.path.join(PASTA, "fontes", "PressStart2P-Regular.ttf")
FONTE_SIMBOLO = next((c for c in ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
                                  "C:/Windows/Fonts/seguisym.ttf") if os.path.exists(c)), None)
ESTRELA = "✢✳✶✻✽✻✶✳"            # vai e volta: a estrelinha "se forma" e desfaz, sem pular
ESTRELA_PARADO = "✢✳✶✻✽✻✶✳"          # sem o pontinho: girando suave, sem parecer que pisca
APAGAR_DEPOIS = int(os.environ.get("GARIMPO_APAGAR_DEPOIS", "0"))     # 0 = nunca apaga (esta tela fica branca sem sinal)
ETAPAS = (("coletando", "Coletar", "Coletando"), ("triando", "Triar", "Triando"),
          ("pronto", "Entregar", "Entregando"))
ESPERANDO = ("Esfriando", "Sistema sobrecarregado", "Pouca memória", "limite", "Placa normal")

_fontes = {}


def fonte(px, tipo="texto"):
    chave = (px, tipo)
    if chave not in _fontes:
        caminho = {"texto": FONTE_TEXTO, "titulo": FONTE_TITULO, "simbolo": FONTE_SIMBOLO}[tipo]
        _fontes[chave] = ImageFont.truetype(caminho, px)
    return _fontes[chave]


def escrever(d, xy, t, px, cor, tipo="texto", **kw):
    d.text(xy, t, font=fonte(px, tipo), fill=cor, fontmode="1", **kw)     # sem suavizar: pixelado
    return d.textlength(t, font=fonte(px, tipo))


def simbolo(d, xy, t, px, cor):
    d.text(xy, t, font=fonte(px, "simbolo"), fill=cor)


def caber(t, px, largura, tipo="texto"):
    f = fonte(px, tipo)
    if f.getlength(t) <= largura:
        return t
    while t and f.getlength(t + "…") > largura:
        t = t[:-1]
    return t.rstrip() + "…"


def primeira_linha(t):
    return (t or "").strip().split("\n")[0]


# ---------------------------------------------------------------- onde desenhar

class Framebuffer:
    """Escreve pedaços da imagem direto na tela (/dev/fb0), linha a linha (32 ou 16 bits)."""

    def __init__(self):
        import numpy as np
        self.np = np
        ler = lambda n: open(f"/sys/class/graphics/fb0/{n}").read().strip()
        self.bpp = int(ler("bits_per_pixel"))
        self.passo = int(ler("stride"))
        larg, alt = (int(v) for v in ler("virtual_size").split(","))
        self.mem = np.memmap("/dev/fb0", dtype=np.uint8, mode="r+", shape=(alt, self.passo))

        self.convertidos = {}       # imagens que se repetem (quadros, brilho...): convertidas uma vez só

    def colar(self, img, x, y, guardar=False):
        np = self.np
        pronto = self.convertidos.get(id(img)) if guardar else None
        if pronto is not None:
            h, larg = pronto.shape
            self.mem[y:y + h, x * (self.bpp // 8):x * (self.bpp // 8) + larg] = pronto
            return
        a = np.asarray(img.convert("RGB"), dtype=np.uint8)
        h, w, _ = a.shape
        if self.bpp == 32:
            bgra = np.empty((h, w, 4), np.uint8)
            bgra[..., 0], bgra[..., 1], bgra[..., 2], bgra[..., 3] = a[..., 2], a[..., 1], a[..., 0], 255
            linhas = bgra.reshape(h, w * 4)
            self.mem[y:y + h, x * 4:(x + w) * 4] = linhas
        else:                                   # 16 bits (RGB565)
            r, g, b = (a[..., i].astype(np.uint16) for i in range(3))
            v = ((r >> 3) << 11) | ((g >> 2) << 5) | (b >> 3)
            linhas = v.astype("<u2").view(np.uint8).reshape(h, w * 2)
            self.mem[y:y + h, x * 2:(x + w) * 2] = linhas
        if guardar:
            self.convertidos[id(img)] = linhas.copy()


class Imagem:
    """Para a prévia no notebook: junta os pedaços numa imagem e guarda os quadros num GIF."""

    def __init__(self):
        self.img = Image.new("RGB", (W, H), FUNDO)
        self.quadros = []

    def colar(self, img, x, y, guardar=False):
        self.img.paste(img, (x, y))


# ---------------------------------------------------------------- dados (API local do pesquisador)

class Dados:
    def __init__(self, api):
        self.api = api.rstrip("/")
        self.foto = None
        self.mudou = threading.Event()

    def _get(self, caminho):
        with urllib.request.urlopen(self.api + caminho, timeout=5) as r:
            return json.load(r)

    def ler(self):
        try:
            saude = self._get("/api/saude")
            lista = self._get("/api/pesquisas")
            ativa = next((p for p in reversed(lista) if p["etapa"] not in ("pronto", "erro", "cancelada")), None)
            if ativa:
                ativa = self._get(f"/api/pesquisas/{ativa['id']}")
            foto = {"saude": saude, "ativa": ativa, "recentes": lista[:6], "ok": True}
        except Exception:
            foto = {"saude": {}, "ativa": None, "recentes": [], "ok": False}
        # Só conta como "mudou" o que pede redesenhar o fundo; temperatura, memória e carga variam o tempo
        # todo e são atualizadas à parte, no cantinho da barra de status (ver Tela.status)
        anterior = self.foto
        self.foto = foto
        if self._chave(foto) != self._chave(anterior):
            self.mudou.set()

    @staticmethod
    def _chave(foto):
        if not foto:
            return None
        saude = {k: v for k, v in foto["saude"].items() if k not in ("temp", "carga", "memoria_livre_mb", "energia")}
        ativa = dict(foto["ativa"] or {})
        ativa.pop("atualizado", None)
        recentes = [(p["id"], p["etapa"]) for p in foto["recentes"]]
        return json.dumps([saude, ativa, recentes, foto["ok"]], sort_keys=True, default=str)

    def vigiar(self):
        while True:
            self.ler()
            time.sleep(2)


# ---------------------------------------------------------------- a tela

def luz(ligar, destino=None):
    """Parado: apaga a luz pelo controle da tela, se ela tiver; se não tiver (caso desta tela HDMI de 5"),
    deixa a tela toda PRETA com o sinal ligado. Cortar o sinal HDMI deixa essa tela BRANCA, então não faz isso."""
    import glob
    import subprocess
    subprocess.run(["vcgencmd", "display_power", "1"], capture_output=True, timeout=5)   # sinal sempre ligado
    controles = glob.glob("/sys/class/backlight/*/bl_power")
    for caminho in controles:
        try:
            with open(caminho, "w") as f:
                f.write("0" if ligar else "1")
        except OSError:
            pass
    if not ligar and destino is not None:
        destino.colar(Image.new("RGB", (W, H), (0, 0, 0)), 0, 0)
    print("Tela:", "acesa" if ligar else ("luz apagada" if controles else "preta (sem controle de luz)"), flush=True)


def preparar_console():
    """Esconde o cursor do console e impede a tela de apagar sozinha (senão o texto dele aparece por cima)."""
    try:
        with open("/dev/tty1", "w") as t:
            t.write("\033[?25l\033[9;0]\033[2J")
        with open("/sys/class/graphics/fbcon/cursor_blink", "w") as f:
            f.write("0")
    except OSError:
        pass
