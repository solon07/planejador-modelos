"""Regra A de frescor da cota (decisão do Mateus, 14/12/2026).

1. Uma leitura vale 5 min a partir do momento em que foi feita.
2. Vencida, só entra como estimativa: última leitura menos o consumo registrado desde ela, menos uma
   margem. Exige que o perfil declare o registro completo, a margem e a idade máxima, sem valores padrão.
3. Sem isso, a cota é desconhecida e a rota não é recomendada.
"""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock
from urllib.error import HTTPError

from atualizar import atualizar, guardar, anterior
from demo import cenario, AGORA
from fontes import leitura, estado
from motor import planejar

QUATRO_MIN = '2026-12-14T12:04:00Z'
DEZ_MIN = '2026-12-14T12:10:00Z'
EST = dict(registro_completo=True, margem=1, idade_max_min=60)


def evento(i, em, **consumo):
    return dict(evento=f'e{i}', tipo='fora', rota='fora-do-perfil', em=em, aceito=True, consumo=consumo)


class Frescor(unittest.TestCase):
    def setUp(self):
        self.d = cenario()
        self.rec = self.d['perfil']['recursos']

    def plano(self, instante):
        self.d['instante'] = instante
        return planejar(**self.d)

    def usa_forte(self, r):
        return any(o['rota'] == 'forte' for o in r['plano'])

    def test_validade_de_cinco_minutos(self):
        q = leitura('x', 3, 'un', AGORA)
        self.assertEqual(q['validade'], '2026-12-14T12:05:00+00:00')
        self.assertEqual(estado(q, QUATRO_MIN), 'observado')
        self.assertEqual(estado(q, '2026-12-14T12:05:00Z'), 'vencido')

    def test_leitura_fresca_e_vencida(self):
        self.assertTrue(self.usa_forte(self.plano(QUATRO_MIN)))
        r = self.plano(DEZ_MIN)
        self.assertFalse(self.usa_forte(r))
        self.assertEqual(r['recursos']['curta']['estado'], 'vencido')
        self.assertIsNone(r['recursos']['curta']['disponivel'])

    def test_estimativa_desconta_consumo_registrado_depois_da_leitura(self):
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST)
        self.d['historico'] = [evento(1, '2026-12-14T11:00:00Z', semana=5),   # antes da leitura: não conta
                               evento(2, '2026-12-14T12:07:00Z', semana=2),   # depois: conta
                               evento(3, '2026-12-14T12:30:00Z', semana=9)]   # futuro: descartado
        r = self.plano(DEZ_MIN)
        semana = r['recursos']['semana']
        self.assertEqual(semana['estado'], 'estimado')
        self.assertEqual(semana['estimado'], 2+1)
        self.assertEqual(semana['disponivel'], 8-2-1)
        self.assertEqual(semana['validade'], '2026-12-14T13:00:00+00:00')
        self.assertTrue(self.usa_forte(r))

    def test_sem_declaracao_nao_estima(self):
        for faltando in ('registro_completo', 'margem', 'idade_max_min'):
            for k in ('curta', 'semana'):
                self.rec[k]['estimativa'] = {c: v for c, v in EST.items() if c != faltando}
            r = self.plano(DEZ_MIN)
            self.assertFalse(self.usa_forte(r), faltando)
            self.assertEqual(r['recursos']['curta']['estado'], 'vencido')
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST, registro_completo=False)
        self.assertFalse(self.usa_forte(self.plano(DEZ_MIN)))

    def test_idade_maxima_e_reset(self):
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST)
        self.assertFalse(self.usa_forte(self.plano('2026-12-14T13:00:00Z')))
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST, idade_max_min=600)
            self.d['inv']['conexoes'][1]['cotas'][k]['reset'] = '2026-12-14T12:08:00Z'
        r = self.plano(DEZ_MIN)
        self.assertEqual(r['recursos']['curta']['estado'], 'vencido')

    def test_validade_gravada_nao_estende_cinco_minutos(self):
        for q in self.d['inv']['conexoes'][1]['cotas'].values():
            q['validade'] = '2026-12-14T18:00:00Z'
        self.assertEqual(self.plano(DEZ_MIN)['recursos']['curta']['estado'], 'vencido')

    def test_consumo_desconta_mesmo_com_leitura_valida(self):
        self.d['historico'] = [evento(1, AGORA, semana=2), evento(2, '2026-12-14T12:02:00Z', semana=3),
                               dict(evento(3, '2026-12-14T12:03:00Z', semana=4), tipo='reserva')]
        semana = self.plano(QUATRO_MIN)['recursos']['semana']
        self.assertEqual(semana['estado'], 'observado')
        self.assertEqual(semana['disponivel'], 8-2-3)

    def test_validade_da_estimativa_para_no_reset(self):
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST)
            self.d['inv']['conexoes'][1]['cotas'][k]['reset'] = '2026-12-14T12:30:00Z'
        self.assertEqual(self.plano(DEZ_MIN)['recursos']['semana']['validade'], '2026-12-14T12:30:00+00:00')

    def test_percentual_invalido_nao_vira_estimativa(self):
        q = self.d['inv']['conexoes'][1]['cotas']['semana']
        q.update(unidade='%', saldo=150)
        self.rec['semana'].update(unidade='%', estimativa=dict(EST))
        r = self.plano(DEZ_MIN)
        self.assertEqual(r['recursos']['semana']['estado'], 'desconhecido')
        self.assertIsNone(r['recursos']['semana']['disponivel'])

    def test_idade_absurda_nao_quebra(self):
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST, idade_max_min=1e300)
        self.assertEqual(self.plano(DEZ_MIN)['recursos']['curta']['estado'], 'vencido')

    def test_consumo_esgota_estimativa(self):
        for k in ('curta', 'semana'):
            self.rec[k]['estimativa'] = dict(EST)
        self.d['historico'] = [evento(1, '2026-12-14T12:06:00Z', curta=3)]
        r = self.plano(DEZ_MIN)
        self.assertEqual(r['recursos']['curta']['disponivel'], 0)
        self.assertFalse(self.usa_forte(r))


