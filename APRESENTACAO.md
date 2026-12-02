# Roteiro de apresentação, AEGIS (≈ 6 minutos)

Link: https://huggingface.co/spaces/armandocarlini/aegis-self-healing

**Antes de começar:** abra o link 1 a 2 minutos antes e espere aparecer **“Python pronto”** no canto superior
direito. Use Chrome ou Edge, de preferência em tela cheia (a sala de operação aproveita a largura).

---

## 1. O problema e a ideia, aba **Visão geral** (45 s)

> "Professor, o AEGIS ataca um problema que é o terror de quem mantém sistemas: os bugs que **surgem com o
> sistema em uso**. Não é a atualização que quebra; é um pico de acessos, um dado que ninguém previu, o banco
> travando. Esses bugs demoram para ser notados e, muitas vezes, a equipe só descobre quando um cliente
> reclama no suporte.
>
> Numa **AI Factory**, a esteira em que agentes de IA planejam, programam, testam e publicam software , o
> AEGIS é a etapa de **operação**: ele identifica rápido o bug em produção e funciona como um **executor de
> debug**, sempre com uma pessoa no controle."

*(Aponte a parede de equipamentos: o último, aceso em laranja, é o AEGIS.)*

## 2. Machine Learning, aba **O modelo** (1 min)

> "A detecção é feita por um **Isolation Forest**, não supervisionado: treinei só com comportamento normal,
> então ele percebe problemas que nunca viu, importante em produção, onde cada bug é diferente. Ele olha 5
> números a cada 10 segundos: tempo médio, tempo dos mais lentos, erros, consultas ao banco e volume.
>
> Os dados de treino são sintéticos e reproduzíveis, separados em treino, calibração e teste. No teste:
> **99,1% de acerto, 98,8% dos problemas detectados e 0,8% de alarmes falsos**; uma regra simples de tempo
> detecta só 75,6%."

*(Em “Teste você mesmo”, arraste “consultas ao banco” de 2 para 26 → muda para **Anormal**.)*

## 3. A sala de operação, **Operação → Demonstração** (2 min 30 s)

> "Aqui é a sala de operação, como num cockpit: cada terminal é uma parte do sistema trabalhando, o
> **monitor** com o modelo, o **agente de debug**, os **testes** e o **deploy**. À esquerda, a pipeline e o
> que precisa de mim."

Cenário **Banco instável** (o mais completo):

Antes de ligar o sistema, clique em **Ver código**. O IDE acompanha a versão inicial, o evento na loja
e o diff da proposta durante o ciclo.

1. **Ligar o sistema** → "A loja está no ar no navegador. O monitor mostra, a cada intervalo de 10 segundos,
   o nível calculado pelo Isolation Forest. Abra **Machine Learning na detecção** para ver as cinco métricas."
2. **Iniciar a rotina de backup** → "O backup trava o banco por instantes. O modelo calcula um nível acima do
   limite por dois intervalos seguidos. Esse resultado abre um incidente com métricas e logs para o agente."
3. **Acionar o agente** → "O agente lê o incidente, os logs e o código numa cópia separada. Esta
   resposta foi gravada de uma execução real com o Claude Code no meu computador, no site não há IA rodando."
4. **Rodar os testes** → "O pytest roda agora: a versão no ar falha no teste do banco travado; a correção
   passa nos 8."
5. **Aprovar → Publicar** → "Aprovei. Mas veja: a correção passou nos testes e, em produção, deixou o
   sistema lento, ela esperava sem limite entre as tentativas. O AEGIS percebeu e **desfez sozinho**."
6. Clique em **Pedir ajuste ao agente** (pede “Limite o tempo total de espera…”) → "Eu peço uma melhoria
   ao próprio agente. Ele revisa a correção."
7. **Rodar os testes → Aprovar → Publicar** → "Agora sim: erros caíram para zero e o comportamento voltou ao
   normal, VERIFIED."

