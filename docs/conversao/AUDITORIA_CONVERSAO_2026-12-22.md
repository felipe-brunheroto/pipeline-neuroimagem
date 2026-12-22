# Auditoria da conversão DICOM para BIDS

Data: 22/12/2026. Objeto: os 12 arquivos de `code/` que fazem a conversão, no
commit `4c7a1a0` (30/11/2026), o modelo `docs/conversao/modelo_neurocovid/` e o
teste `tests/conversao_ponta_a_ponta.py`. Ambiente: Linux x86-64, Python 3.13,
pydicom 3.0.2, dcm2niix 1.0.20260416, Deno 2.9 com o validador BIDS 3.1.1.
Nenhum dado de paciente foi usado: todos os DICOMs foram fabricados com
identificadores falsos.

## 1. Resumo

O pipeline converte, organiza e desidentifica corretamente os dados sintéticos
do NEUROCOVID e do CBR, lado a lado, e o BIDS produzido passa no validador
oficial sem nenhum erro. Nenhum arquivo de código foi alterado, e a entrada do
NEUROCOVID não muda nada na conversão do CBR: o modelo fica fora de `projects/`,
as regras de série são uma cópia separada e o teste de regressão do CBR
(`tests/test_cbr_unchanged.py`, saídas byte a byte) continua passando.

Há treze achados. Três são armadilhas de configuração que o modelo do NEUROCOVID
já evita (A3, A12 e A13). Dois são erros de documentação ou de dependência que fazem
um passo do README falhar numa máquina nova (A1 e A2, corrigidos neste PR na
documentação). Os demais são de baixo impacto ou informativos.

## 2. O que foi rodado

### 2.1 Testes do repositório

`python -m pytest tests -q`: 52 aprovados e 1 pulado, porque um teste de
`test_heavy_lock.py` precisa do nibabel, que é opcional; com o nibabel
instalado, ele também passa. Total: 53 de 53, incluindo o teste de regressão do
CBR. Para rodar foi preciso instalar o numpy, que não está no `requirements.txt`
(achado A1).

### 2.2 Teste ponta a ponta da conversão

`python tests/conversao_ponta_a_ponta.py --validador`. Quatro exames sintéticos
do NEUROCOVID (dois participantes, duas visitas, pastas com nome de paciente
falso, como em CDs reais) e dois do CBR, com a configuração real de
`projects/CBR/`, na mesma pasta de projetos. As séries usam os nomes do
protocolo Skyra 3T dos dois estudos (localizador, T1 MPRAGE, FLAIR, T2 SPACE,
ASL, mapa de campo) e mais uma série inventada. Resultado: 19 de 19
verificações aprovadas, mais o validador oficial, com zero erros e 197 avisos
de quatro tipos. `SIDECAR_KEY_RECOMMENDED` recomenda campos que o pipeline
remove de propósito (`DeviceSerialNumber`, `StationName`) ou que os DICOMs
sintéticos não têm; `NO_AUTHORS`, `TOO_FEW_AUTHORS` e `JSON_KEY_RECOMMENDED`
pedem autores, licença e fontes em `dataset_description.json`, a preencher
antes de qualquer publicação. O detalhe está no anexo.

### 2.3 Checagem estática

Os scripts compilam sem erro. O `pyflakes` não aponta nome indefinido nem erro
de lógica; aponta 4 importações sem uso, 1 variável sem uso e 5 f-strings sem
variável, todos cosméticos.

### 2.4 O que o dcm2niix guarda e o que o pipeline remove

Com `-ba y`, o dcm2niix já tira nome, ID, data de nascimento, sexo, idade, peso e
`AcquisitionDateTime`, e mantém `AcquisitionTime` (só a hora). Ficam no JSON da
conversão `InstitutionName`, `InstitutionAddress`, `StationName`,
`DeviceSerialNumber` e `StudyDescription`, que `deidentify_sidecars.py` remove e
que `make_bids.py` remove de novo. O teste confirmou que nenhum desses valores
chega a `bids/`.

### 2.5 Varredura dos 12 arquivos da conversão

Nenhuma senha, token, chave, e-mail, caminho de máquina pessoal, nome ou data de
paciente. Comentários e mensagens usam códigos de participante como exemplo de
formato.

## 3. Achados

**A1. numpy faltando para os testes (média, corrigido na documentação).** O
README mandava instalar `requirements.txt` e `pytest`, mas os testes importam
numpy, e um deles pula sem o nibabel. Este PR acrescenta `requirements-dev.txt`
(pytest, numpy, nibabel) e o cita no README.

