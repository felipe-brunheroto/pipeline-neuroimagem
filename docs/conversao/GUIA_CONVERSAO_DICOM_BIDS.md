# Conversão de DICOM para BIDS: guia passo a passo

Guia em português da parte do pipeline que converte DICOM em NIfTI, monta o BIDS
e valida cada etapa. Serve para quem vai preparar um estudo novo (o exemplo ao
longo do texto é o NEUROCOVID, que usa o mesmo protocolo do CBR). O restante do pipeline (FreeSurfer,
SAMSEG, processamento noturno, menu dos alunos) está no `README.md`, no
`STRUCTURE.md` e no `QUICKSTART.md`. A auditoria feita em 22/12/2026 está em
`docs/conversao/AUDITORIA_CONVERSAO_2026-12-22.md`, e o modo de trabalhar em
equipe no repositório, em `docs/COLABORACAO.md`.

## 1. Os scripts desta parte

Doze arquivos de `code/` fazem a conversão e não dependem do resto do pipeline:
`paths.py`, `check_environment.py`, `setup_workspace.py`,
`series_classifier.py`, `series_map.csv`, `session_map.py`, `dicom_to_bids.py`,
`deidentify_sidecars.py`, `make_bids.py`, `make_derivatives.py`,
`export_openneuro.py` e `import_bids.py`. O modelo de configuração do NEUROCOVID
está em `docs/conversao/modelo_neurocovid/`, e o teste com dados
sintéticos, em `tests/conversao_ponta_a_ponta.py`.

## 2. Visão geral

O pipeline tem cinco etapas de conversão e uma de checagem final. Cada etapa é
um script em `code/`, roda com `python code/<script>.py --project NEUROCOVID` a partir
da raiz do repositório e lê o que a etapa anterior escreveu.

| Etapa | Script | Lê | Escreve |
|---|---|---|---|
| 0 | `check_environment.py` | nada | só um relatório na tela; cria `projects/NEUROCOVID/Patient Files/` se não existir |
| 1 | `dicom_to_bids.py` | `Patient Files/` | `bids/sourcedata/conversion/` com os NIfTI, `provenance.csv`, `validation_report.csv`, `conversion_log.txt` e `reports/` |
| 2 | `deidentify_sidecars.py` | `bids/sourcedata/conversion/` | os mesmos JSON, sem campos de instituição e equipamento, e `deidentification_log.txt` |
| 3 | `make_bids.py` | `provenance.csv` | o BIDS bruto em `bids/sub-*/ses-*/anat/` (T1w, T2w, FLAIR) e, quando a tarefa é conhecida, `func/` (BOLD), mais os arquivos do conjunto de dados |
| 4 | `make_derivatives.py` | `provenance.csv` | `bids/derivatives/scanner-derived/` (ADC, TRACEW, SWI, perfusão) e `bids/sourcedata/{asl,fmap,unknown}/` |
| 5 | `export_openneuro.py` | `bids/` | checagens antes de compartilhar e, com `--validate`, o validador BIDS oficial |

Um caso à parte: se algum participante já chegou convertido em BIDS por outra
equipe (por exemplo, com dcm2bids), `import_bids.py` traz esses dados para o
mesmo `bids/`, desidentificados e com as visitas numeradas pelo mesmo critério.

A ideia central é separar três coisas. Os DICOMs originais ficam intactos em
`Patient Files/`. A conversão bruta, com os nomes descritivos do scanner e a
ligação de cada NIfTI à sua série DICOM, fica em `bids/sourcedata/conversion/`.
O BIDS limpo, com nomes padronizados e pronto para ferramentas como MRIQC,
fMRIPrep e FreeSurfer, fica na raiz de `bids/`. As etapas 3 e 4 podem ser
repetidas a qualquer momento: cada uma reconstrói só a parte que lhe pertence.

## 3. Pré-requisitos e versões

