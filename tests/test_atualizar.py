import sqlite3
import tempfile
import unittest
from unittest.mock import Mock
from pathlib import Path
from urllib.error import HTTPError

from atualizar import atualizar, proteger
from demo import cenario, AGORA
from motor import planejar
from fontes import inventario, normalizar
from planejador import resumo


class Atualizacao(unittest.TestCase):
    def setUp(self):
        self.d=cenario()
        self.p=self.d['perfil']
        self.c=self.d['inv']['conexoes'][1]
        self.c['provedor']=self.p['rotas'][1]['provedor']='deepseek'
        self.p['fontes']={'carteira':dict(conexao=self.c['id'],conta='conta-forte',fonte='deepseek',ref='op://x/y/z')}
        self.p['recursos']['dinheiro']=dict(conta='conta-forte',arquivo='carteira',janela='disponivel',unidade='USD')
        self.p['rotas'][1]['recursos'].append('dinheiro')
        for x in self.p['rotas'][1]['custos'].values():
            x['dinheiro']=1
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)/'estado.sqlite'

    def consultar(self,get,offline=False):
        result=atualizar(self.d['inv'],self.p,self.path,offline,get=get,api=lambda:{},relogio=lambda:AGORA)
        return planejar(**self.d,leituras=result['leituras']),result

    def test_duas_consultas(self):
        get=Mock(side_effect=[dict(is_available=True,balance_infos=[dict(currency='USD',total_balance=v)])
                              for v in ['4.0','0.0']])
        p1,r1=self.consultar(get)
        p2,r2=self.consultar(get)
        self.assertEqual(get.call_count,2)
        self.assertEqual(p1['plano'][1]['rota'],'forte')
        self.assertEqual(p2['plano'][1]['rota'],'leve')
        self.assertEqual(r2['fontes']['carteira']['estado'],'medido na consulta')

    def test_timeout(self):
        get=Mock(side_effect=TimeoutError())
        p,r=self.consultar(get)
        self.assertEqual(r['fontes']['carteira']['estado'],'timeout')
        self.assertFalse(any(i['rota']=='forte' for i in p['plano']))
        self.assertEqual(self.consultar(get)[1]['fontes']['carteira']['estado'],'backoff')
        self.assertEqual(get.call_count,1)

    def test_429(self):
        get=Mock(side_effect=HTTPError('url',429,'privado',{'Retry-After':'120'},None))
        _,r=self.consultar(get)
        self.assertEqual(r['fontes']['carteira']['estado'],'HTTP 429')
        self.assertIn('12:02:00',r['fontes']['carteira']['ate'])
        self.assertNotIn('privado',str(r))
        self.assertNotIn(b'op://',self.path.read_bytes())

    def test_offline(self):
        get=Mock()
        _,r=self.consultar(get,True)
        get.assert_not_called()
        self.assertEqual(r['api']['estado'],'offline')
        self.assertFalse(self.path.exists())

    def test_cache(self):
        cached={self.c['id']:dict(fetchedAt='2026-12-13T12:00:00Z',quotas={'curta':{'remainingPercentage':95}})}
        resp=atualizar(self.d['inv'],{},self.path,False,api=lambda:cached,relogio=lambda:AGORA)
        self.assertEqual(resp['api']['estado'],'cache')
        self.assertEqual(self.c['cotas']['curta']['saldo'],3)
        self.assertNotEqual(self.c['atualizacao']['provedor'],'medido na consulta')


class CoberturaDepoisDoCache(unittest.TestCase):
    """COR-02: a cobertura da conexão reflete o cache da API fundido, não só o banco."""

    def test_cache_mais_novo_que_o_banco_mostra_observada(self):
        agora='2026-12-14T12:00:00Z'
        with tempfile.TemporaryDirectory() as d:
            banco=Path(d)/'banco'
            db=sqlite3.connect(banco)
            db.executescript("""
            create table provider_connections(id,provider,is_active,test_status,rate_limited_until,max_concurrent,synced_models_at);
            insert into provider_connections values('c1','p',1,'active',null,null,null);
            create table quota_snapshots(provider,connection_id,window_key,remaining_percentage,is_exhausted,next_reset_at,created_at);
            insert into quota_snapshots values('p','c1','5h',40,0,null,'2026-12-14T11:30:00Z');
            """)
            db.close()
            inv=inventario(banco,agora)
            c=inv['conexoes'][0]
            self.assertEqual(c['cotas']['5h']['estado'],'vencido')
            cache={c['id']:dict(fetchedAt='2026-12-14T11:58:00Z',quotas={'5h':{'remainingPercentage':70}})}
            atualizar(inv,{},Path(d)/'estado.sqlite',False,api=lambda:cache,relogio=lambda:agora)
            resumo(inv,agora)
        self.assertEqual(c['cotas']['5h']['saldo'],70)
        self.assertEqual(c['cotas']['5h']['estado'],'observado')
        self.assertEqual(c['cobertura'],{'observado':1})
        self.assertEqual(inv['resumo']['janelas'],{'observado':1})
