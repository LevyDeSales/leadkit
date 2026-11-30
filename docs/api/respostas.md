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
| `q` | Parte literal do nome/e-mail histórico, sem diferenciar caixa latina pt-BR; UUID da submissão ou código do pedido exatos. `%` e `_` são texto literal. Exige dados pessoais autorizados e opt-in. |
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

A paginação usa chave de ordenação, nunca offset. Um único comando SQL produz contagem,
assinatura da seleção, resolução da âncora e itens sob a mesma visibilidade transacional da página.
O cursor liga filtros/ordem/opt-in, instante inicial e SHA-256 dos UUIDs ordenados da seleção.
Não copia nomes nem respostas. Envios iniciados depois do instante inicial aparecem numa nova
consulta. Se um envio inserido antes desse instante confirmar sua transação depois da primeira
página, a assinatura detecta a mudança: a próxima página retorna **422 `validation_failed`**,
com orientação explícita para reabrir a consulta. Nenhuma página divergente é entregue.

Exclusões por retenção ou mudanças de estado que alterem a pertença à seleção também invalidam
o cursor, mesmo se a contagem permanecer igual. A retenção segue livre; cada HTTP encerra sua
transação, sem persistir sessões de consulta. Não há promessa de snapshot durável de exportação.
O serviço executa uma consulta por página, sem N+1; a assinatura exige percorrer e ordenar os
UUIDs de toda a seleção no banco. Respostas e definição completa são carregadas somente para
os itens da página autorizada. Definições são compiladas uma vez por versão nessa página.

A normalização de busca e nome usa a mesma expressão SQL na coluna e no termo: letras ASCII e
acentos latinos pt-BR são convertidos explicitamente para minúsculas, preservando os acentos,
antes do `lower` do PostgreSQL. Isso mantém `ZÉLIA`/`zélia` e as demais letras pt-BR equivalentes
tanto em `LC_CTYPE=C` quanto em locale UTF-8, sem exigir mudança de configuração. Os demais
caracteres conservam a conversão disponível no locale do banco; não se trata de remoção de
acentos nem de collation linguística universal. A comparação final da ordem continua `C`.

Consumidoras que precisem de todos os resultados devem percorrer `next_cursor` até nulo,
mantendo a seleção; `limit` limita apenas cada página. Em invalidação, devem descartar o parcial
e reiniciar a consulta inteira, sem tratar o parcial como exportação completa. Cursores emitidos
antes desta correção são recusados com 422 e exigem reinício.

## Exportar respostas

`GET /admin/api/v1/submissions/export` (`export_submissions`) recebe a seleção comum,
`format=csv|xlsx` e `include_lead_data=true` obrigatório. A operação individual
`GET /admin/api/v1/submissions/{submission_id}/export` (`export_submission`) recebe formato e
opt-in. Ambas exigem papel total e custam cinco fichas, sem confirmação de efeito externo.
O MCP só disponibiliza ambas com total e `GERADOR_MCP_LEAD_DATA=1`, conforme a extensão
`x-lead-data-required`; salva arquivo 0600 com extensão, MIME, caminho, tamanho e SHA-256,
sem respostas no chat. Sessão administrativa autoriza as rotas equivalentes
`/admin/responses/export` e `/admin/responses/{submission_id}/export`.

Uma instrução SQL aplica os mesmos filtros/ordem da central sob um snapshot da requisição,
sem cursor, sem coleta HTTP por envio e sem transação persistida entre requisições.
Limites explícitos: 10.000 envios, 2.000 colunas, 500.000 células, 32 MiB de respostas e definições históricas
lidas (inclui definições repetidas), 32 MiB de conteúdo tabular e 32 MiB de arquivo final.
O banco verifica o orçamento antes de carregar o conteúdo para Python. Ausência ou excesso
retorna 422 com orientação de ajustar/dividir os filtros. O arquivo é preparado inteiro em
memória antes de 200, sem temporários sensíveis no servidor e sem truncamento silencioso.
O contador da tela não congela a seleção; Metadados registra filtros e quantidade efetiva no XLSX.

