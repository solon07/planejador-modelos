"""Etapa 1.5b: consumo e tempo por nível de esforço (ESFORCO.md, seção D3)."""
import unittest

from demo import cenario, AGORA
from esforco import importar_aa, perfis, fatores, expandir, dominadas, positivo, FONTE_AA
from fontes import dt
from motor import planejar, avaliar

AA = 'consumo: AA; tempo: velocidade AA'


def linha(modelo, nivel, custo=None, tps=None, **kw):
    return dict(dict(fonte=FONTE_AA, metrica='intelligence_index', modelo=modelo, esforco=nivel, valor=50,
                     custo_tarefa=custo, tokens_s=tps, em=AGORA, indice='v5'), **kw)


class Dados(unittest.TestCase):
    def test_importador_le_custo_e_velocidade(self):
        pagina = dict(intelligence_index_version=5, data=[
            dict(name='M (High)', evaluations=dict(artificial_analysis_intelligence_index=50),
                 artificial_analysis_intelligence_index_cost=dict(total_cost=100, cost_per_task=dict(total_cost=1.5)),
                 performance_v3=dict(mean_output_tokens_per_second=80, mean_time_to_first_token_seconds=2.5)),
            dict(name='N (Low)', evaluations=dict(artificial_analysis_intelligence_index=40),
                 artificial_analysis_intelligence_index_cost=None,
                 performance_v3=dict(mean_output_tokens_per_second=-3, mean_time_to_first_token_seconds=True))])
        a, b = importar_aa([pagina], AGORA)
        self.assertEqual((a['custo_tarefa'], a['tokens_s'], a['ttft_s']), (1.5, 80, 2.5))
        self.assertEqual((b['custo_tarefa'], b['tokens_s'], b['ttft_s']), (None, None, None))

    def test_importador_tolera_formato_inesperado(self):
        pagina = dict(data=[dict(name='M (High)', evaluations=dict(artificial_analysis_intelligence_index=50),
                                 artificial_analysis_intelligence_index_cost='x', performance_v3=[1]),
                            dict(name='N (Low)', evaluations=dict(artificial_analysis_intelligence_index=40),
                                 artificial_analysis_intelligence_index_cost=dict(cost_per_task=3))])
        self.assertEqual([x['custo_tarefa'] for x in importar_aa([pagina], AGORA)], [None, None])

    def test_positivo(self):
        for v in (0, -1, True, '3', None, 1e9, float('inf')):
            self.assertIsNone(positivo(v), v)
        self.assertEqual(positivo(2.5), 2.5)

    def test_perfis_sem_maximo_acumulado(self):
        bench = [linha('C', 'low', 7.19), linha('C', 'medium', 6.59), linha('C', 'high', 7.76),
                 linha('C', 'none', 1), dict(linha('C', 'max', 9), fonte='outra'), linha('C', None, 3),
                 linha('C', ['high'], 3), linha('C', 'xhigh', 'caro')]
        p = perfis(bench)['C']
        self.assertEqual({n: d['custo_tarefa'] for n, d in p.items()},
                         {'low': 7.19, 'medium': 6.59, 'high': 7.76, 'xhigh': None})

    def test_perfis_independe_da_ordem(self):
        antiga = linha('M', 'high', 2, 10, em='2026-12-01T00:00:00Z')
        fallback = linha('M', 'high', 9, 90, fallback=True)
        normal = linha('M', 'high', 4, 40)
        for ordem in ([antiga, fallback, normal], [normal, fallback, antiga], [fallback, antiga, normal]):
            d = perfis(ordem)['M']['high']
            self.assertEqual((d['custo_tarefa'], d['tokens_s']), (4, 40), ordem)

    def test_perfis_nao_mistura_versoes_do_indice(self):
        bench = [linha('M', 'low', 1, indice='v4', em='2026-11-01T00:00:00Z'), linha('M', 'high', 4)]
        self.assertEqual(set(perfis(bench)['M']), {'high'})

    def test_arquivo_antigo_com_custo_indice(self):
        b = linha('M', 'low')
        b['custo_indice'] = dict(total_cost=100, cost_per_task=dict(total_cost=0.5))
        self.assertEqual(perfis([b])['M']['low']['custo_tarefa'], 0.5)

    def test_fatores(self):
        dados = perfis([linha('M', 'low', 1, 100), linha('M', 'high', 4, 50), linha('M', 'medium', 2)])
        self.assertEqual(fatores('M', 'low', 'high', dados), (4, 8, AA))
        self.assertEqual(fatores('M', 'low', 'medium', dados), (2, 2, 'consumo: AA; tempo: mesma velocidade'))
        consumo, tempo, fonte = fatores('M', 'low', 'xhigh', dados)
        self.assertEqual(fonte, 'consumo: prior; tempo: mesma velocidade')
        self.assertAlmostEqual(consumo, 2.58/0.65)
        self.assertAlmostEqual(fatores('Outro', 'medium', 'max')[0], 4.46)
        self.assertIsNone(fatores('M', 'none', 'high', dados))

    def test_ruido_da_aa_nao_inverte_a_direcao(self):
        dados = perfis([linha('C', 'low', 7.19), linha('C', 'medium', 6.59), linha('C', 'high', 7.76)])
        self.assertEqual(fatores('C', 'medium', 'low', dados)[0], 1)
        self.assertEqual(fatores('C', 'low', 'medium', dados)[0], 1)
        self.assertAlmostEqual(fatores('C', 'medium', 'high', dados)[0], 7.76/6.59)

    def test_fator_implausivel_volta_ao_prior(self):
        dados = perfis([linha('M', 'medium', 1e-6, 1e-6), linha('M', 'high', 1e6, 1e6)])
        consumo, tempo, fonte = fatores('M', 'medium', 'high', dados)
        self.assertEqual((consumo, tempo, fonte), (1.42, 1.42, 'consumo: prior; tempo: mesma velocidade'))


