"""Notificações Toast nativas do Windows ao encerrar a rodada (100% offline, fail-open)."""
import os
import subprocess
import sys
from xml.sax.saxutils import escape as _xml_escape

from . import config
from .log import logger


def _formatar_tempo_notificacao(total_segundos):
    seg = max(0, int(round(float(total_segundos or 0))))
    if seg >= 60:
        return f"{seg // 60}m{seg % 60:02d}s"
    return f"{seg}s"


def montar_resumo_notificacao(resultados, total_segundos):
    """Monta título e corpo curtos para o popup nativo do Windows com programas, QA e tempo."""
    lista = list(resultados or [])
    tempo_txt = _formatar_tempo_notificacao(total_segundos)
    if not lista:
        return (
            "Espelho Mágico",
            f"Rodada concluída em {tempo_txt}.",
        )

    concluidos = [r for r in lista if (getattr(r, "status", "") or "").lower() in ("ok", "parcial", "dry")]
    com_erro_exec = [r for r in lista if (getattr(r, "status", "") or "").lower() == "erro"]
    qa_erros = sum(int(getattr(r, "qa_erros", 0) or 0) for r in lista)
    qa_avisos = sum(int(getattr(r, "qa_avisos", 0) or 0) for r in lista)

    nomes = [str(getattr(r, "nome", "") or "").strip() for r in concluidos if getattr(r, "nome", "")]
    if len(nomes) <= 2 and nomes:
        progs_txt = ", ".join(nomes)
    elif nomes:
        progs_txt = f"{len(nomes)} programa(s)"
    else:
        progs_txt = f"{len(lista)} item(ns)"

    titulo = "Espelho Mágico — Concluído" if not com_erro_exec else "Espelho Mágico — Atenção"
    corpo = f"{progs_txt} · QA {qa_erros} erro(s)/{qa_avisos} aviso(s) · {tempo_txt}"
    if com_erro_exec:
        corpo += f" · {len(com_erro_exec)} falha(s)"
    return titulo, corpo


def enviar_notificacao_windows(titulo, mensagem, timeout=6):
    """Dispara Toast nativo do Windows via WinRT/PowerShell sem abrir janela (fail-open silencioso)."""
    if sys.platform != "win32":
        return False
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return False
    try:
        tit_xml = _xml_escape(str(titulo or "Espelho Mágico"))
        msg_xml = _xml_escape(str(mensagem or "Execução concluída."))
        script = (
            "[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null; "
            "[Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null; "
            "$xml = New-Object Windows.Data.Xml.Dom.XmlDocument; "
            "$xml.LoadXml(\""
            f"<toast><visual><binding template='ToastText02'><text id='1'>{tit_xml}</text><text id='2'>{msg_xml}</text></binding></visual></toast>"
            "\"); "
            "$toast = [Windows.UI.Notifications.ToastNotification]::new($xml); "
            "$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\WindowsPowerShell\\v1.0\\powershell.exe'; "
            "[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast);"
        )
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
            capture_output=True,
            text=True,
            timeout=max(2, int(timeout or 6)),
            creationflags=creationflags,
        )
        if proc.returncode != 0:
            logger.debug(f"[Notificação] Toast Windows retornou código {proc.returncode}: {(proc.stderr or '').strip()[:120]}")
            return False
        return True
    except Exception as exc:
        logger.debug(f"[Notificação] Toast Windows ignorado (fail-open): {exc}")
        return False


def notificar_conclusao_rodada(resultados, total_segundos, opcoes=None):
    """Envia Toast nativo ao fim da rodada quando habilitado (ignora `--sem-ui`, `--dry-run` e desativação no config)."""
    try:
        if opcoes is not None:
            if getattr(opcoes, "sem_ui", False) or getattr(opcoes, "dry_run", False):
                return False
        if not bool(getattr(config, "NOTIFICAR_POPUP_WINDOWS", True)):
            return False
        titulo, mensagem = montar_resumo_notificacao(resultados, total_segundos)
        return enviar_notificacao_windows(titulo, mensagem)
    except Exception as exc:
        logger.debug(f"[Notificação] Falha ignorada ao notificar rodada: {exc}")
        return False
