---
title: AEGIS Self-Healing
colorFrom: gray
colorTo: blue
sdk: static
app_file: index.html
pinned: false
license: mit
short_description: Production bug detection (ML) + agent debug, human-approved
---

# AEGIS, AI Self-Healing System

**Detecção de bugs em produção com Machine Learning + depuração por agente de IA, com aprovação humana**
Trabalho da disciplina de Machine Learning, Engenharia da Computação (entrega 26/11/2026).

[Demonstração no Hugging Face](https://huggingface.co/spaces/armandocarlini/aegis-self-healing) · [Código no GitHub](https://github.com/armandocarlini/AEGIS)

Muitos bugs não aparecem no dia de uma atualização: surgem **com o sistema em uso**, um pico de acessos,
um dado inesperado de um cliente, o banco de dados travando. Eles costumam levar tempo para ser notados e,
muitas vezes, só são descobertos quando um usuário reclama no suporte.

O AEGIS é a **etapa de operação de uma AI Factory** (fábrica de software com agentes de IA): identifica
rapidamente o problema em produção e atua como **executor de debug**.

1. Um modelo **Isolation Forest** (não supervisionado) avalia cada intervalo de 10 s de telemetria e abre um
   alerta após 2 intervalos anormais seguidos.
2. Um **agente desenvolvedor** (Claude Code CLI) lê o incidente, os logs e o código numa cópia isolada,
   diagnostica a causa e propõe a correção.
3. Uma **suíte fixa de testes** (pytest) valida a correção; o agente não pode alterá-la.
4. Um **humano revisa**: pode editar o código, pedir mudanças ao próprio agente, aprovar ou rejeitar. A
   aprovação vale só para o código exato que foi testado (SHA-256); qualquer edição exige novos testes.
5. O orquestrador publica, faz smoke test e observa a produção; se o problema persistir, **desfaz sozinho**.

## Modelos em uso

| Parte | Modelo | Especificação |
|---|---|---|
| Detecção (ML) | **Isolation Forest** `aegis-iforest-1.0.0` (scikit-learn 1.9.1) | `n_estimators=100`, `max_samples=256`, `max_features=1.0`, `bootstrap=False`, `contamination="auto"`, `random_state=42`; 5 métricas por janela de 10 s; limite 0,6136 (quantil 0,98 de 500 janelas normais de calibração); alerta após 2 janelas anormais seguidas |
| Detecção nos seus projetos | Isolation Forest treinado no próprio projeto | mesmos hiperparâmetros, treinado com a telemetria normal do projeto (Laboratório, Estúdio e importação do GitHub) |
| Agente de debug | **Claude Code CLI** com **`claude-opus-5-5`** (Claude Opus 5.5, Anthropic) | fixado com `--model` em toda chamada; troque com `AEGIS_AGENT_MODEL`. Ferramentas Read/Edit/Write numa cópia isolada; Bash e web bloqueados |

A página inicial mostra essa especificação, lida de `model.json` e `metrics.json`. Com o Estúdio local, o topo
da página indica `AGENTE AO VIVO · <modelo>` e `GET /api/ping` devolve o modelo efetivo. As respostas gravadas
exibidas no Space vieram de execuções reais do Claude Code CLI anteriores à fixação do modelo, e o modelo não
ficou registrado nelas.

## Importar um projeto do GitHub

Cole a URL de um repositório e use o AEGIS nele:

```bash
python -m pip install -r requirements.txt
python -m src.studio --github https://github.com/usuario/projeto
```

Ou rode só `python -m src.studio`, abra `http://127.0.0.1:8770`, vá ao **Laboratório**, pareie com o código do
terminal e cole a URL em **Importar do GitHub**. O AEGIS:

1. baixa o repositório em `runtime/github/<dono>__<repo>` (`git clone --depth 1`; sem git, o zip da API do GitHub);
2. detecta a stack e gera `runtime/github/<dono>__<repo>.aegis-project.json` com instalação, execução e testes:
   Node.js (`npm`/`yarn`/`pnpm`, scripts `start`/`dev`/`test`), Python (venv própria, Flask, FastAPI, Django ou
   script, pytest), Go, Java (Maven/Gradle). Se o repositório tiver `aegis-project.json`, ele é usado;
3. instala as dependências (`npm ci`, `pip install -r requirements.txt`…) no download, nunca no ambiente do AEGIS;
4. roda **cópias** do projeto atrás de um **proxy de telemetria**: o serviço recebe a porta em `PORT` e cada
   acesso vira uma linha de log (tempo, status, rota e, em HTTP 5xx, o início da resposta como erro). O projeto
   não precisa escrever logs em formato nenhum;
5. na **Operação**: **Executar cópia** (os testes rodam antes), **Gerar tráfego normal** (acessos às rotas GET
   encontradas no código), **Aprender com a cópia**, e então o ciclo de sempre: incidente, agente, testes,
   aprovação do SHA-256, publicação na cópia, verificação e rollback automático.

Repositórios privados usam as credenciais do git desta máquina ou `GITHUB_TOKEN`. Sem o Estúdio, o Space importa
pelo navegador apenas projetos Python no formato do Laboratório (`app.py` com `handle(db, request)`).

Para colocar a telemetria na frente de um serviço que já está rodando (sem mudar o código dele):

```bash
python -m aegis proxy --porta 8080 --destino 3000 --logs logs/acesso.jsonl
python -m aegis learn --logs logs/acesso.jsonl && python -m aegis watch --logs logs/acesso.jsonl
```

> **Pergunta de pesquisa:** como combinar detecção de anomalias por ML e agentes de desenvolvimento para
> reduzir o tempo de identificação e resolução de bugs que surgem em produção, preservando a confiabilidade
> por validação automatizada e supervisão humana?
> **Hipótese:** a abordagem pode reduzir MTTD e MTTR. Um protótipo controlado **não comprova** isso em
> sistemas reais; abaixo estão apenas os tempos observados.

## Como usar (Space no Hugging Face)

Abra a aba **App**. A **Visão geral** é a página inicial. A **Operação** acompanha o pré-processamento da
telemetria, a detecção, a investigação, os testes e a revisão. A demonstração e os projetos Python
compatíveis rodam no navegador via Pyodide. Espere aparecer “Python pronto” no canto superior direito.

1. Em **Operação → Demonstração**, escolha o problema (*Crescimento do uso*, *Dado inesperado* ou *Banco instável*) e
   siga o painel **“Precisa de você”**, um passo por vez (Passo 1 de 7 … 7 de 7). Os 4 terminais mostram o
   trabalho de cada parte: **agente-debug**, **monitor**, **testes** e **deploy**. Na revisão você pode
   aprovar, pedir ajuste ao agente, editar o código ou rejeitar. Use o ícone na barra de cada terminal
   ou do inspetor para destacar e reencaixar o painel. A janela pode ser movida pela barra e redimensionada
   pelo canto. Arraste pelo cabeçalho para trocar de lugar Ações, Terminais ou Inspetor. A tela mostra
   a prévia durante o movimento. Pelo teclado, foque o cabeçalho e use Alt + setas. As posições,
   larguras e alturas ficam salvas no navegador.
2. Em **Laboratório**, clique em **Novo projeto**, **Importar arquivos** ou **Importar pasta** (preserva
   subpastas). O projeto Python roda na aba do navegador e precisa ter um `app.py` na raiz com
   `handle(db, request)`. Use `setup(db)` para inicializar o SQLite, `make_request(i, rng)` para gerar
   tráfego normal e `make_bad_request(rng)` para dados estranhos. Essas três funções são opcionais.
   O Space usa as bibliotecas disponíveis no Pyodide. Para monitorar um servidor HTTP existente com as
   dependências do seu projeto, use a CLI da próxima seção.
3. Clique em **Abrir editor na Operação** para revisar o mesmo projeto no layout de quatro terminais.
   **Rodar projeto** verifica a inicialização, executa os testes disponíveis e coleta 30 intervalos de
   tráfego normal para treinar e calibrar o Isolation Forest. Se a inicialização, os testes ou o
   tráfego inicial falharem, o AEGIS mostra o erro para revisão. Depois da aprendizagem, o Monitor
   exibe o nível de anomalia, o limite e os motivos do alerta. Edite em **Código**, execute os testes,
   aprove e publique a correção. A troca do código Python preserva o banco em memória.
4. **Analisar logs**: exemplos reais gravados pela loja, ou envie/cole JSON Lines ou CSV.
5. **O modelo**: explicação, métricas reais, distribuição, “teste você mesmo” e paridade Python × navegador.

## Usar a Operação com seu próprio projeto

O Space e a versão baixada usam a mesma Operação. Para um repositório do GitHub, veja
[Importar um projeto do GitHub](#importar-um-projeto-do-github): ele gera esta configuração sozinho. Para rodar Node.js, Python, Java ou outra linguagem
com as bibliotecas do seu projeto, use o Estúdio como ponte local. Seu runtime e os comandos de teste
continuam os mesmos que você usa para desenvolver.

1. Baixe e extraia o AEGIS. Na pasta extraída, instale as dependências com
   `python -m pip install -r requirements.txt`.
2. Dentro da pasta do seu projeto, salve `aegis-project.json`. Use caminhos relativos à pasta do projeto.
   Este exemplo inicia uma aplicação Node.js e usa o executor de testes do Node.

   ```json
   {
     "logs": "logs/acesso.jsonl",
     "window_s": 10,
     "run": ["node", "server.js"],
     "tests": ["node", "--test"]
   }
   ```

   `run` e `tests` são opcionais para conectar apenas a telemetria. O log pode ser JSON Lines, CSV ou o
   formato nginx já aceito pela CLI. Em JSON Lines, use um evento por requisição com `ts`
   (ISO 8601 ou Unix em segundos), `latency_ms` e `status`. `db_queries`, `path` e `error` enriquecem a análise.
   A cópia pode gravar no caminho configurado em `logs` ou na variável `AEGIS_ACCESS_LOG`.
3. Rode `python -m src.studio --projeto caminho/aegis-project.json`. Abra o endereço mostrado no terminal
   ou a página do Space e entre no **Laboratório**. Informe a porta e o código de pareamento do terminal.
   Se o navegador bloquear a ponte no quadro do Hugging Face, abra o app do Space em uma aba própria
   pelo link no Laboratório. Autorize a conexão local quando o navegador solicitar.
4. Clique em **Conectar projeto em execução** para treinar com os logs normais que o projeto já gerou, ou
   **Importar projeto configurado** para abrir uma cópia editável. Na cópia, use **Executar cópia**, gere
   tráfego normal e clique em **Aprender com a cópia**. São necessárias pelo menos 20 janelas de log
   com tráfego suficiente para treinar e calibrar.
5. Na **Operação**, acompanhe o Isolation Forest no Monitor. Um desvio persistente abre o **Incidente**.
   Abra **Código** para escolher o arquivo, peça uma proposta ao agente disponível no Estúdio,
   revise o diff e rode os testes. A aprovação vale para a revisão exata do rascunho.
   **Publicar na cópia** inicia essa revisão numa cópia local. O monitor usa o mesmo modelo para verificar
   quatro janelas da nova versão e reverte a publicação caso ocorram duas janelas anormais consecutivas.
   A implantação no projeto real fica com você.

A loja de exemplo inclui `examples/loja_real/aegis-project.json`. O teste do brinde falha de propósito para
mostrar o bloqueio da execução e permitir a revisão na Operação.

## Usar num projeto real (no seu computador)

Baixe o código (botão na página inicial do Space ou `aegis-code.zip`) e instale `pip install -r requirements.txt`.

```bash
python -m aegis demo --correcao-exemplo   # demonstração local sem Claude Code: HTTP + SQLite + pytest
python -m aegis learn --logs caminho/do/acesso.jsonl                 # aprende o normal do SEU projeto
python -m aegis watch --logs caminho/do/acesso.jsonl --fix --project . --test "python -m pytest -q"
python -m aegis formatos    # formatos de log aceitos (JSON Lines, CSV, nginx com $request_time)
```

- `learn` treina um Isolation Forest só com o log do seu projeto (intervalos mais antigos para treinar, mais
  recentes para calibrar o limite) e salva `.aegis/model.json`.
- `watch` acompanha o log ao vivo; com 2 intervalos anormais seguidos abre um incidente em
  `.aegis/incidents/` (JSON para o agente e Markdown para pessoas, com métricas, erros e linhas do log).
- `fix` (ou `watch --fix`) copia o projeto para uma pasta temporária, roda o agente (Claude Code CLI, se
  instalado) mostrando o rastro do debug, roda **os testes do seu projeto** e abre a revisão no terminal:
  **[a]provar, [p]edir ajuste ao agente, [e]ditar você mesmo, [r]ejeitar**. Ao aprovar, a correção vai para
  um **branch git com commit** (ou, sem git, direto nos arquivos com backup em `.aegis/backups/`). O deploy
  continua sendo o processo da sua equipe; depois, o `watch` confirma se o problema sumiu.
- `demo` faz tudo isso num projeto real de exemplo (`examples/loja_real`): sobe o servidor, gera tráfego
  HTTP, aprende, provoca o bug (pedido com brinde sem preço), detecta, depura, aplica num branch, reinicia o
  servidor e verifica. Com Claude Code disponível, `python -m aegis demo` consulta o agente ao vivo.
  A correção de exemplo incluída permite apresentar o fluxo sem depender do agente. Em novas execuções,
  o demo cria uma pasta numerada e preserva a pasta anterior.

| No Space | Situação |
|---|---|
| Loja, banco SQLite, eventos de produção, logs, métricas | **ao vivo** no navegador do visitante |
| Isolation Forest | **ao vivo** (árvores exportadas, inferência em JavaScript, paridade 200/200 com o Python) |
| pytest, SHA-256, edição, aprovação, publicação, verificação, rollback | **ao vivo** |
| Agente de IA (Claude Code) | **gravado**: respostas reais de execuções locais (proposta + resposta a um pedido do revisor). Pedidos livres funcionam só no estúdio local |

**Estúdio local (agente ao vivo):** `python -m src.studio` abre a mesma interface em
`http://127.0.0.1:8770`, com o Claude Code CLI respondendo de verdade à proposta inicial e a **qualquer
pedido** digitado no terminal do agente.

## Arquitetura

```mermaid
flowchart TD
    A[Sistema em produção] -->|uso, dados, infraestrutura| B[Logs e métricas por intervalo de 10 s]
    B --> C[Isolation Forest]
    C --> D{2 intervalos anormais seguidos?}
    D -- não --> B
    D -- sim --> E[Incidente: métricas, erros, logs]
    E --> F[Agente de debug: diagnóstico + correção em cópia isolada]
    F --> G[pytest: suíte fixa]
    G -- falhou --> F
    G -- passou --> H[Revisão humana]
    H -- editar --> G
    H -- pedir mudança --> F
    H -- rejeitar --> I[Nada é publicado]
    H -- aprovar SHA-256 --> J[Publicar + smoke test]
    J --> K{Problema persiste em produção?}
    K -- sim --> L[Rollback automático]
    K -- não --> M[VERIFIED]
```

Estados: `MONITORING → ANOMALY_DETECTED → INVESTIGATING → PATCH_PROPOSED → VALIDATING → (TESTS_FAILED) →
AWAITING_APPROVAL → REJECTED | DEPLOYED → VERIFIED | ROLLED_BACK | FAILED`.

## 1. Dados (sintéticos)

Os dados são **sintéticos e reproduzíveis** (`src/data.py`); não são logs reais de terceiros. Cada linha é
uma janela lógica de 10 s de uma API, gerada requisição por requisição com o mesmo modelo de custo usado
pela API demonstrativa (custo base lognormal de mediana 6 ms + 0,8 ms por consulta ao banco), com ruído,
picos de tráfego normais e mix variável de endpoints.

| Feature | Definição |
|---|---|
| `latency_mean_ms` | latência média das requisições da janela |
| `latency_p95_ms` | percentil 95 da latência |
| `error_rate` | proporção de respostas HTTP ≥ 500 |
| `db_queries_mean` | média de consultas ao banco por requisição |
| `request_count` | requisições na janela |

`label`, `scenario_id`, `intensity`, `split` e `timestamp` existem só para avaliação/visualização e **não
entram no modelo**. Anomalias: N+1 (40%), dependência lenta (25%), rajada de erros (20%) e mista (15%), com
intensidade aleatória em [0,15; 1], as fracas se sobrepõem parcialmente à classe normal.

| Split | Seed | Normais | Anômalas | Uso |
|---|---|---|---|---|
| treino | 101 | 2000 | 0 | ajuste do modelo (somente normais) |
| calibração | 202 | 500 | 50 | limiar do modelo e do baseline (só as normais) |
| teste | 303 | 500 | 250 | avaliação final, nunca usado para ajuste |

Cada split é uma execução independente do gerador (sem janelas compartilhadas/sobrepostas).
Total: 3.000 normais e 300 anômalas. Arquivo: `data/telemetry_windows.csv`.

## 2. Modelo

- `sklearn.ensemble.IsolationForest(n_estimators=100, max_samples=256, max_features=1.0, bootstrap=False, random_state=42)`.
- Score contínuo `anomaly_score = -score_samples(x)` (maior = mais anômalo; **não é probabilidade**).
- Limiar = quantil 0,98 dos scores das janelas **normais de calibração** (taxa-alvo de falsos positivos 2%): **0,6136**.
- Artefato portável `artifacts/model.json` (árvores, mapeamento de features, limiar, versão, parâmetros), sem pickle.
  `src/detector.py` (Python) e `space/aegis.js` (navegador) implementam a mesma inferência. Paridade com o
  sklearn: diferença máxima 1,1e-16 em 300 janelas; no navegador, 0 de diferença e 200/200 classificações iguais.

## 3. Resultados (conjunto de teste, 750 janelas)

| Métrica | Isolation Forest | Baseline (latência p95 > 17,26 ms) |
|---|---|---|
| Acurácia | **0,9907** | 0,9027 |
| Precisão (anômala) | **0,9841** | 0,9403 |
| Recall (anômala) | **0,9880** | 0,7560 |
| F1 (anômala) | **0,9860** | 0,8381 |
| Taxa de falsos positivos | 0,008 | 0,024 |
| ROC-AUC / PR-AUC | 0,9979 / 0,9961 |, |
| Matriz (TN, FP, FN, TP) | 496, 4, 3, 247 | 488, 12, 61, 189 |

Recall por tipo: N+1 1,00 · dependência lenta 1,00 · rajada de erros 0,967 · mista 0,967.
O baseline de latência perde principalmente rajadas de erro e N+1 de baixa intensidade.

![scores](score_distribution.png) ![matriz](confusion_matrix.png)

**Leitura crítica:** os números são altos porque os dados são sintéticos e as famílias de anomalia foram
definidas por nós; em dados reais espera-se desempenho menor. A proporção de anomalias no teste (33%) é
muito maior que em produção, o que infla a precisão. Por construção do limiar, ~1 a 2% das janelas normais
geram falso alarme, em monitoramento contínuo isso significa alertas falsos recorrentes, que exigiriam
agregação temporal (ex.: k de n janelas) antes de abrir incidente.

**Achado durante o desenvolvimento (registrado por transparência):** na primeira versão do gerador, os
endpoints normais faziam no mínimo ~1,5 consultas/requisição. Na primeira execução real do ciclo, o agente
gerou uma correção com **1 consulta/requisição** (um único JOIN), e o detector marcou 2 de 6 janelas
pós-correção como anômalas, o Isolation Forest sinaliza *qualquer* desvio, inclusive "melhorias". Como
APIs reais têm endpoints de consulta única, ampliamos o gerador para 1 a 4 consultas/req e retreinamos
(F1 no teste antes: 0,971; depois: 0,986). O teste não foi usado para essa decisão; ela decorreu da
telemetria da correção. A verificação pós-publicação usa a mesma regra do alerta (2 intervalos anormais seguidos).

## 4. Os três problemas de produção (sem deploy)

`src/demo_api.py`, loja fictícia (SQLite em memória), handler `GET /orders/summary` (resumo dos pedidos do
dia), instrumentação de consultas, latência e erros, logs estruturados JSON (incluindo mensagens de erro e
avisos do código). `src/scenarios/`, a loja em produção (`Production`) e o código que está no ar em cada
cenário (versão 2.4.0), cada um com um bug **latente** que só aparece com um evento de uso:

| Cenário | Evento em produção | Bug latente | Sintoma | Teste de regressão |
|---|---|---|---|---|
| Crescimento do uso | promoção: +4 pedidos a cada 10 s | 1 consulta por pedido (N+1) | lentidão crescente, sem erros | nº de consultas constante |
| Dado inesperado | pedido com brinde (`unit_price` NULL) | total multiplica `None` | HTTP 500 em 100% dos acessos | item sem preço conta 0 |
| Banco instável | backup trava 12% das consultas | sem nova tentativa | ~20 a 25% dos acessos com HTTP 500 | trava passageira é tolerada |

O detector **não foi treinado para nenhum desses cenários**: ele aprendeu só o comportamento normal. Em
nenhum caso a versão no ar muda antes da correção. A suíte fixa (`tests/service`, 8 testes) inclui contrato,
casos extremos e um teste por tipo de problema; a versão no ar falha exatamente no teste do seu problema.

Medições das execuções registradas (`artifacts/scenarios/*/run.json`, médias por fase):

| Cenário | consultas/acesso (normal → incidente → corrigido) | tempo médio ms | acessos com erro |
|---|---|---|---|
| Crescimento | 3,0 → 11,0 → 2,0 | 8,8 → 15,7 → 8,3 | 0 → 0 → 0 |
| Dado inesperado | 2,0 → 2,0 → 2,0 | 8,0 → 8,2 → 8,1 | 0% → 100% → 0% |
| Banco instável | 2,0 → 1,9 → 2,3 | 8,4 → 8,5 → 10,2 | 0% → 26% → 0% |

## 5. Agente de debug e revisão humana

- **Agente** (`src/agent.py`): `ClaudeCodeAgent` executa `claude -p` num diretório temporário que contém
  **apenas** o código do serviço e `INCIDENT.md` (dados não confiáveis). Ferramentas: Read/Edit/Write; Bash e
  web bloqueados. Escreve `DIAGNOSIS.md` em português (Resumo, Diagnóstico, Correção, Justificativa, Riscos).
  O rastro do debug (arquivos lidos/editados e mensagens) é gravado em `stream-json`. `refine()` atende a um
  **pedido do revisor** e acrescenta “Revisão solicitada” ao diagnóstico.
- **Execuções reais gravadas** (`artifacts/scenarios/<cenário>/{proposal,refined}`): tempo do agente, crescimento 34,9 s (+27,3 s no pedido), brinde 29,2 s (+24,8 s), banco 42,6 s (+37,2 s). Pedidos gravados:
  filtrar os itens só dos pedidos retornados; registrar aviso no log para item sem preço; limitar a espera
  total das novas tentativas a 50 ms e registrar aviso.
- **Caso que mostra o valor do humano (banco instável):** a 1ª proposta do agente elimina os erros e passa
  nos 8 testes, mas espera sem limite entre as novas tentativas. Publicada, ela deixa o sistema lento: a
  verificação vê 2 intervalos anormais seguidos e o orquestrador faz **rollback**. Com o pedido do revisor
  (“limite a espera a 50 ms”), a versão revisada fica normal (1 de 8 intervalos acima do limite, sem
  sequência) e é verificada. Isso é coberto por `tests/test_pipeline.py::test_slow_fix_is_rolled_back_after_publication`.
- **Regras** (`src/pipeline.py`, espelhadas em `space/aegis.js`): validação real com pytest; edição humana e
  pedido ao agente invalidam validação e aprovação; aprovação presa ao SHA-256 validado; promoção recusa
  código alterado; rejeição não publica; rollback se o smoke test falhar ou se houver 2 intervalos anormais
  seguidos em 4 de verificação. Testes: `tests/test_pipeline.py` (11 testes).
- **Isolamento:** diretório temporário + subprocesso, sem `*TOKEN/*KEY/*SECRET` no ambiente. **Não é sandbox
  de segurança.** No Space, tudo acontece só na aba do visitante.

## 6. Como executar

Requer Python 3.11+ (testado com 3.12). Testes: `tests/test_github.py` cobre a importação, o proxy e um
projeto HTTP baixado rodando até o Isolation Forest detectar o erro.

```bash
pip install -r requirements.txt
python -m src.train                              # dados, treino e avaliação -> artifacts/
python -m pytest                                 # orquestrador, CLI e Laboratório
python -m src.run_demo --scenario growth         # ciclo completo; agente ao vivo se `claude` estiver no PATH
python -m src.run_demo --scenario gift --refine "seu pedido ao agente"
python -m src.run_demo --scenario dblock --agent replay --decision approve
python -m src.studio                             # interface + agente ao vivo em http://127.0.0.1:8770
python -m src.studio --github https://github.com/usuario/projeto   # importa e abre um repositório
python -m src.build_space                        # copia os artefatos reais para space/
```

Suíte de serviço contra um código específico (PowerShell: `$env:AEGIS_SERVICE_FILE="..."`):
`AEGIS_SERVICE_FILE=src/scenarios/gift/orders_service.py python -m pytest tests/service` (1 falha esperada).

## 7. Limitações e trabalhos futuros

- Dados de treino sintéticos; problemas simulados numa loja fictícia; métricas não generalizam para produção.
- O detector aponta desvios, não causa raiz nem ataques; também sinaliza desvios “bons” (achado acima).
- Alarmes falsos (~1 a 2% por intervalo), mitigados pela regra de 2 intervalos seguidos.
- O agente é um LLM e pode errar (como no banco instável); testes, verificação e humano são obrigatórios.
- Os testes de regressão de cada problema foram escritos pelo autor; num sistema real, criar o teste do bug
  novo faria parte da correção revisada.
- No Space o agente é gravado; ao vivo apenas no estúdio local.
- Trabalho futuro: logs reais (LogHub HDFS/BGL), mais tipos de falha, sandbox em container, medir MTTD/MTTR
  com equipes reais.

## Licenças e referências

Código: MIT. Dataset: sintético, gerado por `src/data.py`, CC BY 4.0. Nenhum dado real ou pessoal.

- Liu, F. T.; Ting, K. M.; Zhou, Z.-H. *Isolation Forest*. IEEE ICDM, 2008. https://doi.org/10.1109/ICDM.2008.17
- scikit-learn, IsolationForest: https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.IsolationForest.html
- scikit-learn, Outlier and novelty detection: https://scikit-learn.org/stable/modules/outlier_detection.html
- Hugging Face, Static Spaces: https://huggingface.co/docs/hub/spaces-sdks-static
- Pyodide: https://pyodide.org · pytest: https://docs.pytest.org/ · LogHub: https://github.com/logpai/loghub
