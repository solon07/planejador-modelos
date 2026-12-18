"""Etapa 2 (b): coletores locais de cota, sem rede própria, sem op e sem ler credenciais.

Desenho reaproveitado do agent-router (MIT, github.com/nourhelmi/agent-router, src/quota.ts, lido em 15/12/2026):
- Codex: uma troca curta com `codex app-server` (JSON-RPC por linha): initialize, initialized e
  account/rateLimits/read. O instante da leitura é o de antes da chamada. Argv fixo, sem shell, saída limitada,
  o grupo de processos é morto no fim e pedidos do servidor são recusados.
- Claude Code: a statusline recebe no stdin o objeto rate_limits (doc oficial: code.claude.com/docs/en/statusline).
  Um wrapper grava só a projeção desse objeto e repassa o stdin ao comando de statusline que já existia.

Regra A (5 min) e statusline: a statusline é redesenhada a cada poucos segundos com o MESMO rate_limits da última
resposta da API. Carimbar a hora do redesenho "refrescaria" uma leitura velha. Por isso o instante só avança quando
a assinatura da sessão muda (rate_limits, total_api_duration_ms ou total_cost_usd), isto é, quando houve resposta nova.
Entre sessões paralelas, vale a captura mais recente e, no empate, o menor saldo.
"""
from contextlib import closing
from datetime import timedelta
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import tempfile
import time

from fontes import LOCAIS, agora, data, dt, leitura, numero, pseudo

# PLANEJADOR_ESTADO desvia o diretório de estado (testes); sem ela, .estado/ ao lado do código.
ESTADO_DIR = Path(os.environ.get('PLANEJADOR_ESTADO') or Path(__file__).resolve().parent/'.estado')
STATUSLINE = ESTADO_DIR/'claude-statusline.json'
CODEX = ('codex', 'app-server')
LIMITE_SAIDA = 1_000_000
SESSOES_MAX = 50
GUARDA = timedelta(days=8)


class ErroColetor(OSError):
    """Falha do coletor, sem texto do provedor nem identidade."""


# ---------------------------------------------------------------- Codex