| Item | Versão validada | Para quê |
|---|---|---|
| Python | 3.12 (Windows 11 e macOS, pelo repositório); 3.13 (Linux, neste teste) | rodar os scripts |
| pydicom | 3.0.2 | ler as tags DICOM |
| dcm2niix | 1.0.20260416 (pacote pip, que já traz o executável) | a conversão em si |
| numpy | qualquer versão recente | só para o teste com dados sintéticos |
| nibabel | opcional | contar volumes de ASL em `make_derivatives.py` |
| Deno | 2.x | rodar o validador BIDS oficial (`jsr:@bids/validator`, testado na versão 3.1.1) |

Funciona em macOS, Linux e Windows. A pasta de trabalho precisa ficar num disco
local, fora de OneDrive, Dropbox ou Google Drive, porque os dados são de
pacientes.

## 4. Instalação

```bash
git clone https://github.com/felipe-brunheroto/pipeline-neuroimagem.git
cd pipeline-neuroimagem
python3 -m venv .venv
source .venv/bin/activate              # no Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt -r requirements-dev.txt
```

No Mac de processamento, o `start.command` já cria o `.venv` e instala o
`requirements.txt`; veja o `QUICKSTART.md`.

Para o validador oficial, instale o Deno (no Mac: `brew install deno`; nas
outras plataformas, veja deno.com). O pacote npm `@bids/validator` não existe no
registro do npm; use o Deno.

## 5. Antes de tocar em dados reais: o teste sintético

```bash
python tests/conversao_ponta_a_ponta.py --validador
```

O teste fabrica, numa pasta temporária, quatro exames DICOM falsos do
NEUROCOVID (dois participantes com duas visitas cada) e dois do CBR, com os
nomes de série do protocolo Skyra 3T e com nome de paciente, instituição e
número de série inventados. Roda todas as etapas com o modelo de
`docs/conversao/modelo_neurocovid/` e, ao lado, o CBR com a configuração real de
`projects/CBR/`. Confere 19 pontos e, com `--validador`, mais um: que cada etapa
termina sem erro, que o `validation_report.csv` não tem divergências, que a
série desconhecida é relatada e não descartada, que T1w, T2w e FLAIR existem em
todas as visitas, que nenhum identificador falso aparece em nenhum arquivo de
`bids/`, que as datas dos exames não entram em `bids/`, que os DICOMs originais
não mudam, que rodar de novo não muda nada, que o CBR continua convertendo como
antes, que nenhum arquivo de um estudo entra no BIDS do outro, que cada CD vai
para o estudo certo pelo código e que o validador oficial não relata erros. Deve
terminar com TUDO OK. Se algo falhar, a linha diz o quê; não siga para os dados
reais antes de resolver.

## 6. Configurar o NEUROCOVID

### 6.1 NEUROCOVID e CBR: mesmo protocolo, estudos separados

O NEUROCOVID usa o mesmo protocolo de imagem do CBR (Siemens Skyra 3T). No
pipeline, os dois são estudos separados, cada um com sua pasta em `projects/`,
seus participantes, seu `bids/` e seus registros, e dividem só o código. Isso
evita que um mexa no outro e, ao mesmo tempo, permite compará-los: as regras de
série, os fatos do protocolo (`acquisition`) e as opções do FreeSurfer
(`recon`) do modelo são cópias exatas das do CBR, de modo que as mesmas imagens
recebem o mesmo tratamento nos dois estudos.

Três cuidados mantêm os dois estudos sem conflito. Os códigos de participante
precisam ser distinguíveis: o `code_pattern` do NEUROCOVID não pode casar com
nomes do CBR (`CBR-901`, `CBR-901.2`) nem o do CBR com os do NEUROCOVID; quando
um nome casa com os dois, o `pipeline.py` deixa o CD na `inbox/` e avisa, sem
adivinhar. As regras de série ficam duplicadas, uma cópia por estudo: mudar
`projects/NEUROCOVID/series_map.csv` não muda o CBR e vice-versa, então uma
correção de protocolo precisa ser feita nos dois arquivos. E nada no
`projects/CBR/` precisa mudar para o NEUROCOVID entrar; o título do CBR ainda é
"CBR / NEUROCOVID", e trocá-lo mudaria o `dataset_description.json` do CBR, então
é uma decisão à parte.

