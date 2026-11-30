# Acompanhar respostas, PDFs e acesso

[Sumário do guia](README.md) · [Integrações](integracoes.md) · [FAQ](perguntas-frequentes.md)

## Encontrar respostas recebidas

**Onde entrar:** “Respostas” (`/admin/responses`). A central reúne envios com e sem PDF, uma linha por envio, com nome/e-mail históricos, referência, versão, recebimento com fuso, finalidade e situação. Reprocessamentos permanecem no mesmo envio; duas respostas da mesma participante continuam distintas.

Na lista de “Formulários”, a coluna “Respostas” abre a central para aquele formulário. Combine formulário, número da versão, período, finalidade e situação; busque por nome, e-mail ou referência histórica. O período usa os campos de data e hora de Brasília: inclui o início e exclui o fim. Escolha mais recentes, mais antigas, nome A–Z ou Z–A e clique em “Filtrar respostas”. O contador considera todos os resultados; “Próxima página” conserva a consulta. Novos envios recebidos durante a paginação aparecem numa nova consulta.

Abra o nome na linha para ler identidade e respostas originais com os textos da versão respondida. “Voltar à lista de respostas” conserva filtros e ordem. Se não houver resultados, ajuste ou limpe os filtros. Dados ausentes do histórico são indicados, sem substituição pelo cadastro atual. Os links “Com PDF” e “Somente respostas”, em “Históricos operacionais”, preservam acesso às telas anteriores para acompanhar tentativas, PDFs e entregas. Um mesmo formulário pode ter histórico das duas finalidades.

A [referência de consulta por API/MCP](../api/respostas.md) descreve os mesmos filtros, permissões e limites da paginação.

Em “Somente respostas”, na lista de capturas (`/admin/captures`), preencha “Formulário” com o endereço identificador do formulário e, se necessário, “Número da versão”; clique em “Filtrar capturas”. Abra a linha desejada. O detalhe separa “Identificação da participante”, “Respostas do formulário”, “Consentimentos registrados” e “Pontuação registrada”. As perguntas e alternativas usam os textos da versão respondida, mesmo que você tenha alterado ou removido uma pergunta depois. A ordem das alternativas selecionadas é preservada; “Não respondida” indica ausência de resposta, enquanto zero, falso e nenhuma alternativa selecionada continuam distintos.

Se aparecer “Identidade histórica indisponível” ou “Rótulo histórico indisponível”, confira os identificadores e valores originais e peça investigação técnica. O sistema não usa o cadastro atual da participante nem textos da versão atual para preencher essa lacuna. Consentimentos e pontuação mostram o registro do envio, sem presumir textos antigos ausentes. “Detalhes técnicos do envio · uso interno” conserva o JSON para consulta autorizada; você pode abrir essa seção pelo teclado, mesmo sem JavaScript. Esses dados são internos e não devem ser enviados à participante como resultado público.

Em “Com PDF”, na lista de pedidos (`/admin`), use “Buscar” por nome, e-mail ou código e os filtros “Formulário”, “Versão”, “Recebido”, “Status”, “Entrega” e “Planilha”. A versão aparece quando um formulário foi escolhido. Abra o nome na linha para ler “Respostas do formulário”, “Contato e consentimentos” e a “Linha do tempo”.

**Resultado:** você encontra o envio e sua versão, sem alterar o conteúdo respondido. No detalhe, “Jornada” abre os fatos locais e as declarações externas.

**Se não encontrar:** limpe filtros, confira a finalidade e o ambiente. Os registros podem ter saído pela retenção. Contagens e ausência de linhas não comprovam que ninguém respondeu no passado.

## Baixar respostas em CSV ou Excel

Na central, escolha o formulário pelo título e informe datas/horários de Brasília (início
inclusivo e fim exclusivo). Clique em “Filtrar respostas” para aplicar os critérios antes
de baixar. Períodos com frações de segundo usam campos “ISO com fuso (precisão avançada)”:
o texto completo, como `2026-11-30T12:00:00.123456Z`, conserva a precisão e o fuso indicado.
Você pode editar esse texto; informe sempre Z ou um deslocamento como -03:00. Reaplicar filtros
não arredonda esses limites. “Reabrir com estes filtros” recupera uma página vencida sem limpar os critérios.
No detalhe, as perguntas seguem etapas históricas; “Localizar neste envio” informa a quantidade
encontrada e Escape limpa a busca. Sem JavaScript, todas as perguntas continuam abertas.

Na lista, “Baixar CSV” e “Baixar Excel” incluem **todos os envios dos filtros aplicados**, inclusive
as outras páginas, na ordem escolhida. No detalhe, baixam **somente aquele envio completo**;
a busca dentro do envio não reduz o arquivo. Voltar à lista conserva filtros, ordem e página.
Os arquivos são separados do PDF do plano; baixar não gera plano nem envia integrações.

