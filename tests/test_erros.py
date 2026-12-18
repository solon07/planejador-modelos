"""Etapa 2 (g): erros de entrada apontam o arquivo, o campo e a rota, sem ecoar o valor."""
import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from demo import cenario
from planejador import preparar
from validacao import ErroEntrada, ler_historico, validar_perfil

RAIZ = Path(__file__).resolve().parent.parent


class Perfil(unittest.TestCase):
    def setUp(self):
        self.p = copy.deepcopy(cenario()['perfil'])

    def erro(self, p):
        with self.assertRaises(ErroEntrada) as e:
            validar_perfil(p, 'perfil.json')
        return str(e.exception)

    def test_validos_passam(self):
        validar_perfil(self.p)
        d = cenario()
        pendente = preparar(dict(conexoes=d['inv']['conexoes']), 'conexao-forte', 'ficticio/forte', 'Codex', 'high')
        validar_perfil(pendente)  # campos vazios do preparar não são erro: a rota só fica excluída

    def test_recurso_sem_conta(self):
        del self.p['recursos']['curta']['conta']
        self.assertEqual(self.erro(self.p), 'perfil.json.recursos.curta.conta: campo ausente')

    def test_data_sem_fuso_aponta_a_rota(self):
        self.p['rotas'][1]['valida_ate'] = '2026-12-31T00:00:00'
        m = self.erro(self.p)
        self.assertTrue(m.startswith('perfil.json.rotas[1] (id forte).valida_ate: data sem fuso'), m)
        self.assertNotIn('2026-12-31', m)

    def test_custo_negativo(self):
        self.p['rotas'][1]['custos']['correcao']['curta'] = -3
        self.assertEqual(self.erro(self.p),
                         'perfil.json.rotas[1] (id forte).custos.correcao.curta: esperava número maior ou igual a zero')

    def test_recurso_inexistente_na_rota(self):
        self.p['rotas'][0]['recursos'].append('fantasma')
        self.assertIn("rotas[0] (id leve).recursos: recurso 'fantasma' não existe", self.erro(self.p))

    def test_unidade_nao_ecoa_valor(self):
        self.p['recursos']['base']['unidade'] = 'VALOR-QUE-NAO-PODE-APARECER'
        m = self.erro(self.p)
        self.assertIn('recursos.base.unidade', m)
        self.assertNotIn('VALOR-QUE', m)

    def test_metrica_e_ref(self):
        self.p['metricas']['mapa']['max'] = -1
        self.assertIn('metricas.mapa.max: max precisa ser maior que min', self.erro(self.p))
        p = copy.deepcopy(cenario()['perfil'])
        p['fontes'] = {'saldo': dict(fonte='deepseek', conexao='x', conta='y', ref='sk-chave-colada')}
        m = self.erro(p)
        self.assertIn('fontes.saldo.ref', m)
        self.assertNotIn('sk-chave', m)

    def test_estimativa_sem_padrao(self):
        self.p['recursos']['base']['estimativa'] = dict(registro_completo=True, margem=1)
        self.assertIn('recursos.base.estimativa.idade_max_min: campo ausente', self.erro(self.p))


class Historico(unittest.TestCase):
    def test_linha_e_campo(self):
        ok = json.dumps(dict(evento='e1', em='2026-12-14T10:00:00Z', tipo='mapa', rota='leve', aceito=True,
                             consumo={'base': 1}))
        casos = [('{nao json', 'historico.jsonl linha 2: JSON inválido'),
                 (json.dumps(dict(evento='', em='2026-12-14T10:00:00Z')), 'linha 2.evento: identificador'),
                 (json.dumps(dict(evento='e2', em='ontem')), 'linha 2.em: data ISO inválida'),
                 (json.dumps(dict(evento='e2', em='2026-12-14T10:00:00Z', consumo={'base': -1})),
                  'linha 2.consumo.base: esperava número'),
                 (json.dumps(dict(evento='e2', em='2026-12-14T10:00:00Z', aceito='sim')), 'linha 2.aceito')]
        for linha, esperado in casos:
            with self.assertRaises(ErroEntrada) as e:
                ler_historico([ok, linha], 'historico.jsonl')
            self.assertIn(esperado, str(e.exception))
        self.assertEqual(len(ler_historico([ok, '', ok])), 2)


class Cli(unittest.TestCase):
    def rodar(self, *args):
        return subprocess.run([sys.executable, str(RAIZ/'planejador.py'), *args], capture_output=True, text=True,
                              cwd=str(RAIZ), timeout=60)

    def test_mensagem_aponta_o_campo(self):
        p = cenario()['perfil']
        p['rotas'][1]['custos']['correcao']['curta'] = 'muito'
        with tempfile.TemporaryDirectory() as d:
            arq = Path(d)/'perfil.json'
            arq.write_text(json.dumps(p))
            r = self.rodar('planejar', str(RAIZ/'exemplos/projeto.md'), '--offline', '--perfil', str(arq),
                           '--inventario', str(RAIZ/'exemplos/inventario.json'), '--em', '2026-12-14T12:00:00Z')
            ruim = Path(d)/'quebrado.json'
            ruim.write_text('{"rotas": [}')
            r2 = self.rodar('planejar', str(RAIZ/'exemplos/projeto.md'), '--offline', '--perfil', str(ruim),
                            '--inventario', str(RAIZ/'exemplos/inventario.json'), '--em', '2026-12-14T12:00:00Z')
        self.assertNotEqual(r.returncode, 0)
        self.assertIn('rotas[1] (id forte).custos.correcao.curta', r.stderr)
        self.assertNotIn('muito', r.stderr)
        self.assertIn('JSON inválido na linha 1', r2.stderr)


if __name__ == '__main__':
    unittest.main()
