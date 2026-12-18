"""Etapa 2 (d): o extrator lê o formato de BACKLOG (D5) e o TAREFAS.md fixo, e o filtro de segredos
não dispara em referências op:// nem na palavra 1Password. Fixtures sintéticas, no molde do BACKLOG real."""
import json
import tempfile
import unittest
from pathlib import Path

from contexto import extrair

RAIZ = Path(__file__).resolve().parent.parent

BACKLOG = '''# Backlog do projeto

## Feito

- [x] **S06 · O envio falhava em arquivos longos** (upload com 60 s). Commits `c622fcd`
- [x] **ENG-16 · `lab/cota.py`**: cota restante por provedor

## Fase 0 · Base

### [x] STT-01 · Lista de termos em produção · P · ●●● · `cdaa366`, WER 0,199
- **Sessão:** S0.1 · `stt/keyterms.txt`
- **O quê:**
  - trocar a lista;
  - somar os termos que faltam.
- **Pronto quando:**
  - a bancada dá ≥ 45/49 termos;
  - o WER não piora.
- **Evidência:** S04

### [ ] CONF-14 · Novas tentativas no envio · P · ●
- **Depende de:** STT-01 e S06
- **Pronto quando:** há testes para 429→200 e para 503 três vezes seguidas

### [x] ENG-18 · Ensaio de falhas · P · ●●●
- **Roteiro:**
  1. gateway fora → aviso em segundos;
  2. 1Password bloqueado → `erro_chave` → desbloquear e colar.
- **Pronto quando:** os 7 casos passaram

## Fase 4 · Qualidade

- [ ] **EV-01 · Checks determinísticos em todo envio** · P · ●●
'''

FILA = '''# BACKLOG.md — itens fora do caminho crítico

## Fila

1. **Revalidar limites de cota no painel.**
   Pronto quando: valores de cota registrados com data e hora medidas.
2. **Popular a matriz com provedores candidatos.**
   Pronto quando: a matriz tem ao menos 5 provedores.
'''


class Backlog(unittest.TestCase):
    def ler(self, texto, nome='BACKLOG.md'):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/nome
            p.write_text(texto, encoding='utf-8')
            return {t['id']: t for t in extrair([p])}

    def test_titulo_com_checkbox_e_pronto_quando(self):
        ts = self.ler(BACKLOG)
        t = ts['STT-01']
        self.assertEqual((t['titulo'], t['estado'], t['formato']), ('Lista de termos em produção', 'concluida', 'titulo'))
        self.assertEqual(t['aceite'], 'a bancada dá ≥ 45/49 termos; o WER não piora')

    def test_pronto_quando_na_mesma_linha_e_depende_de(self):
        t = self.ler(BACKLOG)['CONF-14']
        self.assertEqual(t['estado'], 'pendente')
        self.assertEqual(t['aceite'], 'há testes para 429→200 e para 503 três vezes seguidas')
        self.assertEqual(t['depende'], ['STT-01', 'S06'])

    def test_corpo_da_tarefa_nao_vira_tarefa(self):
        ts = self.ler(BACKLOG)
        titulos = [t['titulo'] for t in ts.values()]
        self.assertFalse(any('gateway fora' in x or 'trocar a lista' in x or 'Evidência' in x for x in titulos))
        self.assertEqual(ts['ENG-18']['aceite'], 'os 7 casos passaram')
        self.assertEqual(set(ts), {'S06', 'ENG-16', 'STT-01', 'CONF-14', 'ENG-18', 'EV-01'})

    def test_lista_com_id_em_negrito(self):
        ts = self.ler(BACKLOG)
        self.assertEqual((ts['S06']['titulo'], ts['S06']['estado']), ('O envio falhava em arquivos longos', 'concluida'))
        self.assertEqual((ts['EV-01']['titulo'], ts['EV-01']['estado'], ts['EV-01']['aceite']),
                         ('Checks determinísticos em todo envio', 'pendente', None))

    def test_dependencias_resolvidas_pelos_concluidos(self):
        ts = self.ler(BACKLOG)
        self.assertEqual(ts['CONF-14']['motivos'], [])  # STT-01 e S06 estão concluídas

    def test_lista_numerada_de_fila(self):
        ts = self.ler(FILA)
        self.assertEqual(len(ts), 2)
        a, b = ts.values()
        self.assertEqual((a['titulo'], a['estado'], a['aceite']),
                         ('Revalidar limites de cota no painel', 'pendente',
                          'valores de cota registrados com data e hora medidas'))
        self.assertEqual(b['aceite'], 'a matriz tem ao menos 5 provedores')

    def test_lista_numerada_fora_de_fila_nao_e_tarefa(self):
        self.assertEqual(self.ler('# Notas\n\n1. **Um passo de um roteiro.**\n2. **Outro.**\n', 'notas.md'), {})

    def test_secao_depois_do_bloco_volta_ao_comportamento_antigo(self):
        ts = self.ler(BACKLOG+'\n## Próximos passos\n- Diagnosticar o bug\n')
        self.assertTrue(any(t['estado'] == 'inferencia' and t['titulo'] == 'Diagnosticar o bug' for t in ts.values()))


