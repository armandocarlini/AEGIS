# Diagnóstico do incidente INC-20261125-160608

## Resumo

O endpoint de resumo de pedidos (`GET /orders/summary`) começou a falhar em cerca de metade das requisições, com erro de "banco de dados bloqueado", sem nenhuma mudança de versão no sistema. A causa provável é uma disputa momentânea pelo banco: outro processo estava gravando e o endpoint não tentava de novo quando encontrava o bloqueio. Foi feita uma correção no próprio serviço que repete a leitura por alguns instantes antes de desistir.

## Diagnóstico

- **Sintoma:** taxa de erro de 0,5625 (18 de 32 requisições) contra 0,0 na linha de base. Os status observados foram 200 e 500, e a única mensagem de erro foi `OperationalError: database is locked`.
- **Padrão no tempo:** os erros aparecem em rajada (três falhas no mesmo instante, 10:00:40), o que indica um bloqueio curto e intermitente, não uma falha permanente.
- **Latência normal:** a latência média (7,9 ms) e o p95 (10,3 ms) ficaram próximos da linha de base. As falhas são rápidas, o que sugere que o erro é devolvido de imediato ao encontrar o bloqueio, e não depois de uma espera longa.
- **Número de consultas:** nas requisições com erro, `db_queries` caiu para 1 ou 2 (média de 1,625 contra 2,0 na linha de base). Ou seja, a primeira consulta (pedidos) passou e a segunda (itens) falhou, ou a falha ocorreu logo no início da segunda.
- **Código (`orders_service.py`, versão 2.4.0):** a função executa duas consultas de leitura separadas, sem nenhuma tratativa de erro e sem nova tentativa. Quando qualquer uma delas recebe `database is locked`, a exceção sobe direto e a requisição vira 500.
- **Carga:** o volume de requisições ficou estável (32 contra 34 na linha de base), então a mudança não parece ser de aumento de uso. A hipótese mais provável é que um processo de escrita (gravação de pedidos, por exemplo) passou a segurar o bloqueio do banco por instantes, e a leitura caiu nesse intervalo.

**Limitações:** não tive acesso à configuração do banco (modo de journal, tempo de espera configurado na conexão), ao código dos processos que escrevem no banco nem aos logs completos de produção. Por isso, a causa exata da contenção não está confirmada. O diagnóstico se baseia no relatório do detector, nos logs de exemplo e na leitura do código.

## Correção

Alterei apenas o arquivo `orders_service.py`:

1. A lógica de leitura foi movida para a função interna `_read_orders_summary(db)`, sem nenhuma mudança nas consultas SQL nem na montagem da resposta.
2. A função pública `get_orders_summary(db)` chama essa leitura e, se a exceção for de bloqueio do banco (`database is locked`, `database table is locked` ou `database is busy`), repete a leitura do início. Pode haver até 5 tentativas, com esperas de 5 ms, 10 ms, 20 ms e 15 ms entre elas. O tempo total de espera por requisição é limitado a 50 ms.
3. Cada tentativa bloqueada registra um aviso no log (`logger.warning`), com o número da tentativa e a mensagem do banco.
4. Qualquer outro erro é propagado sem alteração, e a última tentativa com bloqueio também é propagada.

O contrato da resposta foi mantido: as mesmas chaves (`order_id`, `customer`, `created_at`, `items`, `total`), pedidos ordenados por id, itens ordenados por id dentro de cada pedido, o mesmo cálculo de total (com `unit_price` nulo tratado como zero, e `round(..., 2)`), lista vazia quando não há pedidos, e `items: []` com total zero para pedidos sem itens.

## Justificativa

- **Por que repetir a leitura:** o erro é transitório (o bloqueio some quando a escrita termina). Repetir a operação depois de uma pequena espera resolve a maior parte dessas falhas sem mudar o que o cliente recebe.
- **Por que a leitura inteira é repetida:** as duas consultas são de leitura e não alteram nada, então recomeçar do zero é seguro e não gera dados duplicados nem inconsistentes.
- **Por que a espera é curta:** o endpoint é síncrono e a latência normal é de poucos milissegundos. Com o orçamento de 50 ms, o impacto de cada requisição bloqueada sobre a latência fica limitado, sem deixar a falha sem tratamento.
- **Por que não mexer em outros pontos:** o código de escrita, a configuração do banco e a estrutura da resposta estão fora do escopo permitido (só `orders_service.py`) e não foram a causa identificada. Além disso, o objeto `db` só oferece `execute`, então não é possível alterar configurações da conexão (como o tempo de espera do bloqueio) por aqui.
- **Verificação:** não executei testes nem comandos de shell, conforme as instruções. A verificação de que o contrato foi preservado foi feita pela leitura do código.

## Riscos

- **A correção mascara, mas não elimina, a contenção.** Se o bloqueio durar mais de cerca de 50 ms de espera acumulada, a requisição ainda falha com 500. Se a escrita ficar travada por mais tempo, a correção não resolve.
- **Janela de tolerância menor:** com o limite de 50 ms, a correção cobre apenas bloqueios muito curtos. Se as escritas normalmente seguram o bloqueio por mais tempo, o efeito sobre a taxa de erro será pequeno. Os avisos no log permitem medir isso.
- **Aumento de latência nas falhas:** requisições que encontram bloqueio ficam até cerca de 50 ms mais lentas. Isso ainda pode aparecer como sinal no p95, mas com impacto bem menor do que a versão anterior (até 0,75 s).
- **Carga extra durante contenção:** as novas tentativas aumentam a quantidade de leituras justamente quando o banco está sob pressão. O orçamento de 50 ms limita esse efeito, mas com muitas requisições simultâneas ele ainda pode contribuir para a contenção.
- **Possível inconsistência entre as duas consultas:** as consultas de pedidos e de itens não rodam dentro de uma mesma transação. Um pedido criado entre as duas pode aparecer sem itens na resposta. Esse comportamento já existia na versão 2.4.0 e não foi alterado.
- **Recomendações para acompanhamento:** verificar no banco o modo de journal (por exemplo, WAL) e o tempo de espera configurado nas conexões; identificar qual processo de escrita segura o bloqueio e por quanto tempo; e, se a causa for confirmada, tratar a contenção na origem (escritas mais curtas, transações menores ou leitura em réplica). Acompanhar os avisos de banco travado no log para medir a duração real dos bloqueios e decidir se o orçamento de 50 ms é suficiente.

## Revisão solicitada

O revisor pediu que o tempo total de espera das novas tentativas fosse limitado a no máximo 50 ms e que um aviso fosse registrado no log quando o banco estiver travado. Por isso, o backoff passou a usar esperas de 5 ms, 10 ms, 20 ms e 15 ms (o último intervalo é truncado para respeitar o orçamento), e cada tentativa bloqueada gera um `logger.warning`. A mudança não reintroduz o bug: o erro de bloqueio continua sendo tratado com novas tentativas, as demais exceções continuam sendo propagadas e o contrato da resposta permanece inalterado. O trade-off é que a janela de tolerância ficou menor (50 ms em vez de cerca de 0,75 s), então bloqueios mais longos ainda resultarão em 500; os avisos no log servem para medir se isso acontece com frequência.
