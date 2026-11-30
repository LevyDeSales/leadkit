# Consulta unificada de respostas

O painel em `/admin/responses`, a API e o MCP usam a seleção por submissão de
`app.admin.queries.responses`. Um envio permanece uma linha mesmo com reprocessamentos;
envios da mesma participante são referências distintas. Pedidos e capturas anteriores continuam
acessíveis em `/admin` e `/admin/captures`, inclusive pelo detalhe da central.

## Operações e seleção

`GET /admin/api/v1/submissions` (`list_submissions`) retorna `items`, `next_cursor` e `total`.
`GET /admin/api/v1/submissions/{submission_id}` (`get_submission`) lê um envio pelo UUID.
O endpoint anterior `.../{submission_id}/commercial-context` permanece disponível.

| Parâmetro da lista | Contrato |
| --- | --- |
| `form` | Slug histórico do formulário, até 64 caracteres. |
| `form_version` | Número positivo da versão respondida, independente da versão atual. |
| `received_from` | Instante ISO 8601 com fuso, inclusivo. |
| `received_until` | Instante ISO 8601 com fuso, exclusivo; deve suceder o início. |
| `generation` | `pdf`, `none` ou `unknown` se a versão histórica estiver indisponível. |
| `status` | `queued`, `running`, `completed`, `failed`, `captured` ou `unknown`. Captura não recebe estado fictício de geração. |
| `q` | Parte literal do nome/e-mail histórico, sem diferenciar maiúsculas; UUID da submissão ou código do pedido exatos. `%` e `_` são texto literal. Exige dados pessoais autorizados e opt-in. |
| `order` | `newest` (padrão), `oldest`, `name_asc` ou `name_desc`. Nome usa minúsculas e collation PostgreSQL `C`, com identidade ausente como texto vazio. Desempate por recebimento e UUID na mesma direção. |
| `limit` | De 1 a 200, padrão 50. |
| `cursor` | Cursor opaco da página anterior, conservando filtros, ordem e opt-in. |
| `include_lead_data` | Padrão `false`; `true` exige papel `total`. |

Os filtros se combinam por interseção. Início sem fuso, intervalo invertido, valor fora do enum,
limite inválido e cursor de outra seleção retornam 422 seguro. Nome e e-mail nunca são buscados
no cadastro compartilhado. Busca ou ordenação por identidade sem opt-in retorna 403, mesmo para
chave total. No MCP, `GERADOR_MCP_LEAD_DATA=1` e papel total também são necessários: sem eles,
`q` e `include_lead_data` são removidos do catálogo e `order` admite somente datas.

## Representações e histórico

Cada item contém `submission_id`, `form_slug`, `form_version`, `form_version_number`,
`created_at` com fuso, `historical_version_available`, `generation`, `status`, `job_public_id`,
`attempt` e `lead_data`. Sem pedido, código e tentativa são nulos. O contador corresponde à
seleção inteira, não apenas à página.

Sem opt-in, somente metadados seguros são carregados; `lead_data` é nulo. Com autorização,
a lista inclui `lead_data.identity` (`name`, `email`, `phone`) e `identity_unavailable`.
O detalhe acrescenta `answers` com os valores originais e `answer_rows` com `name`, `label`,
`value_text` e `historical_label_available`, usando exclusivamente a versão respondida.
Identidade inválida ou histórico ausente ficam explícitos; valores originais autorizados
continuam disponíveis sem inferir contato ou rótulos atuais. Zero, falso, vazio e múltiplas
seleções conservam seu significado. Plano e dados de processamento permanecem separados.

Nenhuma representação inclui plano, token, link de participante, chave de storage ou segredo.
Consultar não cria submissão, gera plano, libera acesso, reenvia integração nem prolonga retenção.
Respostas HTTP administrativas continuam com `Cache-Control: no-store`.

## Paginação e consumidoras

`ResponseSelection` define os filtros comuns. `listing(session, selection, with_lead=False,
limit=50, cursor=None)` devolve o envelope acima; `detail(session, submission_id,
with_lead=False)` devolve o envio ou ausência. As chamadoras conferem o papel antes de ativar
`with_lead`. O serviço recusa busca e ordem por identidade sem essa projeção autorizada.

A paginação usa chave de ordenação, nunca offset. O cursor liga filtros/ordem/opt-in e o instante
inicial da consulta; envios recebidos depois desse instante aparecem numa nova consulta.
Exclusões por retenção e alterações do estado de processamento podem mudar uma seleção entre
páginas: a consulta não bloqueia retenção nem promete um snapshot de exportação durável.
O cursor não copia nomes ou respostas. Na ordem por nome, a próxima página resolve a chave
histórica pela referência da última submissão; se a retenção já a excluiu, retorna 422 e pede uma
nova consulta. O serviço usa duas consultas por página (contagem e seleção com joins históricos)
e uma consulta adicional por página seguinte ordenada por nome, sem buscar cadastro ou fazer
uma consulta adicional por submissão. Definições são compiladas uma vez por versão em cada
página autorizada.

Consumidoras que precisem de todos os resultados devem percorrer `next_cursor` até nulo,
mantendo a seleção; `limit` limita apenas cada página. CSV/XLSX e seus limites operacionais
pertencem às issues #86/#87. A navegação ampliada e os agrupamentos de leitura pertencem à #85.
