import base64
import json
import re
import threading
import time

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from . import config
from .log import escape, logger
from .saude import registrar_oauth

# Os clientes do googleapiclient (httplib2) não são thread-safe; serializamos as chamadas.
google_lock = threading.Lock()

# Timeout (conexão, leitura) e política de retry para os endpoints OAuth do Google.
# Redes corporativas/VPN às vezes derrubam a primeira conexão; sem retry, a troca do
# código de autorização falhava mesmo depois de o usuário já ter autorizado no navegador.
_OAUTH_TIMEOUT = (15, 60)


def _retry_policy():
    return Retry(
        total=5,
        connect=5,
        read=3,
        backoff_factor=2,  # 0s, 2s, 4s, 8s, 16s
        status_forcelist=(500, 502, 503, 504),
        allowed_methods=None,  # inclui POST (endpoint /token)
        raise_on_status=False,
    )


def _montar_retry(session):
    adapter = HTTPAdapter(max_retries=_retry_policy())
    session.mount("https://", adapter)
    session.mount("http://", adapter)

    # Aplica um timeout padrão (o fetch_token do oauthlib não define nenhum -> espera do SO).
    request_original = session.request

    def request_com_timeout(method, url, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = _OAUTH_TIMEOUT
        return request_original(method, url, **kwargs)

    session.request = request_com_timeout
    return session


def autenticar_google():
    """Retorna (drive_service, gmail_service)."""
    creds = None
    if config.TOKEN_PATH.exists():
        try:
            creds = Credentials.from_authorized_user_file(str(config.TOKEN_PATH), config.GOOGLE_SCOPES)
        except Exception as e:
            logger.warning(f"Erro ao ler token.json: {escape(str(e))}")
            creds = None

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request(session=_montar_retry(requests.Session())))
            except Exception as e:
                registrar_oauth(False, erro=str(e))
                logger.warning(f"Erro ao renovar token: {escape(str(e))}. Forçando novo login.")
                creds = None
                config.TOKEN_PATH.unlink(missing_ok=True)

        if not creds or not creds.valid:
            if not config.CREDENTIALS_PATH.exists():
                raise FileNotFoundError(
                    f"O arquivo credentials.json é obrigatório (procurado em {config.CREDENTIALS_PATH})."
                )
            flow = InstalledAppFlow.from_client_secrets_file(str(config.CREDENTIALS_PATH), config.GOOGLE_SCOPES)
            _montar_retry(flow.oauth2session)
            creds = flow.run_local_server(port=0, timeout_seconds=300)

        config.TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

    drive_service = build("drive", "v3", credentials=creds, cache_discovery=False)
    gmail_service = build("gmail", "v1", credentials=creds, cache_discovery=False)
    registrar_oauth(True)
    return drive_service, gmail_service


class ErroEscopoDrive(RuntimeError):
    """Sinaliza ausência de credencial/escopo somente leitura (drive.readonly) para indexação do Drive."""


def _token_tem_escopo(token_path, escopo):
    """Verifica sem efeitos colaterais se ``token.json`` já possui o escopo mínimo (ou equivalente amplo)."""
    try:
        if not token_path or not token_path.exists():
            return False
        dados = json.loads(token_path.read_text(encoding="utf-8"))
        if not isinstance(dados, dict):
            return False
        escopos = dados.get("scopes") or []
        if isinstance(escopos, str):
            escopos = escopos.split()
        conjunto = {str(s).strip() for s in escopos if str(s).strip()}
        return escopo in conjunto or "https://www.googleapis.com/auth/drive" in conjunto
    except Exception:
        return False


def autenticar_drive_leitura(interativo=True):
    """Retorna ``drive_service`` com escopo Least Privilege ``drive.readonly`` apenas quando ``--drive`` é acionado."""
    escopo_ro = config.GOOGLE_DRIVE_READONLY_SCOPE
    escopos_leitura = config.GOOGLE_SCOPES_DRIVE_LEITURA
    creds = None

    if _token_tem_escopo(config.TOKEN_PATH, escopo_ro):
        try:
            creds = Credentials.from_authorized_user_file(str(config.TOKEN_PATH), escopos_leitura)
        except Exception as e:
            logger.warning(f"Erro ao ler token.json para leitura do Drive: {escape(str(e))}")
            creds = None

        if creds and not creds.valid and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request(session=_montar_retry(requests.Session())))
                config.TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
            except Exception as e:
                registrar_oauth(False, erro=str(e))
                logger.warning(f"Erro ao renovar token do Drive: {escape(str(e))}.")
                creds = None

    if not creds or not creds.valid:
        if not interativo:
            raise ErroEscopoDrive(
                "O token.json atual ainda não possui o escopo 'drive.readonly' (ou expirou). "
                "Execute `python orquestrador.py --indexar-memoria --drive` em um terminal interativo "
                "para autorizar a leitura do histórico no Google Drive."
            )
        if not config.CREDENTIALS_PATH.exists():
            raise ErroEscopoDrive(
                f"O arquivo credentials.json é obrigatório para autenticar o Drive "
                f"(procurado em {config.CREDENTIALS_PATH})."
            )
        logger.info(
            "[yellow]🔐 Autorizando escopo mínimo somente leitura do Google Drive (drive.readonly) "
            "para indexação da memória...[/yellow]"
        )
        flow = InstalledAppFlow.from_client_secrets_file(str(config.CREDENTIALS_PATH), escopos_leitura)
        _montar_retry(flow.oauth2session)
        creds = flow.run_local_server(port=0, timeout_seconds=300)
        config.TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")

    drive_service = build("drive", "v3", credentials=creds, cache_discovery=False)
    registrar_oauth(True)
    return drive_service