**A2. Comando do validador que não existe (média).** `npx @bids/validator`
não existe no npm (erro 404). O comando que funciona é `deno run -A
jsr:@bids/validator`. Corrigido no README neste PR; no `export_openneuro.py`
(linhas 116 a 117 e 199) a alternativa com npx continua e pode ser tirada.

**A3. Sem `subject_pattern`, o nome da pasta vira o rótulo do participante
(alta para um estudo novo, evitada pelo modelo).** Num projeto sem
`subject_pattern` e com prefixo diferente de CBR, a pasta
`CD_BRA001_FULANO_DE_TAL_20210315` viraria `sub-CDBRA001FULANODETAL20210315`, e
`BRA-001-2` viraria `sub-BRA0012`. O CBR não sofre com isso porque tem uma regra
própria para nomes `CBR-NNN.V`; o COGAGING e o modelo do NEUROCOVID usam
`subject_pattern`.

**A4. DWI bruta com bval e bvec não chega ao BIDS bruto (baixa para o
NEUROCOVID).** Pela leitura de `make_bids.py` e `make_derivatives.py`, uma DTI
com tabela de gradientes é convertida e fica em `sourcedata/conversion/`, mas
não vai para `sub-*/ses-*/dwi/`. O protocolo do CBR, que o NEUROCOVID
compartilha, só tem ADC e TRACEW, que já são tratados. Vale para DTI do
COGAGING que chegue em DICOM.

**A5. Validação de parâmetros restrita (baixa).** O `validation_report.csv`
compara SeriesDescription, TR e TE; flip angle, espessura de corte, matriz e
fabricante não são comparados.

**A6. `subjects_map.csv` fica na pasta compartilhada `code/` (baixa).** Só é
usado por projetos sem `subject_pattern`, mas contraria a regra de que cada
estudo guarda suas próprias regras.

**A7. Instruções antigas no topo de `dicom_to_bids.py` (baixa).** O texto de
ajuda ainda fala em editar `INPUT_DIR` e `OUTPUT_DIR` e em caminhos posicionais;
o jeito atual é `--project NOME`.

**A8. Intervalo entre as etapas 1 e 2 (informativo).** Até a desidentificação,
os JSON da conversão têm instituição e número de série do equipamento.

**A9. Códigos de participante em exemplos (informativo).** Comentários,
mensagens e documentos usam códigos de participante dos estudos como exemplo de
formato. Não identificam ninguém sem a chave do estudo, mas podem ser trocados
por códigos fictícios.

**A10. NEUROCOVID e CBR (resolvido).** O NEUROCOVID é um estudo próprio, com o
mesmo protocolo de imagem do CBR. O modelo trata os dois como estudos separados
com regras idênticas (guia, seção 6.1). O título do CBR continua "CBR /
NEUROCOVID"; mudá-lo mudaria o `dataset_description.json` do CBR e quebraria o
teste de regressão, então fica como decisão à parte.

**A11. Visibilidade do repositório (para decisão).** O cabeçalho do
`start.command` diz que o repositório é privado, mas no GitHub ele está público.

**A12. `subject_pattern` com `sessions: folder_suffix` (média, evitada pelo
modelo).** Nessa combinação, `dicom_to_bids.py` ignora o sufixo e dá ses-1 a
todas as visitas de um participante. O modelo usa `date_order`; uma trava no
código que recuse essa combinação não afetaria o CBR nem o COGAGING, que não a
usam.

**A13. Código com separador vira rótulo BIDS inválido (média, evitada pelo
modelo).** Com `subject_pattern`, o rótulo é o trecho encontrado no nome da
pasta, em maiúsculas, sem limpeza. Um padrão que aceite separador transforma
`BRA-001` em `sub-BRA-001`, inválido em BIDS. O modelo usa `BRA\d+`, que não
aceita separador; nesse caso a conversão para sem converter nada. Se os códigos
do NEUROCOVID tiverem separador, o `dicom_to_bids.py` precisa tirar os
caracteres não alfanuméricos do rótulo, como já faz no caminho sem
`subject_pattern`.

## 4. O que não foi verificado

Não foi rodado em macOS nem em Windows neste teste (o repositório declara uso
diário em macOS). Nenhum DICOM real foi usado: variações de fabricante, DICOM
comprimido, BOLD e DWI com gradientes não foram exercitados. O protocolo do
NEUROCOVID foi tomado como igual ao do CBR, como informado; não foi conferido em
DICOMs do estudo.

## 5. Mudanças nesta revisão

Nenhuma mudança em código. Arquivos novos: `docs/conversao/` (guia, esta
auditoria e o modelo do NEUROCOVID), `docs/COLABORACAO.md`,
`tests/conversao_ponta_a_ponta.py` e `requirements-dev.txt`. No `README.md`:
instalação para colaboradores com `requirements-dev.txt`, saída do comando com
npx e links para os documentos novos.

