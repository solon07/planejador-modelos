"""Etapa 2 (b): coletores locais do Codex (app-server) e do Claude Code (statusline)."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from atualizar import atualizar
from coletores import (ErroColetor, capturar_statusline, ler_statusline, nome_janela, normalizar_codex,
                       rpc_codex)
from demo import AGORA, cenario
from fontes import estado, leitura as fontes_leitura
from motor import planejar

RAIZ = Path(__file__).resolve().parent.parent

# Forma medida ao vivo em 15/12/2026 10h42 (codex-cli 0.167.1), com valores trocados.
CODEX = {
    'ordinaryUsageAllowed': True,
    'rateLimits': {'limitId': 'codex', 'primary': {'usedPercent': 10, 'windowDurationMins': 300, 'resetsAt': 1797359945},
                   'secondary': {'usedPercent': 55, 'windowDurationMins': 10080, 'resetsAt': 1797664924},
                   'credits': {'hasCredits': False}, 'individualLimit': None, 'spendControlReached': False,
                   'rateLimitReachedType': None},
}
CODEX['rateLimitsByLimitId'] = {'codex': json.loads(json.dumps(CODEX['rateLimits']))}


def servidor(corpo):
    """Executável falso de app-server: um script Python com o corpo dado."""
    d = tempfile.mkdtemp()
    p = Path(d)/'falso.py'
    p.write_text('import json,sys,time\n'+textwrap.dedent(corpo))
    return (sys.executable, str(p))


class Codex(unittest.TestCase):
    def test_nomes_pela_duracao(self):
        self.assertEqual((nome_janela(300), nome_janela(10080), nome_janela(90), nome_janela(0)), ('5h', '7d', '90min', None))
        q = normalizar_codex(CODEX, AGORA)
        self.assertEqual(set(q), {'5h', '7d'})
        self.assertEqual((q['5h']['saldo'], q['7d']['saldo']), (90, 45))
        self.assertEqual(q['5h']['fonte'], 'codex-app')
        self.assertEqual(q['5h']['em'], '2026-12-14T12:00:00+00:00')
        self.assertTrue(q['7d']['reset'].startswith('2026-12-19'))

    def test_posicao_nao_decide_o_nome(self):
        raw = json.loads(json.dumps(CODEX))
        for b in (raw['rateLimits'], raw['rateLimitsByLimitId']['codex']):
            b['primary'], b['secondary'] = b['secondary'], b['primary']
        q = normalizar_codex(raw, AGORA)
        self.assertEqual((q['5h']['saldo'], q['7d']['saldo']), (90, 45))

    def test_limite_atingido_zera(self):
        for mudar in ({'ordinaryUsageAllowed': False}, {'rateLimitReachedType': 'primary'}, {'spendControlReached': True}):
            raw = json.loads(json.dumps(CODEX))
            if 'ordinaryUsageAllowed' in mudar:
                raw.update(mudar)
            else:
                raw['rateLimits'].update(mudar)
                raw['rateLimitsByLimitId']['codex'].update(mudar)
            q = normalizar_codex(raw, AGORA)
            self.assertEqual((q['5h']['saldo'], q['7d']['saldo']), (0, 0), mudar)

    def test_baldes_extras_e_visoes_divergentes(self):
        raw = json.loads(json.dumps(CODEX))
        raw['rateLimitsByLimitId']['outro'] = {'limitId': 'outro', 'primary': {'usedPercent': 1, 'windowDurationMins': 300}}
        raw['rateLimits']['secondary']['usedPercent'] = 60  # a visão legada diverge da indexada
        q = normalizar_codex(raw, AGORA)
        self.assertIn('outro:5h', q)
        self.assertEqual(q['legado:codex:7d']['saldo'], 40)
        self.assertEqual(q['7d']['saldo'], 45)

    def test_resposta_vazia_e_invalida(self):
        for raw in ({}, {'rateLimits': {'primary': {'usedPercent': -5, 'windowDurationMins': 300}}}, []):
            with self.assertRaises(ValueError):
                normalizar_codex(raw, AGORA)

    def test_rpc_sucesso_ignora_notificacao(self):
        cmd = servidor('''
            for linha in sys.stdin:
                m = json.loads(linha)
                if m.get('id') == 1:
                    print(json.dumps({'method': 'aviso', 'params': {}}), flush=True)
                    print(json.dumps({'id': 1, 'result': {}}), flush=True)
                elif m.get('id') == 2:
                    assert m['method'] == 'account/rateLimits/read'
                    print(json.dumps({'id': 2, 'result': {'ok': 1}}), flush=True)
        ''')
        self.assertEqual(rpc_codex(cmd, timeout=10), {'ok': 1})

    def test_rpc_recusa_pedido_do_servidor(self):
        cmd = servidor('''
            for linha in sys.stdin:
                print(json.dumps({'id': 9, 'method': 'pedir/aprovacao', 'params': {}}), flush=True)
        ''')
        with self.assertRaises(ErroColetor):
            rpc_codex(cmd, timeout=10)

    def test_rpc_timeout_e_saida_precoce(self):
        with self.assertRaises(TimeoutError):
            rpc_codex(servidor('time.sleep(30)\n'), timeout=0.5)
        with self.assertRaises(ErroColetor):
            rpc_codex(servidor('pass\n'), timeout=5)
        with self.assertRaises(ErroColetor):
            rpc_codex(('/inexistente/codex', 'app-server'), timeout=1)

    def test_rpc_erro(self):
        cmd = servidor('''
            for linha in sys.stdin:
                print(json.dumps({'id': 1, 'error': {'message': 'conta privada x@y.z'}}), flush=True)
        ''')
        with self.assertRaises(ErroColetor) as e:
            rpc_codex(cmd, timeout=10)
        self.assertNotIn('x@y.z', str(e.exception))


def payload(usado5=20.0, usado7=50.0, api_ms=1000, sessao='s1', custo=0.5, **extra):
    return json.dumps(dict(session_id=sessao, cwd='/privado', transcript_path='/privado/t.jsonl',
                           cost=dict(total_cost_usd=custo, total_api_duration_ms=api_ms, total_duration_ms=99),
                           rate_limits=dict(five_hour=dict(used_percentage=usado5, resets_at=1797359945),
                                            seven_day=dict(used_percentage=usado7, resets_at=1797664924)),
                           **extra)).encode()


class Statusline(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path = Path(d.name)/'.estado'/'claude-statusline.json'
        self.horas = iter(f'2026-12-14T12:{m:02d}:00+00:00' for m in range(60))

    def capturar(self, bruto):
        return capturar_statusline(bruto, self.path, relogio=lambda: next(self.horas))

    def test_instante_so_avanca_com_resposta_nova(self):
        self.assertTrue(self.capturar(payload()))
        self.assertTrue(self.capturar(payload()))  # redesenho com o mesmo rate_limits: não é leitura nova
        q, _ = ler_statusline(self.path)
        self.assertEqual(q['5h']['em'], '2026-12-14T12:00:00+00:00')
        self.assertEqual(q['5h']['saldo'], 80)
        self.capturar(payload(api_ms=2500))  # nova resposta da API, mesma porcentagem
        q, _ = ler_statusline(self.path)
        self.assertEqual(q['5h']['em'], '2026-12-14T12:02:00+00:00')
        self.assertEqual(estado(q['5h'], '2026-12-14T12:06:00+00:00'), 'observado')
        self.assertEqual(estado(q['5h'], '2026-12-14T12:08:00+00:00'), 'vencido')

    def test_so_projecao_e_permissoes(self):
        self.capturar(payload())
        texto = self.path.read_text()
        for privado in ('/privado', 's1', 'total_duration_ms', 'cwd'):
            self.assertNotIn(privado, texto)
        self.assertEqual(stat.S_IMODE(os.stat(self.path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.path.parent).st_mode), 0o700)

    def test_entrada_ruim_nao_levanta(self):
        for bruto in (b'', b'{', b'[]', b'\xff', json.dumps({'rate_limits': 'x'}).encode()):
            self.assertIn(self.capturar(bruto), (True, False))
        q, diag = ler_statusline(self.path)
        self.assertEqual(q, {})

    def test_sem_rate_limits(self):
        self.capturar(json.dumps({'session_id': 'a', 'cost': {}}).encode())
        q, diag = ler_statusline(self.path)
        self.assertEqual(q, {})
        self.assertEqual(diag, {'sessoes': 1, 'com_rate_limits': 0})

    def test_sessoes_paralelas(self):
        self.capturar(payload(sessao='a', usado5=10))           # 12:00
        self.capturar(payload(sessao='b', usado5=30))           # 12:01, mais recente
        q, diag = ler_statusline(self.path)
        self.assertEqual((q['5h']['saldo'], diag['com_rate_limits']), (70, 2))

    def test_empate_fica_com_menor_saldo(self):
        horas = iter(['2026-12-14T12:00:00+00:00']*2)
        capturar_statusline(payload(sessao='a', usado5=10), self.path, relogio=lambda: next(horas))
        capturar_statusline(payload(sessao='b', usado5=30), self.path, relogio=lambda: next(horas))
        self.assertEqual(ler_statusline(self.path)[0]['5h']['saldo'], 70)

    def test_gasto_acima_de_100_fica_sem_saldo(self):
        bruto = json.loads(payload())
        bruto['rate_limits']['spend_limit'] = dict(used_percentage=120, resets_at=1797664924)
        self.capturar(json.dumps(bruto).encode())
        q, _ = ler_statusline(self.path)
        self.assertNotIn('gasto', q)
        self.assertIn('7d', q)

    def test_wrapper_repassa_stdin_e_codigo(self):
        env = dict(os.environ, HOME=str(self.path.parent.parent), PLANEJADOR_ESTADO=str(self.path.parent))
        seguinte = [sys.executable, '-c', 'import sys; d=sys.stdin.read(); print("anterior", len(d)); sys.exit(3)']
        bruto = payload()
        real = RAIZ/'.estado'/'claude-statusline.json'
        antes = real.read_bytes() if real.exists() else None
        p = subprocess.run([sys.executable, str(RAIZ/'statusline.py'), '--', *seguinte], input=bruto,
                           capture_output=True, env=env, cwd=str(RAIZ), timeout=20)
        self.assertEqual(p.returncode, 3)
        self.assertEqual(ler_statusline(self.path)[0]['5h']['saldo'], 80)  # gravou no diretório desviado
        self.assertEqual(real.read_bytes() if real.exists() else None, antes)  # e não mexeu no estado real
        self.assertEqual(p.stdout.decode().strip(), f'anterior {len(bruto)}')
        sozinho = subprocess.run([sys.executable, str(RAIZ/'statusline.py')], input=b'lixo', capture_output=True,
                                 env=env, cwd=str(RAIZ), timeout=20)
        self.assertEqual((sozinho.returncode, sozinho.stdout), (0, b''))


class Integracao(unittest.TestCase):
    """O perfil liga os coletores locais a recursos; o plano usa a leitura sem op e sem rede."""

    def setUp(self):
        self.d = cenario()
        p = self.d['perfil']
        c = self.d['inv']['conexoes'][0]
        c['provedor'] = p['rotas'][0]['provedor'] = 'codex'
        p['fontes'] = {'codex-cota': dict(conexao=c['id'], conta=p['rotas'][0]['conta'], fonte='codex-app')}
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)/'estado.sqlite'

    def test_codex_offline_nao_chama(self):
        chamado = []
        r = atualizar(self.d['inv'], self.d['perfil'], self.path, True, api=lambda: {}, relogio=lambda: AGORA,
                      locais={'codex-app': lambda: chamado.append(1)})
        self.assertEqual((chamado, r['fontes']['codex-cota']['estado']), ([], 'offline'))

    def test_codex_vira_leitura(self):
        r = atualizar(self.d['inv'], self.d['perfil'], self.path, False, api=lambda: {}, relogio=lambda: AGORA,
                      locais={'codex-app': lambda: normalizar_codex(CODEX, AGORA)})
        self.assertEqual(r['fontes']['codex-cota']['estado'], 'medido na consulta')
        self.assertEqual(r['leituras']['codex-cota']['7d']['saldo'], 45)

    def test_codex_falha_usa_ultima_leitura(self):
        ok = lambda: normalizar_codex(CODEX, AGORA)
        atualizar(self.d['inv'], self.d['perfil'], self.path, False, api=lambda: {}, relogio=lambda: AGORA,
                  locais={'codex-app': ok})

        def falha():
            raise ErroColetor('x')
        r = atualizar(self.d['inv'], self.d['perfil'], self.path, False, api=lambda: {},
                      relogio=lambda: '2026-12-14T12:30:00+00:00', locais={'codex-app': falha})
        self.assertEqual(r['fontes']['codex-cota']['estado'], 'inacessível')
        self.assertEqual(r['leituras']['codex-cota']['7d']['em'], AGORA.replace('Z', '+00:00'))

    def test_vinculo_divergente(self):
        self.d['inv']['conexoes'][0]['provedor'] = 'claude'
        r = atualizar(self.d['inv'], self.d['perfil'], self.path, False, api=lambda: {}, relogio=lambda: AGORA,
                      locais={'codex-app': lambda: normalizar_codex(CODEX, AGORA)})
        self.assertEqual(r['fontes']['codex-cota']['estado'], 'inativa ou vínculo ausente')

    def test_statusline_no_plano(self):
        p = self.d['perfil']
        c = self.d['inv']['conexoes'][0]
        c['provedor'] = p['rotas'][0]['provedor'] = 'claude'
        p['fontes'] = {'claude-cota': dict(conexao=c['id'], conta=p['rotas'][0]['conta'], fonte='claude-statusline')}
        leitura = {'5h': fontes_leitura('claude-statusline', 80.0, '%', AGORA)}
        r = atualizar(self.d['inv'], p, self.path, False, api=lambda: {}, relogio=lambda: AGORA,
                      locais={'claude-statusline': lambda: (leitura, {'sessoes': 1, 'com_rate_limits': 1})})
        self.assertEqual(r['fontes']['claude-cota']['estado'], 'captura lida')
        vazio = atualizar(self.d['inv'], p, self.path, False, api=lambda: {}, relogio=lambda: AGORA,
                          locais={'claude-statusline': lambda: ({}, {'sessoes': 0, 'com_rate_limits': 0})})
        self.assertEqual(vazio['fontes']['claude-cota']['estado'], 'sem captura com rate_limits')
        self.assertEqual(vazio['leituras']['claude-cota']['5h']['saldo'], 80.0)  # última leitura guardada

    def test_recurso_ligado_ao_coletor(self):
        p = self.d['perfil']
        nome = next(iter(p['rotas'][0]['recursos']))
        p['recursos'][nome] = dict(conta=p['rotas'][0]['conta'], arquivo='codex-cota', janela='7d', unidade='%')
        leituras = {'codex-cota': normalizar_codex(CODEX, AGORA)}
        plano = planejar(**self.d, leituras=leituras)
        self.assertEqual(plano['recursos'][nome]['estado'], 'observado')
        self.assertEqual(plano['recursos'][nome]['fonte'], 'codex-app')


if __name__ == '__main__':
    unittest.main()


class LifeOS(unittest.TestCase):
    """Cache do LifeOS (~/.cache/lifeos-statusline/usage.json): forma medida em 15/12/2026, valores trocados."""

    def test_leitura_e_combinacao(self):
        from coletores import ler_claude_local, ler_lifeos
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'usage.json'
            p.write_text(json.dumps({'five_hour': {'utilization': 20, 'utilization_precise': 20.5,
                                                   'resets_at': '2026-12-14T17:00:00+00:00'},
                                     'seven_day': {'utilization': 51, 'resets_at': '2026-12-20T14:00:00+00:00'},
                                     'seven_day_opus': None}))
            os.utime(p, (1797249600, 1797249600))  # 2026-12-14T12:00:00Z
            q, diag = ler_lifeos(p)
            self.assertEqual((q['5h']['saldo'], q['7d']['saldo'], q['5h']['em']), (79.5, 49, '2026-12-14T12:00:00+00:00'))
            self.assertEqual(diag['lifeos'], 'lido')
            self.assertEqual(ler_lifeos(Path(d)/'ausente.json')[0], {})
            mais_nova = {'5h': fontes_leitura('claude-statusline', 60, '%', '2026-12-14T12:01:00+00:00')}
            comb, _ = ler_claude_local(statusline=lambda: (mais_nova, {}), lifeos=lambda: ler_lifeos(p))
            self.assertEqual((comb['5h']['saldo'], comb['5h']['origem'], comb['5h']['fonte']), (60, 'claude-statusline', 'claude-local'))
            self.assertEqual((comb['7d']['saldo'], comb['7d']['origem']), (49, 'claude-lifeos'))

    def test_fetched_at_vence_mtime(self):
        # O arquivo gravado (ou tocado) depois da consulta não rejuvenesce a leitura: vale o fetched_at.
        from coletores import ler_lifeos
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'usage.json'
            p.write_text(json.dumps({'five_hour': {'utilization': 10}, 'fetched_at': 1797249600,
                                     'extra_usage': {'is_enabled': False}}))
            os.utime(p, (1797253200, 1797253200))  # uma hora depois
            q, diag = ler_lifeos(p)
            self.assertEqual(q['5h']['em'], '2026-12-14T12:00:00+00:00')
            self.assertIs(diag['extra_usage_ligado'], False)
            p.write_text(json.dumps({'five_hour': {'utilization': 10}, 'fetched_at': 1897249600}))  # futuro: ignora
            os.utime(p, (1797253200, 1797253200))
            self.assertEqual(ler_lifeos(p)[0]['5h']['em'], '2026-12-14T13:00:00+00:00')
