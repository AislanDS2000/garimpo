"""Página /painel: como a orquestração Jev + Decision 2 está se saindo. Só números, nunca o conteúdo das pesquisas."""
import html as _html


def _n(v, casas=0):
    try:
        return f"{float(v):,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except (TypeError, ValueError):
        return "–"


def _tempo(seg):
    try:
        seg = int(seg)
    except (TypeError, ValueError):
        return "–"
    return f"{seg // 60} min {seg % 60:02d} s" if seg >= 60 else f"{seg} s"


def html(linhas, saude):
    e = _html.escape
    n = len(linhas)
    soma = lambda k: sum(float(l.get(k) or 0) for l in linhas)
    conferidos, divergem = soma("decision_itens"), soma("divergem")
    concordancia = f"{_n(100 * (1 - divergem / conferidos), 0)}%" if conferidos else "–"
    media = _tempo(soma("segundos") / n) if n else "–"
    cartoes = [
        ("missões", _n(n)), ("tempo médio", media), ("itens coletados", _n(soma("coletados"))),
        ("avaliados pelo Jev", _n(soma("jev_itens"))), ("conferidos pelo Decision 2", _n(conferidos)),
        ("Jev e Decision concordam", concordancia), ("custo total do Jev", "US$ " + _n(soma("jev_usd"), 3)),
        ("Decision 2", "grátis"), ("segundas rodadas automáticas", _n(sum(1 for l in linhas if l.get("segunda_rodada")))),
    ]
    ligado = lambda b: '<b class="ok">ligado</b>' if b else '<b class="off">desligado</b>'
    linhas_tab = []
    for l in reversed(linhas[-30:]):
        c, d = float(l.get("decision_itens") or 0), float(l.get("divergem") or 0)
        linhas_tab.append(
            "<tr>" + "".join(f"<td>{e(str(x))}</td>" for x in (
                l.get("quando", "–"), l.get("tipo") or "–", _tempo(l.get("segundos")), _n(l.get("coletados")),
                _n(l.get("bons")), _n(l.get("vozes")), _n(l.get("jev_itens")), _n(c),
                f"{_n(100 * (1 - d / c))}%" if c else "–", "US$ " + _n(l.get("jev_usd"), 4),
                "sim" if l.get("segunda_rodada") else "–", _n(l.get("temp_max"), 1) + " °C")) + "</tr>")
    vazio = '<tr><td colspan="12">Nenhuma missão ainda. Os números aparecem aqui ao fim de cada pesquisa.</td></tr>'
    return f"""<!doctype html><html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta http-equiv="refresh" content="60">
<title>Code Agente · painel</title><style>
body{{margin:0;background:#030705;color:#c8f5d6;font:15px/1.45 ui-monospace,Consolas,monospace}}
main{{max-width:1100px;margin:0 auto;padding:28px 18px}}
h1{{color:#e1ffeb;font-size:22px;margin:0 0 4px}} p.sub{{color:#5fbf86;margin:0 0 22px}}
.fluxo{{display:flex;flex-wrap:wrap;gap:8px;align-items:center;margin:0 0 22px;color:#8fe0ad}}
.fluxo span{{border:1px solid #1d6b3e;border-radius:6px;padding:6px 10px;background:#06140c}}
.cards{{display:grid;grid-template-columns:repeat(auto-fill,minmax(190px,1fr));gap:10px;margin-bottom:22px}}
.card{{background:#06140c;border:1px solid #154d2d;border-radius:8px;padding:12px}}
.card b{{display:block;font-size:22px;color:#50f08c}} .card small{{color:#7cc89a}}
.agora{{margin:0 0 18px;color:#8fe0ad}} .ok{{color:#50f08c}} .off{{color:#f07850}}
table{{width:100%;border-collapse:collapse;font-size:13px}} th,td{{padding:6px 8px;border-bottom:1px solid #123d24;text-align:right}}
th{{color:#5fbf86;font-weight:normal}} td:first-child,th:first-child,td:nth-child(2),th:nth-child(2){{text-align:left}}
.rodape{{color:#3f8a5e;font-size:12px;margin-top:18px}}
</style></head><body><main>
<h1>Code Agente · orquestração de IAs</h1>
<p class="sub">Raspberry Pi 3 B+ coletando, duas IAs triando, a IA da conversa analisando.</p>
<div class="fluxo"><span>1 · coleta nas fontes</span>→<span>2 · Jev tria cada item</span>→
<span>3 · Decision 2 confere os melhores, ao mesmo tempo</span>→<span>4 · cobertura fraca? nova rodada</span>→
<span>5 · entrega e apaga tudo</span></div>
<div class="agora">Agora: {_n(saude.get("temp"), 1)} °C · modo {e(str(saude.get("modo", "–")))} ·
Jev {ligado(saude.get("jev"))} · Decision 2 {ligado(saude.get("decision"))} · fila {e(str(saude.get("fila", 0)))}</div>
<div class="cards">{"".join(f'<div class="card"><b>{e(v)}</b><small>{e(k)}</small></div>' for k, v in cartoes)}</div>
<table><tr><th>quando</th><th>tipo</th><th>tempo</th><th>coletados</th><th>bons</th><th>vozes reais</th>
<th>Jev</th><th>Decision</th><th>concordam</th><th>custo Jev</th><th>2ª rodada</th><th>temp. máx.</th></tr>
{"".join(linhas_tab) or vazio}</table>
<p class="rodape">Só números. As perguntas e os itens das pesquisas são apagados do Raspberry depois da entrega
e nunca aparecem aqui. Atualiza sozinho a cada minuto.</p>
</main></body></html>"""
