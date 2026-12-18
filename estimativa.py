"""Etapa 2 (f): estimativa da regra A pelo call_logs do OmniRoute (decisão D2 B, 15/12/2026).

Só leitura (mode=ro e query_only) e só colunas de resumo da tabela call_logs: instante, conexão, status e
contagens de tokens. Nunca as colunas de texto (request_summary, error_summary), a conta (pode ser e-mail), os
arquivos de call_logs/ no disco (têm o corpo das mensagens) nem request_detail_logs.

Calibração tokens -> % da janela: pelos intervalos entre leituras consecutivas do quota_snapshots da mesma conexão
e janela, sem reset no meio. k = soma das quedas de % / soma dos tokens registrados nesses intervalos.
Medida de tokens: entrada sem a parte lida do cache + saída + criação de cache (no teste de 15/12, a de menor erro
na janela de 5 h do Claude; ver relatório).

Guarda: se uma fração grande da queda de % acontece em intervalos sem nenhum uso no call_logs, há consumo fora do
OmniRoute (Claude Desktop, claude.ai, Codex direto) e a estimativa sobraria cota. Acima de FRACAO_MAX, a
estimativa fica desligada para aquele recurso, com o motivo visível.
"""
from contextlib import closing
from datetime import datetime, timedelta, timezone
import sqlite3
import statistics

from fontes import pseudo

FRACAO_MAX = 0.10     # queda de % sem uso registrado tolerada antes de recusar a estimativa
INTERVALOS_MIN = 10   # intervalos com uso registrado para a calibração valer
MEDIDA = 'entrada sem cache + saída + criação de cache'


def _t(s):
    return datetime.fromisoformat(s.replace('Z', '+00:00'))


def _abrir(path):
    db = sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)
    db.execute('pragma query_only=on')
    db.execute('pragma trusted_schema=off')
    return db


def _tokens(ti, to, cr, cc):
    return max(0, (ti or 0)-(cr or 0))+(to or 0)+(cc or 0)


def chamadas(db, conexao, desde, ate):
    """[(instante, tokens)] das chamadas bem-sucedidas da conexão (id pseudônimo do inventário) no intervalo."""
    saida = []
    for ts, cid, ti, to, cr, cc in db.execute(
            """SELECT timestamp, connection_id, tokens_in, tokens_out, tokens_cache_read, tokens_cache_creation
               FROM call_logs WHERE status BETWEEN 200 AND 299 AND timestamp > ? AND timestamp <= ?""",
            (desde.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]+'Z',
             ate.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]+'Z')):
        if cid and pseudo(cid) == conexao and ts:
            saida.append((_t(ts), _tokens(ti, to, cr, cc)))
    return saida


def janela_snapshot(db, conexao, janela, explicita=None):
    """Chave da janela no quota_snapshots para a conexão: a explícita, a mesma do recurso ou, para '5h' e '7d'
    dos coletores, a que começa com 'session' ou 'weekly'."""
    chaves = {k for cid, k in db.execute('SELECT DISTINCT connection_id, window_key FROM quota_snapshots')
              if cid and pseudo(cid) == conexao}
    for k in (explicita, janela):
        if k in chaves:
            return k
    prefixo = {'5h': 'session', '7d': 'weekly'}.get(janela)
    achadas = sorted(k for k in chaves if prefixo and k.lower().startswith(prefixo))
    return achadas[0] if achadas else None


def mesmo_reset(a, b, tolerancia=60):
    """O provedor recalcula o instante do reset a cada leitura com diferenças de milissegundos (medido em
    15/12: 125 de 151 pares da janela de 7 dias do Claude). Até 60 s de diferença é o mesmo período."""
    if a == b:
        return True
    try:
        return abs((_t(a)-_t(b)).total_seconds()) <= tolerancia
    except (TypeError, ValueError, AttributeError):
        return False


