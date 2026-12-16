# garimpo

**Um pesquisador de bolso num Raspberry Pi.** Ele garimpa a web aberta e o **Jev** (TypeSafe) separa o
ouro do cascalho, item por item, com probabilidades calibradas. A IA da sua conversa (Claude, Codex,
ChatGPT ou qualquer cliente MCP) recebe só o que presta, já com nota, força da evidência e tema, e faz
a análise.

Roda num Raspberry Pi 3 B+ e custa quase nada: uma missão inteira sai por cerca de **US$ 0,02** no Jev,
e a segunda opinião do Gemini Decision 2 cabe na cota grátis.

## Para que serve

Você faz uma pergunta na conversa com a sua IA ("o que está previsto para a IA em 2027?", "pequenos
negócios estão usando IA no atendimento?"). A IA chama o garimpo pelo MCP, e o Raspberry:

1. **Planeja** a busca (ou usa o plano que a IA mandou): termos em português e inglês, fontes, critérios.
2. **Coleta em paralelo** em fontes públicas: notícias, Hacker News, YouTube, Reddit, Stack Exchange,
   App Store, GDELT, arXiv e Wikipedia.
3. **Tria cada item com o Jev**, com perguntas pequenas: é do tema? ajuda a responder? qual a força da
   evidência? atende os critérios desta pesquisa? A nota é decidida no código, com pesos visíveis.
4. **Confere os melhores com o Gemini Decision 2**, usando a mesma régua de força. Quando os dois
   discordam, ou o Jev fica dividido entre dois níveis distantes, o item vem marcado "confira".
5. **Entrega** os 25 melhores itens, a cobertura (o que faltou) e uma lista do que a IA ainda deve
   buscar por conta própria. Depois da entrega, apaga tudo.

## Princípios

- **O modelo julga, o código decide.** O Jev só responde perguntas atômicas; pesos, cortes e a nota
  ficam em [`perguntas_jev.py`](perguntas_jev.py), fáceis de revisar e ajustar.
- **Duas opiniões calibradas.** Jev e Decision usam a mesma régua de força da evidência, então dá para
  comparar os dois e mostrar onde eles não têm certeza.
- **Nada fica guardado.** Os itens vivem num banco em memória (`/dev/shm`) e são apagados na entrega.
  O painel guarda só números.
- **Cuida do hardware.** Um guardião ([`guardiao.py`](guardiao.py)) pausa em 70 °C, entra em modo
  econômico em carga alta e retoma sozinho.

## Instalação (Raspberry Pi OS bookworm)

```sh
git clone https://github.com/AislanDS2000/garimpo.git
cd garimpo
sudo sh instalar/instalar.sh          # serviço de pesquisa
sudo sh instalar/instalar.sh --tela   # + a tela da chuva de código (display no /dev/fb0)
```

Depois coloque as chaves (uma por arquivo, só o texto da chave) em `/home/pi/.config/assistente/`:

| Arquivo | Para quê | Obrigatória? |
|---|---|---|
| `typesafe_key.txt` | Jev (triagem) | sim, para a triagem completa |
| `gemini_key.txt` | Plano automático | recomendada |
| `decision_key.txt` | Gemini Decision 2 (segunda opinião) | opcional; sem ela usa a `gemini_key.txt` |
| `youtube_key.txt` | YouTube | opcional |

```sh
sudo chmod 600 /home/pi/.config/assistente/*.txt && sudo chown pi:pi /home/pi/.config/assistente/*.txt
sudo systemctl restart garimpo
```

## Ligar na sua IA (MCP)

O servidor MCP fica na porta `8765`, num endereço protegido por um segredo aleatório criado na
primeira execução:

```sh
echo "http://<ip-do-pi>:8765/mcp/$(sudo cat /home/pi/.config/viko/mcp_segredo)"
```

Adicione esse endereço como servidor MCP (HTTP) no seu cliente. Ferramentas:

| Ferramenta | O que faz |
|---|---|
| `agente_pesquisar` | Começa uma missão (`pergunta`, e opcionalmente o plano: fontes, termos, critérios, temas) |
| `agente_andamento` | Mostra em que etapa a missão está (pode esperar até 50 s por mudança) |
| `agente_resultado` | Entrega o resultado e apaga os dados da missão do Raspberry |

O guia [`AGENTE.md`](AGENTE.md) ensina a IA a montar um bom plano de pesquisa. Para acessar de fora
de casa, use uma rede privada como o Tailscale; não abra a porta na internet.

Painel com os números da orquestração: `http://<ip-do-pi>:8080/painel`.

## Arquivos

| Arquivo | O que faz |
|---|---|
| `servico.py` | Serviço principal: missões, coleta, triagem, segunda opinião, painel |
| `mcp_servidor.py` | Servidor MCP e o plano automático |
| `fontes.py` | Coletores de cada fonte pública |
| `perguntas_jev.py` | Todas as perguntas, critérios e pesos da triagem |
| `ia.py` | Clientes do Jev (TypeSafe) e do Gemini, com conexões reaproveitadas |
| `segunda_opiniao.py` | Conferência com o Gemini Decision 2 |
| `filtros.py`, `qualidade.py` | Repetidas, idade da notícia e peso de quem publicou (sem IA) |
| `guardiao.py` | Temperatura e carga do Raspberry |
| `telegram.py` | Opcional: pedir pesquisas por um robô do Telegram |
| `tela_guarda_chuva.py`, `tela_base.py` | Opcional: a tela da chuva de código no display do Pi |
| `app/index.html` | Página simples para acompanhar a missão no celular |

## Licença

MIT. Veja [LICENSE](LICENSE). As fontes em `fontes/` (Press Start 2P e VT323) são distribuídas sob a
SIL Open Font License 1.1.
