"""
progresso.py
============

Quanto falta do FreeSurfer de um projeto, num quadro simples, e um aviso
quando terminar.

    python3 code/progresso.py --project CBR            # mostra o quadro uma vez
    python3 code/progresso.py --project CBR --avisar   # acompanha e avisa no fim

O quadro: barra de progresso (sessoes com recon-all.done / sessoes previstas:
cross, base e long), a SITUACAO (RODANDO, TERMINOU, TERMINOU COM PROBLEMAS,
TERMINOU COM FALHAS ou PAROU ANTES DE TERMINAR), o que esta rodando agora e ha
quanto tempo, as falhas e a previsao de termino (media das sessoes ja
terminadas x sessoes que faltam).

Quando tudo tem recon-all.done, o quadro so diz TERMINOU depois que o batch
deste projeto acabou (ele ainda faz as tabelas) e depois de conferir, com
verificar_freesurfer.py, que nenhuma rodada deixou sinal de erro e que o
resumo do batch (last_summary.tsv) diz OK. Senao: TERMINOU COM PROBLEMAS,
com as rodadas suspeitas e as etapas do batch que falharam.

Com --avisar, atualiza a cada --intervalo minutos (padrao 5) e, quando nada
mais estiver rodando:
  * abre uma janela com som no Mac (fica na tela ate alguem clicar OK);
  * grava  ~/Desktop/<PROJETO>_TERMINOU.txt  (ou _TERMINOU_COM_PROBLEMAS.txt,
    _PAROU.txt) com o quadro final.
O quadro tambem e gravado, a cada atualizacao, em
    /Users/Shared/pipeline-neuroimagem/status_<PROJETO>.txt
que qualquer conta do Mac le e que da para ver pelo SSH mesmo com o projeto
numa pasta protegida (Desktop/Documents):
    ssh macmini cat /Users/Shared/pipeline-neuroimagem/status_CBR.txt

So le as pastas do FreeSurfer. Mostra apenas codigos de estudo (sub-...).
"""

import argparse
import glob
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import paths
import batch_lock
import run_recon_long as rrl
import verificar_freesurfer as vf

BAR_WIDTH = 30


def status_dir():
    env = os.environ.get("PIPELINE_STATUS_DIR")
    if env:
        return env
    if sys.platform == "darwin":
        return "/Users/Shared/pipeline-neuroimagem"
    import tempfile
    return os.path.join(tempfile.gettempdir(), "pipeline-neuroimagem")


# ---------------------------------------------------------------------------
# o que esta previsto, o que terminou, o que roda
# ---------------------------------------------------------------------------

def expected_runs():
    """[(fs_id, etapa)] de todas as rodadas que o recon do projeto preve."""
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        tree = rrl.discover(str(paths.BIDS_ROOT))
        plan = rrl.build_plan(tree, str(paths.FREESURFER_DIR), "none", 1)
    return [(fs_subject, stage) for stage in ("cross", "base", "long")
            for _label, fs_subject, _cmd in plan[stage]]


def _pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (OSError, ValueError):
        return False
    return True


def running_since(folder):
    """datetime de inicio se o recon-all desta pasta esta rodando agora."""
    for marker in glob.glob(os.path.join(folder, "scripts", "IsRunning.*")):
        try:
            text = Path(marker).read_text(errors="replace")
        except OSError:
            continue
        m = re.search(r"PROCESSID\s+(\d+)", text)
        if m and not _pid_alive(int(m.group(1))):
            continue                      # sobra de uma rodada interrompida
        return datetime.fromtimestamp(os.path.getmtime(marker))
    return None


def runtime_hours(folder):
    """Duracao de um recon-all terminado, em horas (None se nao der para saber)."""
    scripts = os.path.join(folder, "scripts")
    for name, pattern in (("recon-all.done", r"^RUNTIME_HOURS\s+([\d.]+)"),
                          ("recon-all.log", r"recon-all-run-time-hours\s+([\d.]+)")):
        try:
            text = Path(scripts, name).read_text(errors="replace")
        except OSError:
            continue
        found = re.findall(pattern, text, re.MULTILINE)
        if found:
            return float(found[-1])
    try:                                   # macOS: criacao do log -> fim
        start = os.stat(os.path.join(scripts, "recon-all.log")).st_birthtime
        end = os.path.getmtime(os.path.join(scripts, "recon-all.done"))
        if end > start:
            return (end - start) / 3600
    except (OSError, AttributeError):
        pass
    return None