def calibrar(path, conexao, janela, agora, dias=7, explicita=None):
    """Relatório da calibração. Com 'ok': True traz k (% por milhão de tokens); senão, 'motivo'."""
    try:
        with closing(_abrir(path)) as db:
            chave = janela_snapshot(db, conexao, janela, explicita)
            if not chave:
                return dict(ok=False, motivo='não medido: sem leituras desta janela no quota_snapshots')
            inicio = agora-timedelta(days=dias)
            snaps = [(_t(c), cid, r, nr) for c, cid, r, nr in db.execute(
                """SELECT created_at, connection_id, remaining_percentage, next_reset_at FROM quota_snapshots
                   WHERE window_key=? AND remaining_percentage IS NOT NULL AND created_at > ? ORDER BY created_at""",
                (chave, inicio.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S')))
                if cid and pseudo(cid) == conexao]
            calls = chamadas(db, conexao, inicio, agora)
    except (sqlite3.Error, ValueError, TypeError) as e:
        return dict(ok=False, motivo='não medido: banco indisponível ou esquema divergente ('+type(e).__name__+')')
    pares, descartes = [], dict(reset_no_meio=0, subiu=0)
    for a, b in zip(snaps, snaps[1:]):
        queda = a[2]-b[2]
        if not mesmo_reset(a[3], b[3]):
            descartes['reset_no_meio'] += 1
            continue  # reset no meio: o intervalo não serve
        if queda < 0:
            descartes['subiu'] += 1
            continue
        tokens = sum(x for t, x in calls if a[0] < t <= b[0])
        pares.append((queda, tokens))
    usados = [(q, x) for q, x in pares if x > 0]
    queda_total = sum(q for q, _ in pares)
    sem_registro = sum(q for q, x in pares if x == 0)
    rel = dict(janela_snapshot=chave, intervalos=len(pares), com_uso=len(usados), medida=MEDIDA, descartes=descartes,
               queda_total_pp=round(queda_total, 2),
               fracao_sem_registro=round(sem_registro/queda_total, 3) if queda_total else None)
    if len(usados) < INTERVALOS_MIN or not sum(x for _, x in usados):
        return dict(rel, ok=False, motivo=f'não medido: {len(usados)} intervalos com uso registrado (mínimo {INTERVALOS_MIN})')
    k = sum(q for q, _ in usados)/sum(x for _, x in usados)
    rel.update(k_pp_por_mtok=round(k*1e6, 4), erro_mediano_pp=round(statistics.median(abs(q-k*x) for q, x in usados), 3))
    if rel['fracao_sem_registro'] is not None and rel['fracao_sem_registro'] > FRACAO_MAX:
        return dict(rel, ok=False, motivo=(f"consumo fora do OmniRoute: {rel['fracao_sem_registro']:.0%} da queda da janela "
                                           f"aconteceu sem uso no call_logs (limite {FRACAO_MAX:.0%})"))
    return dict(rel, ok=True, k=k)


def eventos(perfil, inv, leituras, agora, path):
    """Para cada recurso com estimativa.fonte == 'call_logs': calibra, soma os tokens da conexão desde a leitura
    da cota e devolve (eventos sintéticos para o histórico, relatórios por recurso). O evento leva o consumo
    estimado em % no instante 'agora'; o motor o desconta como qualquer consumo registrado depois da leitura.
    Sem calibração válida, nenhum evento, e o recurso fica marcado para a estimativa recusar."""
    eventos_, relatorios = [], {}
    conns = {c['id']: c for c in inv.get('conexoes', [])}
    for nome, r in perfil.get('recursos', {}).items():
        est = r.get('estimativa')
        if not isinstance(est, dict) or est.get('fonte') != 'call_logs':
            continue
        conexao = r.get('conexao') or (perfil.get('fontes', {}).get(r.get('arquivo')) or {}).get('conexao')
        q = (leituras.get(r['arquivo'], {}) if 'arquivo' in r else conns.get(conexao, {}).get('cotas', {})).get(r['janela'], {})
        if not conexao or not q.get('em') or r.get('unidade') != '%':
            relatorios[nome] = dict(ok=False, motivo='sem conexão, leitura ou unidade em % para estimar')
            continue
        rel = calibrar(path, conexao, r['janela'], agora, explicita=est.get('janela_calibracao'))
        if rel.get('ok'):
            try:
                with closing(_abrir(path)) as db:
                    tokens = sum(x for _, x in chamadas(db, conexao, _t(q['em']), agora))
            except sqlite3.Error:
                rel = dict(rel, ok=False, motivo='não medido: banco indisponível')
            else:
                pp = rel.pop('k')*tokens
                rel.update(tokens_desde_leitura=tokens, consumo_estimado_pp=round(pp, 3), leitura_em=q['em'])
                eventos_.append(dict(evento=f'call_logs:{nome}:{q["em"]}', em=agora.isoformat(), tipo='call_logs',
                                     consumo={nome: pp}))
        rel.pop('k', None)
        relatorios[nome] = rel
    return eventos_, relatorios
