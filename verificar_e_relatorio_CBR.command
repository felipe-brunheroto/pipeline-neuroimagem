#!/bin/bash
# =============================================================================
#  verificar_e_relatorio_CBR.command  -  confere o FreeSurfer do CBR e gera o
#  relatorio de analise. Duplo clique; nada para digitar.
#
#  No Mac Mini: duplo clique neste arquivo (se o macOS bloquear: Ajustes do
#  Sistema > Privacidade e Seguranca > "Abrir Mesmo Assim"). NADA e
#  reprocessado: so le o que o FreeSurfer ja fez. Ele:
#    1. acha o pipeline neste Mac;
#    2. atualiza o codigo (do pipeline.bundle que vem junto; sem login);
#    3. carrega o FreeSurfer 8.2.0 e confere que o CBR nao esta processando;
#    4. pergunta, numa janela com botoes, se pode comecar;
#    5. refaz as tabelas do FreeSurfer (cross/ e long/ separadas);
#    6. confere cada rodada do FreeSurfer e as tabelas (verificacao automatica);
#    7. gera o relatorio (uma primeira versao ja vai para a Mesa; se a Mesa
#       for sincronizada com a nuvem, ele fica so na pasta do pipeline);
#    8. mede a qualidade de intensidade (qc_intensity.py, 1 a 2 horas; fica
#       para depois se um batch do pipeline estiver rodando);
#    9. refaz o relatorio com essa medida, poe na Mesa e abre.
#  No fim: um resumo para FOTOGRAFAR (so codigos de estudo) e um aviso sonoro.
#  Rodar de novo e seguro: tudo e refeito, nada do FreeSurfer e mudado.
#
#  Variaveis para os testes (nao use no dia a dia): VERIF_REPO, VERIF_PYTHON,
#  VERIF_FSPYTHON, VERIF_FS_HOME, VERIF_SKIP_UPDATE=1, VERIF_NO_DIALOGS=1
#  (responde "Iniciar"), VERIF_ANSWER (outra resposta), VERIF_DESKTOP,
#  VERIF_DESKTOP_CLOUD=0|1 (Mesa na nuvem ou nao), VERIF_NO_OPEN=1,
#  VERIF_SKIP_QC=1, PIPELINE_PROJECTS_DIR.  Bash 3.2 (macOS).
# =============================================================================

PROJ=CBR
PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
FS_HOME_WANTED="${VERIF_FS_HOME:-/Applications/freesurfer/8.2.0}"
GIOVANNA_LOCK="$HOME/COGAGING/logs_recon-all_8.2.0/.lote_em_execucao"
DESKTOP="${VERIF_DESKTOP:-$HOME/Desktop}"
STAMP=$(date +%Y%m%d-%H%M)

titulo() { echo ""; echo "---- $* ----"; }
ok()     { echo "  OK  $*"; }
aviso()  { echo "  ATENCAO  $*"; }
fim()    { echo ""; echo "  Pode fechar esta janela."; }
pare() {
    echo ""
    echo "  PAROU: $*"
    echo "  Nada do FreeSurfer foi mudado. Mande uma foto desta janela."
    fim
    exit 1
}

# Janela com dois botoes; imprime o botao clicado (vazio se a janela falhar).
dialogo() {
    if [ "${VERIF_NO_DIALOGS:-0}" = 1 ]; then echo "${VERIF_ANSWER:-$3}"; return 0; fi
    osascript - "$1" "$2" "$3" 2>/dev/null <<'OSA'
on run argv
    try
        set r to display dialog (item 1 of argv) buttons {item 2 of argv, item 3 of argv} default button (item 3 of argv) with title "CBR - verificacao e relatorio" with icon note
        return button returned of r
    on error number -128
        return item 2 of argv
    end try
end run
OSA
}