Prefira Excel (.xlsx) para leitura: cabeçalhos, filtros, primeira linha congelada, respostas com
quebra de texto, dicionário e metadados. Todas as células são texto, preservando zeros iniciais
sem executar fórmulas ou abrir links automáticos. CSV usa UTF-8 com BOM e ponto e vírgula;
possíveis fórmulas e números com zeros iniciais recebem um apóstrofo de proteção somente no arquivo.

Uma linha representa um envio. No Excel, a aba **Respostas** prioriza perguntas completas e respostas,
com finalidade e situação por extenso. **Dados originais** conserva códigos e JSON, incluindo tipos,
listas, vazio, zero e falso. A referência do envio liga a mesma linha nas duas abas. P001, P002 etc.
ligam cada pergunta ao **Dicionário**, com chave, versões e definição histórica; essas referências
valem dentro do arquivo. **Metadados** registra seleção e quantidade efetiva. No CSV, todos os campos
legíveis vêm primeiro e os códigos/JSONs originais ficam ao final, com referências equivalentes. `[Ausente]` no JSON significa chave não respondida;
`[Não pertence à versão]` indica coluna de outra definição histórica. Perguntas alteradas ganham
colunas distintas; as idênticas reutilizam colunas. Não inclui plano, consentimentos ou links.

Limites: 10.000 envios, 2.000 colunas, 500.000 células e 32 MiB de conteúdo/arquivo; definições históricas também
contam no limite de leitura. Divida por período, formulário ou versão. Excel recusa células acima
de 32.767 caracteres ou cabeçalhos que excedem a altura máxima legível: use CSV para conservar
textos extensos. Alturas se adaptam ao conteúdo; respostas excepcionalmente extensas podem
exigir abrir a célula no seu aplicativo, sem perda do conteúdo. A recusa não entrega arquivo parcial
e oferece volta com contexto. Se o envio já foi excluído pela retenção, a volta abre a central
com os filtros e a ordem conservados, sem tentar recriar as respostas. O contador da tela não congela a seleção: o arquivo reflete os envios
disponíveis na exportação. Guarde os arquivos conforme a política de dados da sua operação.

## Acompanhar o envio das respostas às integrações

Se o destino próprio usa “Enviar respostas ao concluir o formulário”, as respostas seguem após serem salvas, inclusive com PDF pendente, geração que falhou ou plano retido. Habilitar a opção não envia o histórico anterior.

- Em “Com PDF”, abra o pedido e confira “Respostas salvas”: “Sincronização pendente”, “Sincronização concluída” ou “Sincronização falhou”, com destino e revisões. Em falha elegível, marque a confirmação de envio externo e use “Repetir envio de respostas”.
- Em “Somente respostas”, abra a captura e confira “Entregas às integrações”. Os estados são `pending` (pendente), `succeeded` (transporte confirmado) e `failed` (falha). Em falha elegível, marque a confirmação e use “Repetir entrega”.