def snapshot():
    runs = expected_runs()
    fs_dir = str(paths.FREESURFER_DIR)
    done, running, failed, pending, hours = [], [], [], [], []
    for fs_subject, stage in runs:
        folder = os.path.join(fs_dir, fs_subject)
        since = running_since(folder)
        if rrl.recon_done(fs_dir, fs_subject):
            done.append(fs_subject)
            h = runtime_hours(folder)
            if h:
                hours.append(h)
        elif since:
            running.append((fs_subject, stage, since))
        elif os.path.isfile(os.path.join(folder, "scripts", "recon-all.error")):
            failed.append(fs_subject)
        else:
            pending.append(fs_subject)
    batch = our_batch_running()
    check = None
    if running or batch:
        state = "RODANDO"
    elif len(done) == len(runs) and runs:
        # recon-all.done is not the whole story: a run can leave it and still
        # report an error, and the batch can fail after the last run (tables).
        try:
            check = vf.verify(outliers=False, tables=False)
        except Exception as exc:                 # never lose the notice over it
            print(f"  (nao consegui conferir as rodadas: {exc})")
        state = "TERMINOU COM PROBLEMAS" if check and vf.problems(check) else "TERMINOU"
        if check and state != "TERMINOU":
            try:
                vf.write_tsv(check)
            except OSError:
                pass
    elif failed and not pending:
        state = "TERMINOU COM FALHAS"
    else:
        state = "PAROU ANTES DE TERMINAR"
    return {"runs": runs, "done": done, "running": running, "failed": failed,
            "pending": pending, "hours": hours, "batch": batch, "state": state,
            "check": check, "now": datetime.now()}


def our_batch_running():
    """True while a batch of THIS project holds the machine-wide lock (a batch
    of another study does not make this one 'running')."""
    lock = str(paths.BATCH_LOCK)
    if not batch_lock.is_held(lock):
        return False
    project = (batch_lock.holder(lock) or {}).get("project")
    return project in (None, "", paths.PROJECT_NAME)


# ---------------------------------------------------------------------------
# o quadro
# ---------------------------------------------------------------------------

def board(s):
    total, n = len(s["runs"]), len(s["done"])
    pct = 100 * n // total if total else 0
    fill = BAR_WIDTH * n // total if total else 0
    bar = "#" * fill + "-" * (BAR_WIDTH - fill)
    lines = ["=" * 56,
             f"  {paths.PROJECT_NAME} - FreeSurfer (recon-all cross, base e long)",
             f"  [{bar}]  {n}/{total}  ({pct}%)",
             f"  SITUACAO : {s['state']}"]
    for fs_subject, stage, since in s["running"]:
        mins = int((s["now"] - since).total_seconds() // 60)
        lines.append(f"  agora    : {fs_subject} ({stage}), ha {mins // 60} h {mins % 60:02d} min")
    if not s["running"] and s["state"] == "RODANDO":
        lines.append("  agora    : batch ativo, entre uma etapa e outra"
                     + (" (tabelas)" if len(s["done"]) == len(s["runs"]) else ""))
    lines.append("  falhas   : " + (", ".join(s["failed"]) if s["failed"] else "nenhuma"))
    check = s.get("check")
    if check:
        bad = [r["fs_id"] for r in check["rows"] if r["status"] in ("suspeita", "erro")]
        if bad:
            lines.append("  suspeitas: " + ", ".join(bad[:4])
                         + (f" e mais {len(bad) - 4}" if len(bad) > 4 else "")
                         + " (terminaram com sinal de erro)")
        b = check["batch"]
        if b and check["batch_relevant"]:
            steps = f" ({', '.join(b['failed_steps'])})" if b["failed_steps"] else ""
            lines.append(f"  batch    : {b['result']}{steps}, terminou "
                         f"{vf.fmt_when(b['finished'])}")
        if check["table_problems"]:
            lines.append(f"  tabelas  : {len(check['table_problems'])} problema(s)")
        if vf.problems(check):
            lines.append("  detalhes : bids/derivatives/qc/" + vf.TSV_NAME)
    left = total - n
    if left and s["hours"] and s["state"] == "RODANDO":
        mean = sum(s["hours"]) / len(s["hours"])
        remaining = timedelta(hours=mean * left)
        if s["running"]:                    # desconta o que a atual ja rodou
            elapsed = s["now"] - s["running"][0][2]
            remaining = max(timedelta(0), remaining - min(elapsed, timedelta(hours=mean)))
        end = s["now"] + remaining
        lines.append(f"  previsao : ~{remaining.total_seconds() / 3600:.0f} h restantes, "
                     f"termina por volta de {end:%d/%m %H:%M} "
                     f"(media {mean:.1f} h por sessao)")
    elif left and s["state"] == "RODANDO":
        lines.append("  previsao : depois que a primeira sessao terminar")
    lines.append(f"  atualizado: {s['now']:%d/%m/%Y %H:%M}")
    lines.append("=" * 56)
    return "\n".join(lines)


def colour(text, state):
    if not sys.stdout.isatty():
        return text
    code = {"TERMINOU": "32", "RODANDO": "33"}.get(state, "31")
    return text.replace(f"SITUACAO : {state}", f"SITUACAO : \033[1;{code}m{state}\033[0m")


def save_status(text):
    folder = status_dir()
    try:
        os.makedirs(folder, exist_ok=True)
        os.chmod(folder, 0o1777)
    except OSError:
        pass
    path = os.path.join(folder, f"status_{paths.PROJECT_NAME}.txt")
    try:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text + "\n")
        os.replace(tmp, path)
        os.chmod(path, 0o644)
    except OSError as exc:
        print(f"  (nao consegui gravar {path}: {exc})")