def rpc_codex(comando=CODEX, timeout=8.0):
    """account/rateLimits/read pelo cliente oficial instalado. Devolve o 'result' do pedido 2."""
    try:
        p = subprocess.Popen(list(comando), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             start_new_session=True, env=_env())
    except OSError as e:
        raise ErroColetor('cliente do Codex indisponível') from e

    def enviar(obj):
        p.stdin.write((json.dumps(obj)+'\n').encode())
        p.stdin.flush()
    fim = time.monotonic()+timeout
    buf, lidos, iniciado = b'', 0, False
    try:
        enviar({'id': 1, 'method': 'initialize', 'params': {'clientInfo': {'name': 'planejador', 'version': '0.2'}}})
        while True:
            resta = fim-time.monotonic()
            if resta <= 0:
                raise TimeoutError()
            pronto, _, _ = select.select([p.stdout], [], [], min(resta, 1.0))
            if not pronto:
                continue
            bloco = os.read(p.stdout.fileno(), 65536)
            if not bloco:
                raise ErroColetor('o Codex terminou antes da resposta de cota')
            lidos += len(bloco)
            if lidos > LIMITE_SAIDA:
                raise ErroColetor('saída do Codex grande demais')
            buf += bloco
            while b'\n' in buf:
                linha, buf = buf.split(b'\n', 1)
                if not linha.strip():
                    continue
                msg = json.loads(linha)
                if not isinstance(msg, dict):
                    raise ValueError('mensagem inválida')
                if 'method' in msg:
                    if 'id' in msg:
                        raise ErroColetor('o Codex pediu uma ação; o coletor só lê cota')
                    continue  # notificação
                if msg.get('error') is not None:
                    raise ErroColetor('o Codex recusou a leitura de cota; nenhuma autenticação foi alterada')
                if msg.get('id') == 1 and not iniciado:
                    iniciado = True
                    enviar({'method': 'initialized', 'params': {}})
                    enviar({'id': 2, 'method': 'account/rateLimits/read',
                            'params': {'excludeResetCreditDetails': True, 'supportsLunaReserve': False}})
                elif msg.get('id') == 2 and iniciado:
                    if not isinstance(msg.get('result'), dict):
                        raise ValueError('resposta sem result')
                    return msg['result']
                else:
                    raise ValueError('resposta inesperada')
    finally:
        try:
            os.killpg(p.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        p.wait(timeout=2)
        for f in (p.stdin, p.stdout):
            try:
                f.close()
            except OSError:
                pass


def _env():
    # Só o necessário para o cliente achar a própria configuração; nada do planejador vai junto.
    return {k: os.environ[k] for k in ('PATH', 'HOME', 'CODEX_HOME', 'XDG_CONFIG_HOME', 'LANG') if k in os.environ}


def nome_janela(minutos):
    """Nome pela duração, não pela posição: 300 -> 5h, 10080 -> 7d."""
    if isinstance(minutos, bool) or not isinstance(minutos, int) or minutos <= 0:
        return None
    if minutos % 1440 == 0:
        return f'{minutos//1440}d'
    if minutos % 60 == 0:
        return f'{minutos//60}h'
    return f'{minutos}min'


def normalizar_codex(raw, em, fonte='codex-app'):
    """Janelas do balde 'codex' viram '5h' e '7d'; outros baldes ganham prefixo 'balde:'.
    Balde com limite atingido, controle de gasto atingido ou uso ordinário negado fica com saldo 0."""
    if not isinstance(raw, dict):
        raise ValueError('resposta sem objeto')
    baldes = dict(raw.get('rateLimitsByLimitId') or {})
    legado = raw.get('rateLimits')
    if isinstance(legado, dict):
        lid = legado.get('limitId') or 'codex'
        if lid not in baldes:
            baldes[lid] = legado
        elif baldes[lid] != legado:
            baldes['legado:'+lid] = legado  # visões divergentes: as duas restringem
    if len(baldes) > 30:
        raise ValueError('baldes demais')
    negado = raw.get('ordinaryUsageAllowed') is False
    saida = {}
    for bid, b in baldes.items():
        if not isinstance(b, dict) or not isinstance(bid, str) or len(bid) > 64:
            raise ValueError('balde inválido')
        if b.get('spendControlReached') not in (None, True, False):
            raise ValueError('controle de gasto inválido')
        travado = negado or b.get('rateLimitReachedType') is not None or b.get('spendControlReached') is True
        prefixo = '' if bid == 'codex' else bid+':'
        for campo in ('primary', 'secondary'):
            w = b.get(campo)
            if w is None:
                continue
            nome = nome_janela(w.get('windowDurationMins')) or campo
            usado = numero(w['usedPercent'])
            saldo = 0 if travado else max(0, 100-usado)
            q = leitura(fonte, saldo, '%', em, w.get('resetsAt'))
            q['janela_min'] = w.get('windowDurationMins')
            saida[prefixo+nome] = q
        ind = b.get('individualLimit')
        if isinstance(ind, dict) and ind.get('remainingPercent') is not None:
            saldo = 0 if travado else max(0, min(100, float(ind['remainingPercent'])))
            saida[prefixo+'individual'] = leitura(fonte, saldo, '%', em, ind.get('resetsAt'))
    if not saida:
        raise ValueError('nenhuma janela de cota na resposta')
    return saida


def coletar_codex(relogio=agora, rpc=rpc_codex):
    em = relogio()  # instante de antes da chamada: consumo durante ela fica depois, o lado conservador
    return normalizar_codex(rpc(), em)


# ---------------------------------------------------------------- Claude Code (statusline)

def _janelas(rl):
    """Projeção mínima de rate_limits: só porcentagem usada e reset de cada janela conhecida."""
    if not isinstance(rl, dict):
        return None
    out = {}
    for k in ('five_hour', 'seven_day', 'spend_limit'):
        w = rl.get(k)
        if isinstance(w, dict):
            v, r = w.get('used_percentage'), w.get('resets_at')
            if isinstance(v, (int, float)) and not isinstance(v, bool) and isinstance(r, (int, float)) and not isinstance(r, bool):
                out[k] = {'used_percentage': v, 'resets_at': r}
    return out


def capturar_statusline(bruto, caminho=STATUSLINE, relogio=agora):
    """Grava a projeção de rate_limits da sessão. Nunca levanta: a statusline não pode quebrar por causa disto.
    Devolve True se gravou."""
    try:
        d = json.loads(bruto)
        if not isinstance(d, dict):
            return False
        sessao = pseudo(str(d.get('session_id') or 'sem-sessao'))
        janelas = _janelas(d.get('rate_limits'))
        custo = d.get('cost') if isinstance(d.get('cost'), dict) else {}
        assinatura = sha256(json.dumps([janelas, custo.get('total_api_duration_ms'), custo.get('total_cost_usd')],
                                       sort_keys=True).encode()).hexdigest()[:16]
        caminho = Path(caminho)
        caminho.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with open(caminho.with_suffix('.lock'), 'a') as trava:
            os.chmod(trava.fileno(), 0o600)
            fcntl.flock(trava, fcntl.LOCK_EX)
            atual = _ler(caminho)
            t = relogio()
            ant = atual.get(sessao)
            if ant and ant.get('assinatura') == assinatura:
                ant['visto'] = t  # mesma resposta redesenhada: o instante da leitura não avança
            else:
                atual[sessao] = dict(assinatura=assinatura, em=t, visto=t, rate_limits=janelas)
            limite = dt(t)-GUARDA
            vivas = sorted(((k, v) for k, v in atual.items() if data(v.get('visto')) and dt(v['visto']) > limite),
                           key=lambda kv: kv[1]['visto'], reverse=True)[:SESSOES_MAX]
            fd, tmp = tempfile.mkstemp(dir=caminho.parent, prefix='.statusline-')
            with os.fdopen(fd, 'w') as f:
                json.dump(dict(vivas), f)
            os.chmod(tmp, 0o600)
            os.replace(tmp, caminho)
        return True
    except Exception:  # noqa: BLE001 - a statusline do usuário vem antes de qualquer coleta
        return False


def _ler(caminho):
    try:
        d = json.loads(Path(caminho).read_text())
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def ler_statusline(caminho=STATUSLINE, fonte='claude-statusline'):
    """Janelas 5h, 7d e gasto da captura mais recente com rate_limits; no empate, o menor saldo.
    Devolve (leituras, diagnóstico). Sem captura com rate_limits, leituras vazias."""
    sessoes = _ler(caminho)
    com = [v for v in sessoes.values() if isinstance(v, dict) and v.get('rate_limits') and data(v.get('em'))]
    diag = dict(sessoes=len(sessoes), com_rate_limits=len(com))
    if not com:
        return {}, diag
    saida = {}
    for nome, chave in (('5h', 'five_hour'), ('7d', 'seven_day'), ('gasto', 'spend_limit')):
        candidatos = []
        for v in com:
            w = v['rate_limits'].get(chave)
            if not w:
                continue
            try:
                usado = float(w['used_percentage'])
            except (TypeError, ValueError):
                continue
            q = leitura(fonte, 100-usado if 0 <= usado <= 100 else None, '%', v['em'], w.get('resets_at'))
            if q['saldo'] is not None:
                candidatos.append((dt(q['em']), -q['saldo'], q))
        if candidatos:
            saida[nome] = max(candidatos, key=lambda c: (c[0], c[1]))[2]
    diag['em'] = max((q['em'] for q in saida.values()), default=None)
    return saida, diag


# ---------------------------------------------------------------- Claude (cache do LifeOS) e fonte combinada

LIFEOS_USAGE = Path.home()/'.cache'/'lifeos-statusline'/'usage.json'


def ler_lifeos(caminho=LIFEOS_USAGE, fonte='claude-lifeos'):
    """5h e 7d do cache que o LifeOS renova (endpoint de uso da conta claude.ai). Só leitura.
    O instante é o fetched_at do cache (hora da consulta ao endpoint), como no próprio LifeOS; sem ele, a hora de
    gravação do arquivo. Um arquivo tocado depois da consulta não rejuvenesce a leitura."""
    try:
        mtime = os.stat(caminho).st_mtime
        d = json.loads(Path(caminho).read_text())
    except (OSError, ValueError):
        return {}, dict(lifeos='sem cache legível')
    f = d.get('fetched_at') if isinstance(d, dict) else None
    em = data(f if isinstance(f, (int, float)) and not isinstance(f, bool) and 0 < f <= mtime + 300 else mtime)
    saida = {}
    for nome, chave in (('5h', 'five_hour'), ('7d', 'seven_day')):
        w = d.get(chave) if isinstance(d, dict) else None
        if not isinstance(w, dict):
            continue
        v = w.get('utilization_precise', w.get('utilization'))
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v <= 100:
            continue
        saida[nome] = leitura(fonte, 100-v, '%', em, w.get('resets_at'))
    extra = d.get('extra_usage') if isinstance(d, dict) else None
    diag = dict(lifeos='lido' if saida else 'sem janelas', em_lifeos=em)
    if isinstance(extra, dict) and isinstance(extra.get('is_enabled'), bool):
        diag['extra_usage_ligado'] = extra['is_enabled']  # evidência para o atestado sem_excedente, não decide sozinho
    return saida, diag


def ler_claude_local(fonte='claude-local', statusline=ler_statusline, lifeos=ler_lifeos):
    """A leitura mais recente de cada janela entre a statusline e o cache do LifeOS; no empate, o menor saldo."""
    a, da = statusline()
    b, db_ = lifeos()
    saida = {}
    for nome in set(a) | set(b):
        cands = [q for q in (a.get(nome), b.get(nome)) if q and q.get('saldo') is not None and data(q.get('em'))]
        if cands:
            q = dict(max(cands, key=lambda q: (dt(q['em']), -q['saldo'])))
            q['origem'] = q['fonte']
            q['fonte'] = fonte
            saida[nome] = q
    return saida, {**da, **db_}


def repassar(bruto, seguinte):
    """Roda o comando de statusline anterior com o mesmo stdin e devolve o código dele."""
    if not seguinte:
        return 0
    try:
        return subprocess.run(seguinte, input=bruto, timeout=10).returncode
    except (OSError, subprocess.SubprocessError):
        return 0