> "Esse é o ponto do trabalho: a IA acelera o debug, mas os testes, a verificação em produção e o humano são
> o que garantem a confiabilidade."

*(Se sobrar tempo: no cenário **Dado inesperado**, abra “Testar as proteções” → **Simular erro do agente** →
barrada nos testes; ou, na revisão, use **Editar eu mesmo**, mude uma linha e salve → precisa testar e aprovar
de novo.)*

## 4. Projeto próprio, do **Laboratório** à **Operação** (1 min)

1. No Laboratório, mostre **Novo projeto**, **Importar arquivos** e **Importar pasta**. Abra a Operação
   com a livraria e clique em **Rodar projeto**. O Monitor mostra o treino com a telemetria da livraria.
2. Arraste a seção dos terminais pelo topo para mostrar a prévia. Destaque e reencaixe o inspetor.
3. Quando o Isolation Forest estiver ativo, abra **Simular estresse → Dados estranhos**. Acompanhe o
   nível calculado no Monitor. Abra **Incidente** e use **Ir para app.py** para investigar.
4. Em **Código**, revise a correção. Mostre **Rodar os testes**, **Aprovar revisão** e **Publicar a correção**.
   A mesma Operação também recebe projetos reais pela ponte local, conforme o passo a passo no README.

## 5. Logs, aba **Analisar logs** (20 s, opcional)

> "O detector também lê arquivos de log. Estes são logs reais da loja: uso normal e depois o problema. Ele
> aponta exatamente quando começou e lista as mensagens de erro."

## 6. Conclusão, aba **Sobre** (30 s)

> "Limitações: dados de treino sintéticos e problemas simulados numa loja fictícia; alarmes falsos existem;
> o modelo aponta que algo mudou, não a causa; e o agente pode errar, como vimos. No site o agente é
> gravado; localmente, com `python -m src.studio`, ele responde ao vivo a qualquer pedido."

---

## Perguntas prováveis

| Pergunta | Resposta curta |
|---|---|
| Por que Isolation Forest? | Não supervisionado (precisa só de dados normais, fáceis de obter), rápido e bom com poucos números por amostra. Detecta problemas novos. |
| Ele foi treinado com esses 3 problemas? | Não. Foi treinado só com comportamento normal sintético; os 3 problemas da demonstração nunca apareceram no treino. |
| Por que dados sintéticos? | Prazo e reprodutibilidade; não existem logs rotulados desta loja. Foram gerados com o mesmo modelo de custo da loja. Está declarado como limitação. |
| Como escolheu o limite de alerta? | Percentil 98 dos níveis de anomalia nos dados normais de **calibração** (meta de ~2% de alarmes falsos). O teste nunca foi usado para ajustar nada. |
| O “nível de anomalia” é probabilidade? | Não. É `-score_samples` do scikit-learn: quanto maior, mais fácil de isolar, mais anormal. |
| Há vazamento de dados? | Rótulo, cenário e horário não entram no modelo; treino, calibração e teste vêm de execuções com sementes diferentes. |
| E os alarmes falsos? | ~1 a 2% por intervalo. O alerta só abre com 2 intervalos seguidos; nada é publicado sem testes e aprovação. |
| O agente é confiável? | Ele só propõe. Testes fixos (que ele não pode alterar), verificação em produção com rollback e a aprovação humana presa ao código decidem, o caso do banco mostra isso. |
| O que roda de verdade no site? | Loja, banco, eventos, logs, modelo, pytest, SHA-256, edição, aprovação, publicação e rollback. O agente é gravado de execuções reais. |
| Como funciona a aprovação? | Ela fica presa à impressão digital (SHA-256) do código testado. Se alguém editar, inclusive você , precisa testar e aprovar de novo. |
| Como testar com um servidor local? | Rode `python -m aegis demo --correcao-exemplo` para acompanhar a loja HTTP, o alerta, o teste de regressão, o commit em um branch e a verificação após reiniciar. |
