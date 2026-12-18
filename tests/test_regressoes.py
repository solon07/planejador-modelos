import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from demo import cenario, AGORA
from contexto import extrair
from motor import planejar
from planejador import preparar


class Regressao(unittest.TestCase):
    def setUp(self):
        self.d=cenario()
        self.perfil=self.d['perfil']
        self.forte=self.perfil['rotas'][1]

    def test_perfil_desativado(self):
        p=preparar(self.d['inv'],'conexao-forte','ficticio/forte','Claude Code','high')
        self.assertEqual(p['rotas'][0]['cliente'],'Claude Code')
        self.assertFalse(p['rotas'][0]['comprovados'])
        self.assertEqual(len(p['recursos']),2)
        self.d['perfil']=p
        self.assertEqual(planejar(**self.d)['atendidas'],0)

    def test_vinculo(self):
        self.perfil['recursos']['curta']['conta']='outra'
        with self.assertRaises(ValueError):
            planejar(**self.d)

    def test_semana_omitida(self):
        self.forte['recursos']=['curta']
        self.assertTrue(planejar(**self.d)['exclusoes']['forte'])

    def test_oficial_de_outra_conta(self):
        self.perfil['fontes']={'id':dict(fonte='deepseek',conta='outra',conexao='conexao-forte')}
        self.perfil['recursos']['curta'].update(arquivo='id')
        self.d['leituras']={'id':self.d['inv']['conexoes'][1]['cotas']}
        self.assertTrue(planejar(**self.d)['exclusoes']['forte'])

    def test_indireto(self):
        self.d['inv']['conexoes'][1]['ativa']=False
        b=self.d['bench'][0]
        b['esforco']=None
        r=planejar(**self.d)
        self.assertFalse(r['plano'][0]['evidencia']['direta'])
        self.assertLess(r['plano'][0]['nota'],.96)

    def test_demanda_paralela(self):
        self.perfil['projeto']='atual'
        h=dict(tem='x',em=AGORA,evento='um',projeto='outro',externo=True,consumo={'curta':84})
        self.d['historico']=[h,dict(h,evento='dois',projeto='atual')]
        r=planejar(**self.d)
        self.assertEqual(r['recursos']['curta']['externo'],3)
        self.assertTrue(all(o['rota']=='leve' for o in r['plano']))

    def test_espera(self):
        self.d['inv']['conexoes'][1]['cotas']['curta'].update(saldo=0,reset='2026-12-14T13:30:00Z')
        self.perfil['horizonte']=270
        r=planejar(**self.d)
        self.assertIn('13:30',r['plano'][1]['inicio'])

    def test_criterios_e_dependencias(self):
        with TemporaryDirectory() as d:
            f=Path(d)/'notas.md'
            f.write_text('''## Próximos passos
- Diagnosticar o bug
- [ ] B: Testar | depende: A
  Aceite: teste passa
- [ ] A: Preparar base
## Propostas
- [ ] F: Avaliar outro cliente
''')
            t=extrair([f])
            self.assertEqual([i['id'] for i in t[:2]],['A','B'])
            self.assertEqual(t[1]['aceite'],'teste passa')
            self.assertEqual(t[3]['estado'],'inferencia')

    def test_benchmark_vencido(self):
        for b in self.d['bench']:
            b['expira']=AGORA
        self.assertEqual(planejar(**self.d)['atendidas'],0)

    def test_retirada_janela(self):
        import sqlite3
        from fontes import cotas
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
        create table quota_snapshots(provider,connection_id,window_key,remaining_percentage,is_exhausted,next_reset_at,created_at,raw_data);
        insert into quota_snapshots values('p','c','5h',100,0,null,'2026-12-14T11:59:00Z','{"retired":true}');
        """)
        self.assertIsNone(cotas(db)['p','c']['5h']['saldo'])

    def test_arena(self):
        import sqlite3
        from fontes import arena
        db=sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript("""
        create table model_intelligence(model,source,category,score,elo_raw,confidence,synced_at,expires_at);
        insert into model_intelligence values('m','arena_elo','coding',0.7,1250,'medium','2026-12-14 11:00:00','2026-12-20T13:00:00Z');
        """)
        rows=arena(db)
        self.assertEqual(rows[0]['valor'],.7)
        self.assertEqual(rows[0]['fonte'],'OmniRoute/arena_elo')
        self.assertIsNone(rows[0]['esforco'])

    def test_cliente_sem_ferramenta(self):
        self.forte['ferramentas']=[]
        r=planejar(**self.d)
        self.assertIn('forte',r['inadequadas']['B'])
        self.assertEqual(r['plano'][1]['rota'],'leve')

    def test_origem_pagamento(self):
        self.forte['provedor']=self.d['inv']['conexoes'][1]['provedor']='cheaperinference'
        r=planejar(**self.d)
        self.assertTrue(r['exclusoes']['forte'])

    def test_rejeita_perfil_sem_prova(self):
        self.forte['comprovados']='xhigh'
        self.assertTrue(planejar(**self.d)['exclusoes']['forte'])

    def test_recarga_desconhecida(self):
        self.d['inv']['conexoes'][1]['cotas']['curta'].update(fonte='cheaper',recarga=None)
        self.assertTrue(planejar(**self.d)['exclusoes']['forte'])

    def test_conflito_de_cliente(self):
        for b in self.d['bench']:
            b['cliente']='Outro'
        self.assertEqual(planejar(**self.d)['atendidas'],0)

    def test_sem_aceite_por_comentario(self):
        with TemporaryDirectory() as d:
            f=Path(d)/'plano.md'
            f.write_text('<!--\n- [ ] A: Antiga\n-->\n- [ ] B: Vigente')
            self.assertEqual([t['id'] for t in extrair([f])],['B'])

    def test_respeita_catalogo_vencido(self):
        self.d['inv']['conexoes'][1]['sincronizado']='2025-01-01T00:00:00Z'
        self.assertTrue(planejar(**self.d)['exclusoes']['forte'])

    def test_cache_sem_reset_nao_renova(self):
        q=self.d['inv']['conexoes'][1]['cotas']['curta']
        q.update(saldo=0,reset=None)
        self.assertTrue(all(o['rota']=='leve' for o in planejar(**self.d)['plano']))

    def test_bloqueia_conexao_incompativel_com_fonte(self):
        self.perfil['fontes']={'oficial':dict(fonte='deepseek',conta='conta-forte',conexao='conexao-forte')}
        self.perfil['recursos']['curta']['arquivo']='oficial'
        q=self.d['inv']['conexoes'][1]['cotas']['curta']
        self.d['leituras']={'oficial':{'curta':dict(q,fonte='deepseek')}}
        self.assertTrue(planejar(**self.d)['exclusoes']['forte'])