## Anexo: resultado do teste ponta a ponta (22/12/2026)

Data: 2026-12-22 21:48
Python: 3.13.18

| Verificacao | Resultado | Detalhe |
|---|---|---|
| check_environment.py termina sem erro | OK | codigo de saida 0 |
| dicom_to_bids.py termina sem erro | OK | codigo de saida 0 |
| deidentify_sidecars.py termina sem erro | OK | codigo de saida 0 |
| make_bids.py termina sem erro | OK | codigo de saida 0 |
| make_derivatives.py termina sem erro | OK | codigo de saida 0 |
| validation_report.csv existe e nao tem MISMATCH | OK | 84 linhas, 0 MISMATCH |
| serie desconhecida listada no unknown_series_report.csv | OK |  |
| T1w, T2w e FLAIR com JSON em todas as 4 visitas | OK | 4 visitas x 3 imagens |
| nenhum campo identificador nos JSON de bids/ (incluindo sourcedata/conversion) | OK | 0 encontrados |
| nenhum identificador falso em bids/ (nomes de arquivo e textos) | OK | 14 termos procurados |
| datas de exame ausentes de bids/ e guardadas em sourcedata/session_map.tsv | OK | ok |
| DICOMs originais intactos (hash identico) | OK |  |
| segunda rodada (--only-new) nao reconverte nada | OK |  |
| make_bids.py de novo deixa bids/sub-* identico | OK |  |
| CBR na mesma maquina: CBR-901 e CBR-901.2 viram sub-CBR901 ses-1 e ses-2 | OK |  |
| nenhum arquivo de um estudo dentro do BIDS do outro | OK |  |
| pipeline.py manda cada CD ao seu estudo pelo codigo | OK | CBR NEUROCOVID |
| export_openneuro.py (checagens pre-envio) sem problema | OK | codigo 0 |
| validador BIDS oficial: zero erros | OK | 0 erros []; 197 avisos ['JSON_KEY_RECOMMENDED', 'NO_AUTHORS', 'SIDECAR_KEY_RECOMMENDED', 'TOO_FEW_AUTHORS'] |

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
 "n_avisos": 197,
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
sourcedata/asl/README
sourcedata/asl/sub-BRA001/ses-1/perf/sub-BRA001_ses-1_acq-pasl_inv-1800_asl.json
sourcedata/asl/sub-BRA001/ses-1/perf/sub-BRA001_ses-1_acq-pasl_inv-1800_asl.nii.gz
sourcedata/asl/sub-BRA001/ses-1/perf/sub-BRA001_ses-1_acq-pasl_inv-1800_aslcontext.tsv
sourcedata/asl/sub-BRA001/ses-2/perf/sub-BRA001_ses-2_acq-pasl_inv-1800_asl.json
sourcedata/asl/sub-BRA001/ses-2/perf/sub-BRA001_ses-2_acq-pasl_inv-1800_asl.nii.gz
sourcedata/asl/sub-BRA001/ses-2/perf/sub-BRA001_ses-2_acq-pasl_inv-1800_aslcontext.tsv
sourcedata/asl/sub-BRA002/ses-1/perf/sub-BRA002_ses-1_acq-pasl_inv-1800_asl.json
sourcedata/asl/sub-BRA002/ses-1/perf/sub-BRA002_ses-1_acq-pasl_inv-1800_asl.nii.gz
sourcedata/asl/sub-BRA002/ses-1/perf/sub-BRA002_ses-1_acq-pasl_inv-1800_aslcontext.tsv
sourcedata/asl/sub-BRA002/ses-2/perf/sub-BRA002_ses-2_acq-pasl_inv-1800_asl.json
sourcedata/asl/sub-BRA002/ses-2/perf/sub-BRA002_ses-2_acq-pasl_inv-1800_asl.nii.gz
sourcedata/asl/sub-BRA002/ses-2/perf/sub-BRA002_ses-2_acq-pasl_inv-1800_aslcontext.tsv
sourcedata/fmap/README
sourcedata/fmap/sub-BRA001/ses-1/fmap/sub-BRA001_ses-1_acq-grefieldmapping_phase.json
sourcedata/fmap/sub-BRA001/ses-1/fmap/sub-BRA001_ses-1_acq-grefieldmapping_phase.nii.gz
sourcedata/fmap/sub-BRA001/ses-2/fmap/sub-BRA001_ses-2_acq-grefieldmapping_phase.json
sourcedata/fmap/sub-BRA001/ses-2/fmap/sub-BRA001_ses-2_acq-grefieldmapping_phase.nii.gz
sourcedata/fmap/sub-BRA002/ses-1/fmap/sub-BRA002_ses-1_acq-grefieldmapping_phase.json
sourcedata/fmap/sub-BRA002/ses-1/fmap/sub-BRA002_ses-1_acq-grefieldmapping_phase.nii.gz
sourcedata/fmap/sub-BRA002/ses-2/fmap/sub-BRA002_ses-2_acq-grefieldmapping_phase.json
sourcedata/fmap/sub-BRA002/ses-2/fmap/sub-BRA002_ses-2_acq-grefieldmapping_phase.nii.gz
sourcedata/unknown/README
sourcedata/unknown/sub-BRA001/ses-1/sub-BRA001_ses-1_series7_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-BRA001/ses-1/sub-BRA001_ses-1_series7_zzq_sequencia_misteriosa.nii.gz
sourcedata/unknown/sub-BRA001/ses-2/sub-BRA001_ses-2_series7_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-BRA001/ses-2/sub-BRA001_ses-2_series7_zzq_sequencia_misteriosa.nii.gz
sourcedata/unknown/sub-BRA002/ses-1/sub-BRA002_ses-1_series7_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-BRA002/ses-1/sub-BRA002_ses-1_series7_zzq_sequencia_misteriosa.nii.gz
sourcedata/unknown/sub-BRA002/ses-2/sub-BRA002_ses-2_series7_zzq_sequencia_misteriosa.json
sourcedata/unknown/sub-BRA002/ses-2/sub-BRA002_ses-2_series7_zzq_sequencia_misteriosa.nii.gz
sub-BRA001/ses-1/anat/sub-BRA001_ses-1_acq-t1mpragesagp2iso_T1w.json
sub-BRA001/ses-1/anat/sub-BRA001_ses-1_acq-t1mpragesagp2iso_T1w.nii.gz
sub-BRA001/ses-1/anat/sub-BRA001_ses-1_acq-t2spacedafl3sag_FLAIR.json
sub-BRA001/ses-1/anat/sub-BRA001_ses-1_acq-t2spacedafl3sag_FLAIR.nii.gz
sub-BRA001/ses-1/anat/sub-BRA001_ses-1_acq-t2spacesagp2iso_T2w.json
sub-BRA001/ses-1/anat/sub-BRA001_ses-1_acq-t2spacesagp2iso_T2w.nii.gz
sub-BRA001/ses-2/anat/sub-BRA001_ses-2_acq-t1mpragesagp2iso_T1w.json
sub-BRA001/ses-2/anat/sub-BRA001_ses-2_acq-t1mpragesagp2iso_T1w.nii.gz
sub-BRA001/ses-2/anat/sub-BRA001_ses-2_acq-t2spacedafl3sag_FLAIR.json
sub-BRA001/ses-2/anat/sub-BRA001_ses-2_acq-t2spacedafl3sag_FLAIR.nii.gz
sub-BRA001/ses-2/anat/sub-BRA001_ses-2_acq-t2spacesagp2iso_T2w.json
sub-BRA001/ses-2/anat/sub-BRA001_ses-2_acq-t2spacesagp2iso_T2w.nii.gz
sub-BRA001/sub-BRA001_sessions.tsv
sub-BRA002/ses-1/anat/sub-BRA002_ses-1_acq-t1mpragesagp2iso_T1w.json
sub-BRA002/ses-1/anat/sub-BRA002_ses-1_acq-t1mpragesagp2iso_T1w.nii.gz
sub-BRA002/ses-1/anat/sub-BRA002_ses-1_acq-t2spacedafl3sag_FLAIR.json
sub-BRA002/ses-1/anat/sub-BRA002_ses-1_acq-t2spacedafl3sag_FLAIR.nii.gz
sub-BRA002/ses-1/anat/sub-BRA002_ses-1_acq-t2spacesagp2iso_T2w.json
sub-BRA002/ses-1/anat/sub-BRA002_ses-1_acq-t2spacesagp2iso_T2w.nii.gz
sub-BRA002/ses-2/anat/sub-BRA002_ses-2_acq-t1mpragesagp2iso_T1w.json
sub-BRA002/ses-2/anat/sub-BRA002_ses-2_acq-t1mpragesagp2iso_T1w.nii.gz
sub-BRA002/ses-2/anat/sub-BRA002_ses-2_acq-t2spacedafl3sag_FLAIR.json
sub-BRA002/ses-2/anat/sub-BRA002_ses-2_acq-t2spacedafl3sag_FLAIR.nii.gz
sub-BRA002/ses-2/anat/sub-BRA002_ses-2_acq-t2spacesagp2iso_T2w.json
sub-BRA002/ses-2/anat/sub-BRA002_ses-2_acq-t2spacesagp2iso_T2w.nii.gz
sub-BRA002/sub-BRA002_sessions.tsv
```
