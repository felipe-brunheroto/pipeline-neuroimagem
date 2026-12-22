# Como a equipe trabalha neste repositório

## Um repositório só

Todo o código do pipeline, de todos os estudos, fica neste repositório. Não há
uma cópia para colaboração e outra para produção: as duas coisas são separadas
por ramos (branches) dentro do mesmo repositório. Duas cópias acabariam com
códigos diferentes, e a razão de ter um pipeline único é justamente que estudos
diferentes sejam processados com o mesmo código, as mesmas versões e os mesmos
parâmetros, para poderem ser comparados.

A separação fica assim. O ramo `main` é a versão estável, a única que o Mac de
processamento usa. Todo o resto (código novo, correções, documentação, estudo
novo) é feito num ramo próprio e só chega ao `main` por um pull request revisado.

## O que o Mac de processamento roda

O Mac de processamento tem um clone deste repositório no ramo `main`. Ele não
se atualiza sozinho:

1. O `start.command` busca o GitHub, mostra a lista de commits novos do `main` e
   só atualiza se alguém responder "y" (com `git pull --ff-only`). Com `--yes`,
   ele nunca atualiza.
2. O processamento noturno (`pipeline.py run`, ou `run_batch.py` de um estudo, agendado pelo
   `install_schedule.py`) roda o código que já está no clone e não busca nada no
   GitHub.
3. O `diagnostico.py` avisa quando há código novo esperando e quando alguém
   editou código direto no Mac (o que não deve acontecer: código editado ali não
   tem cópia e atrapalha a atualização).

Por isso, um merge no `main` não muda nada no Mac até alguém rodar o
`start.command` e aceitar a atualização. Mesmo assim, trate o `main` como se já
estivesse em uso: só entra nele o que foi revisado e testado.

## Como contribuir

```bash
git clone https://github.com/felipe-brunheroto/pipeline-neuroimagem.git
cd pipeline-neuroimagem
python3 -m pip install -r requirements.txt -r requirements-dev.txt
git checkout -b feat/descricao-curta          # ou fix/..., docs/...
# ... mudanças ...
python3 -m pytest tests -q                    # dados sintéticos; todos têm de passar
git status                                    # confira que não há dado nenhum
git push -u origin feat/descricao-curta
```

Depois, abra um pull request para o `main` no GitHub, descrevendo o que muda e
como foi testado. Outra pessoa revisa antes do merge. Uma mudança em código
compartilhado precisa manter `tests/test_cbr_unchanged.py` passando (as saídas
do CBR não podem mudar). Para mudanças na conversão, rode também
`python tests/conversao_ponta_a_ponta.py --validador`.

Um ramo por assunto, de vida curta. Se dois ramos mexem no mesmo arquivo, quem
fizer o merge por último resolve o conflito; vale combinar antes.

## Como um estudo novo entra

1. Num ramo novo, copie o modelo (por exemplo, `docs/conversao/modelo_neurocovid/`)
   para `projects/<NOME>/` e preencha o `project.json` (prefixo e padrão do código dos
   participantes) e, aos poucos, o `series_map.csv`. O guia
   `docs/conversao/GUIA_CONVERSAO_DICOM_BIDS.md` explica cada campo.
2. Rode o teste sintético e os testes do repositório.
3. Abra o pull request. Depois do merge e da próxima atualização do Mac, o
   estudo passa a ser processado pelo `pipeline.py run`, com as etapas ligadas
   em `steps`.

Até o merge, o estudo pode ser testado numa máquina local com dados sintéticos,
ou com dados reais só numa máquina autorizada a guardá-los.

## Propostas para decisão do responsável pelo repositório

As três propostas abaixo não estão aplicadas. Nenhuma muda como o pipeline
processa os dados.

**Marcar versões com tags.** Cada vez que o Mac for atualizado, marcar o commit
com uma tag de data, por exemplo:

```bash
git tag -a v2026.11.30 4c7a1a0 -m "Versão em uso no Mac de processamento"
git push origin v2026.11.30
```

Assim, cada análise pode citar a versão exata do pipeline que gerou os dados
(útil na seção de métodos de um artigo e para decidir se algo precisa ser
reprocessado). Um passo além, para depois: fazer o `start.command` oferecer a
última tag em vez do último commit do `main`. Isso exige mudar o
`start.command` e os testes dele, então fica para um pull request próprio.

**Proteger o `main` no GitHub** (Settings, Branches): exigir pull request para
mudar o `main`, impedir force-push e impedir apagar o ramo. Exigir aprovação de
outra pessoa só funciona quando houver pelo menos dois colaboradores com acesso
de escrita; antes disso, o próprio responsável ficaria bloqueado.

**Ramo de integração.** Um ramo `dev`, entre os ramos de trabalho e o `main`,
só compensa quando várias pessoas mudam código ao mesmo tempo e as mudanças
precisam ser testadas juntas antes de chegar ao Mac. Com o volume atual, ramos
curtos direto para o `main`, com revisão, são mais simples e suficientes.

## Regras que valem para todos

O código viaja; os dados não. Nenhum DICOM, NIfTI, tabela de participantes,
log ou relatório com dados de pacientes entra no git, nem por `git add -f`. O
`.gitignore` bloqueia as pastas de dados, mas a responsabilidade é de quem faz o
commit: confira `git status` antes de cada um. Os testes usam só dados
sintéticos. Assistentes de IA que trabalhem num clone seguem o `CLAUDE.md`, e,
numa máquina com dados de pacientes, sempre no modo que pede aprovação para cada
comando.
