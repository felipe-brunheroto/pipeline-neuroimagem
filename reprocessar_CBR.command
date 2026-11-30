#!/bin/bash
# =============================================================================
#  reprocessar_CBR.command  -  reprocessa TODO o FreeSurfer do CBR (duplo clique)
#
#  No Mac Mini: duplo clique neste arquivo (se o macOS bloquear: Ajustes do
#  Sistema > Privacidade e Seguranca > "Abrir Mesmo Assim"). Ele faz sozinho,
#  parando com uma mensagem clara se algo estiver estranho:
#    1. acha o pipeline neste Mac;
#    2. atualiza o codigo: do pipeline.bundle que vem junto (sem login no
#       GitHub) ou, se nao houver, do GitHub;
#    3. carrega o FreeSurfer 8.2.0;
#    4. confere que nada pesado esta rodando (FreeSurfer, batch, lote da Giovanna);
#    5. mostra o plano e pede SIM;
#    6. GUARDA (move, nao apaga) o FreeSurfer antigo do CBR em
#       projects/CBR/archive/reprocessamento_<data>/  (e o qc_status.tsv);
#    7. abre duas janelas: o processamento e o quadro de progresso, que avisa
#       com som e uma janela quando terminar ("Avise a Giovanna").
#  Rodar de novo e seguro: se o antigo ja foi guardado, so retoma.
#
#  Variaveis para os testes (nao use no dia a dia): REPROC_REPO, REPROC_PYTHON,
#  REPROC_FS_HOME, REPROC_SKIP_UPDATE=1, REPROC_NO_WINDOWS=1,
#  REPROC_BATCH_ARGS, PIPELINE_PROJECTS_DIR.  Bash 3.2 (macOS).
# =============================================================================

PROJ=CBR
PKG_DIR="$(cd "$(dirname "$0")" && pwd)"
FS_HOME_WANTED="${REPROC_FS_HOME:-/Applications/freesurfer/8.2.0}"
GIOVANNA_LOCK="$HOME/COGAGING/logs_recon-all_8.2.0/.lote_em_execucao"

titulo() { echo ""; echo "---- $* ----"; }
ok()     { echo "  OK  $*"; }
fim() {
    echo ""
    if [ -t 0 ]; then read -r -p "Aperte ENTER para fechar esta janela. " _; fi
}
pare() {
    echo ""
    echo "  PAROU: $*"
    echo "  Nada foi mudado a partir deste ponto. Mande uma foto desta janela."
    fim
    exit 1
}

echo "=============================================================="
echo " Reprocessamento do FreeSurfer do CBR  ($(date '+%d/%m/%Y %H:%M'))"
echo "=============================================================="

# ---- 1. achar o pipeline ----------------------------------------------------
titulo "1/7  Achar o pipeline neste Mac"
if [ -n "${REPROC_REPO:-}" ]; then
    REPO="$REPROC_REPO"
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
        echo "  Achei mais de um pipeline:"
        printf '%s' "$CANDS" | nl -w3 -s'. '
        read -r -p "  Numero do que processa o CBR: " ESC
        REPO=$(printf '%s' "$CANDS" | sed -n "${ESC}p")
        [ -n "$REPO" ] || pare "escolha invalida."
    else
        REPO=$(printf '%s' "$CANDS" | head -1)
    fi
fi
cd "$REPO" || pare "nao consegui entrar em $REPO"
PROJECTS="${PIPELINE_PROJECTS_DIR:-$REPO/projects}"
P="$PROJECTS/$PROJ"
[ -d "$P/bids" ] || pare "nao achei os dados do CBR em $P/bids"
ok "pipeline: $REPO"
ok "dados do CBR: $P"

LOGDIR="$P/logs/reprocessamento"
mkdir -p "$LOGDIR" || pare "nao consegui criar $LOGDIR"
LOG="$LOGDIR/reprocessar_$(date +%Y%m%d_%H%M%S).log"
exec > >(tee -a "$LOG") 2>&1

