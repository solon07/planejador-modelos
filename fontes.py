"""Leituras locais e importadores. Só projeta campos permitidos."""
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone, timedelta
from hashlib import sha256
import json
import math
import re
import sqlite3
import subprocess
from urllib.request import build_opener, HTTPRedirectHandler, ProxyHandler, Request

# Regra A de frescor (decisão do Mateus, 14/12/2026): uma leitura de cota só vale 5 min a partir do
# momento em que foi feita na fonte. Depois disso só entra como estimativa (motor.estimar), se o perfil permitir.
VIDA = timedelta(minutes=5)


def agora():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def dt(s):
    if not isinstance(s, str):
        raise ValueError("timestamp ausente")
    t = datetime.fromisoformat(s.replace('Z', '+00:00'))
    if t.tzinfo is None:
        raise ValueError("fuso ausente")
    return t


def numero(x):
    if isinstance(x, bool) or not isinstance(x, (float, int)) or not math.isfinite(x) or x < 0:
        raise ValueError("quantidade inválida")
    return x


def data(s):
    try:
        if isinstance(s, (float, int)):
            return datetime.fromtimestamp(s, timezone.utc).isoformat()
        return dt(s).isoformat()
    except (ValueError, OverflowError, OSError):
        return None


def estado(q, instante):
    try:
        t = dt(instante)
        em = dt(q['em'])
        if em > t or q.get('unidade') not in ('%', 'USD', 'tokens', 'un', 'req'):
            return 'desconhecido'
        if numero(q['saldo']) > 100 and q['unidade'] == '%':
            return 'desconhecido'
        # Regra A: a validade gravada nunca estende a vida de 5 min contada do momento da leitura.
        if q.get('reset') and dt(q['reset']) <= t or min(dt(q['validade']), em+VIDA) <= t:
            return 'vencido'
        return 'observado'
    except (KeyError, ValueError, TypeError, OverflowError):
        return 'desconhecido'


def leitura(fonte, saldo, unidade, em, reset=None):
    em = data(em)
    if reset is not None and not data(reset):
        saldo = None
    try:
        saldo = numero(float(saldo)) if not isinstance(saldo, bool) else None
    except (ValueError, TypeError):
        saldo = None
    return dict(fonte=fonte, saldo=saldo, unidade=unidade, em=em, reset=data(reset),
                validade=(dt(em)+VIDA).isoformat() if em else None)


def normalizar(fonte, payload, em):
    obj = payload.get('data', payload)
    if fonte == 'or-conta':
        saldo = None
        if obj.get('total_credits') is not None and obj.get('total_usage') is not None:
            saldo = max(0, numero(obj['total_credits'])-numero(obj['total_usage']))
        return {'conta': leitura(fonte, saldo, 'USD', em)}
    if fonte == 'or-chave':
        tetos = [numero(obj['limit_remaining'])] if obj.get('limit_remaining') is not None else []
        resets = []
        for b in (obj.get('budgets') or []) + ([obj['effective_budget']] if obj.get('effective_budget') else []):
            tetos.append(numero(b.get('remaining_usd')))
            if b.get('resets_at'):
                resets.append(dt(b['resets_at']))
        return {'chave': leitura(fonte, min(tetos, default=None), 'USD', em,
                                 min(resets).isoformat() if resets else None)}
    if fonte == 'cheaper':
        q = leitura(fonte, obj.get('available_usd'), 'USD', em)
        q['recarga'] = obj.get('auto_recharge_enabled') if type(obj.get('auto_recharge_enabled')) is bool else None
        return {'disponivel': q}
    if fonte == 'claude':
        result = {}
        for k, nome in [('five_hour', '5h'), ('seven_day', '7d'), ('spend_limit', 'gasto')]:
            window = (obj.get('rate_limits') or {}).get(k) or {}
            v = window.get('used_percentage')
            result[nome] = leitura(fonte, 100-numero(v) if v is not None else None,
                                   '%', em, window.get('resets_at'))
        return result
    if fonte == 'deepseek':
        valores = [x['total_balance'] for x in obj.get('balance_infos',[]) if x.get('currency')=='USD']
        saldo = valores[0] if len(valores)==1 and obj.get('is_available') is True else None
        return {'disponivel': leitura(fonte, 0 if obj.get('is_available') is False else saldo, 'USD', em)}
    if fonte == 'azure':
        headers = {k.lower(): v for k, v in obj.items()}
        return {k: leitura(fonte, headers.get('x-ratelimit-remaining-'+k), u, em)
                for k, u in [('tokens', 'tokens'), ('requests', 'req')]}
    raise ValueError("fonte desconhecida")


def pseudo(s):
    return sha256(s.encode()).hexdigest()[:16]


