"""Guardião: cuida da saúde do Raspberry durante as pesquisas longas.

Antes de cada passo (cada chamada de IA, cada fonte, cada item da triagem) o pesquisador
pergunta ao guardião se pode seguir. O guardião olha:

  temperatura   a partir de 70 °C pausa; só volta quando esfriar até 60 °C (folga, para não
                ficar liga-desliga). Entre 62 e 70 °C segue, mas mais devagar ("modo econômico").
  energia       fonte fraca (subtensão) ou a placa se freando sozinha agora: modo econômico
  carga da CPU  muito alta (o sistema está travando): pausa até aliviar
  memória       pouca memória livre: pausa até liberar

Se não esfriar, a espera vai aumentando (30 s, 1, 2, 4… até 10 min por vez) e a pesquisa
continua de onde parou quando a placa voltar ao normal. Tudo fica anotado no progresso
("Esfriando: 71 °C, volto quando chegar a 60 °C") e num registro com os eventos.
"""
import os
import shutil
import subprocess
import time

PAUSA_EM = float(os.environ.get("GUARDIAO_PAUSA_EM", "70"))
VOLTA_EM = float(os.environ.get("GUARDIAO_VOLTA_EM", "60"))
ECONOMICO_EM = float(os.environ.get("GUARDIAO_ECONOMICO_EM", "62"))
CARGA_MAX = float(os.environ.get("GUARDIAO_CARGA_MAX", "3.5"))     # 4 núcleos: acima disso está engasgando
MEMORIA_MIN_MB = int(os.environ.get("GUARDIAO_MEMORIA_MIN", "80"))
ARQUIVO_TEMP = os.environ.get("GUARDIAO_ARQUIVO_TEMP", "/sys/class/thermal/thermal_zone0/temp")
REGISTRO = "/dev/shm/guardiao.log" if os.path.isdir("/dev/shm") else "guardiao.log"
ESPERA_MAX = 600


def _ler(caminho):
    try:
        with open(caminho) as f:
            return f.read().strip()
    except OSError:
        return ""


def leitura():
    """Como a placa está agora."""
    t = _ler(ARQUIVO_TEMP)
    temp = int(t) / 1000 if t.lstrip("-").isdigit() else None
    carga = _ler("/proc/loadavg").split()
    mem = {l.split(":")[0]: int(l.split()[1]) for l in _ler("/proc/meminfo").splitlines() if len(l.split()) > 1}
    estrangulado = 0
    if shutil.which("vcgencmd"):
        try:
            saida = subprocess.run(["vcgencmd", "get_throttled"], capture_output=True, text=True, timeout=3).stdout
            estrangulado = int(saida.strip().split("=")[-1], 16)
        except Exception:
            pass
    return {"temp": temp,
            "carga": float(carga[0]) if carga else 0.0,
            "memoria_mb": mem.get("MemAvailable", 10 ** 6) // 1024 if mem else None,
            "subtensao": bool(estrangulado & 0x1),         # fonte fraca agora
            "freando": bool(estrangulado & 0x6)}            # placa reduzindo a velocidade agora


def registrar(texto):
    try:
        with open(REGISTRO, "a", encoding="utf-8") as f:
            f.write(time.strftime("%d/%m %H:%M:%S ") + texto + "\n")
    except OSError:
        pass


def _motivo_pausa(l, pausado):
    """Por que parar (ou None). Pausado: só volta quando a temperatura chegar ao VOLTA_EM."""
    if l["temp"] is not None and (l["temp"] >= PAUSA_EM or (pausado == "calor" and l["temp"] > VOLTA_EM)):
        return "calor", f"Esfriando: {l['temp']:.0f} °C, volto quando chegar a {VOLTA_EM:.0f} °C"
    if l["carga"] >= CARGA_MAX:
        return "carga", f"Sistema sobrecarregado (carga {l['carga']:.1f}): esperando aliviar"
    if l["memoria_mb"] is not None and l["memoria_mb"] < MEMORIA_MIN_MB:
        return "memoria", f"Pouca memória livre ({l['memoria_mb']} MB): esperando liberar"
    return None


def economico(l=None):
    """Segue, mas devagar: morno, fonte fraca ou placa se freando."""
    l = l or leitura()
    return bool((l["temp"] is not None and l["temp"] >= ECONOMICO_EM) or l["subtensao"] or l["freando"])


def aguardar(deve_parar=lambda: False, aviso=print, cancelado=Exception):
    """Bloqueia enquanto a placa não estiver bem. Volta True se precisou esperar."""
    pausado, espera, esperou = None, 30, False
    inicio = time.time()
    while True:
        l = leitura()
        motivo = _motivo_pausa(l, pausado)
        if not motivo:
            if pausado:
                minutos = (time.time() - inicio) / 60
                registrar(f"voltou ao normal após {minutos:.0f} min ({l['temp']} °C)")
                aviso(f"Placa normal de novo ({l['temp']:.0f} °C): continuando")
            return esperou
        if motivo[0] != pausado:
            registrar(f"pausa: {motivo[1]}")
        pausado, esperou = motivo[0], True
        aviso(motivo[1])
        fim = time.time() + espera
        while time.time() < fim:
            if deve_parar():
                raise cancelado()
            time.sleep(min(10, max(0.1, fim - time.time())))
            if _motivo_pausa(leitura(), pausado) is None:
                break                                   # melhorou antes do fim da espera
        espera = min(espera * 2, ESPERA_MAX)            # não esfriou: espera mais da próxima vez
