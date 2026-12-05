# Deploy com Docker Swarm

Este exemplo pressupõe Swarm inicializado, Python 3.11 ou posterior no host e Traefik gerenciado
pela operadora. Confira rede, entrypoint e certresolver em [stack.yaml](stack.yaml). API e worker
compartilham banco, storage e, quando houver, o overlay de marca somente leitura. Use domínio,
banco e segredos próprios e ensaie a atualização em ambiente isolado antes da instalação.

Copie **`stack.yaml`, `deploy.sh`, `rollout.py` e `recovery.py` juntos** para uma pasta de configuração fora do
código. Copie os modelos `app.env.example` e `db.env.example` como `app.env` e `db.env`, preencha-os
e restrinja ambos a modo `600`. `DATABASE_URL` deve apontar para o serviço Postgres da mesma stack
e usar o usuário/banco de `db.env`. Escolha `STACK_NAME` e domínio próprios. Não reutilize a pasta
de outra stack.

Construa a imagem, por exemplo `docker build -t leadkit:VERSAO .`, ou carregue uma imagem validada.
Execute da pasta de configuração:

```sh
IMAGE=leadkit:VERSAO ./deploy.sh
```

[deploy.sh](deploy.sh) conserva as validações de nome, domínio, rede confiável do Traefik e limites
de recursos e chama [rollout.py](rollout.py). O helper roda **no host operacional**, com o Docker
CLI já autorizado. Não monte Docker socket no app nem dê à API/worker acesso operacional.
Este roteiro só atesta tasks e containers do **manager local**: task em outro nó, nó indisponível,
container sem identificação ou inventário incompleto interrompem a operação. Multinó exige outro
canal operacional comprovado; este script não cria SSH ou acesso remoto como alternativa.

## Primeira adoção do contrato de projeções

A migration `0016_plan_audiences` introduz o piso1 e deixa participante bloqueada. O código antigo
não conhece audiência e pode enviar o plano integral. Portanto, na primeira adoção:

1. O helper comprova a capacidade conhecida da imagem pelo ID `sha256`, sem rede/env. A distribuição
   atual anuncia4; uma instalação nova chega ao piso4 ao aplicar toda a cadeia.
2. Escala **API e worker para zero**, aguarda o fim real dos processos, inclusive tasks em saída,
   e confirma que não há container antigo executando. Atualiza os serviços ainda pausados para
   que também a **PreviousSpec tenha zero réplicas antes do DDL**. A pausa fica no Swarm se o
   comando for interrompido; não depende da memória de uma flag no script.
3. Aplica a cadeia de migrations com os serviços parados. O piso persistido nunca diminui. Não há API antiga
   capaz de criar/alterar/rotacionar destino nessa janela nem worker antigo com payload em memória.
4. Sobe a imagem compatível ainda com o gate bloqueado e faz uma segunda atualização dos serviços.
   Só aceita habilitar participante quando **Spec e PreviousSpec de API e worker são compatíveis**,
   todas as réplicas esperadas estão saudáveis e a saída dos processos anteriores foi observada.
5. Recolhe o inventário novamente, recusa desvio de Spec/tasks/saúde e atesta o epoch corrente no
   banco. A API pode então aceitar a configuração participante.

Há indisponibilidade temporária na primeira adoção. Não prometa zero downtime nesse corte.
Em banco novo, a stack começa com API/worker pausados, o helper aguarda o banco, migra e só depois
sobe o app. Não use `docker stack deploy` à mão para contornar essa ordem.

Nas atualizações seguintes entre imagens compatíveis, continua o rolling `start-first`. Antes de
alterar a stack, o helper bloqueia novas entregas participantes e espera as transações de envio já
em voo pela mesma trava de configuração. As entregas internas autorizadas seguem o contrato
existente. Falha conserva intenções e configurações; repetir entrega não gera outro plano/PDF.

## Imagens, retorno e recuperação

### Recompor o retorno com a Current comprovada

Se a imagem da Previous histórica foi perdida, o deploy normal continua recusando antes de
`begin`, migrations ou alteração da frota. Uma recuperação separada e explícita pode **substituir
esse histórico por um novo ponto de retorno igual à Current**. Ela não restaura os bytes perdidos
e não instala outra versão. Use somente após revisão, CI e ensaio no daemon da instalação.

