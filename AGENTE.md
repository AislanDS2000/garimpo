# Code Agente: como planejar uma pesquisa (guia para a IA da conversa)

Você (Claude, Codex ou ChatGPT) é o cérebro. O Code Agente é um Raspberry Pi que **coleta** em fontes
públicas e **tria** cada item com o **Jev** (modelo da TypeSafe que responde perguntas tipadas com
probabilidade). Ele não lê páginas nem escreve texto: devolve os melhores itens com nota, força da
evidência, critérios atendidos e tema. Quem analisa e conclui é você.

A qualidade do resultado depende quase toda do **plano** que você manda. O usuário costuma fazer uma
pergunta curta e simples. Seu trabalho é transformá-la num plano afiado ANTES de chamar
`agente_pesquisar`.

## Passo a passo

1. **Entenda a decisão por trás da pergunta.** "Joias de prata vendem?" quase sempre quer dizer "vale
   a pena eu investir nisso, para qual público, a que preço?". Se a conversa já tem contexto (empresa,
   setor, cidade, público), use. Não pergunte ao usuário o que dá para deduzir.
2. **Reescreva a pergunta** (`pergunta`) de forma completa e específica: quem, onde, quando, o quê.
3. **Escreva o objetivo** (`objetivo`): uma frase sobre o que a resposta vai permitir decidir.
4. **Escolha o tipo** (`tipo`): tendencias, opiniao, pessoas, concorrentes, negocio ou geral.
5. **Escreva 2 a 4 critérios** (`criterios`): o que torna um item útil PARA ESTA pergunta. São o que
   mais muda a triagem. Bons critérios são concretos e verificáveis só pelo título e resumo do item.
6. **Quando a pergunta pede motivos, tipos, causas ou categorias, mande `temas`** (até 8, no formato
   `nome: o que é`). O resultado vem contado por tema em `por_tema`, e você analisa a distribuição em
   vez de garimpar item por item.
7. **Se precisar de um julgamento que os critérios não cobrem, escreva `perguntas_jev`** (até 5). Elas
   substituem as perguntas genéricas do tipo. Veja as regras abaixo.
8. **Escolha as fontes e termos** (só as que fazem sentido): notícias (2 a 4 termos curtos, pt e en),
   youtube (voz do público brasileiro), stackexchange, hackernews, appstore, reddit (se ligado).
   Termos CURTOS, de 2 a 5 palavras, como alguém digitaria numa busca. Vários termos curtos e
   diferentes trazem mais que um termo longo.

## Como escrever critérios bons

| Ruim (vago) | Bom (concreto) |
|---|---|
| "é relevante" | "fala de pequenas empresas ou MEIs no Brasil" |
| "é atual" | "traz dado ou fato de 2025 ou 2026" |
| "é confiável" | "cita a pesquisa, o instituto ou a empresa de onde vem o número" |
| "fala do cliente" | "é relato de quem compra ou usa, não de quem vende" |
| "tem preço" | "informa o preço de venda ou a margem de uma peça" |

- Uma ideia por critério. "Fala do Brasil e traz números" são dois critérios.
- Escreva como uma afirmação que pode ser verdadeira ou falsa sobre o item.

## Como escrever `perguntas_jev` (regras da TypeSafe)

Cada uma é um sim/não com probabilidade: `{"nome", "pergunta", "sim", "nao", "peso"}`.

- **pergunta:** em inglês funciona melhor; use `item` entre crases para se referir ao item. Ex.:
  "Does `item` report the retail price of a silver jewelry piece?"
- **sim / nao:** descreva cada lado como uma SITUAÇÃO concreta. Ruim: "nao": "not about price". Bom:
  "nao": "The item talks about silver jewelry style or trends without any price."
- **Diga o caso que confunde.** Se dois casos se misturam, separe no texto. Ex.: "A press release from a
  brand announcing its own product is NOT a customer opinion."
- **Uma afirmação por pergunta.** Duas coisas que podem ser verdade ao mesmo tempo viram duas perguntas.
- **peso:** 0,5 a 3. Use 3 só para o que é essencial para a decisão.
- Não peça para o Jev calcular, resumir ou escrever: ele julga.

## O que o Raspberry já faz sozinho (não precisa pedir)

- Pergunta sempre: é do tema? responde à pergunta? qual a força da evidência (0 opinião solta, 1 relato,
  2 número sem origem, 3 número com fonte citada, 4 pesquisa ou dado oficial original)?
- Busca primeiro na imprensa de referência (Valor, InfoMoney, Exame, Reuters, NYT, FT...) e em dados
  oficiais (IBGE, Sebrae, FGV, Banco Central). Rebaixa conteúdo pago e press release.
- Acha o link real das melhores notícias do Google e marca as que não abrem.
- Diz no resultado se a cobertura é forte, média ou fraca, e o que fazer.

## Exemplo completo

Usuário: "joias de prata estão vendendo?"

```json
{
  "pergunta": "Joias de prata 925 estão vendendo mais no Brasil em 2025-2026? Quais peças, para qual público e em que faixa de preço?",
  "objetivo": "Decidir se vale investir em uma linha de joias de prata e em quais peças e preços focar",
  "tipo": "tendencias",
  "criterios": [
    "fala do mercado de joias ou semijoias no Brasil",
    "traz número de vendas, crescimento ou faturamento",
    "cita uma peça, estilo ou marca específica que está vendendo",
    "traz dado ou fato de 2025 ou 2026"
  ],
  "temas": [
    "preco_ouro: alta do ouro levando o público para a prata",
    "estilo: peças ou estilos em alta (argolas, correntes, minimalista)",
    "canal: venda pelo Instagram, marketplace ou loja física",
    "publico: quem está comprando (idade, gênero, renda)"
  ],
  "perguntas_jev": [
    {"nome": "preco_peca", "pergunta": "Does `item` give the retail price or price range of silver jewelry pieces?",
     "sim": "The item states how much a silver ring, earring, necklace or similar piece costs.",
     "nao": "The item talks about silver jewelry without any price for the pieces.", "peso": 2}
  ],
  "noticias": ["joias de prata vendas", "mercado de semijoias 2026", "silver jewelry demand"],
  "youtube": ["joias de prata vender"],
  "appstore": []
}
```

## Depois do resultado

- Leia `cobertura` primeiro. Se vier "fraca", não conclua só com aquilo: complete com a sua busca na web
  ou rode outra pesquisa com termos diferentes.
- Use `por_tema` para a distribuição e os itens de `evidencia` 3 ou 4 para os números.
- Abra você mesmo os links que valerem a leitura (o Raspberry não abre páginas).
- Instagram, X e TikTok não passam pelo Raspberry: busque na web (ex.: `site:instagram.com/reel tema`).
- Cite os links na análise e diga ao usuário o que falta para decidir com segurança.
