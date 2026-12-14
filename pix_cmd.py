#!/usr/bin/env python3
"""
Pix CMD Pro — cobranças Pix via LofyPay, 100% no terminal (sem web).

Windows (CMD) e Android (Termux), mesmo arquivo:
    Windows: dois cliques em INICIAR_PIX.bat
    Termux:  bash iniciar_pix.sh
    Direto:  python pix_cmd.py

Recursos:
  - Menu profissional com painel de resumo (hoje, mês, pendentes, total)
  - Cobrança com QR Code desenhado no terminal + copia e cola
  - Reconhecimento automático SEM webhook: consulta o status na LofyPay
    a cada poucos segundos (respeitando o rate limit) e avisa com som
  - Idempotência + assinatura HMAC: retentativa nunca duplica cobrança
  - Saldo da conta LofyPay, histórico, relatórios e exportação CSV
  - Chaves configuradas no próprio menu, salvas só neste aparelho

Integração conforme https://docs.lofypay.com
  POST /api/v1/gateway | POST /api/v1/status | GET /api/v1/balance
  POST /api/v1/sandbox/pay (só teste) | GET /api/health

Modos pela Secret Key: sk_test_ = sandbox | sk_live_ = PRODUÇÃO real.
Sem chave = demonstração local (cobranças falsas).
Nunca envie a Secret Key por chat nem coloque no GitHub.
"""

import csv
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

VERSAO = "7.1"
PASTA = Path(__file__).resolve().parent
DB = PASTA / "pix_local.db"
CONFIG = PASTA / "config_local.json"
LOG = PASTA / "pix_cmd.log"
API_BASE = os.environ.get(
    "LOFYPAY_API_BASE", "https://app.lofypay.com/api/v1"
).rstrip("/")
API_ORIGEM = "{0.scheme}://{0.netloc}".format(urlparse(API_BASE))

sys.path.insert(0, str(PASTA))
try:
    import segno
except Exception:
    segno = None

# ---------------------------------------------------------------------------
# Cores do terminal
# ---------------------------------------------------------------------------

_USA_COR = sys.stdout.isatty() and not os.environ.get("NO_COLOR")
if os.name == "nt" and _USA_COR:
    os.system("")  # habilita ANSI no CMD moderno


def cor(texto, codigo):
    return f"\033[{codigo}m{texto}\033[0m" if _USA_COR else texto


def verde(t): return cor(t, "1;32")
def vermelho(t): return cor(t, "1;31")
def amarelo(t): return cor(t, "1;33")
def ciano(t): return cor(t, "1;36")
def cinza(t): return cor(t, "90")
def negrito(t): return cor(t, "1")


