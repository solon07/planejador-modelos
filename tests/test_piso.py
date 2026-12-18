"""Etapa 2 (e): objetivo soma com piso relativo (decisões de 15/12/2026).
Piso = melhor índice cru do tipo entre as rotas com cota, fora o Fable, menos 8 pontos. Quando o nível inicial
da tabela fica abaixo do piso e o nível logo acima passa, o de cima é aceito, inclusive xhigh; max não."""
import unittest

from demo import AGORA, cenario
from motor import planejar

METRICA = dict(fonte='AA', metrica='engineering_index', min=0, max=100, direcao='maior')


def linha(modelo, esforco, valor):
    return dict(fonte='AA', metrica='engineering_index', modelo=modelo, esforco=esforco, valor=valor, em=AGORA,
                cliente=None, versao=None)


class Piso(unittest.TestCase):
    """Tarefa B (correção): leve (medium, nível fixo) tem 68; forte tem high 58, xhigh 63 e max 66."""

    def setUp(self):
        self.d = cenario()
        p = self.d['perfil']
        p['metricas']['correcao'] = METRICA
        self.forte = p['rotas'][1]
        self.forte['esforcos'] = ['high', 'xhigh', 'max']
        self.d['inv']['conexoes'][1]['modelos'][self.forte['modelo']]['esforcos'] = ['high', 'xhigh', 'max']
        for q in self.d['inv']['conexoes'][1]['cotas'].values():
            q['saldo'] = 50  # cabe qualquer nível da forte; o que decide é a política e o piso
        self.d['bench'] += [linha('ficticio/leve', 'medium', 68), linha('ficticio/forte', 'high', 58),
                            linha('ficticio/forte', 'xhigh', 63), linha('ficticio/forte', 'max', 66)]

    def b(self, r):
        return next(i for i in r['plano'] if i['id'] == 'B')

    def test_piso_e_motivos(self):
        r = planejar(**self.d)
        self.assertEqual(r['pisos']['B'], dict(piso=60, melhor=68, rota_melhor='leve', metrica='engineering_index'))
        motivos = r['inadequadas']['B']
        self.assertIn('abaixo do piso: índice 58.0 < 60.0', motivos['forte'])
        self.assertNotIn('forte#xhigh', motivos)            # subiu um nível pelo piso, apesar do teto 4A
        self.assertIn('teto', motivos['forte#max'])          # max continua exigindo ganho medido

    def test_subida_aparece_no_plano(self):
        # A leve tem cota agora (define o piso), mas o mapeamento A só cabe nela e gasta tudo; a correção B vai
        # para o xhigh que subiu pelo piso.
        self.d['perfil']['rotas'][0]['custos']['mapa']['base'] = 8
        self.d['perfil']['rotas'][1]['custos']['mapa'] = {'curta': 1000, 'semana': 1000}
        o = self.b(planejar(**self.d))
        self.assertEqual(o['rota'], 'forte#xhigh')
        self.assertIn('subiu de high para xhigh pelo piso', o['subida_piso'])
        self.assertEqual(o['indice_piso'], 63)

    def test_nivel_inicial_que_passa_nao_sobe(self):
        self.d['bench'][-3]['valor'] = 61  # high passa do piso: o xhigh volta a ser só degrau
        motivos = planejar(**self.d)['inadequadas']['B']
        self.assertNotIn('forte', motivos)
        self.assertIn('teto', motivos['forte#xhigh'])

    def test_fable_fica_fora_do_melhor(self):
        self.d['perfil']['rotas'][0]['modelo_benchmark'] = 'ficticio/fable'
        self.d['bench'].append(linha('ficticio/fable', 'medium', 90))
        r = planejar(**self.d)
        self.assertEqual((r['pisos']['B']['melhor'], r['pisos']['B']['rota_melhor']), (66, 'forte#max'))
        self.assertNotIn('leve', r['inadequadas']['B'])  # o Fable pode ser usado; só não define o piso

    def test_rota_sem_indice_fica_de_fora_com_motivo(self):
        self.d['bench'] = [b for b in self.d['bench'] if not (b['modelo'] == 'ficticio/leve' and b['fonte'] == 'AA')]
        motivos = planejar(**self.d)['inadequadas']['B']
        self.assertEqual(motivos['leve'], 'sem índice na métrica do tipo para conferir o piso')

    def test_sem_saldo_ou_sem_custo_nao_define_o_piso(self):
        self.d['perfil']['rotas'][0]['custos']['correcao']['base'] = 100   # não cabe nos 8 da leve
        self.assertEqual(planejar(**self.d)['pisos']['B']['rota_melhor'], 'forte#max')
        self.setUp()
        del self.d['perfil']['rotas'][0]['custos']['correcao']           # consumo desconhecido
        self.assertEqual(planejar(**self.d)['pisos']['B']['rota_melhor'], 'forte#max')

    def test_excluida_nao_define_o_piso(self):
        self.d['perfil']['rotas'][0]['valida_ate'] = AGORA  # leve sem prova vigente: sem cota utilizável
        r = planejar(**self.d)
        self.assertEqual(r['pisos']['B']['rota_melhor'], 'forte#max')

    def test_escala_fora_de_0_a_100_sem_piso(self):
        r = planejar(**cenario())
        self.assertIn('fora da escala', r['pisos']['B']['motivo'])
        self.assertEqual(r['atendidas'], 4)

    def test_usar_dispensa_o_piso(self):
        r = planejar(**self.d, forcar=['forte'])
        self.assertEqual(r['inadequadas']['B'], {})        # nem política nem piso barram no uso pontual
        self.assertEqual(r['pisos']['B']['piso'], 66-8)    # o piso continua calculado e visível


class Soma(unittest.TestCase):
    def test_soma_e_nao_produto(self):
        """Caso da revisão independente: o produto escolheria 0,5 + 0,5 (produto 0,25); a soma escolhe
        0,99 + 0,10 (soma 1,09). A cota Q não cabe R nas duas tarefas."""
        from tests.test_poda import montar, tarefa
        tarefas = [tarefa(0, 'x'), tarefa(1, 'y')]
        rotas = {'R': dict(recursos=['Q'], custos={'x': {'Q': 2}, 'y': {'Q': 1}}, notas={'x': .99, 'y': .5}),
                 'S': dict(recursos=['P'], custos={'x': {'P': 1}, 'y': {'P': 1}}, notas={'x': .5, 'y': .10})}
        r = planejar(**montar(tarefas, rotas, {'Q': 2, 'P': 10}, horizonte=120))
        self.assertEqual([o['rota'] for o in r['plano']], ['R', 'S'])
        self.assertAlmostEqual(r['conjunto'], 1.09)

if __name__ == '__main__':
    unittest.main()