### 6.2 Criar a pasta do estudo

```bash
mkdir -p projects/NEUROCOVID
cp docs/conversao/modelo_neurocovid/project.json docs/conversao/modelo_neurocovid/series_map.csv projects/NEUROCOVID/
python code/check_environment.py --project NEUROCOVID
```

A última linha deve terminar com GOOD TO GO e cria `projects/NEUROCOVID/Patient
Files/` com um LEIA-ME dentro. O modelo fica fora de `projects/` de propósito:
toda pasta com `project.json` em `projects/` vira um estudo ativo, e o
processamento noturno do Mac (`pipeline.py run`) passa a tratá-la. Por isso, só
faça commit de `projects/NEUROCOVID/` depois de conferir os campos abaixo.

### 6.3 O `project.json`

| Campo | Valor no modelo | O que significa |
|---|---|---|
| `name`, `title` | NEUROCOVID | nome usado em `--project NEUROCOVID` e no `dataset_description.json` |
| `input` | dicom | a entrada é DICOM |
| `subject_prefix`, `subject_pattern`, `code_pattern` | `BRA`, `BRA\d+` | o código do participante, como expressão regular. **`BRA` é o prefixo provável, a confirmar nos nomes das pastas.** |
| `sessions` | date_order | visitas numeradas pela data do exame |
| `recon`, `acquisition` | iguais aos do CBR | FreeSurfer com FLAIR para a superfície pial; PASL multi-TI sem M0 e mapa de campo só com fase. Valem só se o protocolo for de fato o mesmo |
| `steps` | deface e samseg desligados | ligue quando o estudo decidir |

O `subject_pattern` faz o pipeline pegar só o código do participante no nome da
pasta do exame e ignorar o resto. Sem ele, o nome inteiro da pasta vira o rótulo
do participante: uma pasta chamada `CD_BRA001_FULANO_DE_TAL_20210315` viraria
`sub-CDBRA001FULANODETAL20210315`, levando o nome do paciente e a data para
dentro do BIDS. O CBR não precisa dele porque o código tem uma regra própria
para nomes `CBR-NNN.V`, que vale só para o prefixo CBR.

O padrão `BRA\d+` aceita códigos sem separador, como `BRA001`, em qualquer
posição do nome da pasta (`BRA001`, `CD_BRA001_...`, `BRA001.2`). Um código com
separador, como `BRA-001` ou `BRA_001`, não casa com esse padrão: a conversão
para logo no início, avisa qual pasta não tem código e não converte nada. Mudar
o padrão para aceitar o separador não basta, porque o rótulo sairia
`sub-BRA-001`, que não é válido em BIDS; nesse caso, o `dicom_to_bids.py`
precisa de um ajuste pequeno para tirar o separador do rótulo, feito num PR
próprio e com teste.

O primeiro passo com os dados reais, antes de converter, é olhar só os nomes das
pastas dos exames (sem abrir os arquivos) e conferir três coisas: se todas têm o
código, se o código tem separador e se a visita aparece no nome (por exemplo,
um sufixo `.2`). As respostas decidem o `subject_pattern` e a forma de numerar
as sessões, descrita a seguir.

As sessões podem ser numeradas de dois jeitos, e a escolha depende de como as
pastas dos exames do NEUROCOVID são nomeadas.

