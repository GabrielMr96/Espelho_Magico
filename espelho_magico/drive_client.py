"""Upload e atualização de arquivos Markdown no Google Drive."""
import os
import time

from googleapiclient.http import MediaFileUpload

from . import config
from .gmail_client import google_lock
from .log import escape, log_detalhe, logger


def escapar_query(valor):
    """Escapa valores para a sintaxe de query do Drive (aspas simples e barras invertidas)."""
    return valor.replace("\\", "\\\\").replace("'", "\\'")


def montar_query(nome_drive, nome_arquivo, pasta_id=None):
    nomes = f"(name='{escapar_query(nome_drive)}' or name='{escapar_query(nome_arquivo)}')"
    query = f"{nomes} and trashed=false"
    if pasta_id:
        query += f" and '{escapar_query(pasta_id)}' in parents"
    return query


def upload_para_drive(service, caminho_arquivo, nome_arquivo, pasta_id=None, retornar_id=False):
    if not service:
        return None if retornar_id else False

    pasta_id = pasta_id if pasta_id is not None else config.DRIVE_FOLDER_ID
    nome_drive = os.path.splitext(nome_arquivo)[0]
    query = montar_query(nome_drive, nome_arquivo, pasta_id)

    max_tentativas = 3
    for tentativa in range(1, max_tentativas + 1):
        try:
            media = MediaFileUpload(str(caminho_arquivo), mimetype="text/markdown", resumable=True)
            with google_lock:
                items = service.files().list(q=query, spaces="drive", fields="files(id, name)").execute().get("files", [])

                if items:
                    file_id = items[0]["id"]
                    log_detalhe.info(f"[cyan]➜ [Drive] Arquivo existente encontrado. Atualizando (ID: {file_id})...[/cyan]")
                    arquivo = service.files().update(
                        fileId=file_id, body={"name": nome_drive}, media_body=media, fields="id"
                    ).execute(num_retries=3)
                    id_final = arquivo.get("id") or file_id
                    log_detalhe.info(f"[bold green]✔ Atualização concluída! ID no Drive: {id_final}[/bold green]")
                    if len(items) > 1:
                        logger.warning(
                            f"[yellow]⚠ {len(items) - 1} duplicata(s) antiga(s) no Drive com esse nome. "
                            f"Apenas a primeira foi atualizada.[/yellow]"
                        )
                else:
                    log_detalhe.info(f"[cyan]➜ [Drive] Fazendo upload de {escape(nome_drive)} (Tentativa {tentativa}/{max_tentativas})...[/cyan]")
                    metadata = {"name": nome_drive}
                    if pasta_id:
                        metadata["parents"] = [pasta_id]
                    arquivo = service.files().create(body=metadata, media_body=media, fields="id").execute(num_retries=3)
                    id_final = arquivo.get("id") or ""
                    log_detalhe.info(f"[bold green]✔ Upload concluído! ID no Drive: {id_final}[/bold green]")
            return id_final if retornar_id else True
        except Exception as e:
            if tentativa < max_tentativas:
                logger.warning(f"[yellow]⚠ Falha no upload ({escape(nome_arquivo)}): {escape(str(e))}. Tentando novamente em 5s...[/yellow]")
                time.sleep(5)
            else:
                logger.error(f"[bold red]✖ Erro final no upload para o Drive após {max_tentativas} tentativas: {escape(str(e))}[/bold red]")
    return None if retornar_id else False


def listar_markdowns_drive(service, pasta_id=None, page_size=100):
    """Lista paginada de Markdowns no Google Drive (em memória), filtrando opcionalmente por pasta."""
    if not service:
        return []

    pasta_alvo = pasta_id if pasta_id is not None else config.DRIVE_FOLDER_ID
    query = "(mimeType='text/markdown' or name contains '.md') and trashed=false"
    if pasta_alvo:
        query += f" and '{escapar_query(str(pasta_alvo).strip())}' in parents"

    arquivos = []
    page_token = None
    while True:
        kwargs = {
            "q": query,
            "spaces": "drive",
            "pageSize": max(1, min(int(page_size), 1000)),
            "fields": "nextPageToken, files(id, name, mimeType, modifiedTime)",
        }
        if page_token:
            kwargs["pageToken"] = page_token
        with google_lock:
            resp = service.files().list(**kwargs).execute(num_retries=3)
        arquivos.extend(resp.get("files") or [])
        page_token = resp.get("nextPageToken")
        if not page_token:
            break
    return arquivos


def baixar_conteudo_drive_em_memoria(service, file_id, max_tentativas=3, sleep_fn=time.sleep):
    """Lê o conteúdo de um arquivo do Drive 100% em memória (UTF-8), sem gravar em disco."""
    if not service:
        raise ValueError("Serviço do Google Drive não inicializado.")

    tentativas = max(1, int(max_tentativas))
    ultimo_erro = None
    for tentativa in range(1, tentativas + 1):
        try:
            with google_lock:
                bruto = service.files().get_media(fileId=file_id).execute(num_retries=2)
            if isinstance(bruto, bytes):
                return bruto.decode("utf-8", errors="replace")
            if isinstance(bruto, str):
                return bruto
            return str(bruto or "")
        except Exception as exc:
            ultimo_erro = exc
            if tentativa < tentativas:
                sleep_fn(min(4, tentativa))
    raise ultimo_erro
