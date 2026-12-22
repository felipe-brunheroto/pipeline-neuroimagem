# Auditoria da conversão DICOM para BIDS

Data: 22/12/2026. Objeto: os 12 arquivos de `code/` que fazem a conversão, no
commit `4c7a1a0` (30/11/2026), o modelo `docs/conversao/modelo_novo_estudo/` e o
teste `tests/conversao_ponta_a_ponta.py`. Ambiente do teste: Linux x86-64, Python 3.13, pydicom 3.0.2, dcm2niix
1.0.20260416, Deno 2.9 com o validador BIDS 3.1.1. Nenhum dado de paciente foi
usado em nenhum momento: todos os DICOMs foram fabricados com identificadores
falsos.

## 1. Resumo

O pipeline converte, organiza e desidentifica corretamente os dados sintéticos,
e o BIDS produzido passa no validador oficial sem nenhum erro. Nenhuma
credencial, caminho pessoal ou dado identificável de paciente foi encontrado no
código, nem no histórico completo do repositório. Nenhum arquivo de código foi
alterado.

Há onze achados. Um é importante para o COVID e já está contornado pelo modelo de
configuração (achado A3). Dois são erros de documentação ou de dependência que
fazem um passo do README falhar numa máquina nova (A1 e A2). Um é uma lacuna de
funcionalidade que pode importar para o COVID se houver DTI (A4). Os demais são
de baixo impacto ou informativos. As correções no repositório ficam para decisão
do responsável pelo pipeline.

## 2. O que foi rodado

### 2.1 Testes do próprio repositório

`python -m pytest tests -q` no clone completo do `main`, com dados sintéticos
gerados pelos próprios testes. Resultado: 52 aprovados e 1 pulado, porque um
teste de `test_heavy_lock.py` precisa do nibabel, que é opcional; com o nibabel
instalado, ele também passou. Total: 53 de 53. Para rodar foi preciso instalar o
numpy, que não está no `requirements.txt` (achado A1).

### 2.2 Teste ponta a ponta da conversão

`python tests/conversao_ponta_a_ponta.py --validador`, usando o modelo de
`docs/conversao/modelo_novo_estudo/`. Quatro exames sintéticos (dois participantes, duas visitas),
cada um com localizador, T1 MPRAGE 3D, FLAIR 3D e uma série inventada que nenhuma
regra reconhece. As pastas dos exames levam um nome de paciente falso, como
acontece com CDs reais. Resultado: 16 de 16 verificações aprovadas, detalhadas no anexo
ao fim deste documento.

O validador BIDS oficial relatou zero erros e 133 avisos, de quatro tipos.
`SIDECAR_KEY_RECOMMENDED` (128) recomenda campos que o pipeline remove de
propósito, como `DeviceSerialNumber` e `StationName`, ou que os DICOMs sintéticos
não têm, como a bobina. `NO_AUTHORS`, `TOO_FEW_AUTHORS` e `JSON_KEY_RECOMMENDED`
pedem autores, licença e fontes em `dataset_description.json`, a serem
preenchidos pelo grupo antes de qualquer publicação.

### 2.3 Checagem estática

Os 12 scripts e o teste compilam sem erro de sintaxe. O `pyflakes` não aponta
nome indefinido nem erro de lógica; aponta só detalhes cosméticos: 4 importações
sem uso (`make_bids.py`, `make_derivatives.py`), 1 variável sem uso
(`check_environment.py`) e 5 f-strings sem variável. Nenhum afeta o resultado.

### 2.4 O que o dcm2niix guarda e o que o pipeline remove

Conferido com um DICOM sintético que tinha sexo, idade, peso e data e hora de
aquisição. Com `-ba y`, o dcm2niix já tira nome, ID, data de nascimento, sexo,
idade, peso e `AcquisitionDateTime`, e mantém `AcquisitionTime` (só a hora, sem
data). Ficam no JSON da conversão `InstitutionName`, `InstitutionAddress`,
`StationName`, `DeviceSerialNumber` e `StudyDescription`, que a etapa 2
(`deidentify_sidecars.py`) remove e que `make_bids.py` remove de novo ao montar o
BIDS bruto. O teste confirmou que nenhum desses valores chega a `bids/`.

## 3. Varredura de dados identificáveis

Busca nos 12 arquivos da conversão e em todo o histórico do repositório (54
commits, todos os ramos):

