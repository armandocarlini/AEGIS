# Diagnóstico do incidente INC-20261125-160508

## Resumo

Desde as 16:05 (UTC) de 25/11, o endpoint de resumo dos pedidos (`GET /orders/summary`) passou a responder erro 500 em todas as chamadas. O código não mudou (versão 2.4.0 continua a mesma); o que mudou foi um dado guardado no banco, que apareceu num item de pedido sem informação de quantidade ou preço. A correção faz o serviço ignorar esse valor vazio no cálculo do total, em vez de travar a resposta inteira.

## Diagnóstico

- **Sintoma:** taxa de erro passou de 0 para 1,0 na janela do alerta; o status observado foi apenas 500; a latência permaneceu normal (média 8,3 ms contra 8,0 ms de baseline), o que indica que a falha acontece cedo, na montagem da resposta, e não em consultas lentas.
- **Mensagem de erro:** `TypeError: unsupported operand type(s) for *: 'int' and 'NoneType'`. Essa mensagem só pode ser gerada por uma multiplicação entre um inteiro e o valor `None` (NULL no banco).
- **Único ponto de multiplicação no serviço:** `orders_service.py`, no cálculo `i["qty"] * i["unit_price"]`, dentro de `get_orders_summary`. Portanto, a causa provável é uma linha de `order_items` com `qty` ou `unit_price` nulo.
- **Por que afeta todas as requisições:** o endpoint monta o resumo de todos os pedidos de uma vez. Basta uma linha inválida para a exceção interromper a função inteira, por isso a taxa de erro chega a 1,0 e não a uma fração dela.
- **Por que começou agora sem deploy:** o código já era frágil a valores nulos desde sempre. A condição de produção (um item gravado com preço ou quantidade ausentes, possivelmente por uma nova rotina de importação ou de escrita de pedidos) é que trouxe o dado inválido. O volume de requisições também subiu (50 contra 34 na linha de base), o que aumenta a exposição, mas não explica o erro por si só.
- **Ruído nos logs:** `db_queries` continua em 2 e não há indício de bloqueio do banco (`locked`), então a rotina de retry não é a causa.

## Correção

Alteração apenas em `orders_service.py`:

1. Nova função auxiliar `_line_total(order_id, item)`: se `qty` ou `unit_price` for `None`, a parcela do item vale 0 e é registrada uma mensagem `logging.warning` com o número do pedido, o SKU e os valores ausentes; caso contrário, vale `qty * unit_price`, como antes.
2. No cálculo de `total`, a expressão `sum(i["qty"] * i["unit_price"] ...)` passou a `sum(_line_total(oid, i) ...)`.

Nada mais foi alterado: as chaves da resposta, a ordenação por `order_id` e por `item.id`, o formato dos itens (os valores originais, inclusive `None`, continuam aparecendo em `sku`, `qty` e `unit_price`), o tratamento de banco vazio (lista vazia) e de pedidos sem itens (`items: []`, `total: 0`) permanecem iguais.

## Justificativa

- A correção ataca a causa direta do erro: a operação aritmética com um valor ausente. Não há como a exceção se repetir para esse caso.
- Escolhi tratar o valor ausente como 0 no total, e não descartar o pedido ou o item, porque o contrato de resposta precisa continuar com a mesma forma e a mesma quantidade de pedidos e itens. Assim, o endpoint volta a responder 200 com a mesma estrutura.
- A mudança é mínima e local, sem novas dependências, sem alteração de consultas SQL e sem mudança no mecanismo de retry.

## Riscos

- **Total subestimado em silêncio:** um item sem preço ou sem quantidade é somado como 0. O endpoint volta a responder, mas o total de um pedido com essa linha fica menor do que o valor real, e nada no retorno sinaliza isso. Isso precisa ser verificado pelo time de dados.
- **Causa na origem não tratada:** o banco continua aceitando linhas com valores nulos. É preciso descobrir qual rotina gravou esses itens e corrigi-la, além de checar se há outros registros afetados (por exemplo, `SELECT * FROM order_items WHERE qty IS NULL OR unit_price IS NULL`).
- **Não verificado em execução:** não rodei testes nem consultei o banco de produção, pois o ambiente não permite comandos de shell. A conclusão sobre a causa vem da mensagem de erro e da leitura do código.
- **Observação fora do escopo:** a docstring de `orders_service.py` diz "resumo dos pedidos do dia", mas a consulta não filtra por data e retorna todos os pedidos. Não alterei esse comportamento, pois o contrato de resposta deve ser preservado; vale confirmar qual é a intenção correta.

## Revisão solicitada

A revisora pediu que, além de tratar o item sem preço como zero, o serviço registrasse um `logging.warning` com o número do pedido para que a equipe corrija o dado na origem. Fiz isso: `_line_total` agora recebe o `order_id` e, ao encontrar `qty` ou `unit_price` ausente, registra um aviso (com número do pedido, SKU e valores) antes de contar 0 no total. A correção do erro 500, o formato da resposta e a ordenação permanecem os mesmos, então a correção do erro 500 não é desfeita e o endpoint continua respondendo 200. O aviso serve de trilha para localizar os itens inválidos no banco; a correção definitiva continua sendo corrigir a rotina que gravou esses dados.