# Lista para escolher com o mouse; imprime o item escolhido (vazio se cancelar).
escolher() {
    if [ "${VERIF_NO_DIALOGS:-0}" = 1 ]; then echo "$2"; return 0; fi
    osascript - "$@" 2>/dev/null <<'OSA'
on run argv
    set r to choose from list (rest of argv) with prompt (item 1 of argv) with title "CBR"
    if r is false then return ""
    return item 1 of r
end run
OSA
}

# Som e aviso do macOS no fim (nao segura a janela).
avisar() {
    [ "${VERIF_NO_DIALOGS:-0}" = 1 ] && return 0
    afplay /System/Library/Sounds/Glass.aiff >/dev/null 2>&1 &
    osascript - "$1" >/dev/null 2>&1 <<'OSA' &
on run argv
    display dialog (item 1 of argv) buttons {"OK"} default button "OK" with title "CBR - verificacao e relatorio" with icon note
end run
OSA
}

# A Mesa sincronizada com a nuvem (iCloud "Mesa e Documentos", OneDrive...)
# mandaria as tabelas para fora deste Mac: nesse caso nada vai para a Mesa.
mesa_na_nuvem() {
    case "${VERIF_DESKTOP_CLOUD:-}" in 1) return 0 ;; 0) return 1 ;; esac
    case "$(cd "$DESKTOP" 2>/dev/null && pwd -P)" in
        *"/Library/Mobile Documents/"*|*"/Library/CloudStorage/"*) return 0 ;;
    esac
    [ "$(defaults read com.apple.finder FXICloudDriveDesktop 2>/dev/null)" = 1 ] && return 0
    [ -d "$HOME/Library/Mobile Documents/com~apple~CloudDocs/Desktop" ] && return 0
    return 1
}

echo "=============================================================="
echo " Verificacao do FreeSurfer e relatorio do CBR  ($(date '+%d/%m/%Y %H:%M'))"
echo " Nada e reprocessado: so le o que o FreeSurfer ja fez."
echo "=============================================================="

# ---- 1. achar o pipeline ----------------------------------------------------
titulo "1/9  Achar o pipeline neste Mac"
if [ -n "${VERIF_REPO:-}" ]; then
    REPO="$VERIF_REPO"
elif [ -f "$PKG_DIR/code/run_batch.py" ]; then
    REPO="$PKG_DIR"
else
    CANDS=""
    while IFS= read -r f; do
        r="${f%/projects/CBR/project.json}"
        case "$r" in */archive/*|*/.Trash/*) continue ;; esac
        [ -d "$r/.git" ] && [ -f "$r/code/run_batch.py" ] && CANDS="$CANDS$r
"
    done <<EOF
$(find "$HOME" -maxdepth 5 -path '*/projects/CBR/project.json' 2>/dev/null)
EOF
    N=$(printf '%s' "$CANDS" | grep -c .)
    if [ "$N" -eq 0 ]; then
        pare "nao achei o pipeline (uma pasta com code/run_batch.py e projects/CBR)."
    elif [ "$N" -gt 1 ]; then
        ITENS=()
        while IFS= read -r r; do [ -n "$r" ] && ITENS+=("$r"); done <<EOF
$CANDS
EOF
        REPO=$(escolher "Achei mais de um pipeline. Qual processa o CBR?" "${ITENS[@]}")
        [ -n "$REPO" ] || pare "nenhum pipeline escolhido."
    else
        REPO=$(printf '%s' "$CANDS" | head -1)
    fi
fi
cd "$REPO" || pare "nao consegui entrar em $REPO"
PROJECTS="${PIPELINE_PROJECTS_DIR:-$REPO/projects}"
P="$PROJECTS/$PROJ"
FS_DIR="$P/bids/derivatives/freesurfer"
[ -d "$FS_DIR" ] || pare "nao achei o FreeSurfer do CBR em $FS_DIR"
ok "pipeline: $REPO"
ok "FreeSurfer do CBR: $FS_DIR"

LOGDIR="$P/logs/verificacao"
mkdir -p "$LOGDIR" || pare "nao consegui criar $LOGDIR"
LOG="$LOGDIR/verificar_e_relatorio_$STAMP.log"
exec > >(tee -a "$LOG") 2>&1

