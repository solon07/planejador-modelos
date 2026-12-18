import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from fontes import inventario, normalizar, benchmarks, estado
from contexto import extrair

AGORA = "2026-12-14T12:00:00Z"
ANTES = "2026-12-14T11:59:00Z"
DEPOIS = "2026-12-14T14:00:00Z"


class Fontes(unittest.TestCase):
    def test_banco_sem_segredos(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'banco'
            db = sqlite3.connect(p)
            db.executescript("""
            create table provider_connections(id,provider,is_active,test_status,rate_limited_until,max_concurrent,synced_models_at,api_key);
            insert into provider_connections values('c-privada','p',1,'active',null,2,'2026-12-14T11:59:00Z','NAO_MOSTRAR');
            insert into provider_connections values('b','outro',0,'expired',null,null,null,null);
            create table key_value(namespace,key,value);
            insert into key_value values('syncedAvailableModels','p:c-privada','[{"id":"m","name":"NAO_MOSTRAR","supportedThinkingEfforts":["high"]}]');
            create table quota_snapshots(provider,connection_id,window_key,remaining_percentage,is_exhausted,next_reset_at,created_at);
            insert into quota_snapshots values('p','c-privada','5h',91,0,null,'2026-12-14T11:58:00Z');
            insert into quota_snapshots values('p','c-privada','5h',31,0,null,'2026-12-14T11:59:00Z');
            """)
            db.close()
            original = p.read_bytes()
            inv = inventario(p,AGORA)
            self.assertEqual(inv['resumo']['conexoes'],2)
            self.assertEqual(inv['resumo']['ativas'],1)
            c = next(c for c in inv['conexoes'] if c['provedor']=='p')
            self.assertEqual(c['modelos']['m']['esforcos'],['high'])
            self.assertEqual(c['cotas']['5h']['saldo'],31)
            self.assertNotIn('NAO_MOSTRAR',json.dumps(inv))
            self.assertNotIn('c-privada',json.dumps(inv))
            self.assertEqual(original,p.read_bytes())

    def test_ausencia_banco(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(sqlite3.Error):
                inventario(Path(d)/'naoexiste', AGORA)
            self.assertEqual(list(Path(d).iterdir()),[])

    def test_saldos(self):
        self.assertEqual(normalizar('or-conta',{'data':{'total_usage':4,'total_credits':10}},ANTES)['conta']['saldo'],6)
        self.assertIsNone(normalizar('or-chave',{'data':{'limit_remaining':None}},ANTES)['chave']['saldo'])
        chave = normalizar('or-chave',{'data':{'limit_remaining':8,'budgets':[{'remaining_usd':2}]}},ANTES)
        self.assertEqual(chave['chave']['saldo'],2)
        self.assertEqual(normalizar('cheaper',{'available_usd':'1.23','reserved_usd':1},ANTES)['disponivel']['saldo'],1.23)
        c = normalizar('claude',{'rate_limits':{'five_hour':{'used_percentage':44}}},ANTES)
        self.assertEqual(c['5h']['saldo'],56)
        self.assertIsNone(c['7d']['saldo'])
        self.assertEqual(estado(c['5h'],DEPOIS),'vencido')
        self.assertEqual(estado(c['5h'],'2026-12-14T11:00:00Z'),'desconhecido')

    def test_openrouter(self):
        r = benchmarks({'meta':{'as_of':ANTES},'data':[
            {'source':'artificial-analysis','model_permaslug':'a/m','engineering_index':67,'coding_index':None},
            {'source':'openrouter','model_permaslug':'a/m','accuracy':.79,'benchmark_type':'gpqa_diamond','total_tasks':30}]})
        self.assertEqual([(i['metrica'],i['valor']) for i in r],[('engineering_index',67),('gpqa_diamond',.79)])
        self.assertIsNone(r[0]['cliente'])
        self.assertEqual(r[1]['n'],30)


class Contexto(unittest.TestCase):
    def mapa(self,doc):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'plano.md'
            p.write_text(doc)
            return {t['id']:t for t in extrair([p])}

    def test_escopo(self):
        m = self.mapa("""# Legado
- [ ] L: Implementar antes
# Agora
- [x] OK: Entregar
- [ ] B: Corrigir erro | depende: OK | aceite: teste passa
- [ ] C: Testar | depende: F
- [ ] D: Revisar | depende: D
TODO: Explorar outros formatos
- [ ] E: Aguardar | bloqueado: decisão
- [ ] A: Item
- [x] A: Item
```
- [ ] X: Ignorar
```
""")
        self.assertEqual(m['L']['estado'],'legado')
        self.assertEqual(m['OK']['estado'],'concluida')
        self.assertEqual(m['B']['aceite'],'teste passa')
        self.assertEqual(m['B']['tipo'],'correcao')
        self.assertEqual(m['B']['estado'],'pendente')
        for k in 'CDEA':
            self.assertEqual(m[k]['estado'],'bloqueada')
        self.assertEqual(sum(t['estado']=='inferencia' for t in m.values()),1)
        self.assertNotIn('X',m)