def rotulo(s):
    if (isinstance(s, str) and re.fullmatch(r'[\w. /:+()@-]{1,180}',s)
            and not re.search(r'(?i)(sk-|ci_live_|bearer |ghp_|[\w.]+@[\w.]+\.|[a-zA-Z0-9]{40})', s)):
        return s
    return 'omitido-'+pseudo(str(s))


def modelos(db):
    # Os objetos originais podem incluir descrições privadas. Extrair só a projeção SQL.
    registros = {}
    for ns, chave, mid, efforts, tools, limite, vis, api in db.execute("""
        SELECT k.namespace, k.key, json_extract(m.value,'$.id'),
          json_extract(m.value,'$.supportedThinkingEfforts'),json_extract(m.value,'$.supportsTools'),
          json_extract(m.value,'$.inputTokenLimit'), json_extract(m.value,'$.visibility'),
          json_extract(m.value,'$.supportedInApi')
        FROM key_value k, json_each(CASE WHEN k.namespace IN ('syncedAvailableModels','customModels')
          AND json_valid(k.value) THEN k.value ELSE '[]' END) m
        WHERE m.type='object'"""):
        if not mid:
            continue
        e = json.loads(efforts) if isinstance(efforts, str) and efforts.startswith('[') else None
        registros.setdefault((ns, chave), {})[rotulo(mid)] = dict(
            esforcos=[rotulo(x) for x in e] if isinstance(e, list) else None,
            ferramentas=bool(tools) if tools is not None else None,
            contexto=limite if isinstance(limite,int) else None, oculto=vis=='hide' or api==0)
    return registros


def cotas(db):
    res = {}
    raw = "raw_data" in {x[1] for x in db.execute("PRAGMA table_info(quota_snapshots)")}
    reported = ("CASE WHEN raw_data IS NULL THEN 1 WHEN json_valid(raw_data) THEN "
                "coalesce(json_extract(raw_data,'$.fractionReported'),1) AND "
                "NOT coalesce(json_extract(raw_data,'$.retired'),0) ELSE 0 END") if raw else '1'
    for prov, cid, key, valor, vazio, reset, em in db.execute(f"""
        WITH ultima AS (
        SELECT provider,connection_id,window_key,CASE WHEN {reported} THEN remaining_percentage END AS remaining_percentage,is_exhausted,next_reset_at,created_at,
               row_number() OVER (PARTITION BY provider,connection_id,window_key
                                  ORDER BY julianday(created_at) DESC, rowid DESC) AS pos
        FROM quota_snapshots WHERE lower(provider) NOT LIKE '%venice%')
        SELECT provider,connection_id,window_key,remaining_percentage,is_exhausted,next_reset_at,created_at
        FROM ultima WHERE pos=1"""):
        res.setdefault((prov,cid), {})[rotulo(key)] = leitura('OmniRoute/%',0 if vazio and valor is not None else valor,'%',em,reset)
    return res


def arena(db):
    # Inclui linhas sintetizadas pelo OmniRoute. Nunca atribuir um effort a partir do nome.
    return [dict(modelo=rotulo(m),fonte='OmniRoute/arena_elo',metrica=rotulo(k),valor=numero(v),
                 elo=elo,confianca_origem=rotulo(conf),em=data(em),expira=data(expira),
                 cliente=None,esforco=None,versao=None,n=None)
            for m,k,v,elo,conf,em,expira in db.execute("""
              SELECT model,category,score,elo_raw,confidence,strftime('%Y-%m-%dT%H:%M:%SZ',synced_at),expires_at
              FROM model_intelligence WHERE source='arena_elo' AND lower(model) NOT LIKE '%venice%'
              AND score BETWEEN 0 AND 1""") if data(em) and data(expira)]


