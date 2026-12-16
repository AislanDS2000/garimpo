#!/usr/bin/env python3
"""Tela do garimpo: chuva de código em loop, com o mascote embaixo do guarda-chuva (café, letra na mão, cochilo).
A animação é sempre a mesma; na missão só muda o texto embaixo. Tocou nele: dorme em pé, depois chá; tocou na chuva: ele fala. A chuva é feita de código e das perguntas reais.
Só redesenha o que muda, escrevendo direto na memória da tela (leve: 16 quadros por segundo no Raspberry 3)."""
import collections
import gc
import math
import os
import random
import re
import struct
import threading
import time

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import tela_base as t
from tela_base import H, W, caber, escrever, fonte, primeira_linha

FPS = 16
BALAO = (226, 246, 232)
MEDIR = os.environ.get("GARIMPO_MEDIR") == "1"
PRETO = (3, 7, 5)
CW, CH = 16, 20
COLS, LUZ = W // CW, 400
ROWS = LUZ // CH - 1
SW, SH = 240, 180                      # espaço do mascote com o guarda-chuva
SX, SY = (W - SW) // 2, LUZ - 2 - SH
X0, Y0 = SW // 2 - 54, SH - 60         # canto do corpo dele dentro do espaço
TOPO_PANO, RAIO = 20, 104              # guarda-chuva: altura do topo e meia largura
VERDES = ((225, 255, 235), (80, 240, 140), (36, 170, 90), (20, 104, 56), (11, 58, 34))      # textos e respingos
CAUDA = ((225, 255, 235), (110, 246, 160), (64, 215, 120), (44, 180, 96), (31, 144, 76), (22, 110, 59), (15, 78, 43), (9, 46, 27))
LARANJA, ESCURO, LOUCA = t.LARANJA, (24, 18, 16), (232, 232, 236)
CODIGO = ("while True: missao = esperar()", "itens += buscar(fonte, termo)", "for item in itens: avaliar(item)",
          "nota = jev.forca(item)", "if nota > 3: guardar(item)", "melhores = ordenar(itens)", "return entregar(melhores)",
          "cobertura = medir(temas)", "links = achar(melhores)", "def pesquisar(pergunta):", "del itens")


CONVERSA = ("opa, chamou?", "tá chovendo código hoje, hein?", "bora pesquisar o quê?", "um cafezinho antes da missão?",
            "cuidado com o meu guarda-chuva!", "manda a missão que eu vou!", "adoro barulho de código", "aqui embaixo tá sequinho")
EM_MISSAO = ("calma, tô pesquisando...", "já já eu trago!", "tô de olho em tudo", "essa missão tá boa, hein?")
ACORDOU = ("hã? tô acordado!", "opa, chazinho!", "eu só fechei os olhos...")
BOA_NOITE = ("só um cochilinho...", "boa noite...", "me acorda se chover missão")


NOME = os.environ.get("GARIMPO_NOME", "amigo")


def com_nome(frase):
    """'só um cochilinho...' -> 'só um cochilinho, amigo...'; em 'hein?' o nome vem antes."""
    if frase.endswith(", hein?"):
        return frase[:-7] + f", hein, {NOME}?"
    corpo = frase.rstrip(".!?")
    return f"{corpo}, {NOME}{frase[len(corpo):]}"


# ------------------------------------------------------------------ o guarda-chuva e o mascote

def cupula(dx, dy):
    img = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, topo = SW // 2 + dx, TOPO_PANO + dy
    d.rectangle((X0 + 96, topo + 20, X0 + 100, Y0 + 34), fill=(150, 200, 170))
    for k in range(11):
        larg = int(RAIO * math.sqrt(1 - ((10 - k) / 11) ** 2)) // 6 * 6
        d.rectangle((cx - larg, topo + k * 5, cx + larg, topo + k * 5 + 4), fill=(18, 88, 50) if k > 8 else (26, 120, 68))
    for x in range(-96, 97, 24):
        d.rectangle((cx + x - 4, topo + 55, cx + x + 3, topo + 60), fill=(18, 88, 50))
    d.rectangle((cx - 2, topo - 8, cx + 2, topo), fill=(150, 200, 170))
    return img


def caneca(d, x, y, cheia=0.0, cor=(96, 58, 34)):
    """x, y = canto de cima à esquerda; 24x24."""
    d.rectangle((x - 7, y + 5, x, y + 17), outline=LOUCA, width=3)
    d.rectangle((x, y, x + 23, y + 23), fill=LOUCA)
    d.rectangle((x + 3, y, x + 20, y + 4), fill=(60, 62, 66))
    if cheia:
        d.rectangle((x + 3, y + 1, x + 20, y + 4), fill=cor)