def notify(state, text):
    """Janela com som no Mac + arquivo na Mesa."""
    name = {"TERMINOU": "TERMINOU", "TERMINOU COM PROBLEMAS": "TERMINOU_COM_PROBLEMAS",
            "TERMINOU COM FALHAS": "TERMINOU_COM_FALHAS"}.get(state, "PAROU")
    desktop = Path.home() / "Desktop" / f"{paths.PROJECT_NAME}_{name}.txt"
    try:
        desktop.write_text(text + "\n", encoding="utf-8")
    except OSError:
        pass
    title = f"{paths.PROJECT_NAME}: {state}"
    if state == "TERMINOU COM PROBLEMAS":
        message = (f"O FreeSurfer do {paths.PROJECT_NAME} terminou, mas COM PROBLEMAS: "
                   f"veja {desktop.name} na Mesa antes de usar os resultados. "
                   "A maquina esta livre: avise a Giovanna.")
    else:
        message = (f"O FreeSurfer do {paths.PROJECT_NAME} {state.lower()}. "
                   f"Avise a Giovanna. Quadro em {desktop.name} na Mesa.")
    script = (f'display dialog "{message}" with title "{title}" '
              f'buttons {{"OK"}} default button "OK" with icon note')
    try:
        subprocess.Popen(["osascript", "-e", f'beep 3', "-e", script],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass                                  # fora do macOS: fica so o arquivo


def main():
    parser = argparse.ArgumentParser(description="Quadro do progresso do FreeSurfer.")
    parser.add_argument("--avisar", action="store_true",
                        help="Acompanha e avisa (janela com som + arquivo na Mesa) "
                             "quando nada mais estiver rodando.")
    parser.add_argument("--intervalo", type=float, default=5,
                        help="Minutos entre atualizacoes com --avisar (padrao 5).")
    args = parser.parse_args()

    seen_running = False
    while True:
        s = snapshot()
        text = board(s)
        save_status(text)
        if args.avisar and sys.stdout.isatty():
            print("\033[2J\033[H", end="")      # limpa a tela a cada atualizacao
        print(colour(text, s["state"]), flush=True)
        if not args.avisar:
            return
        seen_running = seen_running or s["state"] == "RODANDO"
        # Avisa quando o que estava rodando parou (ou se ja esta tudo pronto).
        # Antes de ver o processamento comecar, so espera: assim da para
        # deixar o --avisar ligado antes de disparar o batch.
        if s["state"].startswith("TERMINOU") and s["state"] != "TERMINOU COM FALHAS" \
                or (seen_running and s["state"] != "RODANDO"):
            notify(s["state"], text)
            print(f"\n  Aviso dado ({s['state']}). Pode fechar esta janela.")
            return
        waiting = "" if seen_running else " Esperando o processamento comecar;"
        print(f"\n {waiting} proxima atualizacao em {args.intervalo:g} min "
              "(Ctrl+C sai sem parar o processamento).", flush=True)
        try:
            time.sleep(args.intervalo * 60)
        except KeyboardInterrupt:
            print("\n  Saiu do acompanhamento; o processamento continua.")
            return


if __name__ == "__main__":
    main()