Pré-condições: backup atual do banco verificado e bytes completos da Current preservados e
ensaiados; o alias `leadkit-local:<hash-do-ID>` já precisa resolver a Current exata. Este modo
recusa alias ausente ou divergente, sem criar ou sobrescrever tags. O backup
de banco não preserva imagens. Prepare essas provas pelo procedimento autorizado de backup;
este modo não chama `backup.sh` nem faz retenção ou exclusão de arquivos.

O escopo é Engine29 com store `io.containerd.snapshotter.v1`, API1.52, manager local ready/reachable,
schema `0020_draft_test_commands` com piso3 ou `0021_purchase_reference` com piso4,
e estado verified com evidência existente
válida para a stack/nó/Current. A operadora informa o ID `sha256:` exato da Current comum à API e
worker e as duas referências Previous observadas. TLS, contexto remoto ou daemon diferente do
CLI são recusados. Use uma pasta operacional privada e a mesma identidade de sistema na retomada.

Na pasta de configuração, preencha os valores a partir das provas da instalação:

```sh
# Variáveis de metadados, sem segredos; recibo novo nesta pasta.
RECOVER_CURRENT=1 IMAGE="$CURRENT_ID" RECOVERY_CURRENT_ID="$CURRENT_ID" \
  EXPECTED_PREVIOUS_API="$PREVIOUS_API_REF" EXPECTED_PREVIOUS_WORKER="$PREVIOUS_WORKER_REF" \
  RECOVERY_RECEIPT=recovery-tentativa.json ./deploy.sh
```

`RECOVER_CURRENT` aceita `0` (padrão) ou `1` e não combina com `ROLLBACK=1`. `IMAGE` precisa ser
literalmente o ID esperado, sem tag. O recibo `.json` fica diretamente na pasta canônica; não use
symlink nem compartilhe o arquivo com permissão de escrita. Não remova, edite ou reutilize um
recibo de outra tentativa. Ele é criado atomicamente em modo600 **antes de begin** e guarda só
IDs, referências, hashes, versões, epoch e progresso; Spec/Env integrais ficam apenas em memória.

O helper prova ausência somente pelo404 exato de ImageInspect da referência esperada no mesmo
daemon. Permissão, timeout, JSON inválido,500 ou404 de outra rota não autorizam recuperação.
Current, tasks e containers precisam estar saudáveis, locais e sem reinícios. A TaskSpec pública
precisa corresponder à TaskTemplate bruta, inclusive placement. A exceção de PullOptions aplica-se
somente às tasks comprovadamente running. Moby explicita `Runtime=container` na ServiceSpec e
omite esse campo na Task pública: somente essa representação de container é preenchida na cópia
de comparação, exigindo ContainerSpec/imagem válidos e recusando runtimes desconhecidos ou
contraditórios. A RAW e o corpo do POST permanecem intactos.

Este modo aceita somente **VIP sem portas publicadas**. Exige Service.Endpoint presente e
Endpoint.Spec integral igual à RAW.EndpointSpec nas mesmas leituras de ID/Version. Os IDs de
TaskTemplate.Networks, NetworksAttachments, redes do container e VIPs precisam corresponder,
sem ausências, duplicatas ou redes extras. Endereços e prefixos da task precisam coincidir com
os do container. VIPs são vinculados pelo ID da rede, com endereço válido e no máximo um por
família em cada rede, nas mesmas famílias da execução; seu prefixo CIDR não comprova a sub-rede
da task. Portas publicadas,
endereços extras e dados incompletos recusam antes de begin. Endpoint, VIPs e vínculos de rede/endereços são congelados nos hashes e
nas coletas antes/depois. Colisão de alias ou atualização/rollback em andamento também recusa.

**Limite da prova:** a API pública não expõe Task.Endpoint nem SpecVersion internas. Esses
controles comprovam o endpoint ativo do serviço e a vinculação pública da execução às redes;
não equivalem integralmente a IsTaskDirty da SwarmKit. Um fato interno invisível ainda pode
causar recriação no update; a checagem posterior detecta a mudança, mas não a desfaz. Ensaio real
e homologação com preservação observada das execuções continuam obrigatórios antes de produção.