Pela data (`sessions: date_order`, com `subject_pattern`), o padrão do modelo e
o que o COGAGING usa. Serve para qualquer nome de pasta que contenha o código.
As visitas viram ses-1, ses-2, na ordem das datas; o mapa entre data e número
fica em `projects/NEUROCOVID/sourcedata/session_map.tsv`, fora de `bids/`,
porque datas são identificadoras. Os números nunca mudam depois de atribuídos;
se chegar um exame mais antigo que um já numerado, a conversão para e pede uma
decisão humana. Uma diferença em relação ao CBR: se um participante faltar à
visita de 6 meses, a de 12 meses vira ses-2, e não ses-3.

Pelo sufixo da pasta (`sessions: folder_suffix`, sem `subject_pattern`), o jeito
do CBR, em que `CBR-901.2` é a visita 2 mesmo que a 1 falte. Para outro prefixo,
o pipeline só entende o sufixo quando a pasta se chama exatamente
`<código>.<visita>`, como `BRA-001.2` (vira `sub-BRA001`, ses-2); uma pasta sem
ponto vira ses-1, e `BRA-001-2` viraria o participante `sub-BRA0012`. Use esta
opção só se todas as pastas forem renomeadas assim antes da conversão, sem nome
de paciente.

Não combine `subject_pattern` com `sessions: folder_suffix`: nessa combinação o
código ignora o sufixo e todas as visitas de um participante recebem o mesmo
rótulo ses-1.

### 6.4 O `series_map.csv`

O `series_map.csv` ensina ao pipeline o nome de cada sequência do protocolo. O
do modelo já traz as regras do CBR (T1 MPRAGE, FLAIR e T2 SPACE, ADC e TRACEW,
mapa de campo, ASL, SWI, localizador). Na primeira conversão, qualquer série que
o NEUROCOVID tenha e o CBR não tenha vai para `bids/sourcedata/unknown/` e
aparece num relatório, com uma linha pronta para você completar (seção 9).

## 7. Estrutura de entrada

Cada exame (um participante numa visita) vai numa pasta própria dentro de
`projects/NEUROCOVID/Patient Files/`, e o nome da pasta precisa conter o código do
participante:

```
projects/NEUROCOVID/Patient Files/
├── BRA001_<qualquer coisa>/     <- exame da 1a visita (o CD inteiro pode ir aqui)
├── BRA001_<qualquer coisa>/     <- exame da 2a visita: outro nome de pasta, mesmo código
└── BRA002_<qualquer coisa>/
```

Dentro de cada pasta, os DICOMs podem estar em qualquer profundidade (até 9
níveis), misturados com os arquivos que vêm nos CDs (DICOMDIR, autorun, .exe):
o pipeline reconhece os DICOMs pela assinatura do arquivo, não pela extensão.
Um erro comum é apontar para dentro de um exame em vez da pasta que contém os
exames; `check_environment.py` e `dicom_to_bids.py` detectam esse caso e
explicam.

Os arquivos dentro de `Patient Files/` nunca são alterados nem apagados pelo
pipeline.

## 8. Como rodar, passo a passo

Todos os comandos rodam a partir da raiz do repositório, com o ambiente ativado.
Com mais de um estudo em `projects/`, o `--project NEUROCOVID` é obrigatório.

```bash
# 1. Converter, organizar e validar
python code/dicom_to_bids.py --project NEUROCOVID

# 2. Remover identificadores de instituição e equipamento dos JSON
python code/deidentify_sidecars.py --project NEUROCOVID

# 3. Montar o BIDS bruto (anatômicas e BOLD)
python code/make_bids.py --project NEUROCOVID

# 4. Derivados do scanner, ASL, mapa de campo e séries desconhecidas
python code/make_derivatives.py --project NEUROCOVID

# 5. Checagens antes de compartilhar e validador oficial
python code/export_openneuro.py --project NEUROCOVID --validate
```

As etapas 1 e 2 são uma unidade: entre elas, os JSON da conversão ainda têm o
nome da instituição e o número de série do equipamento. Não copie nada de
`bids/` antes de a etapa 2 terminar.