Repetir faz novo envio externo do mesmo evento; não gera nem libera PDF. Sucesso confirma somente o transporte, sem comprovar leitura ou atendimento. Troca de URL, segredo ou revisão bloqueia pendências da nova opção na revisão original; elas não podem ser reenviadas pela revisão nova. Não peça novo preenchimento nem crie outro formulário para recuperá-las. Veja os [passos e limites de recuperação](integracoes.md#recuperar-uma-entrega-com-falha).

Os eventos legados de PDF ficam em “Entregas”; o Baserow mantém seus perfis de captura e PDF, com seus próprios momentos de envio. Consulte [Integrações](integracoes.md) para distinguir essas entregas do envio de respostas após salvar.

## Conferir se o PDF atual existe e pode ser acessado

**Onde entrar:** detalhe do pedido → “PDF da tentativa atual” e “Acesso da participante”.

1. Confira o número da “Tentativa” no topo. Cada reprocessamento cria outra tentativa.
2. Leia o estado em “PDF da tentativa atual”. Use “Baixar PDF” quando disponível. Se aparecer “Sem verificação disponível”, use “Verificar e baixar PDF atual” para tentar conferir o arquivo.
3. Confira separadamente o acesso: “Retido”, “Liberado para esta tentativa” ou “Automático”.
4. Para revisar a saída pública, use “Ver como participante”; o plano em “Plano gerado · uso interno” pode conter dados que não devem ser compartilhados. “Ver como participante” mostra a prévia visual real da tentativa atual, com o template, as imagens e a versão do envio. “Detalhes do plano em JSON” fica recolhido para consulta. A prévia não abre o link público, não concede acesso e não envia o plano; o download nela permanece desativado. Se o plano estiver retido, um aviso informa que a revisão interna ainda não libera a participante. Se a tentativa atual ou sua versão histórica não estiver disponível, a tela informa a indisponibilidade sem usar um plano anterior.

| Estado do arquivo | O que fazer |
| --- | --- |
| “Disponível” | O arquivo da tentativa atual foi conferido. Ainda é preciso verificar a permissão da participante. |
| “Arquivo ausente” | Não há arquivo atual disponível; confira processamento e peça investigação técnica se deveria existir. |
| “Removido pela retenção” | O arquivo foi apagado pelo prazo de guarda; o histórico de conclusão pode continuar visível. |
| “Sem verificação disponível” | Falta prova atual; tente verificar pelo botão e procure ajuda se persistir. |
| “Arquivo divergente” | O arquivo não corresponde ao registrado; peça ajuda técnica. |
| “Indisponível no momento” | Há impedimento de acesso; aguarde ou peça verificação técnica antes de gerar novamente. |

**Resultado:** você distingue processamento concluído, arquivo disponível e acesso autorizado. Consultar ou baixar não dispara outra chamada de geração. Um PDF listado em “PDFs” pode ser de uma tentativa anterior; ele não substitui a disponibilidade atual.

**Se a participante não acessar:** confira liberação, disponibilidade e a validade do “Link do lead”, além do ambiente e do pedido corretos. Acesso liberado não renova arquivo apagado nem link vencido. Não envie a ela uma saída interna como atalho.

## Liberar manualmente uma tentativa

**Onde entrar:** pedido → “Acesso da participante”.

A liberação manual só vale para versões que optaram explicitamente por “Manual” no rascunho e foram publicadas. Versões sem essa escolha conservam o comportamento automático legado. Alterar o formulário hoje não muda a política histórica de um pedido anterior. Quando a política histórica não pode ser conferida, o sistema protege o acesso; peça investigação técnica.

1. Confira que o acesso está retido e que o PDF atual está disponível. Nessas condições, a área de liberação apresenta o formulário.
2. Escolha “Modo de liberação”: “Revisão padrão” ou “Outra jornada”. Não é obrigatório haver compra ou reunião.
3. Escolha o “Motivo” que corresponde à decisão.
4. Marque “Confirmo a liberação desta tentativa” e clique em “Liberar acesso”.
5. Confira a indicação de acesso liberado e, separadamente, as entregas ou notificações registradas.

**Resultado:** a autorização fica registrada para essa tentativa e esse arquivo. A notificação depende de um canal participante configurado; liberação não é entrega, recebimento ou leitura. Evento externo de compra, reunião ou presença não libera por conta própria.

**Se houver conflito:** reabra o pedido e confira a tentativa atual antes de repetir. Se outra tentativa foi criada ou o arquivo não está disponível, não use dados antigos para confirmar. Em modo manual, reprocessar fecha o acesso da nova tentativa até outra liberação.

## Tratar falha de geração

**Onde entrar:** pedido → “Linha do tempo” e “Reprocessar…”.

1. Confira se a falha é de geração. Se o plano está pronto e só o envio externo falhou, siga [Reenviar integração](integracoes.md).
2. Peça a correção da causa à administradora técnica quando envolver fila, serviço de geração, modelo ou armazenamento.
3. Quando a causa estiver resolvida e você tiver decidido gerar novamente, abra “Reprocessar…”. Essa ação só fica disponível após o pedido terminar, com sucesso ou falha.
4. Informe “Motivo” de 10 a 300 caracteres, marque a confirmação e clique em “Reprocessar pedido”.
5. Acompanhe a nova tentativa na linha do tempo.

**Resultado:** uma nova tentativa e uma nova chamada de inteligência artificial, com possível custo. O PDF anterior continua no histórico, dentro dos prazos de retenção. Em acesso automático, a participante verá o novo plano quando pronto; em manual, a nova tentativa exigirá liberação.

**Se o botão não aparecer:** confira se ainda está processando. Não peça à participante para preencher tudo de novo para corrigir uma fila ou entrega. A execução técnica pode ser consultada por quem administra o sistema no link “Ver execução no Hatchet”, quando disponível.

## Conferir prazos de guarda

**Onde entrar:** formulário → “Retenção” → “Mudar os prazos…”.

Leia os prazos antes de propor alteração. “Arquivo do PDF” trata a guarda do arquivo; “Pedido inteiro” trata respostas, plano, PDF e contato quando não há outro envio associado a ele. “Pedido inteiro” também controla a guarda das respostas sem PDF (capturas), com prazo contado do aceite do envio. A validade do recibo e a repetição do envio (replay) não prolongam esse prazo.

Campos vazios usam o padrão da instalação. Alterar prazo não exige publicar e alcança pedidos e capturas existentes, inclusive em reduções. A rotina roda diariamente. Nos pedidos com PDF, a exclusão do pedido e do arquivo espera também o vencimento do link da participante; essa proteção não se aplica às capturas. Cópias já enviadas a sistemas externos, como planilhas e CRM, têm guarda própria, sob responsabilidade de quem os opera.

Se a mudança estiver aprovada, preencha os prazos e clique em “Salvar os prazos”. Em redução, leia o impacto, marque a confirmação e use “Confirmar e salvar os prazos”. O que for apagado não volta. Se o impacto não estiver claro, não confirme e consulte a responsável. Aumentar um prazo depois não recupera o que já foi excluído.
