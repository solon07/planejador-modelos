"""Cada consulta real tenta as leituras de custo zero autorizadas pelo perfil."""
from contextlib import closing
from datetime import timedelta
from email.utils import parsedate_to_datetime
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from urllib.error import HTTPError, URLError
from coletores import coletar_codex, ler_claude_local, ler_lifeos, ler_statusline
from fontes import PROVEDORES, PROVEDOR_DA_FONTE, LOCAIS, agora, data, dt, pseudo, rotulo, leitura, consultar, estado, normalizar, benchmarks

ESTADO = Path(__file__).resolve().parent/'.estado'/'backoff.sqlite'


class VersaoNaoSuportada(OSError):
    """OmniRoute fora das versões testadas no gateway.mjs; a API não chegou a ser chamada."""


def gateway():
    root=Path(shutil.which('omniroute') or '/indisponivel').resolve().parent.parent
    # A permissão de escrita fica desativada, inclusive para a geração de salt pelo cliente.
    p=subprocess.run(['node','--permission','--allow-net','--allow-fs-read=*','--allow-child-process',
                      str(Path(__file__).with_name('gateway.mjs')),str(root)],
                     env={'PATH':os.environ['PATH'],'HOME':str(Path.home())},capture_output=True,
                     timeout=6,check=True,stdin=subprocess.DEVNULL)
    obj=json.loads(p.stdout)
    if 'result' in obj:
        return obj['result']
    if obj.get('error')=='versao':
        raise VersaoNaoSuportada(f"versão {obj.get('versao')} do OmniRoute não suportada pelo gateway.mjs")
    if obj.get('error')==408:
        raise TimeoutError()
    if obj.get('error'):
        raise HTTPError('loopback',obj['error'],'',{'Retry-After':obj.get('retry')},None)
    raise OSError()


def proteger(path, chave, acao, relogio=agora):
    path.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
    chave=pseudo(chave)
    t=dt(relogio())
    with closing(sqlite3.connect(path,timeout=2)) as db:
        db.execute('CREATE TABLE IF NOT EXISTS pausas (id TEXT PRIMARY KEY, ate TEXT, erros INTEGER)')
        db.execute('BEGIN IMMEDIATE')
        ate,erros=db.execute('SELECT ate,erros FROM pausas WHERE id=?',(chave,)).fetchone() or (None,0)
        if ate and dt(ate)>t:
            return None,dict(estado='backoff',ate=ate)
        def salvar(fim,n):
            db.execute('INSERT OR REPLACE INTO pausas VALUES (?,?,?)',(chave,fim.isoformat(),n))
            db.commit()
        salvar(t+timedelta(seconds=45),erros)
        retry=None
        try:
            valor=acao()
        except VersaoNaoSuportada as e:
            erro=str(e)
        except HTTPError as e:
            erro='HTTP '+str(e.code)
            retry=(e.headers or {}).get('Retry-After')
        except (TimeoutError,subprocess.TimeoutExpired):
            erro='timeout'
        except URLError as e:
            erro='timeout' if isinstance(e.reason,TimeoutError) else 'erro de rede'
        except (OSError,subprocess.SubprocessError):
            erro='inacessível'
        except (ValueError,TypeError,KeyError,AttributeError):
            erro='formato inválido'
        else:
            db.execute('DELETE FROM pausas WHERE id=?',(chave,))
            db.commit()
            return valor,dict(estado='medido na consulta',em=relogio())
        t=dt(relogio())
        fim=t+timedelta(seconds=min(3600,60*2**min(6,erros)))
        if retry:
            try:
                indicado=t+timedelta(seconds=int(retry)) if retry.isdigit() else parsedate_to_datetime(retry)
                fim=max(fim,indicado)
            except (TypeError,ValueError,OverflowError):
                pass
        salvar(fim,erros+1)
        return None,dict(estado=erro,ate=fim.isoformat())


CAMPOS_LEITURA=('fonte','saldo','unidade','em','reset','validade','recarga')


