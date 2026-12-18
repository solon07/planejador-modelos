"""Filtro de segredos na extração de tarefas e ponte somente leitura com o gateway."""
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from contexto import extrair
from fontes import rotulo

RAIZ = Path(__file__).resolve().parent.parent


class FiltroSegredos(unittest.TestCase):
    def extrair_texto(self, texto):
        with tempfile.TemporaryDirectory() as pasta:
            p = Path(pasta)/'plano.md'
            p.write_text(texto, encoding='utf-8')
            return extrair([p])

    def test_valor_nunca_aparece(self):
        # Segredos antes e depois do gatilho, em tarefa, em linha de continuação e em campo.
        texto = '\n'.join([
            '- [ ] T0: Ajustar sk-ABCDEF0123456789',
            '- [ ] T1: Usar hunter2XYZ como senha',
            '- [ ] T2: Rotacionar AKIAIOSFODNN7EXAMPLE (secret key)',
            '- [ ] T3: Logar no painel',
            '  aceite: logar com admin:Pa55w0rd (senha do painel)',
            '- [ ] T4: Medir | contexto: 8000 | token: VALOR_SECRETO',
            '- [ ] T5: Ler op://cofre/item/campo',
            '- [ ] T6: password: Pa55w0rd!',
            '- [ ] T7: Authorization: abcdef123456',
            '- [ ] T8: Usar AKIAIOSFODNN7EXAMPLE',
            '- [ ] T9: Usar eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.assinatura',
        ])
        saida = json.dumps(self.extrair_texto(texto), ensure_ascii=False)
        for valor in ['ABCDEF0123456789', 'hunter2XYZ', 'AKIAIOSFODNN7EXAMPLE', 'Pa55w0rd', 'VALOR_SECRETO',
                      'cofre/item', 'Pa55w0rd!', 'abcdef123456', 'eyJhbGciOiJIUzI1NiJ9']:
            self.assertNotIn(valor, saida)

    def test_omissao_visivel(self):
        ts = self.extrair_texto('- [ ] Rotacionar a senha do banco\n- [ ] Remover secret vazado\n- [ ] Escrever docs')
        omitidas = [t for t in ts if t['estado'] == 'omitida']
        self.assertEqual([t['origem'] for t in omitidas], [['plano.md#1'], ['plano.md#2']])
        self.assertTrue(all(t['titulo'] == 'linha omitida por possível segredo' for t in omitidas))
        self.assertEqual([t['titulo'] for t in ts if t['estado'] == 'pendente'], ['Escrever docs'])

    def test_linha_limpa_inalterada(self):
        ts = self.extrair_texto('- [ ] A: Corrigir o bug do parser | aceite: teste passa')
        self.assertEqual(ts[0]['titulo'], 'Corrigir o bug do parser')
        self.assertEqual(ts[0]['motivos'], [])

    def test_rotulo(self):
        for s in ['sk-abc', 'Bearer abc', 'pessoa@exemplo.com.br', 'x'*40]:
            self.assertTrue(rotulo(s).startswith('omitido-'), s)
        self.assertEqual(rotulo('claude-opus-5-5'), 'claude-opus-5-5')