Quando chegarem exames novos, coloque as pastas em `Patient Files/` e rode a
etapa 1 com `--only-new`. Ela converte só os exames que ainda não estão em
`provenance.csv` e os que tinham uma série desconhecida que uma regra nova
passou a reconhecer. Depois, repita as etapas 2 a 5.

```bash
python code/dicom_to_bids.py --project NEUROCOVID --only-new
```

## 9. Como validar

A validação tem quatro camadas, nesta ordem.

A primeira é o `bids/sourcedata/conversion/validation_report.csv`, escrito pela
etapa 1. Para cada série, compara três campos entre o DICOM original e o JSON
produzido: SeriesDescription, RepetitionTime e EchoTime (convertidos de
milissegundos para segundos). Cada linha tem status OK, MISMATCH ou MISSING.
Toda linha MISMATCH precisa ser explicada antes de confiar naquela imagem. Há um
MISMATCH conhecido e benigno: o TR das imagens de difusão `TRACEW`, porque o
dcm2niix grava um TR estimado em imagens com vários volumes.

A segunda é o relatório de séries desconhecidas,
`bids/sourcedata/conversion/reports/unknown_series_report.csv`. Cada série que
nenhuma regra reconheceu aparece ali com as pistas do DICOM (descrição da
série, modalidade, ImageType, sequência e número de arquivos). O arquivo `reports/series_map_additions.csv` tem
uma linha pronta por série: preencha `datatype` (anat, func, dwi, fmap, perf,
swi, misc) e `suffix` (T1w, T2w, FLAIR, bold, dwi...), cole em
`projects/NEUROCOVID/series_map.csv` e rode `dicom_to_bids.py --only-new`. As colunas
do `series_map.csv` estão explicadas no cabeçalho de `code/series_map.csv`.

A terceira é o `deidentification_log.txt`, da etapa 2, que conta quantos campos
de cada tipo foram removidos (sem registrar os valores).

A quarta é `export_openneuro.py`. Ele confere se `bids/` tem
`dataset_description.json`, `participants.tsv` e pelo menos um `sub-*`, se
sobrou algum campo identificador ou algum `REQUIRED_FILL_ME` nos JSON brutos e,
com `--validate`, roda o validador BIDS oficial. O resultado esperado é zero
erros. Avisos são normais: o validador recomenda campos como
`DeviceSerialNumber` e `StationName`, que o pipeline remove de propósito, e
autores e licença em `dataset_description.json`, que o grupo deve preencher
antes de qualquer publicação. Se preferir rodar o validador direto:

```bash
deno run -A jsr:@bids/validator projects/NEUROCOVID/bids
```

O `reports/bids_readiness_report.txt` resume, em texto, o que está pronto para
o BIDS e o que ainda depende de alguém.

Por fim, `provenance.csv` liga cada NIfTI à série DICOM de origem (número,
descrição e UID da série), e `conversion_log.txt` guarda o registro completo da
rodada. Para projetos com `subject_pattern`, como o NEUROCOVID, os registros nunca
escrevem o nome da pasta do exame, só o número de ordem dela.

## 10. Saída esperada

```
projects/NEUROCOVID/
├── Patient Files/                       <- seus DICOMs, intocados
├── sourcedata/session_map.tsv           <- data do exame -> ses-N (fica fora de bids/)
└── bids/
    ├── dataset_description.json, README, CHANGES, .bidsignore
    ├── participants.tsv, participants.json
    ├── sub-BRA001/
    │   ├── sub-BRA001_sessions.tsv
    │   ├── ses-1/anat/sub-BRA001_ses-1_acq-<protocolo>_T1w.nii.gz (+ .json)
    │   └── ses-2/anat/...
    ├── sourcedata/
    │   ├── conversion/                  <- conversão bruta, relatórios e logs (privado)
    │   └── asl/ fmap/ func/ unknown/    <- séries guardadas até alguém completar a curadoria
    └── derivatives/scanner-derived/     <- ADC, TRACEW, SWI, perfusão
```