| Item procurado | Resultado |
|---|---|
| Senhas, tokens, chaves de API, e-mails | nenhum nos arquivos da conversão; no repositório, só um e-mail fictício (`stub@example.org`) num teste |
| Caminhos fixos de uma máquina pessoal | nenhum nos arquivos da conversão; no repositório, só `/Users/Shared/pipeline-neuroimagem`, pasta compartilhada do Mac de processamento, em `heavy_lock.py` e `progresso.py` |
| Arquivos de dados (DICOM, NIfTI, MGZ, TSV, CSV de participantes) já versionados | nenhum em toda a história do repositório |
| Nome de hospital ou instituição real | nenhum; os exemplos usam `<hospital>` ou nomes fictícios |
| Nomes ou datas de pacientes | nenhum |
| Códigos de participante | aparecem como exemplo em comentários e mensagens: `CBR-003`, `CBR-003.3`, `CBR-052` (em `dicom_to_bids.py`, `setup_workspace.py`, `projects/CBR/project.json`) e `GER00039` (em `dicom_to_bids.py`) |

Os códigos de participante não identificam ninguém sem a chave do estudo, e
estão no repositório, que é público. Não foram alterados nesta revisão. Se esses códigos forem de
participantes reais, a sugestão é trocá-los por códigos fictícios no próprio
repositório (achado A9).

## 4. Achados

**A1. numpy faltando para os testes (média).** O README do repositório manda
instalar `requirements.txt` e `pytest` e rodar os testes, mas os testes importam
numpy, que não está listado, e um deles pula sem o nibabel. Numa máquina nova, a coleta dos testes falha antes
de rodar qualquer coisa. Corrigido neste PR: `requirements-dev.txt` com
`pytest`, `numpy` e `nibabel`, citado no README.

**A2. Comando do validador que não existe (média).** O README do repositório
(linha 209) e o `export_openneuro.py` (linhas 116 a 117 e 199) oferecem
`npx @bids/validator`. Esse pacote não existe no npm (erro 404); o npm só tem o
`bids-validator` 1.x, antigo. O comando que funciona é `deno run -A
jsr:@bids/validator`, que o `export_openneuro.py` já tenta primeiro quando o
Deno está instalado. Corrigido neste PR só no README; no `export_openneuro.py`, a correção sugerida
é tirar a alternativa com npx.

**A3. Sem `subject_pattern`, o nome da pasta vira o rótulo do participante
(alta para o COVID, contornada).** Em projetos sem `subject_pattern` no
`project.json`, `dicom_to_bids.py` usa o nome inteiro da pasta do exame como
rótulo. Conferido com a função do próprio script: a pasta
`CD_COV001_FULANO_DE_TAL_20210315` vira `sub-CDCOV001FULANODETAL20210315`, e
`COV-001-2` vira `sub-COV0012` (participante errado, sem visita). O CBR não sofre
com isso porque tem uma regra própria para nomes `CBR-NNN.V`, e o COGAGING usa
`subject_pattern`. O modelo `docs/conversao/modelo_novo_estudo/project.json` já vem com
`subject_pattern` e `sessions: date_order`, e o teste confirmou que, assim,
nenhum pedaço do nome da pasta sai. Correção sugerida no código: recusar rodar,
num projeto novo, sem `subject_pattern`.

**A4. DWI bruta com bval e bvec não chega ao BIDS bruto (média, se o COVID tiver
DTI).** Pela leitura de `make_bids.py` e `make_derivatives.py`: o primeiro só
promove anatômicas e BOLD; o segundo só trata imagens marcadas como derivadas
(ADC, TRACEW), ASL, mapa de campo e séries desconhecidas. Uma DTI com tabela de
gradientes é convertida e fica em `sourcedata/conversion/`, mas não vai para
`sub-*/ses-*/dwi/`. Não testei com DWI sintética. Isso também vale para DTI do
COGAGING que chegue em DICOM; o que chega já em BIDS, pelo `import_bids.py`, é
mantido.

**A5. Validação de parâmetros restrita (baixa).** O `validation_report.csv`
compara SeriesDescription, TR e TE. Flip angle, espessura de corte, matriz e
fabricante não são comparados. Sugestão para quando houver tempo: acrescentar
esses campos à lista `checks` em `dicom_to_bids.py`.