Uma linha por submissão, com UUID, formulário, versão, recebimento UTC ISO com fuso,
finalidade, situação e identidade histórica. Cada pergunta tem uma coluna legível e uma de
**JSON original**, preservando tipos, listas, acentos, multiline, zero, falso, null e texto vazio.
Na coluna JSON, `[Ausente]` indica chave não respondida; `[Não pertence à versão]` indica coluna
de outra definição. Respostas literais iguais aos marcadores permanecem inequívocas entre aspas
no JSON. Nunca inclui plano, consentimento, tracking, pontuação, tokens, links ou storage keys.

Política conservadora: mesma chave, mesmo formulário e definição integral da pergunta idêntica
(rótulo, tipo, opções, condições e demais propriedades) reutilizam a coluna. Adicionar uma
pergunta não duplica as inalteradas. Qualquer alteração da definição cria outra coluna, sem
adivinhar equivalência semântica. O cabeçalho legível contém pergunta integral, formulário,
versões e referência P001, P002 etc. (válida dentro daquele arquivo). A coluna original ligada
pela mesma referência conserva chave e hash SHA-256 integral; o dicionário XLSX registra também
a definição histórica. Sem histórico, usa chave e versão próprias,
sem recorrer ao cadastro ou à definição atuais.

CSV: UTF-8 com BOM, delimitador `;`, campos entre aspas e CRLF, com multiline preservado.
Um apóstrofo neutraliza prefixos `=`, `+`, `-`, `@`, inclusive depois de espaços/controles,
e números com zeros iniciais. Só o arquivo muda; JSON original conserva o valor exato.
A exceção à proteção é exclusiva das células originais produzidas pela serialização: um número
JSON completo, validado pela gramática numérica JSON, permanece literal, inclusive negativo.
Texto arbitrário começando por hífen nunca recebe essa exceção; strings originais têm aspas JSON.
Após `csv.reader`, `json.loads` recupera cada valor presente original sem remover apóstrofos.
Importadores CSV têm inferências distintas: prefira XLSX para garantia de células textuais.

Ordem CSV: nove campos de contexto com finalidade/situação humanas; todas as perguntas legíveis;
finalidade/situação em códigos originais; todos os JSONs originais. Não intercala JSON entre perguntas.
O individual seleciona somente o UUID autorizado: parâmetros extras de seleção não restringem esse envio.

XLSX: todas as células são texto, sem fórmulas ou hyperlinks automáticos; cabeçalho destacado,
autofiltro, primeira linha e referência do envio congeladas nas abas de respostas, wrap e larguras
controladas. **Respostas** contém os nove campos humanos e todas as perguntas legíveis;
**Dados originais** contém referência do envio, códigos de finalidade/situação e todos os JSONs.
Mesma referência de envio liga as linhas, na mesma ordem; referências P001 etc. ligam as colunas
ao **Dicionário**, com pergunta, formulário, chave, versões, hash e definição. **Metadados** explica
seleção, quantidade e convenções. Concatenar Respostas com Dados originais, sem repetir sua primeira
coluna, recompõe a tabela lógica do CSV (ressalvada a proteção de apresentação do CSV).
Alturas são calculadas pelo conteúdo e quebras de texto. Se o cabeçalho não couber na altura máxima
de 409 pontos, o XLSX é recusado com orientação de CSV; o corpo pode exigir expandir/consultar
células excepcionalmente longas no aplicativo. Nada é apagado ou encurtado para caber.
Todas as abas são verificadas antes da escrita: máximo de 32.767 unidades UTF-16
por célula (excesso orienta CSV/divisão), 1.048.576 linhas e 16.384 colunas, além dos limites
operacionais menores. Nada é truncado pela biblioteca. Datas ficam em texto com fuso.

MIME `text/csv; charset=utf-8` ou
`application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`, nomes fixos seguros
`respostas.csv`/`respostas.xlsx`, `Content-Disposition: attachment`, `no-store` e `nosniff`.
O detalhe acrescenta `lead_data.answer_groups`, etapas históricas e opções em `parts` para
listas, sem quebrar heurísticamente rótulos contendo ponto e vírgula. `answer_rows` permanece.

Na central HTML, instantes com frações de segundo aparecem em campos textuais
identificados como ISO com fuso (precisão avançada), usando o parâmetro canônico visível.
Reaplicar não arredonda o período. Datas representáveis no controle nativo usam Brasília;
valores sem fuso no modo avançado são recusados, preservando o texto para correção.
Um download individual ausente retorna 404 com acesso à central filtrada, sem cursor anterior;
outros erros de um envio existente podem voltar ao detalhe. Não recupera dados excluídos.