Após confirmar `begin` com piso3/blocked e epoch próprio, cada serviço recebe sua **mesma Spec
integral**, sem force, scale, migrations, stack deploy, imagem nova ou mudança das políticas de
rollback. O POST usa a versão da baseline validada por CAS, conserva autenticação da Current e
não usa um novo inspect do CLI como versão. O manager grava legitimamente Current→Previous.
A baseline é lida com `insertDefaults=false`: hashes e corpo do POST usam somente essa Spec
bruta. Como `docker service inspect` solicita defaults, uma segunda visão do Engine com
`insertDefaults=true` serve exclusivamente para comparar Spec/PreviousSpec completas com a CLI.
As três leituras devem manter ID e versão originais; drift recusa a recuperação, sem adotar uma
baseline nova nem enviar defaults interpolados no update.
Documentos ausentes, nulos ou sem a estrutura essencial recusam antes de `begin`;
PreviousSpec precisa também corresponder integralmente à RAW, pois não recebe defaults.
Uma versão obsoleta é erro; não há refresh/retry automático. A disponibilidade interna continua
conforme o contrato existente enquanto novas entregas participantes permanecem bloqueadas.

O helper exige Current/Previous executáveis3, hashes de Spec/endpoint preservados, mesmos
task/containerIDs, StartedAt, RestartCount e saúde. Faz duas coletas completas iguais antes de
atestar o epoch próprio. O recibo declara `current_replaces_lost_history`; a mensagem final
explica que a imagem histórica não foi restaurada.

Se houver falha após begin, preserve o gate blocked e o recibo. Um papel pode ter sido recomposto
enquanto o outro ainda aponta para a histórica ausente. Timeout pode esconder um commit: **não
execute rollback da histórica, force ou comandos avulsos para tentar repetir**. Repita a mesma
entrada explícita e o mesmo recibo somente para reconciliar fatos da própria tentativa. O helper
preserva no recibo o resultado observado do envio: `not_sent` antes de iniciar POST,
`rejected` para recusa conclusiva, `acknowledged` para resposta positiva ou `unknown` quando o
envio iniciou sem resposta conclusiva. Morte do processo pode deixar somente `intent_recorded`.
Erro não classificado é terminal; não vira resultado desconhecido. Uma recusa conclusiva registrada impede
reentrada mesmo que outro cliente tenha instalado Spec idêntica. Sem envio confirmado, somente
a baseline intocada permite nova tentativa explícita.

Após envio incerto, a reconciliação observa Spec/Previous/versão/execução compatíveis e não reenvia
o update já refletido nesse estado. **Sem resposta, a versão avançada não demonstra autoria:**
o protocolo de Spec idêntica não identifica qual cliente escreveu. O recibo conserva a incerteza
e registra a versão efetivamente observada, sem convertê-la em prova de commit próprio.
Estado alheio, epoch diferente, task reiniciada ou versão/Spec desconhecida recusam retomada.
Resposta perdida de attest é reconhecida por epoch e hash da evidência persistida; a etapa
`attesting` interrompida pode ser reconciliada. Um recibo `done` apenas verifica sua atestação
verified correspondente e nunca atesta novamente um bloqueio posterior, mesmo com o mesmo epoch.
Recibos usam formato2; o formato anterior não distingue recusa de incerteza e é recusado, exigindo
reconciliação operacional. Uma falha sem correspondência permanece fechada; não há retomada universal.

A CI usa a perna `contract-two` do Swarm existente, com guard real de Engine29/containerd e
fixture OCI com provenance. Ela ensaia perda da Previous própria, CAS obsoleta, interrupção após
commit e antes de attest, reentrada, retorno utilizável e atualização posterior. Esse ensaio
precisa passar no SHA proposto; fake de Docker não comprova ausência de reinício. A patch exata
do daemon é registrada: resultado de29.4.2 não afirma equivalência à29.1.3. Se tasks mudarem no
ensaio, interrompa a proposta sem acrescentar force ou escolher pausa automaticamente.