# ---- 2. atualizar o codigo ---------------------------------------------------
titulo "2/9  Atualizar o codigo"
if [ "${VERIF_SKIP_UPDATE:-0}" = 1 ]; then
    ok "(teste: atualizacao pulada)"
else
    [ -d .git ] || pare "$REPO nao e um clone do git; nao sei atualizar."
    RAMO=$(git rev-parse --abbrev-ref HEAD 2>/dev/null)
    [ "$RAMO" = main ] || pare "o pipeline esta no ramo '$RAMO', nao no main."
    if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
        git status --short --untracked-files=no | sed 's/^/    /'
        pare "ha arquivos de codigo modificados neste Mac (acima)."
    fi
    ANTES=$(git rev-parse --short HEAD)
    if [ -f "$PKG_DIR/pipeline.bundle" ]; then
        git bundle verify -q "$PKG_DIR/pipeline.bundle" >/dev/null 2>&1 \
            || pare "o pipeline.bundle nao confere com este clone."
        git fetch -q "$PKG_DIR/pipeline.bundle" \
            "+refs/remotes/origin/main:refs/remotes/origin/main" \
            || pare "nao consegui ler o pipeline.bundle."
        DE="pacote (pipeline.bundle)"
    elif GIT_TERMINAL_PROMPT=0 git fetch -q origin </dev/null 2>/dev/null; then
        DE="GitHub"
    else
        pare "sem pipeline.bundle ao lado deste arquivo e sem acesso ao GitHub."
    fi
    git merge -q --ff-only refs/remotes/origin/main 2>/dev/null \
        || pare "o codigo deste Mac tem mudancas proprias; nao da para atualizar sozinho."
    ok "codigo de $DE: $ANTES -> $(git rev-parse --short HEAD)"
fi
for f in code/verificar_freesurfer.py code/relatorio_analise.py code/extract_fs_stats.py \
         code/qc_intensity.py code/batch_lock.py code/heavy_lock.py; do
    [ -f "$f" ] || pare "falta $f no pipeline (codigo antigo?)."
done

# Python: o mesmo do start.command (.venv), senao um python3 >= 3.10
if [ -n "${VERIF_PYTHON:-}" ]; then
    PYV="$VERIF_PYTHON"
elif [ -x .venv/bin/python ]; then
    PYV="$REPO/.venv/bin/python"
else
    PYV=""
    for c in python3.13 python3.12 python3.11 python3.10 /opt/homebrew/bin/python3 \
             /usr/local/bin/python3 python3; do
        if command -v "$c" >/dev/null 2>&1 &&
           "$c" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
            PYV="$(command -v "$c")"; break
        fi
    done
    [ -n "$PYV" ] || pare "nao achei Python 3.10 ou mais novo."
fi
ok "python: $PYV"

# ---- 3. FreeSurfer e maquina -----------------------------------------------------
titulo "3/9  FreeSurfer e o que esta rodando"
FS_OK=0
if [ -f "$FS_HOME_WANTED/SetUpFreeSurfer.sh" ]; then
    export FREESURFER_HOME="$FS_HOME_WANTED"
    # shellcheck disable=SC1091
    source "$FREESURFER_HOME/SetUpFreeSurfer.sh" >/dev/null 2>&1
    if command -v asegstats2table >/dev/null 2>&1; then
        FS_OK=1
        ok "$(cat "$FREESURFER_HOME/build-stamp.txt" 2>/dev/null || echo "$FREESURFER_HOME")"
    fi
fi
[ "$FS_OK" = 1 ] || aviso "FreeSurfer nao encontrado em $FS_HOME_WANTED: sem tabelas novas e sem QC de intensidade (o resto roda)."