def fumaca(d, x, y, f):
    for k in range(3):
        q = int((f * 2 + k * 5) % 14)
        d.rectangle((x + k * 8 + (q // 4 % 2) * 2, y - q, x + k * 8 + (q // 4 % 2) * 2 + 2, y - q + 4), fill=(120 - q * 5, 135 - q * 5, 126 - q * 5))


def xicara(d, x, y, fino):
    caneca(d, x, y, 1, (204, 146, 62))
    d.line((x + 18, y, x + 18, y + 10), fill=(120, 120, 124))     # o saquinho do chá
    d.rectangle((x + 15, y + 10, x + 21, y + 16), fill=(60, 170, 96))
    if fino is not None:
        fumaca(d, x + 2, y - 10, fino)


PEGANDO, SONO = 18, 48                 # passos (4 por segundo) até pegar no sono e de cada volta dormindo


def dormindo(d, fino):
    """Dorme em pé, sem sair do lugar: boceja, os olhos pesam, e depois só respira (com bolhinha no nariz e Z subindo)."""
    x0, chao = X0, Y0 + 48
    pegando = fino < PEGANDO
    n = fino if pegando else fino - PEGANDO
    ar = 0.0 if pegando and n < 10 else .5 - .5 * math.cos((n - 10) / 8 * 2 * math.pi if pegando else n / 16 * 2 * math.pi)      # 0 = soltou, 1 = encheu
    if pegando and 2 <= n < 8:                                    # bocejo: estica
        ar = math.sin((n - 2) / 6 * math.pi) * 2
    pesa = 0 if pegando and n < 8 else 4                          # relaxado, um pouco mais baixo
    if not pegando and 40 <= n < 44:                              # uma pescadinha de cabeça por volta
        pesa += round(5 * math.sin((n - 40) / 4 * math.pi))
    topo = round(chao - 48 + pesa - ar * 4)
    largo = 0 if ar > 1 else round(2 * (1 - ar)) if pesa else 0   # solta o ar: fica mais baixinho e gordinho

    def r(x, y, x2, y2, cor=LARANJA):
        d.rectangle((x0 + x, round(y), x0 + x2 - 1, round(y2) - 1), fill=cor)
    r(18 - largo, topo, 90 + largo, chao)
    r(90, chao - 24, 102, chao - 12)                              # a mão do guarda-chuva não solta
    braco = chao - 24 + (pesa and 5) + round(2 * (1 - min(1, ar)))
    boceja = pegando and 3 <= n < 7
    if boceja:
        braco = topo + 26
    r(6 - largo, braco, 18, braco + 12)
    for x in (24, 36, 66, 78):
        r(x, chao, x + 6, chao + 12)
    ol = topo + 16
    if pegando and n < 2:                                         # olhos pesando
        for x in (30, 72):
            r(x, ol - 2, x + 6, ol + 8, ESCURO)
    elif pegando and 8 <= n < 13:
        fecha = 5 if 9 <= n < 10 or n >= 12 else 8                # pisca devagar, lutando contra o sono
        for x in (30, 72):
            r(x, ol + 8 - (12 - fecha), x + 6, ol + 8, ESCURO)
    else:                                                         # fechados, em curva
        for x in (24, 66):
            r(x, ol + 2, x + 4, ol + 5, ESCURO), r(x + 4, ol + 5, x + 14, ol + 8, ESCURO), r(x + 14, ol + 2, x + 18, ol + 5, ESCURO)
    if boceja:
        a = round(7 * math.sin((n - 3) / 4 * math.pi))
        r(54 - 4 - a // 2, ol + 14 - a // 2, 54 + 4 + a // 2, ol + 16 + a, (96, 40, 30))
    if not pegando and n < 40:                 # bolhinha: cresce e encolhe com a respiração
        raio = 2 + round(8 * ar)
        bx, by = x0 + 60 + raio, ol + 12 + raio // 3
        d.ellipse((bx - raio, by - raio, bx + raio, by + raio), fill=(120, 190, 225), outline=(206, 236, 248))
        if raio > 5:
            d.rectangle((bx - raio // 2, by - raio // 2, bx - raio // 2 + 2, by - raio // 2 + 2), fill=(240, 250, 255))
    if not pegando and 40 <= n < 41.5:                            # ploc!
        for k in range(6):
            a, q = k * math.pi / 3, 9 + (n - 40) * 8
            x, y = x0 + 70 + q * math.cos(a), ol + 15 + q * math.sin(a)
            d.rectangle((x - 1, y - 1, x + 1, y + 1), fill=(170, 220, 240))
    if not pegando:
        for k in range(3):                                        # Z: nasce pequeno, sobe em curva, cresce e apaga
            q = (n / 16 + k / 3) % 1
            px_ = (16, 20, 24)[min(2, int(q * 3))]
            luz = int(225 * min(1, q * 5, (1 - q) * 2.2))
            if luz > 30:
                escrever(d, (round(x0 - 2 - q * 38 + 5 * math.sin(q * 9)), round(topo - 2 - q * 46)), "Z" if q > .5 else "z", px_, (luz, luz, luz))


def mascote(papel, fino):
    """fino = posição em meios passos: a pose usa o inteiro; fumaça, letra e respiração usam a fração."""
    f = int(fino)
    img = Image.new("RGBA", (SW, SH), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x0, y0 = X0, Y0

    def px(x, y, w=1, h=1.0, cor=LARANJA):
        d.rectangle((x0 + x * 6, y0 + int(y * 12), x0 + (x + w) * 6 - 1, y0 + int((y + h) * 12) - 1), fill=cor)

    def corpo(olhos="normal", esq=2.0, pernas=(1.0, 1.0), dx=0, agacha=0.0):
        nonlocal y0
        y0 += int(agacha)
        px(3, 0, 12, 4), px(1, esq, 2), px(15, 2 - agacha / 12, 2)
        for k, x in enumerate((4, 6, 11, 13)):
            px(x, 4, 1, pernas[k // 2] - agacha / 12)
        if olhos == "aperta":                                     # > <
            for k, (a, b) in enumerate(((4, 12.5), (5, 11.5), (4, 12.5))):
                px(a, .75 + k * .5, 1.5, .5, ESCURO), px(b, .75 + k * .5, 1.5, .5, ESCURO)
        elif olhos == "feliz":
            for x in (5, 12):
                px(x - 1, 1.5, 1, .5, ESCURO), px(x, 1, 1, .5, ESCURO), px(x + 1, 1.5, 1, .5, ESCURO)
        elif olhos == "dorme":
            px(4, 1.75, 3, .34, ESCURO), px(11, 1.75, 3, .34, ESCURO)
        else:
            y = {"cima": .5, "baixo": 1.5}.get(olhos, 1)
            px(5 + dx, y, 1, 1, ESCURO), px(12 + dx, y, 1, 1, ESCURO)

    if papel == "guarda":
        corpo("aperta" if f % 14 == 13 else "normal", dx=(0, 0, 0, 0, 0, 0, -1, -1, 0, 0, 1, 1, 0, 0)[f % 14], agacha=f // 4 % 2)
    elif papel == "sono":
        dormindo(d, fino)
    elif papel == "cha":                                          # acorda no susto e toma um chá
        if f < 3:
            y0 -= (8, 4, 0)[f]
            corpo("cima", .4, (1.4, 1.4) if f < 2 else (1, 1))
        elif f < 6:
            corpo("feliz", 2)
            xicara(d, 50, y0 + 18, fino)
        elif f < 13 or f >= 25:
            corpo("aperta", 5, agacha=f % 2)
            d.rectangle((x0 + 18, y0 + 30, x0 + 47, y0 + 41), fill=LARANJA)
            xicara(d, x0 + 42, y0 + 26 - f % 2 * 2, None)
            d.rectangle((x0 + 30, y0 + 34, x0 + 45, y0 + 43), fill=(196, 102, 70))
        else:
            corpo("feliz" if f < 18 else "aperta" if f == 22 else "normal", 2, agacha=(f % 2) * 2 if f < 18 else 0)
            xicara(d, 50, y0 + 18, fino)
    elif papel == "fala":                                         # fala: pulinho e bracinho
        corpo("feliz" if f % 8 < 5 else "normal", (.6, 1.2)[f % 2] if f < 6 else 1.6, agacha=(f % 2) * 2 if f < 6 else 0)
    elif papel == "cafe":
        chao, n = SH - 24, f % 32
        if n < 16:                                                # a caneca no chão
            caneca(d, 40, chao, 1)
            fumaca(d, 43, chao - 8, fino)
            corpo("baixo" if n % 8 < 6 else "normal" if n < 14 else "aperta", 2.2, dx=-1 if n < 14 else 0)
        elif n < 18:                                              # abaixa e pega
            corpo("baixo", 3, dx=-1, agacha=6)
            caneca(d, 46, chao - 6, 1)
        elif n < 20:
            corpo("feliz", 2)
            caneca(d, 52, y0 + 18, 1)
            fumaca(d, 56, y0 + 8, fino)
        elif n < 26:                                              # gole gostoso: > <
            corpo("aperta", 5, agacha=n % 2)
            d.rectangle((x0 + 18, y0 + 30, x0 + 47, y0 + 41), fill=LARANJA)
            caneca(d, x0 + 42, y0 + 26 - n % 2 * 2, 1)
            d.rectangle((x0 + 30, y0 + 34, x0 + 45, y0 + 43), fill=(196, 102, 70))
        elif n < 30:                                              # ahh
            corpo("feliz", 2, agacha=(n % 2) * 2)
            caneca(d, 52, y0 + 18)
            fumaca(d, x0 + 40, y0 - 6, fino)
        else:
            corpo("baixo", 3, dx=-1, agacha=6)
            caneca(d, 44, chao - 4)
    elif papel == "mao":                                # uma letra pousa na mão; ele olha e solta
        n, l = f % 16, "{=+<:>*7"[(f // 16) % 8]
        bx, by = x0 + 4, y0 - 4
        if n < 5:
            escrever(d, (bx, int(TOPO_PANO + 56 + fino % 16 * 6)), l, 24, VERDES[1])
            corpo("cima", 1.2, dx=-1)
        elif n < 11:
            corpo("normal" if n < 9 else "aperta", 1.2 + (n == 5) * .3, dx=-1)
            escrever(d, (bx, by - 10 + (n == 5) * 3), l, 24, VERDES[0])
        else:
            corpo("feliz", .4, dx=0)
            q = fino % 16 - 11
            escrever(d, (int(bx - q * 12), int(by - 14 - q * 9 + q * q)), l, 24, VERDES[min(4, int(q))])
    return img


CICLOS = {"guarda": 56, "cafe": 32, "mao": 64, "sono": PEGANDO + SONO, "cha": 32, "fala": 16}


def fazer_luz(forca):
    m = Image.new("L", (W, 56), 0)
    d = ImageDraw.Draw(m)
    for x in range(0, W, 4):
        a = max(0.0, 1 - abs(x - W / 2) / (W * .46)) ** 1.4
        d.rectangle((x, 26, x + 3, 29), fill=int(min(255, 230 * a * forca)))
    m = m.filter(ImageFilter.GaussianBlur(4))
    return Image.composite(Image.new("RGB", m.size, (60, 255, 130)), Image.new("RGB", m.size, PRETO), m).crop((0, 26, W, 50))


def pontos(img):
    """Imagem -> pontos da tela (32 bits, azul-verde-vermelho). Transparente vira 0."""
    if img.mode == "RGBA":
        a = np.asarray(img)
        return np.where(a[..., 3] > 110, np.frombuffer(img.convert("RGB").tobytes("raw", "BGRX"), "<u4").reshape(a.shape[:2]) | 0xFF000000, 0).astype("<u4")
    return (np.frombuffer(img.convert("RGB").tobytes("raw", "BGRX"), "<u4") | np.uint32(0xFF000000)).reshape(img.height, img.width)


LETRAS = "".join(map(chr, range(32, 127))) + "áàâãéêíóôõúüçÁÀÂÃÉÊÍÓÔÕÚÇ°ºª·…–—“”"
_mascaras = {}


def mascara(l, px):
    m = _mascaras.get((l, px))
    if m is None:
        img = Image.new("L", (max(1, round(fonte(px).getlength(l))), px + 2), 0)
        escrever(ImageDraw.Draw(img), (0, 0), l, px, 255)
        m = _mascaras[(l, px)] = np.asarray(img) > 110
    return m


def ponto(cor):
    return np.uint32(0xFF000000 | cor[0] << 16 | cor[1] << 8 | cor[2])


def linha(texto, px, cor, fundo):
    """Uma linha de texto em pontos da tela."""
    m = np.concatenate([mascara(l, px) for l in texto or " "], axis=1)
    return np.where(m, ponto(cor), ponto(fundo)).astype("<u4")


class Camada:
    """Um desenho com partes transparentes, já recortado e pronto para colar."""

    def __init__(self, img):
        self.x, self.y, x2, y2 = img.getbbox() or (0, 0, 1, 1)
        self.p = pontos(img.crop((self.x, self.y, x2, y2)))
        self.m = self.p != 0
        self.x2, self.y2 = x2, y2

    def colar(self, ped, x0, y0, rx, ry):
        """Cola em ped (que começa em rx, ry na tela) com o canto do desenho inteiro em x0, y0."""
        ax, ay = x0 + self.x - rx, y0 + self.y - ry
        h, w = self.p.shape
        a, b, c, d = max(0, ax), max(0, ay), min(ped.shape[1], ax + w), min(ped.shape[0], ay + h)
        if c > a and d > b:
            np.copyto(ped[b:d, a:c], self.p[b - ay:d - ay, a - ax:c - ax], where=self.m[b - ay:d - ay, a - ax:c - ax])


# ------------------------------------------------------------------ a tela

class TelaGuardaChuva:
    def __init__(self, destino, dados):
        self.destino, self.dados = destino, dados
        mem = getattr(destino, "mem", None)                       # no Raspberry: a própria memória da tela
        self.tela = mem.view("<u4") if mem is not None and destino.bpp == 32 else None
        self.base = np.full((LUZ, W), pontos(Image.new("RGB", (1, 1), PRETO))[0, 0], "<u4")      # só a chuva
        self.sorte = random.Random(5)
        self.f, self.status_em, self.frase = 0, 0.0, None
        self.glifos, self.poses, self.gotas_img, self.difs = {}, {}, {}, {}
        self.vazio = pontos(Image.new("RGB", (CW, CH), PRETO))
        self.luzes = [pontos(fazer_luz(.5 + k * .07)) for k in range(12)]
        self.luz_alvo, self.luz_nivel = 0, -1
        self.papel, self.desde = "guarda", 0
        self.corpo = self.pano = self.pose = self.balanco = None
        self.missao, self.aviso = None, ("", 0.0)
        self.balao = self.balao_r = self.rodape_texto = None
        self.toques = collections.deque(maxlen=4)                 # (x, y) de cada toque na tela
        self.conversa = self.sem_nome = 0
        self.proximo_nome = 2                                     # a cada 2 a 4 falas
        self.gotas = []                                           # [x, y, vx, vy, letra, vida, escorre?]
        self.textos = list(CODIGO)
        self.lims = [self._limite(i) for i in range(COLS)]
        self.panos = [self._pano_y(x) for x in range(W)]
        self.cel = [[None] * ROWS for _ in range(COLS)]           # o desenho que está em cada célula
        sombra = np.zeros((LUZ, W), bool)                         # por onde o guarda-chuva passa ao balançar
        for k in range(112):
            b = self.balanco_em(k)
            if b not in self.poses:
                self.poses[b] = Camada(cupula(*b))
            p = self.poses[b]
            sombra[SY + p.y:SY + p.y2, SX + p.x:SX + p.x2] |= p.m[:LUZ - SY - p.y]
        self.atras = [[bool(sombra[r * CH:r * CH + CH, i * CW:i * CW + CW].any()) for r in range(ROWS)] for i in range(COLS)]
        self.cols = [self.nova_coluna(i, True) for i in range(COLS)]
        self.mostrar(np.full((H, W), self.base[0, 0], "<u4"), 0, 0)
        self.cena = self.roteiro()

    def mostrar(self, p, x, y):
        if self.tela is not None:
            h, w = p.shape
            self.tela[y:y + h, x:x + w] = p
        else:                                                     # prévia no computador
            b = np.ascontiguousarray(p).view(np.uint8).reshape(p.shape + (4,))
            self.destino.colar(Image.fromarray(b[..., 2::-1].copy()), x, y)

    # ---------- letras

    def glifo(self, l, tom):
        g = self.glifos.get((l, tom))
        if g is None:
            img = Image.new("RGB", (CW, CH), PRETO)
            escrever(ImageDraw.Draw(img), (3, -3), l, 24, CAUDA[tom])
            g = self.glifos[(l, tom)] = pontos(img)
        return g

    def _pano_y(self, x):
        """Altura do pano na tela, na posição x (None = fora do guarda-chuva)."""
        dx = abs(x - W / 2)
        if dx > RAIO - 2:
            return None
        return SY + TOPO_PANO + 5 * (10 - 11 * math.sqrt(1 - (dx / RAIO) ** 2))

    def _limite(self, i):
        y = self._pano_y(i * CW + CW / 2)
        return ROWS if y is None else int(math.ceil((y + 4) / CH))   # a última letra entra atrás do pano

    def por(self, i, r, g):
        """Põe um desenho de letra numa célula."""
        col = self.cel[i]
        if col[r] is g:
            return
        col[r] = g
        x, y = i * CW, r * CH
        self.base[y:y + CH, x:x + CW] = g
        b = self.balao_r
        if self.atras[i][r] or b and x < b[2] and x + CW > b[0] and y < b[3] and y + CH > b[1]:
            return self.compor(x, y, x + CW, y + CH)              # passa por trás do guarda-chuva ou do balão
        self.mostrar(g, x, y)

    # ---------- montar pedaços: chuva, guarda-chuva, mascote e respingos

    def compor(self, x, y, x2, y2):
        x, y, x2, y2 = max(0, int(x)), max(0, int(y)), min(W, int(x2)), min(LUZ - 2, int(y2))
        if x2 <= x or y2 <= y:
            return
        ped = self.base[y:y2, x:x2].copy()
        if self.pano is not None and x < SX + SW and x2 > SX and y2 > SY:
            self.pano.colar(ped, SX, SY, x, y)
            self.corpo.colar(ped, SX, SY, x, y)
        for g in self.gotas:
            if g[0] < x2 and g[0] + 12 > x and g[1] < y2 and g[1] + 22 > y:
                self.gota_img(g).colar(ped, int(g[0]), int(g[1]), x, y)
        b = self.balao_r
        if b and x < b[2] and x2 > b[0] and y < b[3] and y2 > b[1]:
            bx, by, p, m = self.balao
            a, t_, c, e = max(x, b[0]), max(y, b[1]), min(x2, b[2]), min(y2, b[3])
            np.copyto(ped[t_ - y:e - y, a - x:c - x], p[t_ - by:e - by, a - bx:c - bx], where=m[t_ - by:e - by, a - bx:c - bx])
        self.mostrar(ped, x, y)

    def gota_img(self, g):
        tom = (2 + (g[5] > 18)) if g[6] else min(4, g[5] // 5)
        chave = (g[4], tom)
        c = self.gotas_img.get(chave)
        if c is None:
            i = Image.new("RGBA", (12, 22), (0, 0, 0, 0))
            escrever(ImageDraw.Draw(i), (1, -2), g[4], 24, VERDES[tom])
            c = self.gotas_img[chave] = Camada(i) if i.getbbox() else Camada(Image.new("RGBA", (1, 1), PRETO + (255,)))
        return c

    def respingar(self, i, letra):
        """A letra bateu no pano: pula para cima e para o lado de fora."""
        x = i * CW + CW // 2
        y = self.panos[x]
        if y is None or letra in " .,:" or len(self.gotas) > 11:
            return
        lado = 1 if x > W / 2 else -1
        self.gotas.append([x - 6, y - 22, lado * self.sorte.uniform(1, 4), -self.sorte.uniform(5, 8), letra, 0, False])

    def mover_gotas(self):
        if self.f % 10 == 0:                                      # escorrendo pelas pontas
            lado = 1 if self.f % 20 else -1
            self.gotas.append([W // 2 + lado * 108 - 4, SY + TOPO_PANO + 48, 0, 3.2, "0{=+}7<A:R>9"[self.f // 10 % 12], 0, True])
        vivas, velhas = [], self.gotas
        sujos = []
        for g in velhas:
            x, y = g[0], g[1]
            g[0] += g[2]
            g[1] += g[3]
            g[5] += 1
            if not g[6]:
                g[3] += .95
                cx = int(g[0]) + 6
                chao = self.panos[cx] if 0 <= cx < W else None
                if chao is not None and g[3] > 0 and g[1] > chao - 20:       # escorre pelo pano
                    g[1], g[3] = chao - 20, .5
                    g[2] = math.copysign(max(abs(g[2]), 3.5), cx - W / 2)
            if g[5] < (32 if g[6] else 22) and 0 < g[0] < W - 12 and g[1] < LUZ - 20:
                vivas.append(g)
                sujos.append((min(x, g[0]), min(y, g[1]), max(x, g[0]) + 13, max(y, g[1]) + 23))
            else:
                sujos.append((x, y, x + 13, y + 23))
        self.gotas = vivas
        for r in sujos:
            self.compor(*r)

    # ---------- chuva: cada coluna escreve uma linha de código, de cima para baixo

    def nova_coluna(self, i, inicio=False):
        txt = self.sorte.choice(self.textos)
        txt = txt[self.sorte.randrange(max(1, len(txt) // 3)):] + " "
        q, lim = self.sorte.randrange(9, 17), self.lims[i]
        passos = [(0, 0), (1, 1)]                                 # em que distância da cabeça a letra troca de tom
        for k in range(2, 8):
            passos.append((max(passos[-1][0] + 1, round(1 + (k - 1) * q / 7)), k))
        fim = max(q + 1, passos[-1][0] + 1)
        return {"s": (txt * (lim // len(txt) + 1))[:lim], "y": -self.sorte.randrange(1, 26 if inicio else 12), "q": fim,
                "vel": self.sorte.choice((4, 5, 6, 6)), "fase": self.sorte.randrange(6), "passos": passos, "lim": lim}

    def chuva(self):
        f, vazio = self.f, self.vazio
        for i, k in enumerate(self.cols):
            if (f + k["fase"]) % k["vel"]:
                continue
            y, lim, s = k["y"], k["lim"], k["s"]
            k["y"] = y + 1
            for atras, tom in k["passos"]:
                r = y - atras
                if 0 <= r < lim and s[r] != " ":
                    self.por(i, r, self.glifo(s[r], tom))
            r = y - k["q"]
            if 0 <= r < lim:
                self.por(i, r, vazio)
            if lim < ROWS and lim <= y < lim + 6 and (y - lim) % 3 == 0:
                self.respingar(i, s[y % lim])                     # continua batendo enquanto a linha passa
            if r >= lim:
                self.cols[i] = self.nova_coluna(i)

    # ---------- mascote, luz e textos

    @staticmethod
    def balanco_em(f):
        fase = f % 112 / 112 * 2 * math.pi                        # balanço macio do guarda-chuva
        return round(2 * math.sin(fase)), round(1 + math.cos(fase))

    def desenhar(self):
        meio = (self.f - self.desde) // 2
        if self.papel == "sono" and meio >= PEGANDO * 2:          # já dormiu: repete só o sono
            meio = PEGANDO * 2 + (meio - PEGANDO * 2) % (SONO * 2)
        meio %= CICLOS[self.papel] * 2
        balanco = self.balanco_em(self.f)
        if (self.papel, meio) != self.pose or balanco != self.balanco:
            antes, pose = self.corpo, (self.papel, meio)
            corpo = self.poses.get(pose)
            if corpo is None:
                corpo = self.poses[pose] = Camada(mascote(self.papel, meio / 2))
            self.corpo = corpo
            if balanco != self.balanco:
                self.balanco = balanco
                self.pano = self.poses.get(balanco)
                if self.pano is None:
                    self.pano = self.poses[balanco] = Camada(cupula(*balanco))
                self.compor(SX, SY, SX + SW, SY + SH)
            elif antes is not corpo:
                r = self.diferenca(self.pose, pose, antes, corpo)
                if r:
                    self.compor(*r)
            self.pose = pose
        self.mover_gotas()

    def diferenca(self, p1, p2, a, b):
        """Só o pedaço que muda entre duas poses (calculado uma vez)."""
        r = self.difs.get((p1, p2), 0)
        if r == 0:
            quadros = []
            for c in (a, b):
                q = np.zeros((SH, SW), "<u4")
                c.colar(q, 0, 0, 0, 0)
                quadros.append(q)
            muda = quadros[0] != quadros[1]
            ys, xs = np.flatnonzero(muda.any(1)), np.flatnonzero(muda.any(0))
            r = (SX + xs[0], SY + ys[0], SX + xs[-1] + 1, SY + ys[-1] + 1) if len(ys) else None
            self.difs[(p1, p2)] = r
        return r

    def luz(self, missao):
        """A luz do chão respira devagar; em missão fica mais forte."""
        if self.f % 4 == 0:
            alvo = 9 + 2 * math.sin(self.f / 14) if missao else 2 + 2 * math.sin(self.f / 22)
            nivel = min(11, max(0, round(alvo)))
            if self.luz_nivel >= 0:                               # vai de um em um: sem pulo
                nivel = self.luz_nivel + (nivel > self.luz_nivel) - (nivel < self.luz_nivel)
            if nivel != self.luz_nivel:
                self.luz_nivel = nivel
                self.mostrar(self.luzes[nivel], 0, LUZ - 2)

    def dizer(self, texto, cor=VERDES[1]):
        if texto != self.frase:
            self.frase = texto
            faixa = np.full((26, W), ponto(PRETO), "<u4")
            p = linha(caber(texto, 24, W - 40), 24, cor, PRETO)
            x = (W - p.shape[1]) // 2
            faixa[:, x:x + p.shape[1]] = p
            self.mostrar(faixa, 0, 424)

    def rodape(self):
        s = (self.dados.foto or {}).get("saude") or {}
        self.status_em = time.time()
        texto = f"{s.get('temp') or '--'}°C · modo {s.get('modo', '--')}"
        if texto != self.rodape_texto:
            self.rodape_texto = texto
            faixa = np.full((22, W), ponto(PRETO), "<u4")
            p, q = linha("Code Agente", 20, (70, 125, 90), PRETO), linha(texto, 20, (52, 96, 68), PRETO)
            faixa[:, 16:16 + p.shape[1]] = p
            faixa[:, W - 16 - q.shape[1]:W - 16] = q
            self.mostrar(faixa, 0, 452)

    # ---------- balão de fala

    def falar(self, texto):
        self.calar()
        self.sem_nome += 1
        if self.sem_nome >= self.proximo_nome:           # o nome dele, só de vez em quando
            texto, self.sem_nome, self.proximo_nome = com_nome(texto), 0, self.sorte.randrange(2, 5)
        partes = [texto]
        if len(texto) > 31:                                       # comprida: duas linhas, quebrando perto do meio
            c = min((k for k, l in enumerate(texto) if l == " "), key=lambda k: abs(k - len(texto) / 2))
            partes = [texto[:c], texto[c + 1:]]
        ls = [linha(x, 24, (10, 60, 34), BALAO) for x in partes]
        p = np.full((26 * len(ls), max(l.shape[1] for l in ls)), ponto(BALAO), "<u4")
        for k, l in enumerate(ls):
            p[k * 26:k * 26 + l.shape[0], :l.shape[1]] = l[:26]
        h, w = p.shape
        x, y = 474, 334 - h
        cx = np.zeros((h + 26, w + 24), "<u4")                    # cantos em degrau e a pontinha para ele
        cx[0:h + 12, 4:-4] = ponto(BALAO)
        cx[4:h + 8, :] = ponto(BALAO)
        cx[6:6 + h, 12:12 + w] = p
        for k in range(4):
            cx[h + 8 + k * 4:h + 12 + k * 4, 4:20 - k * 4] = ponto(BALAO)
        self.balao = (min(x, W - w - 30), y, cx, cx != 0)
        self.balao_r = (self.balao[0], y, self.balao[0] + cx.shape[1], y + cx.shape[0])
        self.compor(*self.balao_r)

    def calar(self):
        if self.balao:
            r, self.balao, self.balao_r = self.balao_r, None, None
            self.compor(*r)

    # ---------- roteiro: o loop é sempre o mesmo; a missão só muda o texto

    def situacao(self):
        """O texto embaixo: (frase, cor, está em missão)."""
        foto = self.dados.foto or {}
        agora = time.time()
        if not foto.get("ok", True):
            return "reconectando ao pesquisador…", VERDES[2], False
        a = foto.get("ativa")
        if not a:
            if self.missao is not None:                           # acabou agora
                fim = next((p for p in foto.get("recentes", []) if p["id"] == self.missao), {}).get("etapa", "pronto")
                self.textos = list(CODIGO)
                self.missao, self.aviso = None, ("missão concluída" if fim == "pronto" else "a missão parou: " + fim, agora + 8)
            if agora < self.aviso[1]:
                return self.aviso[0], VERDES[0], False
            return "esperando missão", VERDES[2], False
        if a["id"] != self.missao:                                # começou agora
            self.missao, self.aviso = a["id"], ("missão iniciada", agora + 5)
            self.textos = list(CODIGO) + [primeira_linha(a["pedido"])] * 3
        if agora < self.aviso[1]:
            return self.aviso[0], VERDES[0], True
        prog = a.get("progresso") or ""
        n = re.search(r"(\d+)/(\d+)", prog)
        conta = f" · {n.group(0)}" if n else ""
        m = re.match(r"Coletando \d+/\d+ · ([^:]+): (.*) · \d+ itens", prog)
        if prog.startswith(t.ESPERANDO):
            return prog[:1].lower() + prog[1:], VERDES[1], True
        if m:
            return f"pesquisando em {m.group(1)}: {m.group(2)}", VERDES[1], True
        if prog.startswith("Achando"):
            return "separando os melhores" + conta, VERDES[1], True
        if a["etapa"] == "triando":
            return "classificando" + conta, VERDES[1], True
        return "pesquisando" if a["etapa"] == "coletando" else "missão na fila", VERDES[1], True

    def passo(self):
        """O que acontece em todo quadro, com ou sem brincadeira."""
        if self.f % 8 == 0 or self.frase is None:
            frase, cor, self.em_missao = self.situacao()
            self.dizer(frase, cor)
        self.luz(self.em_missao)
        self.chuva()

    em_missao = False

    def fazer(self, papel):
        self.papel, self.desde = papel, self.f

    def roteiro(self):
        cenas = (("guarda", 120), ("cafe", 256), ("guarda", 96), ("mao", 128), ("guarda", 120), ("sono", (PEGANDO + SONO) * 4))
        while True:
            for papel, quadros in cenas:
                papel = "mao" if papel == "sono" and self.em_missao else papel      # em missão ele não cochila
                if papel != self.papel:
                    self.fazer(papel)
                for _ in range(quadros):
                    if self.toques:
                        yield from self.brincar()
                        self.fazer("guarda")
                        break
                    if papel == "sono" and self.em_missao:       # acorda
                        break
                    self.passo()
                    yield

    def brincar(self):
        """Toque nele: dorme em pé; de novo: chá; de novo: dorme... Toque na chuva: ele fala.
        Sem toque por um tempo, volta ao normal."""
        modo, sobra, fala = None, 0, 0
        while True:
            if self.toques:
                x, _ = self.toques.popleft()
                sobra = 35 * FPS
                if abs(x - W / 2) < 130:                          # nele (ou no guarda-chuva)
                    modo = "cha" if modo == "sono" else "sono"
                    self.fazer(modo)
                    self.falar(self.sorte.choice(ACORDOU if modo == "cha" else BOA_NOITE))
                    fala = 3 * FPS
                else:                                             # na chuva: conversa
                    frases = EM_MISSAO if self.em_missao else CONVERSA
                    self.conversa += 1
                    self.falar(frases[self.conversa % len(frases)])
                    modo, fala = None, 5 * FPS
                    self.fazer("fala")
            if fala:
                fala -= 1
                if not fala:
                    self.calar()
                    if self.papel == "fala":
                        self.fazer("guarda")
                        sobra = min(sobra, 2 * FPS)
            if self.papel == "cha" and self.f - self.desde >= CICLOS["cha"] * 4 - 1:      # terminou o chá
                self.fazer("guarda")
            sobra -= 1
            if sobra <= 0:
                return self.calar()
            self.passo()
            yield

    def quadro(self):
        self.f += 1
        next(self.cena)
        self.desenhar()
        if time.time() - self.status_em > 15:
            self.rodape()

    def rodar(self):
        for papel, n in CICLOS.items():                           # todas as poses prontas antes de começar: nada trava depois
            for meio in range(n * 2):
                self.poses[(papel, meio)] = Camada(mascote(papel, meio / 2))
        for l in LETRAS:
            for px in (20, 24):
                mascara(l, px)
            for tom in range(len(CAUDA)):
                self.glifo(l, tom)
        gc.collect()
        gc.freeze()                                               # sem paradas de limpeza no meio da animação
        proximo = time.perf_counter()
        while True:
            self.quadro()
            agora = time.perf_counter()
            proximo = max(proximo + 1 / FPS, agora - .2)          # atrasou muito: segue daqui, sem correr atrás
            if MEDIR:
                self.medir(agora)
            time.sleep(max(0.0, proximo - time.perf_counter()))

    def medir(self, agora):
        """GARIMPO_MEDIR=1: a cada 30 s escreve o intervalo entre quadros (para achar engasgos)."""
        v = self.__dict__.setdefault("tempos", [])
        v.append(agora)
        if len(v) > 30 * FPS:
            d = sorted((b - a) * 1000 for a, b in zip(v, v[1:]))
            print(f"quadros: meio {d[len(d) // 2]:.0f} ms, 99% {d[int(len(d) * .99)]:.0f} ms, pior {d[-1]:.0f} ms", flush=True)
            v.clear()


class Toque(threading.Thread):
    """Lê a película de toque (ADS7846) e avisa a tela a cada toque."""

    def __init__(self, fila):
        super().__init__(daemon=True)
        self.fila = fila

    @staticmethod
    def achar():
        with open("/proc/bus/input/devices") as f:
            for bloco in f.read().split("\n\n"):
                if "ouch" in bloco and (m := re.search(r"event\d+", bloco)):
                    return "/dev/input/" + m.group(0)

    def run(self):
        while True:
            try:
                self.ler(self.achar())
            except (OSError, TypeError):                          # sem touch (ou sumiu): tenta de novo mais tarde
                time.sleep(30)

    def ler(self, caminho):
        import fcntl
        tam = struct.calcsize("llHHi")
        with open(caminho, "rb", buffering=0) as f:
            faixa = []
            for eixo in (0, 1):
                b = bytearray(24)
                fcntl.ioctl(f, 0x80184540 + eixo, b)              # EVIOCGABS: menor e maior valor do eixo
                faixa.append(struct.unpack("6i", b)[1:3])
            bruto, ultimo, novo = [0, 0], 0.0, False
            while True:
                _, _, tipo, cod, valor = struct.unpack("llHHi", f.read(tam))
                if tipo == 3 and cod in (0, 1):
                    bruto[cod] = valor
                elif tipo == 1 and cod == 330:
                    novo = valor == 1
                elif tipo == 0 and novo:
                    novo, agora = False, time.monotonic()
                    if agora - ultimo > .35:                      # um toque só, mesmo se a película tremer
                        x, y = (int((v - a) * t_ / max(1, b - a)) for v, (a, b), t_ in zip(bruto, faixa, (W, H)))
                        print(f"toque em {x},{y}", flush=True)
                        self.fila.append((x, y))
                    ultimo = agora


def main():
    dados = t.Dados("http://127.0.0.1:8080")
    dados.ler()
    threading.Thread(target=dados.vigiar, daemon=True).start()
    t.preparar_console()
    t.luz(True)
    tela = TelaGuardaChuva(t.Framebuffer(), dados)
    Toque(tela.toques).start()
    tela.rodar()


if __name__ == "__main__":
    main()