class FiltroSemFalsoPositivo(unittest.TestCase):
    def ler(self, texto):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'plano.md'
            p.write_text(texto, encoding='utf-8')
            return extrair([p])

    def test_1password_e_referencia_op_nao_omitem(self):
        ts = self.ler('- [ ] A: Destravar o 1Password antes do F9\n'
                      '- [ ] B: Ler a chave de op://Auto-Env/item-x/credencial com op read\n'
                      '- [ ] C: Explicar o esquema `op://` no README\n')
        self.assertEqual([t['estado'] for t in ts], ['pendente']*3)
        saida = json.dumps(ts, ensure_ascii=False)
        self.assertNotIn('Auto-Env', saida)
        self.assertIn('op://<referência>', ts[1]['titulo'])

    def test_referencia_com_valor_real_continua_omitida(self):
        ts = self.ler('- [ ] A: Trocar op://cofre/item/campo por sk-ABCDEF0123456789XYZ\n'
                      '- [ ] B: Destravar o 1Password com a senha hunter2\n'
                      '- [ ] C: Exportar API_KEY=valor\n')
        self.assertEqual([t['estado'] for t in ts], ['omitida']*3)
        saida = json.dumps(ts, ensure_ascii=False)
        for valor in ('ABCDEF0123456789', 'hunter2', 'API_KEY=valor'):
            self.assertNotIn(valor, saida)

    def test_segredo_em_sublista_de_pronto_quando_nao_entra_no_aceite(self):
        texto = ('### [ ] X-01 · Tarefa · P\n- **Pronto quando:**\n  - passo um;\n'
                 '  - usar sk-ABCDEF0123456789XYZ;\n  - passo três.\n')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'BACKLOG.md'
            p.write_text(texto, encoding='utf-8')
            ts = extrair([p])
        x = next(t for t in ts if t['id'] == 'X-01')
        self.assertNotIn('ABCDEF', json.dumps(ts))
        self.assertTrue(any(t['estado'] == 'omitida' for t in ts))
        self.assertEqual(x['aceite'], 'passo um')


class TarefasFixo(unittest.TestCase):
    def test_modelo_do_formato_fixo(self):
        ts = {t['id']: t for t in extrair([RAIZ/'exemplos/TAREFAS.md'])}
        self.assertEqual(ts['COR-01']['depende'], ['MAP-01'])
        self.assertEqual((ts['COR-01']['tipo'], ts['COR-01']['tipo_inferido']), ('correcao', False))
        self.assertEqual(ts['COR-01']['requer'], ['shell'])
        self.assertTrue(ts['REV-01']['longa'])
        self.assertEqual((ts['PUB-01']['estado'], ts['IDEIA-01']['estado'], ts['BASE-01']['estado']),
                         ('bloqueada', 'inferencia', 'concluida'))
        self.assertEqual([t for t in ts if ts[t]['estado'] == 'pendente'], ['MAP-01', 'COR-01', 'REV-01'])


if __name__ == '__main__':
    unittest.main()