**A6. `subjects_map.csv` fica na pasta compartilhada `code/` (baixa).** O arquivo
opcional que permite forçar o rótulo de uma pasta específica é lido de
`code/subjects_map.csv`, não de `projects/<NOME>/`. Ele só é usado por projetos
sem `subject_pattern`, então não afeta o COVID configurado como no modelo, mas
contraria a regra do repositório de que cada estudo guarda suas próprias regras.

**A7. Instruções antigas no topo de `dicom_to_bids.py` (baixa).** O texto de
ajuda ainda fala em editar `INPUT_DIR` e `OUTPUT_DIR` dentro do script e em
passar caminhos posicionais. Isso ainda funciona, mas o jeito atual é
`--project NOME`, com os caminhos vindos de `paths.py`. Passar caminhos à mão
pula a organização por estudo; o guia não usa essa forma.

**A8. Intervalo entre as etapas 1 e 2 (informativo).** Até a etapa 2 rodar, os
JSON em `bids/sourcedata/conversion/` têm nome da instituição e número de série
do equipamento. O README já avisa que as duas etapas são uma unidade; o
guia repete o aviso.

**A9. Códigos de participante nos exemplos de um repositório público
(informativo).** Ver seção 3.

**A10. Relação entre o CBR e o "NEUROCOVID" (pergunta em aberto).** O
`project.json` do CBR tem o título "CBR / NEUROCOVID", e o README do repositório
fala em "CBR / NEUROCOVID" na tabela de projetos, mas a descrição é só da coorte
Chemobrain. Não ficou claro se NEUROCOVID é o projeto de COVID-19 que vai começar
a usar o pipeline. Se for, parte desses exames pode já estar prevista dentro de
`projects/CBR`, com códigos CBR, e o estudo novo precisaria ser pensado a partir
disso.

**A11. Visibilidade do repositório (informativo, para decisão).** O cabeçalho do
`start.command` diz que o repositório é privado, mas no GitHub ele está público.
Nenhum dado de paciente está nele (seção 3), e a regra "o código viaja, os dados
não" vale nos dois casos; a escolha entre público e privado é do responsável
pelo repositório. Se ficar público, vale corrigir o comentário; se virar
privado, cada colaborador precisa de acesso ao repositório para clonar.

## 5. O que não foi verificado

O pipeline não foi rodado em macOS nem em Windows neste teste (o repositório
declara validação em Windows 11 com Python 3.12 e uso diário em macOS). Nenhum
DICOM real foi usado, então variações de fabricante, DICOM com compressão JPEG,
BOLD, DWI com gradientes, ASL e mapa de campo não foram exercitados aqui; os
testes do repositório cobrem ASL e mapa de campo do protocolo do CBR com dados
sintéticos. O protocolo de aquisição do projeto COVID não foi visto.

## 6. Mudanças feitas nesta revisão

Nenhuma mudança em código. Arquivos novos: `docs/conversao/` (guia, esta
auditoria e o modelo de estudo novo), `docs/COLABORACAO.md`,
`tests/conversao_ponta_a_ponta.py` e `requirements-dev.txt`. No `README.md`:
a instalação para colaboradores passa a usar `requirements-dev.txt`, o comando
do validador com npx saiu, e há links para os documentos novos. As correções
sugeridas em A2 (no código), A3, A5, A6, A7, A9 e A11 ficam para decisão.

## Anexo: resultado do teste ponta a ponta (22/12/2026)

Data: 2026-12-22 20:41
Python: 3.13.18

| Verificacao | Resultado | Detalhe |
|---|---|---|
| check_environment.py termina sem erro | OK | codigo de saida 0 |
| dicom_to_bids.py termina sem erro | OK | codigo de saida 0 |
| deidentify_sidecars.py termina sem erro | OK | codigo de saida 0 |
| make_bids.py termina sem erro | OK | codigo de saida 0 |
| make_derivatives.py termina sem erro | OK | codigo de saida 0 |
| validation_report.csv existe e nao tem MISMATCH | OK | 48 linhas, 0 MISMATCH |
| serie desconhecida listada no unknown_series_report.csv | OK |  |
| T1w e FLAIR com JSON em todas as 4 visitas | OK | 4 visitas x 2 imagens |
| nenhum campo identificador nos JSON de bids/ (incluindo sourcedata/conversion) | OK | 0 encontrados |
| nenhum identificador falso em bids/ (nomes de arquivo e textos) | OK | 14 termos procurados |
| datas de exame ausentes de bids/ e guardadas em sourcedata/session_map.tsv | OK | ok |
| DICOMs originais intactos (hash identico) | OK |  |
| segunda rodada (--only-new) nao reconverte nada | OK |  |
| make_bids.py de novo deixa bids/sub-* identico | OK |  |
| export_openneuro.py (checagens pre-envio) sem problema | OK | codigo 0 |
| validador BIDS oficial: zero erros | OK | 0 erros []; 133 avisos ['JSON_KEY_RECOMMENDED', 'NO_AUTHORS', 'SIDECAR_KEY_RECOMMENDED', 'TOO_FEW_AUTHORS'] |