def guardar(path,chave,valores):
    """Guarda só os campos de leitura das janelas com saldo, para a regra A estimar depois.
    Uma leitura sem saldo ou mais antiga que a guardada não substitui a base boa. Falha de banco não derruba o plano."""
    dados={j:{k:q.get(k) for k in CAMPOS_LEITURA if k in q} for j,q in valores.items()
           if isinstance(q,dict) and q.get('saldo') is not None and q.get('em')}
    if not dados:
        return False
    try:
        atual=anterior(path,chave)
        if atual and max(dt(q['em']) for q in atual.values())>max(dt(q['em']) for q in dados.values()):
            return False
        with closing(sqlite3.connect(path,timeout=2)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS leituras (id TEXT PRIMARY KEY, dados TEXT)')
            db.execute('INSERT OR REPLACE INTO leituras VALUES (?,?)',(pseudo(chave),json.dumps(dados)))
            db.commit()
    except (sqlite3.Error,ValueError,TypeError,KeyError):
        return False
    return True


def anterior(path,chave):
    try:
        with closing(sqlite3.connect(path,timeout=2)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS leituras (id TEXT PRIMARY KEY, dados TEXT)')
            row=db.execute('SELECT dados FROM leituras WHERE id=?',(pseudo(chave),)).fetchone()
        dados=json.loads(row[0]) if row else None
        if not isinstance(dados,dict) or not dados or not all(
                isinstance(q,dict) and set(q)<=set(CAMPOS_LEITURA) and q.get('em') for q in dados.values()):
            return None
        return dados
    except (sqlite3.Error,ValueError,TypeError):
        return None


def incluir_cache(c,row,instante):
    em=data(row.get('fetchedAt'))
    if not em:
        return
    for k,q in row['quotas'].items():
        if q.get('fractionReported') is False:
            continue
        campos=[(rotulo(k),'%',q.get('remainingPercentage'))]
        if q.get('currency')=='USD':
            campos.append((rotulo(k)+'-USD','USD',q.get('remaining')))
        for nome,un,v in campos:
            if v is None:
                continue
            prev=c['cotas'].get(nome,{})
            if prev.get('em') and dt(prev['em'])>=dt(em):
                continue
            info=leitura('OmniRoute/cache',v,un,em,q.get('resetAt'))
            info['estado']=estado(info,instante)
            c['cotas'][nome]=info


def atualizar(inv,perfil,path=ESTADO,offline=False,get=consultar,api=gateway,relogio=agora,locais=None):
    if offline:
        caches,local={},dict(estado='offline')
    else:
        caches,local=proteger(path,'gateway',api,relogio)
        if caches is not None:
            local=dict(estado='cache',consulta=relogio(),registros=len(caches))
    por_id={c['id']:c for c in inv['conexoes']}
    for cid,c in por_id.items():
        ignorada='venice' in c['provedor'].lower()
        row=(caches or {}).get(cid) if not ignorada else None
        if row:
            incluir_cache(c,row,relogio())
        c['atualizacao']=dict(api=local['estado'] if not caches or row else 'sem registro',
                            cache_em=data(row['fetchedAt']) if row else None,
                            provedor='excluído' if ignorada else ('offline' if offline else 'sem coletor autorizado'))
    leituras={}
    fontes={}
    bench=[]
    vistos=set()
    for alias,s in perfil.get('fontes',{}).items():
        f=s['fonte']
        c=por_id.get(s.get('conexao'))
        if f not in PROVEDOR_DA_FONTE or (f!='benchmarks' and (not c or c['provedor']!=PROVEDOR_DA_FONTE[f]
                or not c['ativa'] or not s.get('conta'))):
            fontes[alias]=dict(estado='inativa ou vínculo ausente')
            continue
        eh_local=f in LOCAIS
        if offline or (not eh_local and not s.get('ref')):
            fontes[alias]=dict(estado='offline' if offline else 'sem referência op')
            continue
        chave=f+'|'+(s['ref'] if not eh_local else 'local')
        if chave in vistos:
            raise ValueError('fonte repetida')
        vistos.add(chave)
        def buscar():
            # Regra A: a leitura leva o instante de antes da consulta. Consumo durante a requisição fica
            # depois dela e é descontado, o lado conservador.
            inicio=relogio()
            resposta=get(f,s['ref'])
            return benchmarks(resposta) if f=='benchmarks' else normalizar(f,resposta,inicio)
        if f in ('claude-statusline','claude-lifeos','claude-local'):
            # Arquivos locais (wrapper da statusline, cache do LifeOS): sem pausa, porque ler não custa nada.
            padrao={'claude-statusline':ler_statusline,'claude-lifeos':ler_lifeos,'claude-local':ler_claude_local}[f]
            valores,diag=(locais or {}).get(f,padrao)()
            st=dict(estado='captura lida' if valores else 'sem captura com rate_limits',**diag)
            valores=valores or None
        elif f=='codex-app':
            valores,st=proteger(path,chave,(locais or {}).get(f,lambda:coletar_codex(relogio)),relogio)
        else:
            valores,st=proteger(path,chave,buscar,relogio)
        if valores is None and f!='benchmarks':
            # Regra A: sem leitura nova, a última fica disponível com a data real dela. Vencida, ela só
            # entra no plano como estimativa, e só se o perfil permitir; caso contrário a cota é desconhecida.
            ultima=anterior(path,chave)
            if ultima:
                leituras[alias]=ultima
                st['leitura_anterior']=max((q.get('em') or '' for q in ultima.values()),default=None)
        elif valores is not None and f!='benchmarks':
            guardar(path,chave,valores)
        if valores is not None:
            if f=='benchmarks':
                bench=valores
                st.update(estado='catálogo consultado',itens=len(bench))
            else:
                leituras[alias]=valores
                if not any(estado(q,relogio())=='observado' for q in valores.values()):
                    st['estado']='sem leitura utilizável'
        if f!='benchmarks':
            st.update(conexao=c['id'],conta=s['conta'],fonte=f)
            c['atualizacao']['provedor']='ver fontes'
        fontes[alias]=st
    return dict(api=local,fontes=fontes,leituras=leituras,bench=bench)