class Plano(unittest.TestCase):
    def setUp(self):
        self.d = cenario()
        self.forte = self.d['perfil']['rotas'][1]
        self.modelo = self.d['inv']['conexoes'][1]['modelos'][self.forte['modelo']]
        self.modelo['esforcos'] = ['low', 'medium', 'high', 'xhigh']
        self.forte['esforcos'] = 'catalogo'
        m = self.forte['modelo']
        self.d['bench'] += [linha(m, 'low', 1, 100), linha(m, 'medium', 1.5, 100), linha(m, 'high', 2, 100),
                            linha(m, 'xhigh', 3, 50)]

    def rotas(self):
        conns = {c['id']: c for c in self.d['inv']['conexoes']}
        return {r['id']: r for r in expandir(self.d['perfil']['rotas'], conns, None, perfis(self.d['bench']))}

    def test_expansao_usa_dado_do_modelo(self):
        x = self.rotas()['forte#xhigh']
        self.assertEqual((x['fator_consumo'], x['fator_tempo'], x['fonte_fatores']), (1.5, 3.0, AA))
        self.assertEqual(x['custos']['correcao']['curta'], 3*1.5)

    def test_sem_todos_os_niveis_nao_mistura(self):
        self.d['bench'] = [b for b in self.d['bench'] if b.get('esforco') != 'medium' or b['fonte'] != FONTE_AA]
        r = self.rotas()
        for k in ('forte#low', 'forte#medium', 'forte#xhigh'):
            self.assertTrue(r[k]['fonte_fatores'].startswith('consumo: prior'), k)

    def test_modelo_benchmark(self):
        for b in self.d['bench']:
            if b['fonte'] == FONTE_AA:
                b['modelo'] = 'Nome AA'
        self.assertTrue(self.rotas()['forte#xhigh']['fonte_fatores'].startswith('consumo: prior'))
        self.forte['modelo_benchmark'] = 'Nome AA'
        self.assertEqual(self.rotas()['forte#xhigh']['fonte_fatores'], AA)

    def test_tempo_da_tarefa_e_horizonte(self):
        o = planejar(**self.d, forcar=['forte#low'])['plano'][0]
        self.assertEqual((o['minutos'], o['fonte_fatores']), (30.0, AA))
        # xhigh leva 3 vezes o tempo de high: 180 min por tarefa não cabem em 4 tarefas num horizonte de 240.
        r = planejar(**self.d, forcar=['forte#xhigh'])
        feitas = [o for o in r['plano'] if o['rota']]
        self.assertEqual((feitas[0]['minutos'], len(feitas)), (180.0, 1))
        self.assertIn('fora do horizonte', str(r['plano'][1]['falhas']))

    def test_consumo_medido_da_base_usa_o_mesmo_fator(self):
        h = [dict(evento='e1', tipo='correcao', rota='forte', em='2026-12-13T12:00:00Z', aceito=True,
                  consumo={'curta': 4, 'semana': 2})]
        t = [x for x in self.d['tarefas'] if x['tipo'] == 'correcao'][0]
        _, _, c = avaliar(t, self.rotas()['forte#xhigh'], self.d['perfil'], self.d['bench'], h, dt(AGORA))
        self.assertEqual(c['curta'], 4*1.5)

    def test_tempo_menor_e_diferenca_estrita(self):
        rotas = self.rotas()
        opcoes = [('forte#low', .5, {}, {'curta': 1}), ('forte#medium', .5, {}, {'curta': 1})]
        self.assertEqual(dominadas(opcoes, rotas)[1], {'forte#medium'})
        rotas['forte#medium']['fator_tempo'] = rotas['forte#low']['fator_tempo']
        self.assertEqual(dominadas(opcoes, rotas)[1], set())

    def test_campos_de_fator_sao_reservados(self):
        for campo in ('fator_tempo', 'fator_consumo', 'fonte_fatores', 'consumo_estimado'):
            d = cenario()
            d['perfil']['rotas'][0][campo] = 3
            with self.assertRaises(ValueError, msg=campo):
                planejar(**d)


if __name__ == '__main__':
    unittest.main()
