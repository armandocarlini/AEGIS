## Resumo

Um brinde chega ao banco com o preço vazio. A correção mantém o brinde visível e calcula o total com os itens que têm preço.

## Diagnóstico

O resumo multiplica a quantidade pelo preço de cada item. O SQLite devolve o preço vazio como `None`, o que causa `TypeError`.

## Correção

Ignore preços vazios na soma e mantenha a lista de itens original. O teste de regressão confere o total de um pedido com um item pago e um brinde.

## Riscos

O exemplo considera que um preço vazio representa um brinde. Se o domínio permitir preços ausentes por erro de cadastro, vale validar essa regra na entrada do pedido.