def inventario(path, instante):
    fontes = {}
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=3)) as db:
        db.execute('pragma query_only=on')
        db.execute('pragma trusted_schema=off')
        db.execute('pragma temp_store=memory')
        db.execute('begin')
        def obter(nome, func):
            try:
                v = func(db)
                fontes[nome] = 'lido' if v else 'vazio'
                return v
            except (sqlite3.DatabaseError, ValueError):
                fontes[nome] = 'inacessivel ou esquema divergente'
                return {}
        notas = obter('arena_elo',arena) or []
        cat = obter('catalogos', modelos)
        quotas = obter('quota_snapshots', cotas)
        caps = obter('model_capabilities', lambda d: {
            (p,rotulo(m)): dict(esforcos=json.loads(e) if e else None, contexto=l, ferramentas=b)
            for p,m,e,l,b in d.execute("""SELECT provider,model_id,reasoning_efforts,limit_context,tool_call
                FROM model_capabilities WHERE provider IN (SELECT provider FROM provider_connections)""")})
        aliases = obter('aliases',lambda d:{rotulo(k):rotulo(v) for k,v in d.execute(
            """SELECT key,json_extract(value,'$') FROM key_value
            WHERE namespace='modelAliases' AND json_valid(value) AND json_type(value)='text'""")})
        conns = []
        for cid,p,ativa,status,ate,maximo,sync in db.execute("""
            SELECT id,provider,is_active,test_status,rate_limited_until,max_concurrent,synced_models_at
            FROM provider_connections ORDER BY provider,id"""):
            ms = cat.get(('syncedAvailableModels',p+':'+cid),{})
            qs = quotas.get((p,cid),{})
            for q in qs.values():
                q['estado'] = estado(q, instante)
            motivo = []
            if ativa != 1:
                motivo.append('inativa')
            if status != 'active':
                motivo.append('saúde sem confirmação')
            if ate and (not data(ate) or dt(data(ate))>dt(instante)):
                motivo.append('rate limit')
            if not ms:
                motivo.append('sem catálogo sincronizado')
            conns.append(dict(id=pseudo(cid),provedor=rotulo(p), ativa=ativa==1,
                              status=rotulo(status) if status else None, impedimentos=motivo,
                              simultaneas=maximo if isinstance(maximo,int) else None, ate=data(ate),
                              sincronizado=data(sync), modelos=ms, cotas=qs,
                              cobertura='excluída' if 'venice' in p.lower() else
                              ('sem leitura' if not qs else dict(Counter(q['estado'] for q in qs.values())))))
    resumo = dict(arena=len(notas),conexoes=len(conns), ativas=sum(c['ativa'] for c in conns),
                  provedores=len({c['provedor'] for c in conns}),
                  com_catalogo=sum(bool(c['modelos']) for c in conns),
                  modelos_por_conexao=sum(len(c['modelos']) for c in conns),
                  com_cota=sum(bool(c['cotas']) for c in conns),
                  com_leitura_valida=sum(any(q['estado']=='observado' for q in c['cotas'].values()) for c in conns),
                  janelas=dict(Counter(q['estado'] for c in conns for q in c['cotas'].values())))
    extras = {rotulo(k): v for (ns,k),v in cat.items() if ns=='customModels'}
    return dict(em=instante, resumo=resumo, fontes=fontes, arena=notas, conexoes=conns, personalizados=extras,
                capacidades=[dict(provedor=rotulo(p),modelo=m,**v) for (p,m),v in caps.items()],aliases=aliases)


def benchmarks(payload):
    itens = []
    for r in payload['data']:
        modelo = r.get('model_permaslug')
        fonte = r.get('source')
        if not modelo or not fonte:
            continue
        valores = {k:v for k,v in r.items() if k.endswith('_index')}
        if r.get('benchmark_type'):
            valores[r['benchmark_type']] = r.get('accuracy', r.get('score'))
        for k,v in valores.items():
            if v is None:
                continue
            e = (r.get('run_config') or {}).get('reasoning_effort')
            itens.append(dict(modelo=rotulo(modelo), fonte=rotulo(fonte), metrica=rotulo(k),
                              valor=numero(v), cliente=None, esforco=rotulo(e) if e else None,
                              n=r.get('total_tasks') if isinstance(r.get('total_tasks'), int) else None,
                              em=data(r.get('last_run_timestamp') or payload.get('meta',{}).get('as_of'))))
    return itens


PROVEDORES = {'or-chave':'openrouter','or-conta':'openrouter','deepseek':'deepseek',
              'cheaper':'cheaperinference','benchmarks':'openrouter'}
# Coletores locais (Etapa 2, b): sem op e sem rede própria; ver coletores.py.
LOCAIS = {'codex-app':'codex','claude-statusline':'claude','claude-lifeos':'claude','claude-local':'claude'}
PROVEDOR_DA_FONTE = {**PROVEDORES, **LOCAIS}

URLS = {'deepseek':'https://api.deepseek.com/user/balance',
        'or-conta':'https://openrouter.ai/api/v1/credits',
        'or-chave':'https://openrouter.ai/api/v1/key',
        'benchmarks':'https://openrouter.ai/api/v1/benchmarks?include_run_config=true',
        'cheaper':'https://api.cheaperinference.com/v1/account/balance'}


class SemRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def consultar(fonte, ref):
    if not ref.startswith('op://') or '\n' in ref:
        raise ValueError("use referência op")
    proc = subprocess.run(['op','read',ref], capture_output=True, stdin=subprocess.DEVNULL, timeout=10, check=True, start_new_session=True)
    token = proc.stdout.decode().strip()
    if not token or any(c.isspace() for c in token):
        raise ValueError("credencial inválida")
    req = Request(URLS[fonte], headers={'Authorization':'Bearer '+token,'Accept':'application/json'})
    with build_opener(ProxyHandler({}), SemRedirect()).open(req, timeout=15) as r:
        return json.loads(r.read(12_000_000))
