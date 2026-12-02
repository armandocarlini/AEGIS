# Diagnóstico do incidente INC-20261125-160401

## Resumo

O endpoint de resumo de pedidos (`GET /orders/summary`) ficou cerca de duas vezes mais lento sem que nenhum erro ocorresse e sem nenhuma mudança de versão. A causa é o volume crescente de pedidos do dia: o código fazia uma consulta ao banco por pedido, então o trabalho cresce a cada pedido novo. A correção faz o serviço buscar os itens de todos os pedidos em uma única consulta, e a resposta continua exatamente igual.

## Diagnóstico

**Sintomas observados (métricas do detector, janela de 5 amostras):**

| Métrica | Linha de base | Observado |
|---|---|---|
| Latência média (ms) | 8,76 | 19,475 |
| Latência p95 (ms) | 12,474 | 23,61 |
| Consultas ao banco por requisição (média) | 3,0 | 15,0 |
| Taxa de erro | 0,0 | 0,0 |
| Requisições na janela | 34 | 28 |

Os logs de amostra confirmam: todas as requisições retornaram HTTP 200, com `db_queries = 15` e latência estável entre 21 e 22 ms, na versão 2.4.0 (a mesma de antes do incidente).

**Causa provável: padrão "N+1" de consultas em `orders_service.py`.**

- A função `get_orders_summary` executa uma consulta para listar os pedidos e, em seguida, **uma consulta separada para os itens de cada pedido**, dentro de um laço `for`.
- Assim, o número de consultas por requisição é `1 + número_de_pedidos`. A linha de base de 3 consultas corresponde a cerca de 2 pedidos; o valor de 15 corresponde a cerca de 14 pedidos. O volume de pedidos do dia aumentou, e o código não foi preparado para isso.
- Como cada consulta tem um custo fixo de ida e volta ao banco, a latência acompanha o número de consultas. O aumento de latência (~2,2x) é menor que o aumento de consultas (5x) porque parte do tempo é fixa, como a montagem da resposta e a sobrecarga de cada requisição.
- O número de requisições caiu de 34 para 28 na janela. Isso não explica a anomalia: menos tráfego não deveria dobrar a latência. A anomalia está no custo por requisição, não no volume.

**Hipóteses descartadas ou não sustentadas pelos dados:**

- *Erros de banco bloqueado (`database is locked`)*: a taxa de erro é zero e nenhuma mensagem de erro foi registrada. O laço de repetição em `_fetch` só age quando há bloqueio; não há evidência de que ele esteja sendo acionado. Ele continua sendo um risco secundário (ver Riscos).
- *Deploy ou mudança de versão*: não houve; a versão e o hash são os mesmos.
- *Problema de infraestrutura pontual*: o aumento de consultas por requisição, medido diretamente pela aplicação, aponta para o código e para o volume de dados, não para o ambiente.

## Correção

Alterei apenas `orders_service.py`, na função `get_orders_summary`:

1. A consulta de pedidos (com o join de clientes e a ordenação por `o.id`) foi mantida como estava.
2. Os itens passaram a ser buscados em uma consulta por lotes de até 500 pedidos, filtrando pelos `order_id` retornados: `SELECT order_id, sku, qty, unit_price FROM order_items WHERE order_id IN (...) ORDER BY order_id, id`.
3. Os itens são agrupados em memória por `order_id`, preservando a ordem por `id` dentro de cada pedido.
4. Para cada pedido, a lista de itens é obtida do agrupamento; se não houver itens, a lista é vazia, como antes.
5. Se não houver pedidos, a função retorna `[]` sem executar a segunda consulta.

O número de consultas é **1 + ceil(pedidos / 500)**: com até 500 pedidos no dia, são sempre 2 consultas, independentemente do volume; o crescimento só acontece em lotes de 500.

**Contrato preservado:**

- Mesmas chaves no resultado: `order_id`, `customer`, `created_at`, `items`, `total`.
- Pedidos ordenados por `order_id`; itens ordenados por `id` dentro de cada pedido.
- `total` = soma de `qty * (unit_price or 0)`, arredondada para 2 casas, como antes.
- Pedidos sem itens retornam `items: []` e `total: 0.0`.
- Banco vazio retorna `[]`.
- Pedidos sem cliente correspondente continuam excluídos pelo `JOIN` original.
- O mecanismo de repetição em caso de bloqueio do banco foi mantido sem alterações.

## Justificativa

- **Corrige a causa, não o sintoma.** O custo passa a não depender do número de pedidos, então o crescimento do volume deixa de degradar o endpoint.
- **Mantém o mesmo resultado.** A mudança é na forma de buscar os dados, não na regra de negócio. A montagem da resposta e as regras de total continuam idênticas.
- **Escopo mínimo.** Apenas o arquivo permitido foi editado, sem novos arquivos e sem alteração de interface, dependências ou esquema.
- **Menos pontos de contato com o banco.** Além de reduzir a latência, a menor quantidade de consultas reduz a chance de conflitos de bloqueio (`database is locked`), que o código já trata.

## Riscos

- **Não foi possível executar testes.** Esta sessão não permite comandos de shell, então a correção foi validada apenas por leitura do código. Recomenda-se rodar os testes existentes e comparar a resposta antiga e a nova para um conjunto de pedidos real antes de publicar.
- **Premissas sobre o esquema.** A correção assume que `order_items` tem as colunas `order_id`, `sku`, `qty`, `unit_price` e `id`, como o código original já pressupunha. Não foi possível verificar o esquema real.
- **Memória e volume.** Os itens trazidos são apenas os dos pedidos retornados, mas a consulta de pedidos original não filtra por data; se o número de pedidos crescer muito, o uso de memória da requisição cresce. O ideal, em uma etapa futura, é filtrar por data no próprio banco, o que mudaria o contrato de dados e precisaria de validação de negócio.
- **Laço de repetição em caso de bloqueio.** Ele continua com espera curta e sem alarme. Se o bloqueio do banco se tornar frequente, a latência pode voltar a subir sem gerar erro. Vale monitorar a ocorrência de `database is locked` como sinal separado.
- **Possível causa adicional não verificada.** Se a latência ainda estiver alta após a correção, é preciso checar a sobrecarga de conexão com o banco e os índices de `order_items` (por `order_id`), que não puderam ser inspecionados aqui. O filtro `WHERE order_id IN (...)` só é eficiente com esse índice.

## Revisão solicitada

A revisão pediu que os itens fossem buscados apenas dos pedidos retornados, filtrando por `order_id`, em vez de ler a tabela inteira. Atendi: a consulta de itens agora usa `WHERE order_id IN (...)`, em lotes de até 500 pedidos para respeitar o limite de parâmetros do SQLite, e o agrupamento, a ordenação, os totais e os casos de borda permanecem iguais. A correção do N+1 foi mantida, pois o número de consultas continua independente do volume de pedidos na faixa de até 500 pedidos. Não há risco de reintroduzir o problema, mas a eficiência depende de um índice em `order_items(order_id)`, que não pude verificar.