# --- Parsing MIME --------------------------------------------------------------

def _charset_da_parte(parte):
    for h in parte.get("headers", []) or []:
        if h.get("name", "").lower() == "content-type":
            m = re.search(r'charset="?([\w\-]+)"?', h.get("value", ""), re.I)
            if m:
                return m.group(1)
    return "utf-8"


def decodificar_base64(data, charset="utf-8"):
    bruto = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
    try:
        return bruto.decode(charset, errors="replace")
    except LookupError:  # charset desconhecido
        return bruto.decode("utf-8", errors="replace")


def extrair_corpo(payload):
    """Percorre a árvore MIME e devolve (html, texto_puro), priorizando text/html.

    Ignora anexos (partes com filename). Corrige o bug antigo em que a primeira parte
    folha (geralmente text/plain) era retornada antes do text/html.
    """
    html = None
    texto = None

    def visitar(parte):
        nonlocal html, texto
        mime = (parte.get("mimeType") or "").lower()
        filhos = parte.get("parts") or []
        if filhos:
            for filho in filhos:
                visitar(filho)
            return
        if parte.get("filename"):
            return
        data = (parte.get("body") or {}).get("data")
        if not data:
            return
        if mime == "text/html" and html is None:
            html = decodificar_base64(data, _charset_da_parte(parte))
        elif mime == "text/plain" and texto is None:
            texto = decodificar_base64(data, _charset_da_parte(parte))

    visitar(payload or {})
    return html, texto


def _header(headers, nome, padrao):
    return next((h["value"] for h in headers if h.get("name", "").lower() == nome.lower()), padrao)


def executar_requisicao_google(req, max_tentativas=5):
    """Executa uma requisição do Google API Client de forma thread-safe e com backoff para rate limits."""
    for tentativa in range(max_tentativas):
        try:
            with google_lock:
                return req.execute()
        except HttpError as e:
            codigo = getattr(e.resp, "status", None)
            if codigo in (403, 429) and tentativa < max_tentativas - 1:
                espera = 15 * (tentativa + 1)
                logger.warning(
                    f"[yellow]⚠ Limite de requisições do Gmail (status {codigo}). "
                    f"Aguardando {espera}s antes de tentar novamente...[/yellow]"
                )
                time.sleep(espera)
                continue
            if codigo in (500, 502, 503, 504) and tentativa < max_tentativas - 1:
                time.sleep(5)
                continue
            raise


def _ler_mensagem_gmail(gmail_service, msg_id):
    """Baixa e estrutura uma mensagem do Gmail; devolve None se falhar ou não tiver corpo legível."""
    try:
        detalhes = executar_requisicao_google(
            gmail_service.users().messages().get(userId="me", id=msg_id, format="full")
        )
        payload = detalhes.get("payload", {})
        html, texto = extrair_corpo(payload)
        conteudo = html or texto
        if not conteudo:
            logger.warning(f"[yellow]⚠ E-mail {msg_id} sem corpo legível. Ignorado.[/yellow]")
            return None
        headers = payload.get("headers", [])
        return {
            "id": msg_id,
            "assunto": _header(headers, "Subject", "Newsletter_Sem_Assunto"),
            "remetente": _header(headers, "From", "Desconhecido"),
            "data": _header(headers, "Date", ""),
            "conteudo_html": conteudo,
            "eh_html": html is not None,
        }
    except Exception as e:
        logger.error(f"[bold red]✖ Falha ao ler e-mail {msg_id}: {escape(str(e))}[/bold red]")
        return None


