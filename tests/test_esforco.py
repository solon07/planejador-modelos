"""Etapa 1.5a: esforço como dimensão da rota (ESFORCO.md, seção d)."""
import io
import json
import unittest
from unittest.mock import patch, Mock

import esforco
from demo import cenario, AGORA
from esforco import nivel, canonico, variante_aa, importar_aa, expandir, dominadas, PRIOR, fator
from fontes import dt
from motor import planejar, avaliar


def pagina(*linhas, versao=5, mais=False):
    return dict(intelligence_index_version=versao, pagination=dict(has_more=mais), data=[
        dict(name=n, evaluations=dict(artificial_analysis_intelligence_index=v, artificial_analysis_legal_index=None))
        for n, v in linhas])


class Rotulos(unittest.TestCase):
    def test_lista_fechada(self):
        for s, n in [('Xhigh', 'xhigh'), ('Extra High', 'xhigh'), ('ultra', 'xhigh'), (' MAX ', 'max'),
                     ('Light', 'low'), ('Non-reasoning', 'none'), ('minimal', 'minimal')]:
            self.assertEqual(nivel(s), n, s)
        for s in ('auto', 'Reasoning', 'Default Fallback', 'turbo', '', None, 3):
            self.assertIsNone(nivel(s), s)

    def test_canonico_sem_apelidos(self):
        self.assertEqual(canonico(' High '), 'high')
        for s in ('ultra', 'standard', 'light', 'Extra High'):
            self.assertIsNone(canonico(s), s)

    def test_prior_aprovado_fixo(self):
        # Valores aprovados pelo Mateus em 14/12/2026; mudar exige nova decisão.
        self.assertEqual(PRIOR, {'low': (0.83, 0.65), 'medium': (1.0, 1.0), 'high': (1.11, 1.42),
                                 'xhigh': (1.19, 2.58), 'max': (1.23, 4.46)})
        self.assertIsNone(fator(0, 'none', 'high'))

    def test_sufixo_da_artificial_analysis(self):
        self.assertEqual(variante_aa('Claude Opus 5.5 (Max, Default Fallback)'), ('Claude Opus 5.5', 'max', True))
        self.assertEqual(variante_aa('GPT-6.2 Sol (Xhigh)'), ('GPT-6.2 Sol', 'xhigh', False))
        self.assertEqual(variante_aa('Claude Opus 4.5 (Reasoning)'), ('Claude Opus 4.5', None, False))
        self.assertEqual(variante_aa('Modelo Y (Reasoning, High)'), ('Modelo Y', 'high', False))
        self.assertEqual(variante_aa("Llama X (Jan '25)"), ("Llama X (Jan '25)", None, False))
        self.assertEqual(variante_aa('Solar Pro 4'), ('Solar Pro 4', None, False))
        self.assertEqual(variante_aa('Claude Opus 4.7 (Non-reasoning, High)'), ('Claude Opus 4.7', 'none', False))

    def test_importador(self):
        linhas = importar_aa([pagina(('Claude Opus 5.5 (Low, Default Fallback)', 35), ('GPT-6.3 Astra (High)', 61),
                                     ('Sem Nota (Medium)', None), ('Ruim (High)', 'x'), ('Negativo (High)', -1))], AGORA)
        self.assertEqual(len(linhas), 2)
        a = linhas[0]
        self.assertEqual((a['modelo'], a['esforco'], a['fallback'], a['metrica'], a['valor'], a['indice']),
                         ('Claude Opus 5.5', 'low', True, 'intelligence_index', 35, 'v5'))
        self.assertIsNone(a['versao'])
        self.assertIn('Artificial Analysis', a['atribuicao'])
        with self.assertRaises(ValueError):
            importar_aa([pagina(('X (High)', 1))], None)

    def test_consulta_usa_op_e_cabecalho_proprio(self):
        respostas = [pagina(('A (High)', 50), mais=True), pagina(('B (Low)', 20))]
        pedidos = []

        class Resposta(io.BytesIO):
            def __enter__(self):
                return self

        def abrir(req, timeout):
            pedidos.append(req)
            return Resposta(json.dumps(respostas[len(pedidos)-1]).encode())
        op = Mock(return_value=Mock(stdout=b'chave-ficticia-123\n'))
        with patch.object(esforco.subprocess, 'run', op), \
             patch.object(esforco, 'build_opener', return_value=Mock(open=abrir)):
            paginas = esforco.consultar_aa('op://cofre/item/credential')
        self.assertEqual(len(paginas), 2)
        self.assertEqual(op.call_args[0][0], ['op', 'read', 'op://cofre/item/credential'])
        self.assertEqual(pedidos[0].get_header('X-api-key'), 'chave-ficticia-123')
        self.assertIsNone(pedidos[0].get_header('Authorization'))
        self.assertTrue(pedidos[1].full_url.endswith('page=2'))
        with self.assertRaises(ValueError):
            esforco.consultar_aa('chave-direta')