### Validador BIDS oficial

```
{
 "erros": [],
 "avisos": [
  "JSON_KEY_RECOMMENDED",
  "NO_AUTHORS",
  "SIDECAR_KEY_RECOMMENDED",
  "TOO_FEW_AUTHORS"
 ],
 "n_avisos": 133,
 "schema": "2.0.1"
}
```

### Arvore bids/ produzida (sem os NIfTI de conversao)

```
.bidsignore
CHANGES
README
dataset_description.json
participants.json
participants.tsv
sessions.json
sourcedata/unknown/README
sourcedata/unknown/sub-COV001/ses-1/sub-COV001_ses-1_series4_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-COV001/ses-1/sub-COV001_ses-1_series4_zzq_sequencia_misteriosa.nii.gz
sourcedata/unknown/sub-COV001/ses-2/sub-COV001_ses-2_series4_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-COV001/ses-2/sub-COV001_ses-2_series4_zzq_sequencia_misteriosa.nii.gz
sourcedata/unknown/sub-COV002/ses-1/sub-COV002_ses-1_series4_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-COV002/ses-1/sub-COV002_ses-1_series4_zzq_sequencia_misteriosa.nii.gz
sourcedata/unknown/sub-COV002/ses-2/sub-COV002_ses-2_series4_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-COV002/ses-2/sub-COV002_ses-2_series4_zzq_sequencia_misteriosa.nii.gz
sub-COV001/ses-1/anat/sub-COV001_ses-1_acq-3DFLAIRSAG_FLAIR.json
sub-COV001/ses-1/anat/sub-COV001_ses-1_acq-3DFLAIRSAG_FLAIR.nii.gz
sub-COV001/ses-1/anat/sub-COV001_ses-1_acq-T13DMPRAGESAG_T1w.json
sub-COV001/ses-1/anat/sub-COV001_ses-1_acq-T13DMPRAGESAG_T1w.nii.gz
sub-COV001/ses-2/anat/sub-COV001_ses-2_acq-3DFLAIRSAG_FLAIR.json
sub-COV001/ses-2/anat/sub-COV001_ses-2_acq-3DFLAIRSAG_FLAIR.nii.gz
sub-COV001/ses-2/anat/sub-COV001_ses-2_acq-T13DMPRAGESAG_T1w.json
sub-COV001/ses-2/anat/sub-COV001_ses-2_acq-T13DMPRAGESAG_T1w.nii.gz
sub-COV001/sub-COV001_sessions.tsv
sub-COV002/ses-1/anat/sub-COV002_ses-1_acq-3DFLAIRSAG_FLAIR.json
sub-COV002/ses-1/anat/sub-COV002_ses-1_acq-3DFLAIRSAG_FLAIR.nii.gz
sub-COV002/ses-1/anat/sub-COV002_ses-1_acq-T13DMPRAGESAG_T1w.json
sub-COV002/ses-1/anat/sub-COV002_ses-1_acq-T13DMPRAGESAG_T1w.nii.gz
sub-COV002/ses-2/anat/sub-COV002_ses-2_acq-3DFLAIRSAG_FLAIR.json
sub-COV002/ses-2/anat/sub-COV002_ses-2_acq-3DFLAIRSAG_FLAIR.nii.gz
sub-COV002/ses-2/anat/sub-COV002_ses-2_acq-T13DMPRAGESAG_T1w.json
sub-COV002/ses-2/anat/sub-COV002_ses-2_acq-T13DMPRAGESAG_T1w.nii.gz
sub-COV002/sub-COV002_sessions.tsv
```