class UltimaLeitura(unittest.TestCase):
    """A leitura direta bem-sucedida fica guardada; se a próxima falhar, ela volta com a data real."""

    def setUp(self):
        self.d = cenario()
        self.p = self.d['perfil']
        self.c = self.d['inv']['conexoes'][1]
        self.c['provedor'] = self.p['rotas'][1]['provedor'] = 'deepseek'
        self.p['fontes'] = {'carteira': dict(conexao=self.c['id'], conta='conta-forte', fonte='deepseek', ref='op://x/y/z')}
        self.p['recursos']['dinheiro'] = dict(conta='conta-forte', arquivo='carteira', janela='disponivel', unidade='USD')
        self.p['rotas'][1]['recursos'].append('dinheiro')
        for x in self.p['rotas'][1]['custos'].values():
            x['dinheiro'] = 1
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'estado.sqlite'

    def consultar(self, get, instante):
        # As cotas da outra janela são relidas a cada consulta, para isolar a fonte direta.
        for k, q in self.c['cotas'].items():
            self.c['cotas'][k] = leitura(q['fonte'], q['saldo'], q['unidade'], instante, q['reset'])
        res = atualizar(self.d['inv'], self.p, self.path, get=get, api=lambda: {}, relogio=lambda: instante)
        return planejar(**dict(self.d, instante=instante), leituras=res['leituras']), res

    def test_falha_usa_ultima_leitura(self):
        ok = dict(is_available=True, balance_infos=[dict(currency='USD', total_balance='4.0')])
        get = Mock(side_effect=[ok, HTTPError('u', 500, 'erro', {}, None)])
        p1, _ = self.consultar(get, AGORA)
        self.assertEqual(p1['recursos']['dinheiro']['estado'], 'observado')
        p2, r2 = self.consultar(get, DEZ_MIN)
        self.assertEqual(r2['fontes']['carteira']['estado'], 'HTTP 500')
        self.assertEqual(r2['fontes']['carteira']['leitura_anterior'], p1['recursos']['dinheiro']['em'])
        self.assertEqual(p2['recursos']['dinheiro']['estado'], 'vencido')
        self.assertFalse(any(o['rota'] == 'forte' for o in p2['plano']))
        self.p['recursos']['dinheiro']['estimativa'] = dict(registro_completo=True, margem=0.5, idade_max_min=60)
        p3, _ = self.consultar(get, DEZ_MIN)
        self.assertEqual(p3['recursos']['dinheiro']['estado'], 'estimado')
        self.assertEqual(p3['recursos']['dinheiro']['disponivel'], 3.5)

    def test_guarda_so_campos_da_leitura(self):
        q = dict(leitura('deepseek', 4, 'USD', AGORA), extra='nao-guardar', corpo='x'*50)
        self.assertTrue(guardar(self.path, 'deepseek|op://x/y/z', {'disponivel': q}))
        dados = self.path.read_bytes()
        self.assertNotIn(b'nao-guardar', dados)
        self.assertNotIn(b'op://x/y/z', dados)
        self.assertEqual(set(anterior(self.path, 'deepseek|op://x/y/z')['disponivel']),
                         {'fonte', 'saldo', 'unidade', 'em', 'reset', 'validade'})

    def test_leitura_sem_saldo_ou_antiga_nao_substitui(self):
        chave = 'deepseek|op://x/y/z'
        guardar(self.path, chave, {'disponivel': leitura('deepseek', 4, 'USD', DEZ_MIN)})
        self.assertFalse(guardar(self.path, chave, {'disponivel': leitura('deepseek', None, 'USD', '2026-12-14T12:20:00Z')}))
        self.assertFalse(guardar(self.path, chave, {'disponivel': leitura('deepseek', 9, 'USD', AGORA)}))
        self.assertEqual(anterior(self.path, chave)['disponivel']['saldo'], 4)

    def test_banco_corrompido_nao_derruba(self):
        self.path.write_bytes(b'isto nao e sqlite')
        self.assertIsNone(anterior(self.path, 'k'))
        self.assertFalse(guardar(self.path, 'k', {'d': leitura('deepseek', 4, 'USD', AGORA)}))

    def test_carimbo_antes_da_consulta(self):
        relogio = ['2026-12-14T12:00:00Z']
        ok = dict(is_available=True, balance_infos=[dict(currency='USD', total_balance='4.0')])

        def get(*_):
            relogio[0] = '2026-12-14T12:00:30Z'   # a resposta chega 30 s depois
            return ok
        res = atualizar(self.d['inv'], self.p, self.path, get=get, api=lambda: {}, relogio=lambda: relogio[0])
        self.assertEqual(res['leituras']['carteira']['disponivel']['em'], '2026-12-14T12:00:00+00:00')


if __name__ == '__main__':
    unittest.main()