HOLDER=$("$PYV" -c "import sys, json; sys.path.insert(0, 'code'); import batch_lock; \
p = sys.argv[1]; print((batch_lock.holder(p) or {}).get('project', '?') \
if batch_lock.is_held(p) else '')" "$PROJECTS/.batch.lock" 2>/dev/null)
case "$HOLDER" in
    "") ok "nenhum batch rodando" ;;
    "$PROJ"|"?") pare "o processamento do CBR (batch) esta rodando agora: rode este arquivo quando ele terminar." ;;
    *) aviso "um batch de $HOLDER esta rodando: o QC de intensidade fica para depois (o resto roda)." ;;
esac
CBR_RODANDO=$(ls "$FS_DIR"/*/scripts/IsRunning.* 2>/dev/null | head -3)
if [ -n "$CBR_RODANDO" ]; then
    # um marcador pode ter sobrado de uma rodada interrompida: a verificacao
    # diz quais estao vivos; aqui so se para se houver recon-all do CBR vivo
    if pgrep -f "recon-all.*sub-$PROJ" >/dev/null 2>&1; then
        pare "o FreeSurfer do CBR esta rodando agora: rode este arquivo quando terminar."
    fi
fi
# Outra analise pesada (o lote da Giovanna, outro recon-all) nao impede nada:
# aqui so se le e mede, sem SynthSeg (cerca de 200 MB de memoria, 1 nucleo).
OCUPADO=""
OUTRO=$(pgrep -fl 'recon-all|run_samseg|mri_synthseg' 2>/dev/null | grep -v pgrep | head -3)
[ -n "$OUTRO" ] && OCUPADO="ha outra analise do FreeSurfer rodando neste Mac"
"$PYV" code/heavy_lock.py busy >/dev/null 2>&1 && OCUPADO="uma analise pesada do pipeline esta rodando"
[ -d "$GIOVANNA_LOCK" ] && OCUPADO="o lote da Giovanna esta rodando"
if [ -n "$OCUPADO" ]; then
    ok "$OCUPADO; tudo bem: esta verificacao e leve e roda junto"
elif [ -z "$HOLDER" ]; then
    ok "maquina livre"
fi

REL="$P/relatorios/$STAMP"
DESK_DIR="$DESKTOP/CBR_relatorio_$STAMP"
if mesa_na_nuvem; then
    NUVEM=1; ONDE="$REL"; ONDE_TXT="$REL"
    DESTINO_TXT="gerar o relatorio (fica na pasta do pipeline: a Mesa deste Mac vai para a nuvem)"
    aviso "a Mesa deste Mac e sincronizada com a nuvem: o relatorio NAO vai para la;"
    echo "         fica em $REL (abre no Finder no fim)."
else
    NUVEM=0; ONDE="$DESK_DIR"; ONDE_TXT="Mesa > $(basename "$DESK_DIR")"
    DESTINO_TXT="gerar o relatorio e coloca-lo na Mesa"
fi

# ---- 4. confirmacao (botoes) -------------------------------------------------------
titulo "4/9  Confirmacao"
QC_TXT="medir a qualidade de intensidade (1 a 2 horas)"
[ "$FS_OK" = 1 ] || QC_TXT="(sem QC de intensidade: FreeSurfer nao encontrado)"
[ -n "$HOLDER" ] && QC_TXT="(sem QC de intensidade agora: um batch de $HOLDER esta rodando)"
[ "${VERIF_SKIP_QC:-0}" = 1 ] && QC_TXT="(teste: sem QC de intensidade)"
TABELAS_TXT="refazer as tabelas do FreeSurfer (cross e long separadas)"
[ "$FS_OK" = 1 ] || TABELAS_TXT="(sem tabelas novas: FreeSurfer nao encontrado)"
RESP=$(dialogo "Verificar o FreeSurfer do CBR e gerar o relatorio.

NADA sera reprocessado. Vou:
 1. $TABELAS_TXT;
 2. conferir cada rodada do FreeSurfer e as tabelas;
 3. $QC_TXT;
 4. $DESTINO_TXT.

Pode usar o Mac enquanto isso." "Cancelar" "Iniciar")
case "$RESP" in
    Iniciar) ok "confirmado" ;;
    "") pare "a janela de confirmacao nao abriu (rode com o Mac desbloqueado)." ;;
    *) echo "  Cancelado. Nada foi mudado."; fim; exit 0 ;;
esac

mkdir -p "$REL" || pare "nao consegui criar $REL"

# ---- 5. tabelas ---------------------------------------------------------------------
titulo "5/9  Tabelas do FreeSurfer"
TAB_RC=skip
if [ "$FS_OK" = 1 ]; then
    "$PYV" code/extract_fs_stats.py --project "$PROJ" --subjects-dir "$FS_DIR" \
        --output-dir "$FS_DIR/stats" > "$LOGDIR/tabelas_$STAMP.log" 2>&1
    TAB_RC=$?
    grep -E "^ (cross|long):|\[warn\]|antigas|ok with --all-segs|DONE|ERROR" \
        "$LOGDIR/tabelas_$STAMP.log" | sed -E 's/(session\(s\)):.*/\1/; s/ written to:$/ written/; s/^/    /' \
        | cut -c1-160
    if [ "$TAB_RC" = 0 ]; then ok "tabelas refeitas"; else aviso "alguma tabela falhou (detalhes: $LOGDIR/tabelas_$STAMP.log)"; fi
else
    aviso "pulado (sem FreeSurfer)"
fi

# ---- 6. verificacao ---------------------------------------------------------------------
titulo "6/9  Conferir cada rodada do FreeSurfer"
"$PYV" code/verificar_freesurfer.py --project "$PROJ" > "$REL/verificacao.txt" 2>&1 \
    || pare "a verificacao falhou (veja $REL/verificacao.txt)."
sed 's/^/  /' "$REL/verificacao.txt"

copiar() {   # o relatorio e os numeros (so codigos de estudo) para a Mesa
    mkdir -p "$REL/tabelas_freesurfer" "$REL/qc_intensidade"
    for g in cross long; do
        [ -d "$FS_DIR/stats/$g" ] && cp -R "$FS_DIR/stats/$g" "$REL/tabelas_freesurfer/"
    done
    [ -f "$FS_DIR/stats/LEIA-ME.txt" ] && cp "$FS_DIR/stats/LEIA-ME.txt" "$REL/tabelas_freesurfer/"
    QI="$P/bids/derivatives/qc-intensidade/sessions.tsv"
    [ -f "$QI" ] && cp "$QI" "$REL/qc_intensidade/sessions.tsv"
    [ "$NUVEM" = 1 ] && return 0
    mkdir -p "$DESK_DIR" && cp -R "$REL/." "$DESK_DIR/" \
        || aviso "nao consegui copiar para a Mesa ($DESK_DIR)"
}

# ---- 7. relatorio (primeira versao) ---------------------------------------------------
titulo "7/9  Relatorio (primeira versao)"
"$PYV" code/relatorio_analise.py --project "$PROJ" --out "$REL" 2>&1 | sed 's/^/  /'
[ -f "$REL/relatorio_$PROJ.html" ] || pare "o relatorio nao foi gerado (veja $LOG)."
copiar
ok "relatorio: $ONDE_TXT"

# ---- 8. QC de intensidade -------------------------------------------------------------
titulo "8/9  Qualidade de intensidade (qc_intensity.py)"
QC_RC=skip
if [ "${VERIF_SKIP_QC:-0}" = 1 ]; then
    ok "(teste: pulado)"
elif [ "$FS_OK" != 1 ]; then
    aviso "pulado (sem FreeSurfer)"
elif [ -n "$HOLDER" ]; then
    aviso "pulado: um batch de $HOLDER esta rodando. Rode este arquivo de novo quando ele terminar."
else
    FSPY="${VERIF_FSPYTHON:-$FREESURFER_HOME/bin/fspython}"
    QCPY="$PYV"
    if [ -x "$FSPY" ] && PIPELINE_PROJECT="$PROJ" "$FSPY" -c "import sys; \
sys.path.insert(0, 'code'); import qc_intensity, nibabel, numpy" >/dev/null 2>&1; then
        QCPY="$FSPY"
    else
        aviso "sem o Python do FreeSurfer (fspython): a medida do campo N4 fica de fora."
    fi
    echo "  Leva de 1 a 2 horas. Pode usar o Mac (nao desligue; ele nao dorme enquanto isso)."
    ACORDADO=""      # o Mac nao entra em repouso durante a medida
    command -v caffeinate >/dev/null 2>&1 && ACORDADO="caffeinate -i"
    $ACORDADO "$QCPY" code/qc_intensity.py --project "$PROJ" --no-synthseg \
        > "$LOGDIR/qc_intensidade_$STAMP.log" 2>&1
    QC_RC=$?
    tail -3 "$LOGDIR/qc_intensidade_$STAMP.log" | sed 's/^/    /'
    case "$QC_RC" in
        0) ok "QC de intensidade feito" ;;
        3) aviso "um batch comecou a rodar: QC de intensidade nao feito agora." ;;
        *) aviso "o QC de intensidade falhou (detalhes: $LOGDIR/qc_intensidade_$STAMP.log)" ;;
    esac