def log(mensagem):
    """Registro local sem segredos (nunca grava chave nem copia e cola)."""
    try:
        if LOG.exists() and LOG.stat().st_size > 512_000:
            LOG.replace(PASTA / "pix_cmd.log.1")
        with LOG.open("a", encoding="utf-8") as f:
            f.write(f"{datetime.now().isoformat(timespec='seconds')} {mensagem}\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Configuração e chaves (só neste aparelho)
# ---------------------------------------------------------------------------

def _ler_config():
    try:
        dados = json.loads(CONFIG.read_text(encoding="utf-8"))
        return dados if isinstance(dados, dict) else {}
    except Exception:
        return {}


def _gravar_config(config):
    CONFIG.write_text(json.dumps(config, indent=2), encoding="utf-8")
    try:
        os.chmod(CONFIG, 0o600)
    except OSError:
        pass


def modo_da_chave(chave):
    if chave.startswith("sk_test_"):
        return "teste"
    if chave.startswith("sk_live_"):
        return "producao"
    if chave.startswith("pk_"):
        return "chave_publica"
    if chave:
        return "chave_invalida"
    return "demo"


CHAVE = ""
CHAVE_PUBLICA = ""
MODO = "demo"
VALIDADE_MIN = 30
SOM = True


def recarregar_config():
    global CHAVE, CHAVE_PUBLICA, MODO, VALIDADE_MIN, SOM
    config = _ler_config()
    CHAVE = os.environ.get("LOFYPAY_API_KEY", "").strip() or str(
        config.get("secret_key", "")
    ).strip()
    CHAVE_PUBLICA = os.environ.get("LOFYPAY_PUBLIC_KEY", "").strip() or str(
        config.get("public_key", "")
    ).strip()
    MODO = modo_da_chave(CHAVE)
    try:
        VALIDADE_MIN = min(1440, max(1, int(config.get("validade_min", 30))))
    except (TypeError, ValueError):
        VALIDADE_MIN = 30
    SOM = bool(config.get("som", True))
    return MODO


def salvar_chaves(secret, public):
    secret = (secret or "").strip()
    public = (public or "").strip()
    if secret.startswith("pk_"):
        raise ValueError("Isso é a Public Key (pk_). No campo Secret Key vai sk_test_ ou sk_live_.")
    if secret and not secret.startswith(("sk_test_", "sk_live_")):
        raise ValueError("Secret Key inválida: precisa começar com sk_test_ ou sk_live_.")
    if public.startswith("sk_"):
        raise ValueError("Isso é a Secret Key (sk_). No campo Public Key vai a chave pk_.")
    if public and not public.startswith("pk_"):
        raise ValueError("Public Key inválida: precisa começar com pk_.")
    nova_secret = secret or CHAVE
    nova_public = public or CHAVE_PUBLICA
    if nova_secret.startswith("sk_test_") and nova_public.startswith("pk_live_"):
        raise ValueError("Ambientes diferentes: Secret de teste com Public de produção.")
    if nova_secret.startswith("sk_live_") and nova_public.startswith("pk_test_"):
        raise ValueError("Ambientes diferentes: Secret de produção com Public de teste.")
    config = _ler_config()
    if secret:
        config["secret_key"] = secret
    if public:
        config["public_key"] = public
    _gravar_config(config)
    recarregar_config()
    log(f"chaves atualizadas; modo={MODO}")


def remover_chaves():
    config = _ler_config()
    config.pop("secret_key", None)
    config.pop("public_key", None)
    _gravar_config(config)
    recarregar_config()
    log("chaves removidas")


def resumo_chave(chave, prefixos):
    if not chave:
        return "não configurada"
    tipo = "inválida"
    for prefixo, nome in prefixos:
        if chave.startswith(prefixo):
            tipo = nome
            break
    return f"configurada ({tipo}, final …{chave[-4:]})"


# ---------------------------------------------------------------------------
# Banco local
# ---------------------------------------------------------------------------

def agora_dt():
    return datetime.now(timezone.utc)


def agora():
    return agora_dt().isoformat(timespec="seconds")


def conectar():
    conn = sqlite3.connect(DB, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    return conn


def iniciar_banco():
    with conectar() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pagamentos (
                id TEXT PRIMARY KEY,
                valor_centavos INTEGER NOT NULL,
                cliente TEXT DEFAULT '',
                descricao TEXT DEFAULT '',
                status TEXT NOT NULL DEFAULT 'pendente',
                copia_e_cola TEXT NOT NULL,
                id_externo TEXT DEFAULT '',
                criado_em TEXT NOT NULL,
                pago_em TEXT
            )
            """
        )
        colunas = {r[1] for r in conn.execute("PRAGMA table_info(pagamentos)")}
        for nome, tipo in [("documento", "TEXT DEFAULT ''"),
                           ("email", "TEXT DEFAULT ''"),
                           ("expira_em", "TEXT"),
                           ("modo", "TEXT DEFAULT ''")]:
            if nome not in colunas:
                conn.execute(f"ALTER TABLE pagamentos ADD COLUMN {nome} {tipo}")
    try:
        backup = PASTA / f"pix_local-backup-{datetime.now():%Y%m%d}.db"
        if DB.exists() and not backup.exists():
            shutil.copy2(DB, backup)
            antigos = sorted(PASTA.glob("pix_local-backup-*.db"))
            for velho in antigos[:-7]:
                velho.unlink(missing_ok=True)
    except OSError:
        pass


# ---------------------------------------------------------------------------
# API LofyPay — com rate limit, assinatura HMAC e retentativas seguras
# ---------------------------------------------------------------------------

class ErroAPI(RuntimeError):
    def __init__(self, mensagem, status_http=None, codigo="", retry_after=None):
        super().__init__(mensagem)
        self.status_http = status_http
        self.codigo = codigo
        self.retry_after = retry_after

    @property
    def temporario(self):
        return self.status_http in (429, 500, 502, 503) or self.status_http is None


# Rate limit documentado: 30 req/min por IP. Mantemos no máx. ~28/min.
_TRAVA_API = threading.Lock()
_ultima_chamada = [0.0]
INTERVALO_MIN = 2.15
ULTIMA_VERIFICACAO = [None]
CONEXAO_OK = [None]


def _esperar_vez():
    with _TRAVA_API:
        espera = _ultima_chamada[0] + INTERVALO_MIN - time.monotonic()
        if espera > 0:
            time.sleep(espera)
        _ultima_chamada[0] = time.monotonic()


MENSAGENS_ERRO = {
    "missing_key": "Chave não enviada. Configure na opção 6.",
    "public_key_used": "Você usou a Public Key (pk_) como Secret Key.",
    "invalid_format": "Formato da chave inválido.",
    "key_not_found": "Chave não encontrada. Confira se copiou inteira.",
    "key_revoked": "Chave revogada. Gere outra no painel da LofyPay.",
    "live_key_not_allowed": "Chave de produção não pode chamar o sandbox.",
    "deposit_below_minimum": "Valor abaixo do mínimo aceito pela processadora.",
    "provider_error": "A processadora recusou gerar a cobrança. Nada foi cobrado.",
}


def chamar_api(caminho, corpo=None, metodo="POST", idempotencia=None, timeout=20):
    """Uma chamada à API. Levanta ErroAPI com mensagem amigável."""
    if MODO == "chave_publica":
        raise ErroAPI(MENSAGENS_ERRO["public_key_used"])
    if MODO == "chave_invalida":
        raise ErroAPI("Secret Key inválida. Corrija na opção 6.")
    url = API_BASE + caminho
    dados_bytes = json.dumps(corpo).encode() if corpo is not None else None
    headers = {"Authorization": f"Bearer {CHAVE}", "Accept": "application/json"}
    if dados_bytes is not None:
        headers["Content-Type"] = "application/json"
    if idempotencia:
        headers["Idempotency-Key"] = idempotencia
    # Assinatura HMAC anti-replay (opcional na API, recomendada)
    timestamp = str(int(time.time()))
    nonce = secrets.token_urlsafe(24)
    corpo_hash = hashlib.sha256(dados_bytes or b"").hexdigest()
    canonica = "\n".join([metodo, urlparse(url).path, timestamp, nonce, corpo_hash])
    headers["X-Timestamp"] = timestamp
    headers["X-Nonce"] = nonce
    headers["X-Signature"] = hmac.new(
        CHAVE.encode(), canonica.encode(), hashlib.sha256
    ).hexdigest()
    _esperar_vez()
    requisicao = Request(url, data=dados_bytes, headers=headers, method=metodo)
    try:
        with urlopen(requisicao, timeout=timeout) as resposta:
            CONEXAO_OK[0] = True
            return json.loads(resposta.read().decode() or "{}")
    except HTTPError as erro:
        try:
            dados = json.loads(erro.read().decode() or "{}")
        except Exception:
            dados = {}
        codigo = str(dados.get("code") or "")
        detalhe = (
            MENSAGENS_ERRO.get(codigo)
            or dados.get("message") or dados.get("error") or codigo
            or f"HTTP {erro.code}"
        )
        retry = erro.headers.get("Retry-After") if erro.headers else None
        raise ErroAPI(
            f"LofyPay recusou ({erro.code}): {detalhe}",
            status_http=erro.code,
            codigo=codigo,
            retry_after=float(retry) if retry and str(retry).isdigit() else None,
        ) from erro
    except (URLError, TimeoutError, OSError) as erro:
        CONEXAO_OK[0] = False
        motivo = getattr(erro, "reason", erro)
        raise ErroAPI(f"Sem conexão com a LofyPay: {motivo}") from erro


def chamar_com_retentativa(caminho, corpo, idempotencia=None, tentativas=3):
    """Retenta só falhas temporárias. Com Idempotency-Key, nunca duplica."""
    ultimo = None
    for tentativa in range(tentativas):
        try:
            return chamar_api(caminho, corpo, idempotencia=idempotencia)
        except ErroAPI as erro:
            ultimo = erro
            if not erro.temporario or tentativa == tentativas - 1:
                raise
            espera = erro.retry_after or (2 ** tentativa)
            log(f"retentativa {tentativa + 1} em {espera:.0f}s: {erro}")
            time.sleep(min(espera, 30))
    raise ultimo


def criar_cobranca_lofypay(valor_centavos, cliente, documento, email,
                           descricao, referencia):
    client = {"name": cliente or "Cliente"}
    if documento:
        client["document"] = documento
    if email:
        client["email"] = email
    corpo = {
        "amount": valor_centavos / 100,
        "method": "pix",
        "external_reference": referencia,
        "expiration": VALIDADE_MIN * 60,
        "client": client,
    }
    dados = chamar_com_retentativa("/gateway", corpo, idempotencia=referencia)
    if dados.get("status") not in ("success", "OK") or not dados.get("idTransaction"):
        detalhe = dados.get("message") or dados.get("error") or dados.get("status")
        raise ErroAPI(f"LofyPay não criou a cobrança: {detalhe}")
    if not dados.get("paymentCode"):
        raise ErroAPI("LofyPay criou a cobrança sem código copia e cola.")
    ambiente = str(dados.get("environment", "")).lower()
    esperado = {"teste": "test", "producao": "live"}.get(MODO)
    if ambiente and esperado and ambiente != esperado:
        log(f"AVISO ambiente inesperado: {ambiente} (modo {MODO})")
    return dados["idTransaction"], dados["paymentCode"]


STATUS_LOFYPAY = {
    "WAITING_FOR_APPROVAL": "pendente",
    "PAID_OUT": "pago",
    "EXPIRED": "expirado",
    "REFUNDED": "estornado",
    "FAILED": "falhou",
    "CANCELLED": "cancelado",
}


def consultar_status_lofypay(id_externo):
    dados = chamar_api("/status", {"idtransaction": id_externo})
    ULTIMA_VERIFICACAO[0] = datetime.now()
    return STATUS_LOFYPAY.get(str(dados.get("status", "")).upper(), "pendente")


def simular_pagamento_sandbox(id_externo):
    chamar_com_retentativa(
        "/sandbox/pay", {"idTransaction": id_externo, "status": "paid"}
    )


def consultar_saldo():
    return chamar_api("/balance", metodo="GET")


def testar_conexao():
    """Health check (sem autenticação) + saldo (valida a chave)."""
    resultado = {}
    try:
        requisicao = Request(API_ORIGEM + "/api/health", method="GET")
        with urlopen(requisicao, timeout=10) as resposta:
            resultado["api_no_ar"] = bool(
                json.loads(resposta.read().decode() or "{}").get("ok")
            )
    except Exception:
        resultado["api_no_ar"] = False
    if MODO in ("teste", "producao"):
        resultado["saldo"] = consultar_saldo()
    return resultado


def criar_cobranca(valor_centavos, cliente, documento, email, descricao, referencia):
    if MODO == "demo":
        codigo = f"DEMO-PIX-{uuid.uuid4().hex[:16].upper()}-VALOR-{valor_centavos}"
        return "", codigo
    return criar_cobranca_lofypay(
        valor_centavos, cliente, documento, email, descricao, referencia
    )


# ---------------------------------------------------------------------------
# Reconhecimento automático (polling sem webhook)
# ---------------------------------------------------------------------------

AVISOS = []
TRAVA_AVISOS = threading.Lock()


def eh_termux():
    return bool(os.environ.get("TERMUX_VERSION")) or Path("/data/data/com.termux").exists()


def notificar(titulo, mensagem):
    if SOM:
        try:
            if os.name == "nt":
                import winsound
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            else:
                print("\a", end="", flush=True)
        except Exception:
            pass
    try:
        if eh_termux() and shutil.which("termux-notification"):
            subprocess.Popen(
                ["termux-notification", "--title", titulo, "--content", mensagem],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
        if eh_termux() and shutil.which("termux-vibrate"):
            subprocess.Popen(["termux-vibrate", "-d", "300"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception:
        pass


def registrar_aviso(texto):
    with TRAVA_AVISOS:
        AVISOS.append(texto)
    log(texto)


def verificar_pendentes():
    """
    Consulta as pendentes em rodízio, uma a cada ~3 segundos
    (bem abaixo do limite de 30/min por IP). Sem webhook.
    """
    indice = 0
    while True:
        time.sleep(3)
        if MODO == "demo":
            continue
        try:
            with conectar() as conn:
                # Só pendentes do modo atual: cobrança de teste não pode
                # ser consultada com a chave de produção (e vice-versa).
                pendentes = conn.execute(
                    "SELECT * FROM pagamentos WHERE status='pendente' "
                    "AND id_externo != '' AND modo=? ORDER BY criado_em",
                    (MODO,),
                ).fetchall()
            if not pendentes:
                continue
            p = pendentes[indice % len(pendentes)]
            indice += 1
            try:
                status = consultar_status_lofypay(p["id_externo"])
            except ErroAPI as erro:
                if erro.retry_after:
                    time.sleep(min(erro.retry_after, 60))
                continue
            if status != "pendente":
                with conectar() as conn:
                    conn.execute(
                        "UPDATE pagamentos SET status=?, pago_em=? "
                        "WHERE id=? AND status='pendente'",
                        (status, agora() if status == "pago" else None, p["id"]),
                    )
                nome = p["cliente"] or "sem cliente"
                registrar_aviso(
                    f"*** {fmt(p['valor_centavos'])} de {nome}: {status.upper()} ***"
                )
                if status == "pago":
                    notificar("Pix recebido!", f"{fmt(p['valor_centavos'])} de {nome}")
        except Exception as erro:
            log(f"verificador: {erro}")


# ---------------------------------------------------------------------------
# Interface no terminal
# ---------------------------------------------------------------------------

ROTULOS_MODO = {
    "demo": ("DEMONSTRAÇÃO — sem chave, cobranças falsas", amarelo),
    "teste": ("SANDBOX LOFYPAY — sk_test_, sem dinheiro real", ciano),
    "producao": ("PRODUÇÃO REAL — sk_live_, dinheiro de verdade", verde),
    "chave_publica": ("PUBLIC KEY como Secret Key — corrija na opção 6", vermelho),
    "chave_invalida": ("SECRET KEY INVÁLIDA — corrija na opção 6", vermelho),
}
CORES_STATUS = {
    "pago": verde, "pendente": amarelo, "expirado": cinza,
    "estornado": vermelho, "falhou": vermelho, "cancelado": cinza,
}


def fmt(centavos):
    return f"R$ {centavos / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def fmt_reais(valor):
    return fmt(round(float(valor or 0) * 100))


def limpar():
    os.system("cls" if os.name == "nt" else "clear")


def perguntar(texto):
    try:
        return input(texto).strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return ""


def mostrar_avisos():
    with TRAVA_AVISOS:
        avisos, AVISOS[:] = AVISOS[:], []
    for aviso in avisos:
        print(verde(aviso))


def pausa():
    mostrar_avisos()
    perguntar("\nAperte Enter para voltar ao menu...")


def cabecalho():
    rotulo, pintar = ROTULOS_MODO[MODO]
    print(ciano("╔" + "═" * 54 + "╗"))
    print(ciano("║") + negrito(f"  PIX CMD PRO v{VERSAO} — cobranças Pix via LofyPay").ljust(54) + ciano("║"))
    print(ciano("║") + ("  " + pintar(rotulo)).ljust(54 + (len(pintar(rotulo)) - len(rotulo))) + ciano("║"))
    print(ciano("╚" + "═" * 54 + "╝"))


def resumo_dashboard():
    hoje = datetime.now().strftime("%Y-%m-%d")
    mes = datetime.now().strftime("%Y-%m")
    with conectar() as conn:
        def soma(where, params=()):
            # Só o modo atual (teste/demo não infla a produção) e o dia
            # no horário local: pago_em é UTC, então converte antes.
            return conn.execute(
                f"SELECT COALESCE(SUM(valor_centavos),0) AS t FROM pagamentos "
                f"WHERE status='pago' AND modo=? {where}", (MODO, *params),
            ).fetchone()["t"]
        total_hoje = soma(
            "AND substr(datetime(pago_em,'localtime'),1,10)=?", (hoje,))
        total_mes = soma(
            "AND substr(datetime(pago_em,'localtime'),1,7)=?", (mes,))
        total = soma("")
        pendentes = conn.execute(
            "SELECT COUNT(*) AS n FROM pagamentos "
            "WHERE status='pendente' AND modo=?", (MODO,)
        ).fetchone()["n"]
    verificacao = (
        ULTIMA_VERIFICACAO[0].strftime("%H:%M:%S") if ULTIMA_VERIFICACAO[0] else "—"
    )
    conexao = {True: verde("online"), False: vermelho("sem conexão"), None: cinza("—")}[CONEXAO_OK[0]]
    print(f"  Hoje: {negrito(fmt(total_hoje))}   Mês: {negrito(fmt(total_mes))}   "
          f"Total: {negrito(fmt(total))}")
    print(f"  Pendentes: {amarelo(str(pendentes))}   LofyPay: {conexao}   "
          f"Última verificação: {verificacao}")
    print(cinza("  Reconhecimento automático ligado (sem webhook)"))


def desenhar_qr(codigo):
    if segno is None:
        print(amarelo("(QR Code indisponível: pasta 'segno' não encontrada)"))
        return
    qr = segno.make(codigo, error="m")
    matriz = [list(linha) for linha in qr.matrix]
    largura = len(matriz[0]) + 4
    linhas = [[0] * largura, [0] * largura]
    for linha in matriz:
        linhas.append([0, 0] + linha + [0, 0])
    linhas += [[0] * largura, [0] * largura]
    if len(linhas) % 2:
        linhas.append([0] * largura)
    for i in range(0, len(linhas), 2):
        cima, baixo = linhas[i], linhas[i + 1]
        texto = ""
        for a, b in zip(cima, baixo):
            # módulos escuros sobre fundo claro (padrão do QR Code)
            texto += " " if a and b else "▄" if a else "▀" if b else "█"
        print(texto)


def copiar(texto):
    try:
        if os.name == "nt":
            subprocess.run("clip", input=texto.encode("utf-16le"), check=True)
            return True
        if shutil.which("termux-clipboard-set"):
            subprocess.run(["termux-clipboard-set", texto], check=True)
            return True
    except Exception:
        pass
    return False


def data_local(iso):
    try:
        dt = datetime.fromisoformat(iso)
        return dt.astimezone().strftime("%d/%m/%Y %H:%M")
    except Exception:
        return iso or ""


def restante(p):
    if p["status"] != "pendente" or not p["expira_em"]:
        return ""
    try:
        falta = datetime.fromisoformat(p["expira_em"]) - agora_dt()
    except Exception:
        return ""
    if falta.total_seconds() <= 0:
        return " (validade vencida — aguardando confirmação da LofyPay)"
    minutos = int(falta.total_seconds() // 60)
    return f" (expira em {minutos} min)"


def mostrar_cobranca(p):
    print(f"\n{negrito(fmt(p['valor_centavos']))}"
          + (f" — {p['cliente']}" if p["cliente"] else ""))
    pintar = CORES_STATUS.get(p["status"], negrito)
    print(f"Status: {pintar(p['status'].upper())}{restante(p)}")
    print()
    desenhar_qr(p["copia_e_cola"])
    print("\nCódigo copia e cola:")
    print(p["copia_e_cola"])
    if copiar(p["copia_e_cola"]):
        print(cinza("(código copiado para a área de transferência)"))
    else:
        print(amarelo("(não consegui copiar sozinho neste aparelho — "
                      "copie o código acima manualmente)"))


def buscar(pid):
    with conectar() as conn:
        row = conn.execute("SELECT * FROM pagamentos WHERE id=?", (pid,)).fetchone()
    return dict(row) if row else None


def _enter_pressionado():
    """True se o usuário apertou Enter, sem bloquear (Windows e Termux)."""
    try:
        if os.name == "nt":
            import msvcrt
            if msvcrt.kbhit():
                return msvcrt.getch() in (b"\r", b"\n")
            return False
        import select
        if select.select([sys.stdin], [], [], 0)[0]:
            sys.stdin.readline()
            return True
    except Exception:
        pass
    return False


def aguardar_pagamento(p):
    """Tela de espera: atualiza sozinha até pagar/expirar ou Enter."""
    print("\nAguardando pagamento... (Enter volta ao menu, a cobrança continua)")
    print(cinza("O reconhecimento é automático, sem webhook."))
    inicio = time.monotonic()
    while not _enter_pressionado():
        atual = buscar(p["id"])
        if atual and atual["status"] != "pendente":
            print(verde(f"\n*** {fmt(atual['valor_centavos'])}: "
                        f"{atual['status'].upper()} ***"))
            return atual
        decorrido = int(time.monotonic() - inicio)
        print(f"\r  aguardando há {decorrido // 60:02d}:{decorrido % 60:02d} "
              f"{restante(atual or p)}   ", end="", flush=True)
        time.sleep(1)
    print()
    return buscar(p["id"]) or p


def acoes_cobranca(p):
    while True:
        mostrar_avisos()
        print("\n[1] Aguardar pagamento (tela ao vivo)")
        print("[2] Copiar código de novo")
        print("[3] Enviar pelo WhatsApp")
        if MODO in ("demo", "teste") and p["status"] == "pendente":
            print("[4] Simular pagamento" + (" (sandbox)" if MODO == "teste" else " (demo)"))
        print("[0] Voltar ao menu")
        escolha = perguntar("Escolha: ")
        if escolha == "0":
            return
        if escolha == "1":
            if p["status"] == "pendente":
                p = aguardar_pagamento(p)
            else:
                print(f"Status: {p['status']}")
        elif escolha == "2":
            print("Copiado!" if copiar(p["copia_e_cola"])
                  else "Não consegui copiar neste aparelho.")
        elif escolha == "3":
            mensagem = (f"Pagamento Pix de {fmt(p['valor_centavos'])}\n"
                        f"Código copia e cola:\n{p['copia_e_cola']}")
            url = "https://wa.me/?text=" + quote(mensagem)
            if eh_termux() and shutil.which("termux-open-url"):
                subprocess.Popen(["termux-open-url", url],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                print("Abrindo o WhatsApp...")
            elif os.name == "nt":
                subprocess.Popen(["cmd", "/c", "start", "", url])
                print("Abrindo o WhatsApp no navegador...")
            else:
                print("Abra este link:\n" + url)
        elif escolha == "4" and MODO in ("demo", "teste") and p["status"] == "pendente":
            try:
                if MODO == "teste":
                    simular_pagamento_sandbox(p["id_externo"])
                    print("Pagamento simulado no sandbox.")
                    p = aguardar_pagamento(p)
                else:
                    with conectar() as conn:
                        conn.execute(
                            "UPDATE pagamentos SET status='pago', pago_em=? WHERE id=?",
                            (agora(), p["id"]),
                        )
                    p = buscar(p["id"])
                    print(verde("Status agora: PAGO (demonstração)"))
            except Exception as erro:
                print(vermelho(f"Erro: {erro}"))
        else:
            print("Opção inválida.")


def parse_valor(texto):
    """Valor digitado -> centavos. Aceita 25,50 / 25.50 / 1.234,56 /
    1234.56 / 25. Ponto sozinho em grupos de 3 é milhar (1.234 =
    R$ 1.234,00, não R$ 1,23). Rejeita mais de 2 casas decimais em vez
    de arredondar em silêncio, e qualquer letra/símbolo estranho."""
    texto = texto.strip().replace("R$", "").replace(" ", "")
    if not texto or any(c not in "0123456789.," for c in texto):
        raise ValueError
    if "," in texto and "." in texto:
        if texto.count(",") > 1:
            raise ValueError
        inteiro, _, decimais = texto.rpartition(",")
        inteiro = inteiro.replace(".", "")
    elif "," in texto:
        if texto.count(",") > 1:
            raise ValueError
        inteiro, _, decimais = texto.partition(",")
    elif "." in texto:
        partes = texto.split(".")
        if all(len(p) == 3 for p in partes[1:]) and partes[0] not in ("", "0"):
            inteiro, decimais = "".join(partes), ""  # 1.234 = milhar
        elif texto.count(".") > 1:
            raise ValueError
        else:
            inteiro, _, decimais = texto.partition(".")
    else:
        inteiro, decimais = texto, ""
    if not inteiro.isdigit() or (decimais and not decimais.isdigit()):
        raise ValueError
    if len(decimais) > 2:
        raise ValueError
    centavos = int(inteiro) * 100 + int((decimais + "00")[:2] or 0)
    if centavos <= 0:
        raise ValueError
    return centavos


def menu_novo_pagamento():
    limpar(); cabecalho()
    print(negrito("\nNOVO PAGAMENTO\n"))
    if MODO == "producao":
        print(vermelho("ATENÇÃO: PRODUÇÃO REAL — a cobrança vale dinheiro de verdade.\n"))
    texto = perguntar("Valor (R$) [0 cancela]: ")
    if texto in ("", "0"):
        return
    try:
        centavos = parse_valor(texto)
    except ValueError:
        print(vermelho("Valor inválido. Exemplo: 25,00"))
        pausa(); return
    cliente = perguntar("Cliente (opcional): ")[:80]
    documento = re.sub(r"\D", "", perguntar("CPF/CNPJ do cliente (opcional): "))
    if documento and len(documento) not in (11, 14):
        print(vermelho("Documento inválido: CPF tem 11 dígitos, CNPJ tem 14."))
        pausa(); return
    email = perguntar("E-mail do cliente (opcional): ")[:120]
    if email and "@" not in email:
        print(vermelho("E-mail inválido."))
        pausa(); return
    descricao = perguntar("Descrição (opcional): ")[:120]

    # proteção contra cobrança duplicada por engano
    with conectar() as conn:
        duplicada = conn.execute(
            "SELECT * FROM pagamentos WHERE status='pendente' "
            "AND valor_centavos=? AND cliente=? "
            "AND criado_em > ? ORDER BY criado_em DESC LIMIT 1",
            (centavos, cliente,
             (agora_dt() - timedelta(minutes=2)).isoformat(timespec="seconds")),
        ).fetchone()
    if duplicada:
        print(amarelo(f"\nJá existe uma cobrança pendente igual "
                      f"({fmt(centavos)} — {cliente or 'sem cliente'}) "
                      f"criada há pouco."))
        if perguntar("Criar outra mesmo assim? [s/N]: ").lower() != "s":
            p = dict(duplicada)
            limpar(); cabecalho(); mostrar_cobranca(p); acoes_cobranca(p)
            return

    print(f"\nResumo: {negrito(fmt(centavos))}"
          f"{' — ' + cliente if cliente else ''}"
          f" · validade {VALIDADE_MIN} min · modo {MODO}")
    if perguntar("Gerar cobrança? [S/n]: ").lower() == "n":
        return
    pid = uuid.uuid4().hex[:12]
    referencia = f"pixcmd-{pid}"
    print(cinza("Gerando cobrança na LofyPay...") if MODO != "demo"
          else cinza("Gerando cobrança de demonstração..."))
    try:
        id_externo, codigo = criar_cobranca(
            centavos, cliente, documento, email, descricao, referencia
        )
    except Exception as erro:
        print(vermelho(f"\nErro: {erro}"))
        log(f"erro ao criar cobrança: {erro}")
        pausa(); return
    expira = (agora_dt() + timedelta(minutes=VALIDADE_MIN)).isoformat(timespec="seconds")
    with conectar() as conn:
        conn.execute(
            "INSERT INTO pagamentos (id, valor_centavos, cliente, descricao,"
            " copia_e_cola, id_externo, criado_em, documento, email, expira_em, modo)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (pid, centavos, cliente, descricao, codigo, id_externo, agora(),
             documento, email, expira, MODO),
        )
    log(f"cobrança criada id={pid} valor={centavos} modo={MODO}")
    p = buscar(pid)
    limpar(); cabecalho(); mostrar_cobranca(p); acoes_cobranca(p)


def linha_pagamento(i, p):
    pintar = CORES_STATUS.get(p["status"], negrito)
    return (f"[{i}] {fmt(p['valor_centavos']):>12} · {pintar(p['status']):<18} · "
            f"{(p['cliente'] or 'sem cliente')[:24]:<24} · {data_local(p['criado_em'])}")


def menu_historico():
    limpar(); cabecalho()
    busca = perguntar("\nBuscar por cliente/descrição [Enter = todos]: ")
    with conectar() as conn:
        if busca:
            linhas = conn.execute(
                "SELECT * FROM pagamentos WHERE cliente LIKE ? OR descricao LIKE ? "
                "ORDER BY criado_em DESC LIMIT 30",
                (f"%{busca}%", f"%{busca}%"),
            ).fetchall()
        else:
            linhas = conn.execute(
                "SELECT * FROM pagamentos ORDER BY criado_em DESC LIMIT 30"
            ).fetchall()
    print(negrito(f"\nHISTÓRICO ({len(linhas)} mais recentes)\n"))
    if not linhas:
        print("Nenhum pagamento encontrado.")
        pausa(); return
    for i, p in enumerate(linhas, 1):
        print(linha_pagamento(i, p))
    escolha = perguntar("\nNúmero para abrir a cobrança [0 volta]: ")
    if escolha.isdigit() and 1 <= int(escolha) <= len(linhas):
        p = dict(linhas[int(escolha) - 1])
        limpar(); cabecalho(); mostrar_cobranca(p); acoes_cobranca(p)


def menu_pendentes():
    limpar(); cabecalho()
    with conectar() as conn:
        linhas = conn.execute(
            "SELECT * FROM pagamentos WHERE status='pendente' AND modo=? "
            "ORDER BY criado_em DESC", (MODO,)
        ).fetchall()
    print(negrito(f"\nPENDENTES: {len(linhas)}\n"))
    for i, p in enumerate(linhas, 1):
        print(linha_pagamento(i, p) + restante(p))
    if MODO != "demo":
        print(cinza("\nVerificação automática a cada poucos segundos, sem webhook."))
    escolha = perguntar("\nNúmero para abrir [0 volta]: ")
    if escolha.isdigit() and 1 <= int(escolha) <= len(linhas):
        p = dict(linhas[int(escolha) - 1])
        limpar(); cabecalho(); mostrar_cobranca(p); acoes_cobranca(p)


def menu_saldo():
    limpar(); cabecalho()
    print(negrito("\nSALDO LOFYPAY\n"))
    if MODO == "demo":
        print(amarelo("Sem chave configurada. Configure na opção 6."))
        pausa(); return
    print(cinza("Consultando..."))
    try:
        saldo = consultar_saldo()
    except Exception as erro:
        print(vermelho(f"Erro: {erro}"))
        pausa(); return
    print(f"  Disponível:  {verde(fmt_reais(saldo.get('available')))}")
    print(f"  Bloqueado:   {fmt_reais(saldo.get('blocked'))}")
    print(f"  A receber:   {fmt_reais(saldo.get('receivable'))}")
    if saldo.get("next_release_at"):
        print(f"  Próxima liberação: {data_local(saldo['next_release_at'])}")
    print(cinza(f"  Ambiente: {saldo.get('environment', '?')} · "
                f"consultado em {data_local(saldo.get('as_of', ''))}"))
    pausa()


def menu_relatorios():
    limpar(); cabecalho()
    print(negrito("\nRELATÓRIOS\n"))
    hoje = datetime.now().strftime("%Y-%m-%d")
    mes = datetime.now().strftime("%Y-%m")
    with conectar() as conn:
        for rotulo, where, params in [
            ("Hoje", "substr(datetime(pago_em,'localtime'),1,10)=?", (hoje,)),
            ("Este mês", "substr(datetime(pago_em,'localtime'),1,7)=?", (mes,)),
            ("Total", "1=1", ()),
        ]:
            row = conn.execute(
                f"SELECT COUNT(*) AS n, COALESCE(SUM(valor_centavos),0) AS t, "
                f"COALESCE(AVG(valor_centavos),0) AS m FROM pagamentos "
                f"WHERE status='pago' AND modo=? AND {where}", (MODO, *params),
            ).fetchone()
            print(f"  {rotulo:<10} {row['n']:>4} pagamentos · {fmt(row['t'])}"
                  f" · ticket médio {fmt(round(row['m']))}")
        por_status = conn.execute(
            "SELECT status, COUNT(*) AS n FROM pagamentos WHERE modo=? "
            "GROUP BY status", (MODO,)
        ).fetchall()
    print("\n  Por status: " + " · ".join(f"{r['status']} {r['n']}" for r in por_status))
    if perguntar("\nExportar histórico completo para CSV? [s/N]: ").lower() == "s":
        destino = PASTA / f"historico-pix-{datetime.now():%Y%m%d-%H%M}.csv"
        with conectar() as conn:
            linhas = conn.execute(
                "SELECT * FROM pagamentos ORDER BY criado_em"
            ).fetchall()
        with destino.open("w", newline="", encoding="utf-8-sig") as f:
            escritor = csv.writer(f, delimiter=";")
            escritor.writerow(["id", "valor", "cliente", "documento", "email",
                               "descricao", "status", "modo", "criado_em",
                               "pago_em", "id_lofypay"])
            for p in linhas:
                escritor.writerow([
                    p["id"], f"{p['valor_centavos'] / 100:.2f}".replace(".", ","),
                    p["cliente"], p["documento"], p["email"], p["descricao"],
                    p["status"], p["modo"], data_local(p["criado_em"]),
                    data_local(p["pago_em"] or ""), p["id_externo"],
                ])
        print(verde(f"Exportado: {destino.name} ({len(linhas)} registros)"))
    pausa()


def menu_configuracoes():
    limpar(); cabecalho()
    print(negrito("\nCONFIGURAÇÕES\n"))
    print("Secret Key:", resumo_chave(CHAVE, [("sk_test_", "teste"),
                                                ("sk_live_", "PRODUÇÃO"),
                                                ("pk_", "public key (errada aqui)")]))
    print("Public Key:", resumo_chave(CHAVE_PUBLICA, [("pk_test_", "teste"),
                                                        ("pk_live_", "produção")]))
    print(f"Validade da cobrança: {VALIDADE_MIN} minutos")
    print(f"Som ao receber: {'ligado' if SOM else 'desligado'}")
    print("\n[1] Adicionar / trocar chaves da API")
    print("[2] Testar conexão e chave")
    print("[3] Validade da cobrança")
    print("[4] Ligar/desligar som")
    print("[5] Remover chaves salvas")
    print("[0] Voltar")
    escolha = perguntar("Escolha: ")
    if escolha == "1":
        configurar_chaves()
    elif escolha == "2":
        print(cinza("\nTestando..."))
        try:
            resultado = testar_conexao()
            print("API LofyPay:", verde("no ar") if resultado["api_no_ar"]
                  else vermelho("fora do ar / sem internet"))
            if "saldo" in resultado:
                print(verde("Chave válida!") +
                      f" Ambiente {resultado['saldo'].get('environment', '?')}, "
                      f"saldo disponível {fmt_reais(resultado['saldo'].get('available'))}")
            elif MODO == "demo":
                print(amarelo("Sem chave: modo demonstração."))
        except Exception as erro:
            print(vermelho(f"Erro: {erro}"))
        pausa()
    elif escolha == "3":
        texto = perguntar("Validade em minutos (1 a 1440): ")
        if texto.isdigit() and 1 <= int(texto) <= 1440:
            config = _ler_config()
            config["validade_min"] = int(texto)
            _gravar_config(config)
            recarregar_config()
            print(verde(f"Validade: {VALIDADE_MIN} minutos"))
        else:
            print(vermelho("Valor inválido."))
        pausa()
    elif escolha == "4":
        config = _ler_config()
        config["som"] = not SOM
        _gravar_config(config)
        recarregar_config()
        print(verde(f"Som {'ligado' if SOM else 'desligado'}."))
        pausa()
    elif escolha == "5":
        if perguntar("Remover as chaves salvas? Digite SIM: ") == "SIM":
            remover_chaves()
            print(amarelo("Chaves removidas. Modo demonstração."))
        pausa()


def configurar_chaves():
    print("\nCole as chaves (não aparecem na tela). Enter vazio mantém a atual.")
    print(cinza("Produção real: Secret Key sk_live_... · Teste: sk_test_..."))
    print(cinza("A Public Key (pk_...) é opcional: o Pix não usa, fica guardada."))
    try:
        secret = getpass.getpass("Secret Key: ")
        public = getpass.getpass("Public Key (opcional): ")
    except (EOFError, KeyboardInterrupt):
        print("\nCancelado.")
        pausa(); return
    if secret.strip().startswith("sk_live_"):
        print(vermelho("\nATENÇÃO: chave de PRODUÇÃO — dinheiro real, "
                       "cobranças e saques na sua conta."))
        if perguntar("Digite SIM para salvar: ") != "SIM":
            print("Cancelado.")
            pausa(); return
    try:
        salvar_chaves(secret, public)
        rotulo, pintar = ROTULOS_MODO[MODO]
        print(verde("\nChaves salvas neste aparelho. Modo agora: ") + pintar(rotulo))
        if MODO in ("teste", "producao"):
            print(cinza("Testando a chave na LofyPay..."))
            try:
                saldo = consultar_saldo()
                print(verde("Chave válida e funcionando!") +
                      f" Saldo disponível: {fmt_reais(saldo.get('available'))}")
            except Exception as erro:
                print(amarelo(f"A chave foi salva, mas o teste falhou: {erro}"))
    except ValueError as erro:
        print(vermelho(f"\nErro: {erro}"))
    pausa()


def assistente_inicial():
    """Primeira vez sem chave: oferece configurar produção/teste."""
    limpar(); cabecalho()
    print(negrito("\nBEM-VINDO AO PIX CMD PRO\n"))
    print("Nenhuma chave da LofyPay configurada ainda.")
    print("[1] Configurar agora (produção real ou teste)")
    print("[2] Usar em modo demonstração por enquanto")
    if perguntar("Escolha: ") == "1":
        configurar_chaves()


def main():
    recarregar_config()
    iniciar_banco()
    log(f"iniciado v{VERSAO} modo={MODO}")
    threading.Thread(target=verificar_pendentes, daemon=True).start()
    if MODO == "demo" and not _ler_config().get("ja_configurou"):
        assistente_inicial()
        config = _ler_config()
        config["ja_configurou"] = True
        _gravar_config(config)
    while True:
        limpar(); cabecalho()
        mostrar_avisos()
        print()
        resumo_dashboard()
        print()
        print(f"  {ciano('[1]')} Novo pagamento")
        print(f"  {ciano('[2]')} Histórico")
        print(f"  {ciano('[3]')} Pagamentos pendentes")
        print(f"  {ciano('[4]')} Saldo LofyPay")
        print(f"  {ciano('[5]')} Relatórios e exportação")
        print(f"  {ciano('[6]')} Configurações e chaves da API")
        print(f"  {ciano('[0]')} Sair")
        escolha = perguntar("\nEscolha: ")
        try:
            if escolha == "1":
                menu_novo_pagamento()
            elif escolha == "2":
                menu_historico()
            elif escolha == "3":
                menu_pendentes()
            elif escolha == "4":
                menu_saldo()
            elif escolha == "5":
                menu_relatorios()
            elif escolha == "6":
                menu_configuracoes()
            elif escolha == "0":
                print("Até logo!")
                return
        except KeyboardInterrupt:
            print()
            continue
        except Exception as erro:
            log(f"erro inesperado: {erro!r}")
            print(vermelho(f"\nAlgo deu errado: {erro}"))
            print(cinza("Detalhes em pix_cmd.log. O programa continua aberto."))
            pausa()


if __name__ == "__main__":
    main()