class Cenario(unittest.TestCase):
    """A rota 'forte' (Codex, high) passa a valer para todos os níveis do catálogo."""

    def setUp(self):
        self.d = cenario()
        self.forte = self.d['perfil']['rotas'][1]
        self.modelo = self.d['inv']['conexoes'][1]['modelos'][self.forte['modelo']]
        self.modelo['esforcos'] = ['low', 'medium', 'high', 'xhigh']
        self.forte['esforcos'] = 'catalogo'

    def plano(self, **kw):
        return planejar(**self.d, **kw)

    def rotas(self):
        conns = {c['id']: c for c in self.d['inv']['conexoes']}
        unid = {k: v['unidade'] for k, v in self.d['perfil']['recursos'].items()}
        return {r['id']: r for r in expandir(self.d['perfil']['rotas'], conns, unid)}

    def test_expansao_com_consumo_pelo_prior(self):
        rotas = self.rotas()
        self.assertEqual(set(rotas), {'leve', 'forte', 'forte#low', 'forte#medium', 'forte#xhigh'})
        low = rotas['forte#low']
        self.assertTrue(low['consumo_estimado'])
        self.assertEqual((low['base'], low['esforco_base']), ('forte', 'high'))
        self.assertAlmostEqual(low['custos']['correcao']['curta'], 3*0.65/1.42)
        self.assertNotIn('consumo_estimado', rotas['forte'])

    def test_recurso_em_requisicoes_nao_escala(self):
        self.d['perfil']['recursos']['curta']['unidade'] = 'req'
        low = self.rotas()['forte#low']
        self.assertEqual(low['custos']['correcao']['curta'], 3)
        self.assertAlmostEqual(low['custos']['correcao']['semana'], 3*0.65/1.42)

    def test_catalogo_sem_apelidos(self):
        self.modelo['esforcos'] = ['none', 'minimal', 'auto', 'turbo', 'ultra', 'standard', 'high']
        self.assertEqual(set(self.rotas()), {'leve', 'forte'})

    def test_campos_reservados(self):
        for campo, valor in (('id', 'forte#x'), ('base', 'leve'), ('esforco_base', 'low')):
            d = cenario()
            d['perfil']['rotas'][1][campo] = valor
            with self.assertRaises(ValueError, msg=campo):
                planejar(**d)

    def test_arroba_em_id_volta_a_valer(self):
        self.d['perfil']['rotas'][0]['id'] = 'leve@20250514'
        self.assertIn('leve@20250514', self.plano()['exclusoes'])

    def test_nota_de_outro_nivel_ajustada_pelo_prior(self):
        # As notas do demo são do nível high. Em low, a nota vem do prior (0,83/1,11), como evidência indireta.
        o = self.plano(forcar=['forte#low'])['plano'][0]
        self.assertEqual(o['rota'], 'forte#low')
        self.assertEqual(o['esforco_origem'], 'catálogo')
        self.assertTrue(o['consumo_estimado'])
        ev = o['evidencia']
        self.assertFalse(ev['direta'])
        self.assertEqual(ev['prior_esforco']['de'], 'high')
        self.assertAlmostEqual(o['nota'], .98*0.83/1.11*.75)

    def test_prior_sobre_o_valor_cru(self):
        for t in self.d['perfil']['metricas'].values():
            t.update(min=.4, max=1)
        o = self.plano(forcar=['forte#low'])['plano'][0]
        ajustado = .98*0.83/1.11
        self.assertAlmostEqual(o['evidencia']['prior_esforco']['valor_ajustado'], round(ajustado, 6))
        self.assertAlmostEqual(o['nota'], (ajustado-.4)/.6*.75)

    def test_teto_da_escala(self):
        r = self.plano(forcar=['forte#xhigh'])
        self.assertEqual(r['plano'][0]['evidencia']['prior_esforco']['valor_ajustado'], 1)

    def test_metrica_menor_e_melhor_nao_usa_prior(self):
        for t in self.d['perfil']['metricas'].values():
            t['direcao'] = 'menor'
        r = self.plano(forcar=['forte#low'])
        self.assertTrue(all(o['rota'] is None for o in r['plano']))
        self.assertEqual(r['inadequadas']['A']['forte#low'], 'sem evidência comparável')

    def test_linha_sem_nivel_nao_alimenta_rota_expandida(self):
        for b in self.d['bench']:
            if b['modelo'] == self.forte['modelo']:
                b['esforco'] = None
        r = self.plano(forcar=['forte'])
        for tarefa, rej in r['inadequadas'].items():
            for k in ('forte', 'forte#low', 'forte#medium', 'forte#xhigh'):
                self.assertEqual(rej.get(k), 'sem evidência comparável', (tarefa, k))

    def test_linha_sem_nivel_com_padrao_declarado_vira_referencia(self):
        for b in self.d['bench']:
            b['esforco'] = None
        self.forte['esforco_padrao'] = 'high'
        o = self.plano(forcar=['forte#xhigh'])['plano'][0]
        self.assertEqual(o['rota'], 'forte#xhigh')
        ev = o['evidencia']
        self.assertEqual(ev['prior_esforco']['de'], 'high')
        self.assertAlmostEqual(ev['prior_esforco']['fator'], round(1.19/1.11, 4))
        self.assertIn('esforço estimado pelo prior', ev['lacunas'])

    def test_rotulo_literal_fora_da_lista_ainda_casa(self):
        d = cenario()
        forte = d['perfil']['rotas'][1]
        forte['esforco'] = forte['comprovados'][0] = 'auto'
        d['inv']['conexoes'][1]['modelos'][forte['modelo']]['esforcos'] = ['auto']
        for b in d['bench']:
            if b['modelo'] == forte['modelo']:
                b['esforco'] = 'auto'
        r = planejar(**d, forcar=['forte'])
        self.assertEqual(r['plano'][0]['rota'], 'forte')
        self.assertTrue(r['plano'][0]['evidencia']['direta'])

    def test_nivel_exato_vence_linha_sem_nivel_nas_duas_ordens(self):
        base = [b for b in self.d['bench'] if b['modelo'] == self.forte['modelo'] and b['metrica'] == 'mapa'][0]
        exata = dict(base, esforco='low', valor=.50)
        sem = dict(base, esforco=None, valor=.95)
        self.forte['esforco_padrao'] = 'low'
        for ordem in ([exata, sem], [sem, exata]):
            self.d['bench'] = ordem
            o = self.plano(forcar=['forte#low'])['plano'][0]
            self.assertEqual(o['evidencia']['valor'], .50, ordem)
            self.assertEqual(o['evidencia']['esforco'], 'low')

    def test_empate_prefere_sem_fallback_e_nota_menor(self):
        base = [b for b in self.d['bench'] if b['modelo'] == self.forte['modelo'] and b['metrica'] == 'mapa'][0]
        a = dict(base, esforco='low', valor=.60, fallback=True)
        b = dict(base, esforco='low', valor=.90)
        c = dict(base, esforco='low', valor=.70)
        for ordem in ([a, b, c], [c, b, a], [b, a, c]):
            self.d['bench'] = ordem
            ev = self.plano(forcar=['forte#low'])['plano'][0]['evidencia']
            self.assertEqual(ev['valor'], .70, ordem)

    def test_nota_direta_por_nivel(self):
        self.d['bench'] += [dict(b, esforco='xhigh', valor=.99) for b in self.d['bench']
                            if b['modelo'] == self.forte['modelo']]
        ev = self.plano(forcar=['forte#xhigh'])['plano'][0]['evidencia']
        self.assertTrue(ev['direta'])
        self.assertNotIn('prior_esforco', ev)
        self.assertEqual(ev['valor'], .99)

    def test_atribuicao_indice_e_fallback_no_plano(self):
        self.d['bench'] = [dict(b, atribuicao='Dados: AA', indice='v5', fallback=True) for b in self.d['bench']]
        ev = self.plano(forcar=['forte'])['plano'][0]['evidencia']
        self.assertEqual((ev['atribuicao'], ev['indice']), ('Dados: AA', 'v5'))
        self.assertIn('nota inclui tentativas concluídas por modelo de fallback', ev['lacunas'])

    def test_dominada_e_podada(self):
        # Com linha exata e nota igual, low gasta menos que os outros níveis: eles são dominados.
        self.d['bench'] += [dict(b, esforco=n) for b in self.d['bench'] if b['modelo'] == self.forte['modelo']
                            for n in ('low', 'medium', 'xhigh')]
        r = self.plano(forcar=['forte'])
        rej = [v for t in r['inadequadas'].values() for k, v in t.items() if k in ('forte', 'forte#medium', 'forte#xhigh')]
        self.assertIn('dominada por outro nível da mesma rota', rej)
        self.assertTrue(all(o['rota'] in (None, 'forte#low') for o in r['plano']))

    def test_rotas_base_diferentes_nao_se_podam(self):
        rotas = self.rotas()
        opcoes = [('leve', .9, {}, {'curta': 1, 'semana': 1}), ('forte#low', .5, {}, {'curta': 2, 'semana': 2})]
        self.assertEqual(dominadas(opcoes, rotas)[1], set())
        opcoes = [('forte', .9, {}, {'curta': 1, 'semana': 1}), ('forte#xhigh', .5, {}, {'curta': 2, 'semana': 2})]
        self.assertEqual(dominadas(opcoes, rotas)[1], {'forte#xhigh'})
        # Um nível mais lento não elimina um mais rápido, mesmo melhor e mais barato.
        opcoes = [('forte', .9, {}, {'curta': 1, 'semana': 1}), ('forte#low', .5, {}, {'curta': 2, 'semana': 2})]
        self.assertEqual(dominadas(opcoes, rotas)[1], set())

    def test_empate_exato_nao_poda_nenhum(self):
        rotas = self.rotas()
        rotas['forte#low']['fator_tempo'] = 1  # mesmo tempo, mesma nota, mesmo consumo
        opcoes = [('forte', .5, {}, {'curta': 1}), ('forte#low', .5, {}, {'curta': 1})]
        self.assertEqual(dominadas(opcoes, rotas)[1], set())

    def test_evidencia_medida_nao_cai_diante_de_estimada(self):
        rotas = self.rotas()
        opcoes = [('forte', .5, dict(amostras=3), {'curta': 3}), ('forte#low', .9, dict(amostras=0), {'curta': 1})]
        self.assertEqual(dominadas(opcoes, rotas)[1], set())

    def test_consumo_medido_da_base_passa_aos_niveis(self):
        h = [dict(evento=f'e{i}', tipo='correcao', rota='forte', em='2026-12-13T12:00:00Z', aceito=False,
                  consumo={'curta': 3, 'semana': 3}) for i in range(3)]
        h[0]['consumo'] = {'curta': 9, 'semana': 3}
        rotas = self.rotas()
        t = [x for x in self.d['tarefas'] if x['tipo'] == 'correcao'][0]
        _, _, c_x = avaliar(t, rotas['forte#xhigh'], self.d['perfil'], self.d['bench'], h, dt(AGORA))
        self.assertAlmostEqual(c_x['curta'], 9*2.58/1.42)
        _, ev_b, c_b = avaliar(t, rotas['forte'], self.d['perfil'], self.d['bench'], h, dt(AGORA))
        self.assertEqual((c_b['curta'], ev_b['amostras']), (9, 3))
        self.d['perfil']['recursos']['curta']['unidade'] = 'req'
        _, _, c_l = avaliar(t, self.rotas()['forte#low'], self.d['perfil'], self.d['bench'], h, dt(AGORA))
        self.assertEqual(c_l['curta'], 9)

    def test_rota_declarada_continua_exigindo_prova(self):
        self.forte['comprovados'] = []
        r = self.plano(forcar=['forte'])
        self.assertIn('esforço sem prova', r['exclusoes']['forte'])
        self.assertEqual(r['exclusoes']['forte#low'], [])
        self.assertEqual(r['plano'][0]['esforco_origem'], 'catálogo')
        d = cenario()
        d['perfil']['rotas'][1]['comprovados'] = []
        self.assertIn('esforço sem prova', planejar(**d)['exclusoes']['forte'])

    def test_catalogo_com_apelido_nao_prova_nivel(self):
        self.modelo['esforcos'] = ['high', 'ultra']
        self.forte['esforcos'] = ['high', 'xhigh']
        r = self.plano(forcar=['forte#xhigh'])
        self.assertIn('esforço ausente no catálogo', r['exclusoes']['forte#xhigh'])

    def test_esforco_comprovado(self):
        self.forte['esforcos'] = None
        o = self.plano(forcar=['forte'])['plano'][0]
        self.assertEqual((o['rota'], o['esforco_origem'], o['consumo_estimado']), ('forte', 'comprovado', False))

    def test_aplica_vale_para_os_niveis(self):
        self.d['perfil']['recursos']['extra'] = dict(conta='conta-forte', janela='extra', unidade='un',
                                                     arquivo='nenhum', aplica=['forte'])
        ex = self.plano()['exclusoes']
        for k in ('forte', 'forte#low'):
            self.assertIn('limite não contabilizado: extra', ex[k], k)

    def test_forcar(self):
        r = self.plano(forcar=['Claude Code'])
        self.assertEqual({o['rota'] for o in r['plano']}, {'leve'})
        self.assertEqual((r['usar_sem_correspondencia'], r['sem_perfil']), ([], []))
        r = self.plano(forcar=['nao-existe'])
        self.assertEqual(r['atendidas'], 0)
        self.assertEqual(r['usar_sem_correspondencia'], ['nao-existe'])
        for vazio in ([''], ['  '], []):
            with self.assertRaises(ValueError):
                self.plano(forcar=vazio)


if __name__ == '__main__':
    unittest.main()