def buscar_emails(gmail_service):
    """Lista os e-mails não lidos do marcador e extrai o conteúdo. Uma falha isolada não derruba o lote."""
    query = f"label:{config.GMAIL_LABEL} is:unread"
    ids = []
    try:
        token = None
        while True:
            resp = executar_requisicao_google(
                gmail_service.users().messages().list(userId="me", q=query, pageToken=token)
            )
            ids.extend(m["id"] for m in resp.get("messages", []))
            token = resp.get("nextPageToken")
            if not token:
                break
    except Exception as e:
        logger.error(f"[bold red]✖ Erro ao listar e-mails do Gmail: {escape(str(e))}[/bold red]")
        return []

    if not ids:
        logger.info(f"[yellow]Nenhum e-mail novo encontrado no marcador {config.GMAIL_LABEL}.[/yellow]")
        return []

    emails = []
    for msg_id in ids:
        item = _ler_mensagem_gmail(gmail_service, msg_id)
        if item:
            emails.append(item)
        # Pausa curta cooperativa para respeitar limites por segundo do Gmail
        time.sleep(0.1)
    return emails


def buscar_emails_anteriores(gmail_service, prefixo, max_results=30, dias=21):
    """Busca e-mails já lidos recentes no marcador compatíveis com `prefixo` para compor histórico."""
    if not gmail_service or not prefixo:
        return []
    pref_low = prefixo.lower()
    query = f'label:{config.GMAIL_LABEL} -is:unread newer_than:{dias}d "{prefixo}"'
    try:
        resp = executar_requisicao_google(
            gmail_service.users().messages().list(userId="me", q=query, maxResults=max_results)
        )
    except Exception as e:
        logger.warning(f"[yellow]⚠ Erro ao buscar histórico no Gmail para '{escape(prefixo)}': {escape(str(e))}[/yellow]")
        return []

    emails = []
    for msg in resp.get("messages", []):
        item = _ler_mensagem_gmail(gmail_service, msg["id"])
        if not item:
            continue
        ass = item["assunto"].lower()
        rem = item["remetente"].lower()
        if pref_low in rem or ass.startswith(pref_low):
            emails.append(item)
        time.sleep(0.05)
    return emails


def _reconstruir_gmail_service():
    """Reconstrói o cliente Gmail (nova sessão HTTP/SSL) após queda SSL EOF ou reset de conexão."""
    try:
        if not config.TOKEN_PATH.exists():
            return None
        creds = Credentials.from_authorized_user_file(str(config.TOKEN_PATH), config.GOOGLE_SCOPES)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request(session=_montar_retry(requests.Session())))
            config.TOKEN_PATH.write_text(creds.to_json(), encoding="utf-8")
        if creds and creds.valid:
            return build("gmail", "v1", credentials=creds, cache_discovery=False)
    except Exception as exc:
        logger.warning(f"[yellow]⚠ Falha ao reconstruir sessão Gmail após erro SSL: {escape(str(exc))}[/yellow]")
    return None


def marcar_como_lido(gmail_service, msg_id, max_tentativas=3, reconstrutor_service=None):
    """Marca mensagem como lida com retry exponencial e reconstrução de sessão em falhas SSL/EOF/5xx."""
    import ssl

    servico = gmail_service
    recriar = reconstrutor_service or _reconstruir_gmail_service
    erros_conexao = (ssl.SSLError, BrokenPipeError, ConnectionResetError, TimeoutError, OSError)

    for tentativa in range(1, max(1, int(max_tentativas)) + 1):
        try:
            executar_requisicao_google(
                servico.users().messages().modify(
                    userId="me", id=msg_id, body={"removeLabelIds": ["UNREAD"]}
                )
            )
            logger.debug(f"E-mail {msg_id} marcado como lido.")
            return True
        except erros_conexao as e:
            if tentativa < max_tentativas:
                espera = 2 ** (tentativa - 1)
                logger.warning(
                    f"[yellow]⚠ Erro SSL/conexão ao marcar mensagem {msg_id} como lida "
                    f"(tentativa {tentativa}/{max_tentativas}): {escape(str(e))} — reconstruindo sessão em {espera}s...[/yellow]"
                )
                time.sleep(espera)
                novo_srv = recriar()
                if novo_srv is not None:
                    servico = novo_srv
                continue
            logger.error(f"Erro ao marcar mensagem {msg_id} como lida após {max_tentativas} tentativa(s): {escape(str(e))}")
            return False
        except HttpError as e:
            status = getattr(e.resp, "status", None)
            if status in (500, 502, 503, 504) and tentativa < max_tentativas:
                espera = 2 ** (tentativa - 1)
                logger.warning(
                    f"[yellow]⚠ HTTP {status} ao marcar mensagem {msg_id} como lida "
                    f"(tentativa {tentativa}/{max_tentativas}) — aguardando {espera}s...[/yellow]"
                )
                time.sleep(espera)
                continue
            logger.error(f"Erro ao marcar mensagem {msg_id} como lida: {escape(str(e))}")
            return False
        except Exception as e:
            logger.error(f"Erro ao marcar mensagem {msg_id} como lida: {escape(str(e))}")
            return False
    return False