# ---- 2. atualizar o codigo ---------------------------------------------------
titulo "2/7  Atualizar o codigo"
if [ "${REPROC_SKIP_UPDATE:-0}" = 1 ]; then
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
for f in code/run_batch.py code/heavy_lock.py code/progresso.py; do
    [ -f "$f" ] || pare "falta $f no pipeline (codigo antigo?)."
done

# Python: o mesmo do start.command (.venv), senao um python3 >= 3.10
if [ -n "${REPROC_PYTHON:-}" ]; then
    PYV="$REPROC_PYTHON"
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

# ---- 3. FreeSurfer -------------------------------------------------------------
titulo "3/7  FreeSurfer"
[ -f "$FS_HOME_WANTED/SetUpFreeSurfer.sh" ] || pare "FreeSurfer nao encontrado em $FS_HOME_WANTED"
export FREESURFER_HOME="$FS_HOME_WANTED"
# shellcheck disable=SC1091
source "$FREESURFER_HOME/SetUpFreeSurfer.sh" >/dev/null 2>&1
command -v recon-all >/dev/null 2>&1 || pare "recon-all nao ficou disponivel."
ok "$(cat "$FREESURFER_HOME/build-stamp.txt" 2>/dev/null || echo "$FREESURFER_HOME")"

# ---- 4. nada pesado rodando ----------------------------------------------------
titulo "4/7  Conferir que nada pesado esta rodando"
RODANDO=$(pgrep -fl 'recon-all|run_samseg|mri_synthseg' 2>/dev/null | grep -v pgrep)
[ -z "$RODANDO" ] || { echo "$RODANDO" | sed 's/^/    /'; pare "ha FreeSurfer rodando neste Mac (acima)."; }
"$PYV" -c "import sys; sys.path.insert(0, 'code'); import batch_lock; \
sys.exit(1 if batch_lock.is_held('$PROJECTS/.batch.lock') else 0)" \
    || pare "o batch do pipeline esta rodando agora."
"$PYV" code/heavy_lock.py busy && pare "uma analise pesada do pipeline esta rodando (heavy_lock)."
[ -d "$GIOVANNA_LOCK" ] && pare "o lote da Giovanna esta rodando ($GIOVANNA_LOCK)."
ok "nada rodando"

PLANO=$("$PYV" code/run_batch.py --project "$PROJ" --dry-run ${REPROC_BATCH_ARGS:-} 2>&1)
if [ $? -ne 0 ] || echo "$PLANO" | grep -q "WOULD REFUSE"; then
    echo "$PLANO" | grep -E "WOULD REFUSE|ERROR" | sed 's/^/    /'
    pare "o batch se recusaria a rodar (acima)."
fi
ok "o batch pode rodar"

# ---- 5. plano e confirmacao ---------------------------------------------------
FS_DIR="$P/bids/derivatives/freesurfer"
QC_FILE="$P/bids/derivatives/qc/qc_status.tsv"
JA_GUARDADO=$(ls -d "$P"/archive/reprocessamento_*/freesurfer_antes 2>/dev/null | tail -1)
titulo "5/7  O que vai acontecer"
if [ -n "$JA_GUARDADO" ]; then
    MODO=retomar
    echo "  O FreeSurfer antigo ja foi guardado antes em:"
    echo "     $JA_GUARDADO"
    echo "  Vou so RETOMAR o reprocessamento de onde parou."
elif [ -d "$FS_DIR" ]; then
    MODO=guardar
    ARQ="$P/archive/reprocessamento_$(date +%Y%m%d)"
    N_ANT=$(ls -d "$FS_DIR"/sub-* 2>/dev/null | wc -l | tr -d ' ')
    echo "  1. GUARDAR (mover, sem apagar) o FreeSurfer antigo do CBR ($N_ANT pastas)"
    echo "     e o qc_status.tsv em:  $ARQ"
    echo "  2. Reprocessar TODO o CBR do zero, um recon-all por vez."