@unittest.skipUnless(shutil.which('node'), 'node ausente')
class PonteGateway(unittest.TestCase):
    """Roda gateway.mjs contra um cliente falso: nunca toca o OmniRoute real."""

    def rodar(self, versao='3.8.55', resposta=None, status=200, salt=True):
        with tempfile.TemporaryDirectory() as pasta:
            raiz, home = Path(pasta)/'omniroute', Path(pasta)/'home'
            (raiz/'bin/cli').mkdir(parents=True)
            (raiz/'package.json').write_text(json.dumps({'version': versao}))
            registro = Path(pasta)/'chamadas.json'
            (raiz/'bin/cli/api.mjs').write_text(f"""
import {{ writeFileSync }} from 'node:fs'
export async function apiFetch(path, opts) {{
  writeFileSync({json.dumps(str(registro))}, JSON.stringify({{ path, opts }}))
  const body = {json.dumps(json.dumps(resposta or {}))}
  return {{ ok: {str(status == 200).lower()}, status: {status},
           headers: {{ get: k => k === 'retry-after' ? '120' : null }},
           json: async () => JSON.parse(body) }}
}}""")
            (home/'.omniroute').mkdir(parents=True)
            if salt:
                (home/'.omniroute/cli-token-salt.json').write_text('{}')
            p = subprocess.run(['node', str(RAIZ/'gateway.mjs'), str(raiz)], capture_output=True, timeout=20,
                               env={'PATH': os.environ['PATH'], 'HOME': str(home)}, stdin=subprocess.DEVNULL)
            chamada = json.loads(registro.read_text()) if registro.exists() else None
            return json.loads(p.stdout), chamada

    def test_projecao_somente_leitura(self):
        resposta = {'caches': {'conexao-1': {'fetchedAt': '2026-12-14T12:00:00Z', 'email': 'x@y.z',
                                             'quotas': {'weekly': {'remainingPercentage': 62, 'resetAt': 'r',
                                                                   'token': 'NAO', 'remaining': 'texto'}}}}}
        saida, chamada = self.rodar(resposta=resposta)
        self.assertEqual(chamada['path'], '/api/usage/provider-limits')
        self.assertEqual(chamada['opts']['method'], 'GET')
        self.assertTrue(chamada['opts']['baseUrl'].startswith('http://127.0.0.1:'))
        hid = sha256(b'conexao-1').hexdigest()[:16]
        self.assertEqual(list(saida['result']), [hid])
        q = saida['result'][hid]['quotas']['weekly']
        self.assertEqual(q['remainingPercentage'], 62)
        self.assertIsNone(q['remaining'])
        self.assertNotIn('NAO', json.dumps(saida))
        self.assertNotIn('x@y.z', json.dumps(saida))

    def test_erro_http_com_retry(self):
        saida, _ = self.rodar(status=429)
        self.assertEqual(saida, {'error': 429, 'retry': '120'})

    def test_sem_salt_nao_chama(self):
        saida, chamada = self.rodar(salt=False)
        self.assertEqual(saida, {'error': 0})
        self.assertIsNone(chamada)

    def test_versao_nao_testada_avisa_e_nao_chama(self):
        # GW-01: a saída diz a versão encontrada, antes até de olhar o salt, e o cliente nem é importado.
        for versao, salt in [('3.9.0', True), ('3.8.54', False)]:
            saida, chamada = self.rodar(versao=versao, salt=salt)
            self.assertEqual(saida, {'error': 'versao', 'versao': versao})
            self.assertIsNone(chamada)


@unittest.skipUnless(shutil.which('node'), 'node ausente')
class AvisoVersaoPlanejador(unittest.TestCase):
    """GW-01 pelo caminho do planejador: gateway() real, OmniRoute falso numa pasta temporária."""

    def test_aviso_no_lugar_do_erro_generico(self):
        import atualizar
        with tempfile.TemporaryDirectory() as pasta:
            raiz, home = Path(pasta)/'omniroute', Path(pasta)/'home'
            (raiz/'bin/cli').mkdir(parents=True)
            (raiz/'bin/omniroute').write_text('')
            (raiz/'package.json').write_text(json.dumps({'version': '3.9.0'}))
            (raiz/'bin/cli/api.mjs').write_text("export async function apiFetch() { process.exit(3) }")
            (home/'.omniroute').mkdir(parents=True)
            (home/'.omniroute/cli-token-salt.json').write_text('{}')
            with mock.patch.object(atualizar.shutil, 'which', return_value=str(raiz/'bin/omniroute')), \
                    mock.patch.dict(os.environ, {'HOME': str(home)}):
                r = atualizar.atualizar({'conexoes': []}, {}, Path(pasta)/'estado.sqlite')
        self.assertIn('3.9.0', r['api']['estado'])
        self.assertIn('não suportada', r['api']['estado'])


if __name__ == '__main__':
    unittest.main()
