"""Etapa 2 (c): níveis de esforço sem catálogo sincronizado (modelos do Claude)."""
import unittest

from demo import cenario
from motor import capacidades, catalogo_esforco, planejar


class Fallback(unittest.TestCase):
    """A rota 'leve' vira Claude Code numa conexão 'claude' cujo catálogo não lista níveis (medido em 14/12)."""

    def setUp(self):
        self.d = cenario()
        self.leve = self.d['perfil']['rotas'][0]
        self.conn = self.d['inv']['conexoes'][0]
        self.conn['provedor'] = self.leve['provedor'] = 'claude'
        self.modelo = self.conn['modelos'][self.leve['modelo']]
        self.modelo['esforcos'] = None
        self.leve['esforcos'] = 'catalogo'
        self.d['inv']['capacidades'] = [dict(provedor='anthropic', modelo=self.leve['modelo'],
                                             esforcos=['low', 'medium', 'high', 'xhigh', 'max'])]
        # Rota claude exige janela curta e semana: a cota 'base' vira '5h' e ganha uma '7d' igual.
        cotas = self.conn['cotas']
        cotas['5h'] = cotas.pop('base')
        cotas['7d'] = dict(cotas['5h'])
        rec = self.d['perfil']['recursos']
        rec['base']['janela'] = '5h'
        rec['semana-leve'] = dict(rec['base'], janela='7d')
        self.leve['recursos'].append('semana-leve')
        for c in self.leve['custos'].values():
            c['semana-leve'] = c['base']

    def conns(self):
        return {c['id']: c for c in self.d['inv']['conexoes']}

    def test_ordem_do_fallback(self):
        caps = capacidades(self.d['inv'])
        self.assertEqual(catalogo_esforco(self.leve, self.conns(), caps)[1], 'capacidades')
        self.modelo['esforcos'] = ['low', 'high']
        self.assertEqual(catalogo_esforco(self.leve, self.conns(), caps), (['low', 'high'], 'catálogo'))
        self.modelo['esforcos'] = None
        self.assertEqual(catalogo_esforco(self.leve, self.conns(), {})[1], 'cliente')
        self.leve['cliente'] = 'Outro cliente'
        self.assertEqual(catalogo_esforco(self.leve, self.conns(), {}), (None, None))

    def test_lista_vazia_do_catalogo_vale(self):
        self.modelo['esforcos'] = []
        self.assertEqual(catalogo_esforco(self.leve, self.conns(), capacidades(self.d['inv'])), ([], 'catálogo'))
        r = planejar(**self.d)
        self.assertFalse(any(k.startswith('leve#') for k in r['exclusoes']))

    def test_niveis_pelas_capacidades_com_origem(self):
        r = planejar(**self.d, forcar=['leve#high'])
        self.assertEqual(r['exclusoes']['leve#high'], [])
        o = next(i for i in r['plano'] if i['rota'])
        self.assertEqual((o['rota'], o['esforco_origem']), ('leve#high', 'capacidades'))

    def test_niveis_pelo_cliente_sem_capacidades(self):
        self.d['inv']['capacidades'] = []
        r = planejar(**self.d, forcar=['leve#high'])
        o = next(i for i in r['plano'] if i['rota'])
        self.assertEqual(o['esforco_origem'], 'cliente')

    def test_capacidades_limitam_os_niveis(self):
        self.d['inv']['capacidades'][0]['esforcos'] = ['low', 'medium', 'high']
        r = planejar(**self.d)
        self.assertNotIn('leve#xhigh', r['exclusoes'])
        self.assertIn('leve#low', r['exclusoes'])

    def test_rota_declarada_continua_exigindo_prova(self):
        self.leve['comprovados'] = []
        r = planejar(**self.d, forcar=['leve'])
        self.assertIn('esforço sem prova', r['exclusoes']['leve'])
        self.assertEqual(r['exclusoes']['leve#high'], [])

    def test_nivel_declarado_fora_das_capacidades(self):
        self.d['inv']['capacidades'][0]['esforcos'] = ['low', 'high']
        self.leve['esforcos'] = None
        r = planejar(**self.d, forcar=['leve'])
        self.assertIn('esforço ausente nas capacidades do modelo', r['exclusoes']['leve'])


if __name__ == '__main__':
    unittest.main()