else
    MODO=novo
    echo "  Nao ha FreeSurfer antigo do CBR: vou processar tudo do zero."
fi
echo "  Depois abro duas janelas: o processamento e o quadro de progresso."
echo "  Leva cerca de um dia e meio. Nao encerre a sessao deste Mac (bloquear pode)."
echo ""
read -r -p "  Digite SIM e aperte ENTER para comecar (qualquer outra coisa cancela): " RESP
case "$RESP" in SIM|sim|Sim) ;; *) echo "  Cancelado. Nada foi mudado."; fim; exit 0 ;; esac

# ---- 6. guardar o antigo ---------------------------------------------------------
titulo "6/7  Guardar o FreeSurfer antigo"
if [ "$MODO" = guardar ]; then
    [ -e "$ARQ/freesurfer_antes" ] && pare "$ARQ/freesurfer_antes ja existe."
    mkdir -p "$ARQ" || pare "nao consegui criar $ARQ"
    mv "$FS_DIR" "$ARQ/freesurfer_antes" || pare "nao consegui mover $FS_DIR"
    [ -f "$QC_FILE" ] && { mv "$QC_FILE" "$ARQ/" || pare "nao consegui mover o qc_status.tsv"; }
    [ -f "$P/logs/batch/state.json" ] && cp "$P/logs/batch/state.json" "$ARQ/"
    chmod -R a-w "$ARQ/freesurfer_antes"
    ok "guardado em $ARQ (protegido contra escrita)"
else
    ok "nada a guardar ($MODO)"
fi
PLANO=$("$PYV" code/run_batch.py --project "$PROJ" --dry-run ${REPROC_BATCH_ARGS:-} 2>&1)
RECON=$(echo "$PLANO" | grep -E '^ +recon ' | head -1 | sed 's/^ *//')
ok "plano do batch: ${RECON:-recon (sem linha no plano)}"

# ---- 7. abrir as duas janelas ----------------------------------------------------
titulo "7/7  Comecar"
q() { printf '%q' "$1"; }
JP="$LOGDIR/janela_processamento.command"
JV="$LOGDIR/janela_progresso.command"
cat > "$JP" <<EOF
#!/bin/bash
cd $(q "$REPO") || exit 1
export FREESURFER_HOME=$(q "$FREESURFER_HOME")
source "\$FREESURFER_HOME/SetUpFreeSurfer.sh" >/dev/null 2>&1
echo "CBR: PROCESSAMENTO - nao feche esta janela"
$(q "$PYV") code/run_batch.py --project $PROJ --retry-failed --jobs 1 ${REPROC_BATCH_ARGS:-}
echo ""; echo "O batch terminou. Pode fechar esta janela."
EOF
cat > "$JV" <<EOF
#!/bin/bash
cd $(q "$REPO") || exit 1
$(q "$PYV") code/progresso.py --project $PROJ --avisar
EOF
chmod +x "$JP" "$JV"
if [ "${REPROC_NO_WINDOWS:-0}" = 1 ]; then
    ok "(teste) abriria: $JP"
    ok "(teste) abriria: $JV"
else
    open "$JP" || pare "nao consegui abrir a janela do processamento ($JP)"
    sleep 5
    open "$JV" || echo "  (nao abri o quadro; rode: $PYV code/progresso.py --project $PROJ --avisar)"
    ok "janelas abertas"
fi

echo ""
echo "=============================================================="
echo " PRONTO. O CBR esta sendo reprocessado."
echo "  - Janela 'PROCESSAMENTO': nao feche."
echo "  - Janela do quadro: mostra o progresso e, no fim, toca um som e abre"
echo "    'CBR: TERMINOU - Avise a Giovanna' (e deixa CBR_TERMINOU.txt na Mesa)."
echo "  - Pode bloquear a tela; NAO encerre a sessao."
echo "  Registro desta janela: $LOG"
echo "=============================================================="
fim
