"""Etapa 2 (f): estimativa pelo call_logs do OmniRoute, só leitura e só colunas de resumo."""
import json
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from estimativa import calibrar, eventos
from fontes import leitura, pseudo
from motor import estimar

CANARIO = 'CANARIO-corpo-da-mensagem-que-nao-pode-vazar'
CID = 'conexao-real-claude'
AGORA = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def iso(t):
    return t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.%f')[:-3]+'Z'


def banco(pasta, fora=0.0, intervalos=20, tokens_por_ponto=100_000):
    """Leituras de 10 em 10 min caindo 1 pp; cada intervalo tem chamadas que somam tokens_por_ponto, menos a
    fração 'fora', em que a queda acontece sem nenhuma chamada registrada (uso fora do OmniRoute)."""
    path = Path(pasta)/'storage.sqlite'
    db = sqlite3.connect(path)
    db.execute("""CREATE TABLE call_logs (id INTEGER PRIMARY KEY, timestamp TEXT, connection_id TEXT, status INTEGER,
                  tokens_in INTEGER, tokens_out INTEGER, tokens_cache_read INTEGER, tokens_cache_creation INTEGER,
                  account TEXT, request_summary TEXT, error_summary TEXT, model TEXT)""")
    db.execute("""CREATE TABLE quota_snapshots (id INTEGER PRIMARY KEY, provider TEXT, connection_id TEXT,
                  window_key TEXT, remaining_percentage REAL, next_reset_at TEXT, created_at TEXT, raw_data TEXT)""")
    inicio = AGORA-timedelta(hours=5)
    sem = int(intervalos*fora)
    for i in range(intervalos+1):
        t = inicio+timedelta(minutes=10*i)
        db.execute('INSERT INTO quota_snapshots VALUES (NULL,?,?,?,?,?,?,?)',
                   ('claude', CID, 'session (5h)', 90-i, '2026-12-15T17:00:00Z', iso(t), CANARIO))
        if 0 < i and i > sem:
            meio = t-timedelta(minutes=5)
            # entrada 150k, sendo 100k do cache: conta 50k + saída 30k + criação 20k = 100k
            db.execute('INSERT INTO call_logs VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?)',
                       (iso(meio), CID, 200, 150_000, 30_000, 100_000, 20_000, 'pessoa@exemplo.com', CANARIO, CANARIO, 'm'))
    db.execute('INSERT INTO call_logs VALUES (NULL,?,?,?,?,?,?,?,?,?,?,?)',  # erro: não conta
               (iso(inicio+timedelta(minutes=45)), CID, 500, 10**9, 0, 0, 0, '', CANARIO, CANARIO, 'm'))
    db.commit()
    db.close()
    return path


class CallLogs(unittest.TestCase):
    def test_calibracao_e_canario(self):
        with tempfile.TemporaryDirectory() as d:
            rel = calibrar(banco(d), pseudo(CID), '5h', AGORA)
        self.assertTrue(rel['ok'], rel)
        self.assertAlmostEqual(rel['k']*1e6, 10.0)       # 1 pp por 100 mil tokens
        self.assertEqual((rel['janela_snapshot'], rel['fracao_sem_registro']), ('session (5h)', 0.0))
        self.assertNotIn(CANARIO, json.dumps(rel))
        self.assertNotIn('pessoa@', json.dumps(rel))

    def test_consumo_fora_do_omniroute_recusa(self):
        with tempfile.TemporaryDirectory() as d:
            rel = calibrar(banco(d, fora=0.3), pseudo(CID), '5h', AGORA)
        self.assertFalse(rel['ok'])
        self.assertIn('consumo fora do OmniRoute', rel['motivo'])

    def test_poucos_intervalos_nao_medido(self):
        with tempfile.TemporaryDirectory() as d:
            rel = calibrar(banco(d, intervalos=5), pseudo(CID), '5h', AGORA)
        self.assertFalse(rel['ok'])
        self.assertTrue(rel['motivo'].startswith('não medido'))

    def test_sem_tabela(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'vazio.sqlite'
            sqlite3.connect(p).close()
            self.assertIn('não medido', calibrar(p, pseudo(CID), '5h', AGORA)['motivo'])

    def test_somente_leitura(self):
        with tempfile.TemporaryDirectory() as d:
            p = banco(d)
            antes = p.read_bytes()
            calibrar(p, pseudo(CID), '5h', AGORA)
            self.assertEqual(p.read_bytes(), antes)

    def perfil_e_inv(self, em):
        perfil = dict(recursos={'claude-5h': dict(conexao=pseudo(CID), conta='max1', janela='5h', unidade='%',
                                                  estimativa=dict(fonte='call_logs', registro_completo=True,
                                                                  margem=2, idade_max_min=180))})
        inv = dict(conexoes=[dict(id=pseudo(CID), cotas={'5h': leitura('codex-app', 50, '%', iso(em))})])
        return perfil, inv

    def test_evento_e_estimativa(self):
        leitura_em = AGORA-timedelta(minutes=130)  # as 3 últimas chamadas (300 mil tokens) vêm depois da leitura
        perfil, inv = self.perfil_e_inv(leitura_em)
        with tempfile.TemporaryDirectory() as d:
            evs, rels = eventos(perfil, inv, {}, AGORA, banco(d))
        rel = rels['claude-5h']
        self.assertTrue(rel['ok'], rel)
        self.assertEqual(rel['tokens_desde_leitura'], 300_000)
        self.assertAlmostEqual(rel['consumo_estimado_pp'], 3.0)
        self.assertNotIn('k', rel)
        q = inv['conexoes'][0]['cotas']['5h']
        est = dict(perfil['recursos']['claude-5h']['estimativa'], calibracao_ok=True)
        st, desconto, ate = estimar('claude-5h', q, est, evs, AGORA)
        self.assertEqual(st, 'estimado')
        self.assertAlmostEqual(desconto, 3.0+2)
        self.assertEqual(estimar('claude-5h', q, dict(est, calibracao_ok=False), evs, AGORA)[0], 'vencido')

    def test_sem_calibracao_sem_evento(self):
        perfil, inv = self.perfil_e_inv(AGORA-timedelta(minutes=35))
        with tempfile.TemporaryDirectory() as d:
            evs, rels = eventos(perfil, inv, {}, AGORA, banco(d, fora=0.5))
        self.assertEqual(evs, [])
        self.assertFalse(rels['claude-5h']['ok'])


if __name__ == '__main__':
    unittest.main()