O rótulo `acq-` preserva o nome do protocolo do scanner sem caracteres
especiais (por exemplo, `t1_mprage_sag_p2_iso` vira `acq-t1mpragesagp2iso`), para
que nada se perca na renomeação. A árvore produzida pelo teste sintético está no
anexo da auditoria.

## 11. Limitações conhecidas

Difusão com tabela de gradientes. `make_bids.py` só leva para o BIDS bruto as
anatômicas e o BOLD; `make_derivatives.py` cuida dos mapas derivados do scanner
(ADC, TRACEW), que não têm bval/bvec. Pela leitura do código, uma DWI bruta com
bval e bvec, como uma DTI de 64 direções, é convertida e fica em
`sourcedata/conversion/`, mas não é promovida para `sub-*/ses-*/dwi/`. Não
testei esse caso com dados sintéticos. O protocolo do CBR, que o NEUROCOVID
compartilha, não tem DTI: só ADC e TRACEW, que já são tratados. Se alguma visita
do NEUROCOVID tiver DTI, esse é o primeiro ponto a resolver com o responsável
pelo pipeline.

BOLD. O repouso (descrição com "rest") vira `task-rest_bold`. BOLD de tarefa
fica em `sourcedata/func/` até alguém informar o `TaskName`.

ASL e mapa de campo. São curados só em parte, em `sourcedata/asl/` e
`sourcedata/fmap/`, com os campos desconhecidos marcados `REQUIRED_FILL_ME`. O
pipeline nunca inventa um valor de aquisição.

Validação de parâmetros. O `validation_report.csv` compara três campos. Flip
angle, espessura de corte e matriz não são comparados.

## 12. Problemas comuns

`ERROR: choose a project with --project NAME`: há mais de um estudo em
`projects/` e o comando não disse qual. Acrescente `--project NEUROCOVID`.

`exam folder #N has no study code matching ...`: o nome de uma pasta de exame
não contém o código no formato de `subject_pattern`. Renomeie a pasta ou ajuste
o padrão em `project.json`.

A conversão para com um erro sobre ordem de sessões: chegou um exame mais
antigo que outro já numerado para o mesmo participante. Nada foi convertido e
nenhum número foi mudado. A decisão (renumerar ou não) é humana; converse com o
responsável pelo pipeline antes de mexer em `session_map.tsv`.

`dcm2niix not found`: o ambiente virtual não está ativado, ou o pacote pip do
dcm2niix não tem binário para a sua plataforma. Rode `check_environment.py`,
que mostra como instalar por outro caminho (conda ou o executável oficial).

Muitas séries em `unknown/`: é o esperado na primeira rodada de um protocolo
novo. Siga a seção 9.

`npx @bids/validator` dá erro 404: esse pacote não existe no npm. Use o Deno
(seção 4).

## 13. Regras de segurança

Os DICOMs e tudo dentro de `bids/` são dados de pacientes. Ficam no computador
de processamento, nunca em nuvem pessoal, e-mail, chat ou GitHub. O código pode
ser compartilhado; os dados não. Nada em `Patient Files/` deve ser editado à
mão. Um conjunto só é considerado desidentificado depois das etapas 1 e 2 e de
`export_openneuro.py` sem problemas. Se um assistente de IA (por exemplo, o
Claude Code) for usado na máquina com dados, ele deve trabalhar no modo que pede
aprovação para cada comando, como determina o `CLAUDE.md` do repositório.

## 14. Depois da conversão

Com o BIDS pronto e validado, o mesmo repositório leva o estudo ao FreeSurfer 8
longitudinal, às tabelas por região e ao controle de qualidade visual, com as
mesmas versões e os mesmos parâmetros dos outros estudos. Para isso, ligue as
etapas desejadas em `steps` no `project.json` e siga o `README.md`. Mudanças no
código seguem `docs/COLABORACAO.md`.