fi

# ---- 9. relatorio final ----------------------------------------------------------------
titulo "9/9  Relatorio final"
if [ "$QC_RC" = 0 ]; then
    "$PYV" code/relatorio_analise.py --project "$PROJ" --out "$REL" 2>&1 | sed 's/^/  /'
    if [ "${PIPESTATUS[0]}" = 0 ]; then
        copiar
        ok "relatorio refeito com o QC de intensidade"
    else
        aviso "nao consegui refazer o relatorio; fica o da etapa 7 (veja acima)."
    fi
else
    ok "o relatorio da etapa 7 e o final"
fi
ABRIR="$ONDE/relatorio_$PROJ.pdf"
[ -f "$ABRIR" ] || ABRIR="$ONDE/relatorio_$PROJ.html"
if [ "${VERIF_NO_OPEN:-0}" != 1 ]; then
    open "$ONDE" >/dev/null 2>&1 || true            # a pasta, para o pendrive
    [ -f "$ABRIR" ] && { open "$ABRIR" >/dev/null 2>&1 || true; }
fi

QC_LINHA="nao feito"
QI="$P/bids/derivatives/qc-intensidade/sessions.tsv"
if [ "$QC_RC" = 0 ] && [ -f "$QI" ]; then
    QC_LINHA=$("$PYV" -c "import csv, sys
rows = list(csv.DictReader(open(sys.argv[1], encoding='utf-8'), delimiter='\t'))
falta = sum(1 for r in rows if r.get('not_measured'))
print(f'{len(rows)} sessoes medidas' + (f', {falta} com alguma medida faltando' if falta else ''))" "$QI" 2>/dev/null)
fi
case "$TAB_RC" in 0) TAB_LINHA="refeitas" ;; skip) TAB_LINHA="nao refeitas (sem FreeSurfer)" ;; *) TAB_LINHA="alguma falhou (ver log)" ;; esac

echo ""
echo "=============================================================="
echo " TERMINOU ($(date '+%d/%m/%Y %H:%M'))  -  FOTOGRAFE A PARTIR DAQUI"
echo "=============================================================="
sed 's/^/ /' "$REL/verificacao.txt" | grep -v "detalhes (com os valores)"
echo ""
echo "  tabelas do FreeSurfer : $TAB_LINHA"
echo "  QC de intensidade     : $QC_LINHA"
echo "  relatorio             : $ONDE_TXT"
echo "  (codigos de estudo apenas; levar so no pendrive criptografado)"
echo "=============================================================="
avisar "Terminou. O relatorio do CBR esta em: $ONDE_TXT (pasta aberta no Finder). Fotografe o resumo na janela do Terminal."
fim
