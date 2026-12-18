import unittest
from demo import cenario
from motor import planejar


class Plano(unittest.TestCase):
    def setUp(self):
        self.d = cenario()
        self.perfil = self.d['perfil']
        self.g = self.perfil['rotas'][1]
        self.c = self.d['inv']['conexoes'][1]
        self.q = self.c['cotas']

    def run_plan(self):
        return planejar(**self.d)

    def test_comparacao(self):
        r = self.run_plan()
        self.assertEqual([o['rota'] for o in r['plano']], ['leve','forte','leve','leve'])
        # D1 C (15/12/2026): o objetivo passou do produto para a soma das notas.
        self.assertAlmostEqual(r['conjunto'],.96+.89+.82+.75)
        self.assertAlmostEqual(r['simples']['conjunto'],.98+.62+.94+.75)
        self.assertIn('B',r['plano'][0]['alternativas'][0]['mudam'])
        self.assertEqual(len(r['plano'][1]['consumo']),2)

    def test_renovacao(self):
        self.q['curta']['reset']='2026-12-14T14:00:00Z'
        r=self.run_plan()
        self.assertAlmostEqual(r['conjunto'],.96+.89+.94+.93)  # D1 C: soma
        self.assertTrue(r['plano'][2]['projecao'])
        self.q['semana']['saldo']=0
        self.assertTrue(all(o['rota']=='leve' for o in self.run_plan()['plano']))

    def test_cliente_incompativel(self):
        self.g['esforco']='ultra'
        self.assertNotIn('forte',str([o['rota'] for o in self.run_plan()['plano']]))

    def test_inativa(self):
        self.c['ativa']=False
        self.assertTrue(all(o['rota']=='leve' for o in self.run_plan()['plano']))

    def test_falhas_fechadas(self):
        for v in [None,0]:
            self.q['semana']['saldo']=v
            self.assertTrue(all(o['rota']=='leve' for o in self.run_plan()['plano']))
        self.q['semana']['saldo']=10
        self.q['curta']['validade']=self.d['instante']
        self.assertTrue(all(o['rota']=='leve' for o in self.run_plan()['plano']))

    def test_sem_evidencia(self):
        self.d['bench']=[]
        self.assertEqual(self.run_plan()['atendidas'],0)

    def test_historico(self):
        self.d['bench']=[]
        h = dict(evento='a',tipo='mapa',rota='leve',em='2026-12-13T12:00:00Z',
                 aceito=True,consumo={'base':2})
        self.d['historico']=[h,h,dict(h,evento='b',em='2026-12-15T12:00:00Z')]
        r=self.run_plan()
        self.assertEqual(r['atendidas'],1)
        self.assertEqual(r['plano'][0]['evidencia']['amostras'],1)
        self.assertEqual(r['plano'][0]['consumo']['base'],2)

    def test_contas_duplicadas(self):
        self.g['recursos'].append('copia')
        self.perfil['recursos']['copia']=dict(self.perfil['recursos']['curta'])
        with self.assertRaises(ValueError):
            self.run_plan()

    def test_reservas(self):
        self.perfil['recursos']['curta']['pendente']=3
        self.assertTrue(all(o['rota']=='leve' for o in self.run_plan()['plano']))
        self.perfil['recursos']['curta']['pendente']=0
        self.perfil['recursos']['curta']['refletida']=3
        self.assertEqual(self.run_plan()['plano'][1]['rota'],'forte')

    def test_replaneja(self):
        self.q['curta']['saldo']=2
        r=self.run_plan()
        self.assertEqual(r['plano'][-1]['rota'],'forte')
        self.c['simultaneas']=1
        self.g['ocupadas']=1
        self.assertTrue(all(o['rota']=='leve' for o in self.run_plan()['plano']))

    def test_grade_com_oraculo_independente(self):
        from itertools import product
        for curta,semana,reset in product(range(9),range(9),(False,True)):
            self.q['curta'].update(saldo=curta,reset='2026-12-14T14:00:00Z' if reset else '2026-12-14T18:00:00Z')
            self.q['semana']['saldo']=semana
            melhor=0
            for escolhas in product((0,1),repeat=4):
                uso=[x*y for x,y in zip(escolhas,[1,3,2,2])]
                if sum(uso)>semana or sum(uso[:2] if reset else uso)>curta:
                    continue
                nota=sum(p[i] for i,p in zip(escolhas,[(.96,.98),(.62,.89),(.82,.94),(.75,.93)]))  # D1 C: soma
                melhor=max(melhor,nota)
            r=self.run_plan()
            self.assertAlmostEqual(r['conjunto'],melhor)
            self.assertGreaterEqual(r['conjunto'],r['simples']['conjunto'])