A capacidade vem de **executar o comando da imagem exata**, nunca de um label arbitrário.
O deploy sempre conserva a referência `leadkit-local:<hash-do-ID>` no daemon local antes de
instalar a Spec, inclusive quando há RepoDigest. No image store containerd, um RepoDigest pode ser
derivado do nome local; reaproveitar a última tag desse nome pode impedir a resolução da referência
antiga e até do ID, sem comprovar descarte físico dos dados. O alias adicional conserva uma
associação ao conteúdo e seu ID é conferido após a criação; cada container continua sendo conferido
contra o ID efetivamente validado. Preserve esse alias e a imagem para restart e rollback; não os
retagueie nem remova enquanto Spec ou PreviousSpec os usar. O nome sozinho não atesta identidade.
Tags de entrada reaproveitadas recebem outra referência de conteúdo e passam pelas mesmas
verificações; o helper não aceita silenciosamente uma réplica que continue com outro ID. A documentação Docker
explica por que [digests fixam a imagem e tags podem variar](https://docs.docker.com/engine/swarm/services/).

Guarde imagens compatíveis e backup verificado. O retorno suportado usa a mesma pasta/scripts:

```sh
ROLLBACK=1 IMAGE=leadkit:VERSAO_COMPATIVEL ./deploy.sh
```

Em instalação antiga, atualize os scripts e execute o roteiro enquanto as referências históricas
ainda resolvem, antes de reutilizar a tag de entrada. Só reutilize a tag depois de confirmar o
sucesso e a normalização de Spec/PreviousSpec para referências conservadas pelo helper. Se uma
PreviousSpec legada permanecer após a primeira execução, mantenha a tag histórica intacta e
planeje outra atualização compatível por uma tag própria, sem substituir aquela referência.
Se uma referência histórica já deixou de resolver, o helper pode recusar a operação antes das migrations;
esse caso não tem recuperação automática por nome. Preserve o gate, o inventário e as provas no
host e investigue a identidade original por um procedimento operacional próprio. Não baixe nem
retagueie uma imagem arbitrária para fazê-la parecer a imagem histórica, nem descarte serviços ou
provas para contornar a recusa. Criar o alias da imagem nova não recupera a referência antiga.

`ROLLBACK=1` pula migrations, mas **não pula o piso, as provas de capacidade, réplicas, saúde,
PreviousSpec e atestação**. Imagem abaixo do piso persistido é recusada antes de alterar a stack ou o banco.
Depois da0016 não existe recuperação suportada que restaure imagem0 com réplicas ativas, mesmo
sem participante criada ou com o gate bloqueado.

- Falha depois da pausa e antes da migration: mantenha zero e retome o roteiro com imagem válida.
- Falha depois da migration: mantenha zero ou somente imagens compatíveis e corrija para frente.
  Não restaure réplicas antigas; o retorno automático inicial só pode apontar à Spec antiga pausada.
- Falha durante atualização compatível: o Swarm pode retornar à PreviousSpec compatível. O helper
  acusa a falha e deixa o gate bloqueado; corrigida a causa, execute o roteiro novamente.
- Interrupção/restart do deploy: o banco conserva piso/fase/epoch e o Swarm conserva a pausa ou Spec.
  O novo comando serializado usa outro epoch; resposta antiga não reabre a habilitação.
- Restart normal de uma task na mesma Spec/imagem compatível: não reduz piso nem exige apagar dados.
  O processo confere o piso antes de preparar destinos ou registrar workflows.

O arquivo `.deployment.lock` serializa comandos da pasta pelo lock do sistema, liberado quando o
processo termina. Preserve uma pasta autoritativa por stack e não execute mutações Docker paralelas.
Comandos Docker/SQL deliberados que ignorem esse roteiro estão fora da garantia; um binário antigo
que ignora estado novo não pode ser protegido por uma flag nova no app. Não apague destinatárias,
faça downgrade, restaure banco ou use `stamp` para viabilizar retorno.

## CLI da imagem e contrato da evidência

A CLI não lê `.env`, não chama provedores/Hatchet e não consulta Docker:

```sh
python -m app.deployment_contract capability
python -m app.deployment_contract status
python -m app.deployment_contract begin
python -m app.deployment_contract attest
```

`capability` funciona sem configuração/rede e devolve `{"contract":3}` na imagem atual. Os outros comandos leem
somente `DATABASE_URL` do ambiente; no roteiro, o Docker a recebe pelo `--env-file app.env`, sem
valor em argv/log. `status` é somente leitura e devolve `minimum_contract`, `phase` e `epoch`.
Tabela ausente é bootstrap0; tabela presente sem singleton é piso conservador1 e bloqueio.

`begin` lê **stdin JSON** com exatamente `{"epoch":"UUID"}` e fecha o gate sem reduzir o piso.
`attest` lê exatamente `{"epoch":"UUID","evidence":{...}}`. Sucesso de escrita é `{"ok":true}`.
A saída de erro é sempre JSON `{"error":{"code":"deployment_contract_blocked","message":"..."}}`,
com mensagem fixa e sem detalhes recebidos; exit1 indica recusa/indisponibilidade e exit2 entrada
inválida. Não há traceback de SQL/configuração. stdin tem limite de64KiB.

A evidência é gerada pelo helper, sem preenchimento manual no app:

| Campo | Conteúdo permitido |
| --- | --- |
| `schema_version`, `stack`, `node_id` | Versão1, nome da stack e ID do manager local. |
| `services.api`, `services.worker` | Ambos obrigatórios, com o mesmo contrato abaixo. |
| `id`, `spec_version`, `observed_spec_version` | Serviço e versão observada novamente; versões precisam coincidir. |
| `image`, `contract` | ID `sha256` real e capacidade conhecida executada na imagem. |
| `previous_image`, `previous_contract` | ID/capacidade conhecida da imagem de retorno. |
| `replicas`, `tasks` | Quantidade positiva e lista completa das tasks atuais saudáveis. |
| `retired` | Tasks anteriores observadas com processo parado e estado terminal. |
| Cada task | `id`, `node_id`, `container_id`, `image`, `state`, `healthy`, `running`. |

Campos extras são recusados. Não guarde Spec/Env completos, URLs de destinos, dados de participante,
conteúdo de payload ou segredos. IDs de tasks/containers são evidência operacional, não dados da lead.
Ausência de observação fecha o gate. `/readyz`, conexão Hatchet ou uma réplica saudável não provam
compatibilidade de toda a frota. A atestação é uma declaração do host operacional autorizado; o
app valida o contrato e o epoch, sem ganhar acesso ao daemon.

O Swarm pode remover tasks e containers depois da escala para zero. O helper conserva a
inspeção positiva de encerramento: `State.Running=false`, `StartedAt` e `FinishedAt` válidos,
com início ≤ fim ≤ observação, `ExitCode` inteiro válido e identidade real do container. A ordem
preserva os nanossegundos do Docker; um encerramento histórico anterior à observação é permitido.
A prova vincula task, CID completo, imagem imutável, nó, início da execução e instante da
observação. Inspeções idênticas do mesmo encerramento conservam a mesma prova, inclusive o
`observed_at`, para permitir comparação estável de snapshots semeados com `exit_proofs`.
Um novo `StartedAt`, término ou código de saída substitui a prova; processo vivo, identidade
diferente ou inspeção contraditória invalidam a anterior. Se o container desaparecer depois, essa prova
permite confirmar a saída sem depender de um evento `destroy` ainda retido. Cada uso exige
novamente nó disponível, daemon local identificado, listagem local bem-sucedida sem aquele
container e Task terminal ou removida do inventário.

Quando a inspeção ainda encontra o processo vivo, `docker wait` também pode conservar uma
prova explícita `kind=wait`: a execução precisa ter StartedAt válido, CID completo, imagem,
task e nó local conhecidos antes da chamada. A CLI precisa terminar com código0, sem erro,
e imprimir exatamente um código de saída inteiro0..255. A prova registra a janela da chamada
e seu instante de conclusão, **sem inventar FinishedAt**: esses fatos diferem da inspeção parada.
Erro, timeout, No such container, saída vazia/inválida e identidade divergente não geram essa
prova. Seu reuso após remoção exige as mesmas verificações de nó, ausência local e Task terminal;
o mapa permanece estável entre coletas e restart observado invalida a evidência anterior.
A semântica é a da [CLI oficial](https://docs.docker.com/reference/cli/docker/container/wait/).

Sem inspeção positiva nem wait válido conservados, a alternativa continua exigindo imagem e
CID previamente observados e evento local `destroy` do mesmo ID, com `timeNano` dentro da
janela iniciada antes da observação, além das mesmas verificações de nó e inventário. A consulta
de eventos tem fim absoluto; falha de `inspect`, ausência ou `DesiredState=remove` isolados
não comprovam parada. O ensaio CI reutiliza essa prova também antes do DDL e após a retomada.
Depois de `wait` ou de um `inspect` que falhe, o helper renova o inventário antes de decidir
se a task terminou ou foi removida. Se uma saída positiva já foi comprovada mas a Task ainda
não ficou terminal, a coleta com espera concede até 30 segundos por task para convergência,
inclusive quando o container desapareceu durante `wait` e há evento `destroy` local válido,
contados após o retorno de `docker wait` quando necessário, conferindo novamente o inventário;
prazo esgotado mantém o bloqueio. A simples chamada de `docker wait` sem retorno validado e `DesiredState`
isolados nunca substituem a prova do processo. Os objetos recebidos precisam corresponder
exatamente aos IDs de tasks solicitados, sem omissões ou duplicados. Uma imagem diferente para um container
já observado é inconsistência e bloqueia o roteiro; não substitui a identidade conservada.
Se esse refresh descobrir outra task durante a coleta, o helper recusa a coleta incompleta
antes de comprovar a pausa ou executar DDL. Repita o roteiro após investigar o inventário;
não há tentativa automática que possa omitir o processo recém-descoberto.

Eventos Docker guardam somente os últimos 256 registros globais; não são um histórico durável.
Sem inspeção positiva ou wait válido conservados, evento ausente, antigo, perdido após restart, inválido ou
de outro ID mantém o bloqueio.
Uma prova positiva já validada é conservada durante a execução, com nova conferência do nó
e inventário local em cada uso. O CI conserva somente essa evidência operacional na baseline
privada do ensaio para a conferência final, sem depender da retenção posterior do evento.
O roteiro não substitui essa prova por uma tag de imagem nem por uma lista vazia. Preserve
os processos antigos observáveis durante o ensaio; se a prova foi perdida, investigue no host
antes de retomar, sem apagar o piso ou forjar evidência.

O [backup.sh](backup.sh) usa o serviço DB da stack e grava dump no diretório configurado. Agende e
ensaie restauração em banco isolado. A baseline pública é para banco vazio; uma instalação existente
exige ensaio de compatibilidade próprio antes de qualquer promoção autorizada.

### Adoção composta de capacidade2

A imagem2 contém continuidade e liberação juntas. Não use imagem parcial apenas porque sua CLI
anuncia2. A `0017_continuation_release`, sucessora da0016, grava schema aditivo e piso2 bloqueado
atomicamente, apagando epoch/evidência anteriores. Nunca altere assinaturas antigas nem use stamp.

O helper compara a capacidade executada pelo ID imutável com o piso persistido antes de tag,
migration, begin ou alteração da stack. Alvo abaixo do piso e rollback que elevaria o piso são
recusados. Piso0 ou alvo acima do piso exigem pausa/drenagem antes do DDL. Recuperação com
Current/Previous abaixo do piso também repete a prova, mesmo quando suas réplicas já estão em zero.
Quando bootstrap ou elevação de piso já exigem pausa, o helper não consulta antecipadamente a
capacidade das referências antigas para tomar essa mesma decisão. PreviousSpec ausente permanece
sem identidade/capacidade atribuída; pausa, prova de saída e normalização do retorno em zero
continuam obrigatórias antes do DDL, assim como Current/Previous compatíveis antes da atestação.
Ausência de processo sem prova positiva, inventário desconhecido ou réplica antiga viva mantém
os serviços bloqueados. A prova continua limitada ao manager local observado.

Em1→2: begin fecha o gate sem elevar piso; quiesce persiste Current/Previous em zero; a única
migration composta confirma piso2/blocked; begin instala novo epoch porque o DDL limpou o anterior;
instalação/force normaliza Current2/Previous2; duas coletas coerentes precedem attest. Os campos
contract/previous_contract do manifesto aceitam1/2 conhecidos e precisam ser pelo menos o piso
persistido. Attest só confirma evidência/instante/fase, sem promover ou reduzir o piso.

Falha antes do commit SQL permite retomar o upgrade ou reinstalar/atestar1 enquanto o piso seguir1.
Commit desconhecido exige ler revisão/status antes de escolher imagem. Depois do commit0017,
permaneça em0/blocked e recupere somente com imagem composta2; imagem1 está proibida inclusive
como retorno automático ativo. Falha antes da atestação mantém2/blocked, com novo epoch na retomada.
Depois da atestação, retorno usa imagem composta compatível2 e revalida ambas as funcionalidades.
Atualizações2→2 com Current/Previous compatíveis preservam rolling. Nenhum /readyz substitui
schema, piso, prova de saída ou atestação. Esta documentação não afirma ensaio de uma instalação.


### Adoção do envio de respostas com capacidade3

A migration `0019_persisted_webhook_v2`, após `0018_journey_events`, acrescenta snapshot e
emissor persistido e fixa piso3, fase bloqueada e evidência/epoch vazios no mesmo commit.
Antes do DDL, o helper existente deve pausar e comprovar a saída das escritoras API/worker2;
o guard de startup não encerra processos já vivos. O intake PDF2 não cria essa intenção e o
retry2 pode trocar sua revisão, portanto não basta esconder a opção na interface.

O mecanismo existente compara capacidade/piso, drena quando necessário, normaliza Current e
Previous com imagens compatíveis3, inicia epoch e atesta ambas as funções antes de permitir
selecionar a nova entrega em formulário sintético. O seletor exclusivo também faz o dispatcher
antigo recusar v2, sem degradar seu envelope. Nenhuma integração real é ativada pela atualização.

Após o commit0019, retorno somente para imagem3 compatível, inclusive rollback automático e
PreviousSpec. Desligar a opção não reduz o piso nem torna imagem2 segura. Atualizações3→3 e
retorno3→3 reutilizam o fluxo atual; a primeira adoção2→3 exige pausa e não promete zero downtime.
Preserve issuer e snapshots no backup/restore; não restaure dump antigo para contornar o piso.
Os ensaios CI cobrem baselines históricas0/1, baseline2 fixada e capacidade3, com falha apósDDL,
recuperação, confirmação de frota e recusa de retorno incompatível.


### Adoção do vínculo de compra com capacidade4 (0021)

A migration `0021_purchase_reference` amplia o papel persistido de chave com `convite_compra`.
Runtime3 não lê esse papel nas interfaces de chaves, inclusive quando a chave foi revogada.
Por isso0021 eleva o piso para4 e fecha o gate, limpando epoch, evidência e instante de atestação
na mesma transação PostgreSQL do DDL. As assinaturas estruturais anteriores permanecem congeladas;
a assinatura0021 não muda por esse UPDATE de estado. Não há nova flag, trava ou launcher.

**Atualização3→4:** preserve backup verificado e uma imagem4 elegível por ID/digest, ensaiada
contra0021. Use o `deploy.sh` existente com alvo4: comprovar capacidades, fechar o gate, pausar
API/worker e drenar todos os processos antigos, persistir Current/Previous em zero e somente
então migrar. Depois do commit, instalar e normalizar Current/Previous4, iniciar novo epoch e
atestar evidência de saúde, réplicas e saída dos processos antigos. O guard de startup não encerra
escritoras já vivas; essa é a razão do dreno antes do schema. A primeira adoção exige pausa.

**Volta de imagem após o commit0021:** manter schema e piso4; `ROLLBACK=1` pula migrations,
mas recusa imagem3 antes de mutação e exige Current/Previous compatíveis4. Revogar ou excluir a
chave não torna o runtime3 elegível. Atualizações4→4 e retornos4→4 conservam o fluxo existente.
A recuperação excepcional de Previous perdida conserva os mesmos gates e passa a exigir
capacidade4 exata para schema0021/piso4; schema0020/piso3 continua suportado. Não promove
schema nem piso e não substitui adoção drenada.

**Rollback antes do avanço do schema:** falha de dreno impede DDL e deixa gate fechado;
falha SQL antes do commit0021 reverte schema e piso juntos. Enquanto o banco permanecer0020/piso3,
a retomada ou reinstalação/atestação de imagem3 compatível segue permitida pelo roteiro existente.
Após o commit, falha de instalação/atestação mantém piso4 e gate bloqueado: retomar com imagem4,
sem reativar réplicas3 ou baixar o piso. Não usar downgrade, stamp ou restore antigo como retorno.
Este contrato não autoriza deploy e não comprova ensaio de uma instalação real.
