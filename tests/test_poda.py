"""Regressão da poda do beam: o plano não pode gastar a cota escassa nas tarefas fáceis."""
import unittest
from fontes import leitura
from motor import planejar

AGORA = '2026-12-14T12:00:00Z'
FIM = '2026-12-15T12:00:00Z'


def montar(tarefas, rotas_spec, saldos, horizonte):
    perfil = dict(recursos={}, rotas=[], minutos=60, horizonte=horizonte, metricas={})
    inv = {'conexoes': []}
    bench = []
    for tp in {t['tipo'] for t in tarefas}:
        perfil['metricas'][tp] = dict(fonte='x', metrica=tp, min=0, max=1, direcao='maior')
    for nome, s in rotas_spec.items():
        cid, conta, modelo = 'c-'+nome, 'conta-'+nome, 'm/'+nome
        cotas = {k: leitura('sint', saldos[k], 'un', AGORA, FIM) for k in s['recursos']}
        inv['conexoes'].append(dict(id=cid, provedor='p-'+nome, ativa=True, impedimentos=[], sincronizado=AGORA,
                                    simultaneas=None, modelos={modelo: dict(esforcos=['high'], ferramentas=True)},
                                    cotas=cotas))
        for k in s['recursos']:
            perfil['recursos'][k] = dict(conexao=cid, conta=conta, janela=k, unidade='un')
        perfil['rotas'].append(dict(id=nome, conta=conta, conexao=cid, provedor='p-'+nome, modelo=modelo,
                                    cliente='cli', versao='v', esforco='high', comprovados=['high'], prova='x',
                                    valida_ate=FIM, sem_excedente=True, limites_completos=True, ferramentas=[],
                                    recursos=list(s['recursos']), custos=s['custos']))
        for tp, v in s['notas'].items():
            bench.append(dict(fonte='x', metrica=tp, modelo=modelo, valor=v, cliente='cli', versao='v',
                              esforco='high', em=AGORA))
    return dict(tarefas=tarefas, perfil=perfil, inv=inv, bench=bench, historico=[], instante=AGORA)


def tarefa(i, tipo):
    return dict(id=f'T{i}', titulo=f'T{i}', estado='pendente', tipo=tipo, requer=[], depende=[])


class Poda(unittest.TestCase):
    def test_armadilha_cota_escassa(self):
        # 12 tarefas fáceis e 1 crítica. S é ligeiramente melhor nas fáceis, mas a crítica
        # só tem boa nota em S e consome toda a cota R. O ótimo guarda R para a crítica.
        m = 12
        tarefas = [tarefa(i, 'facil') for i in range(m)] + [tarefa(m, 'critica')]
        rotas = {'S': dict(recursos=['R'], custos={'facil': {'R': 1}, 'critica': {'R': m}},
                           notas={'facil': .99, 'critica': .99}),
                 'M': dict(recursos=['P'], custos={'facil': {'P': 1}, 'critica': {'P': 1}},
                           notas={'facil': .985, 'critica': .01})}
        r = planejar(**montar(tarefas, rotas, {'R': m, 'P': 100}, horizonte=60*(m+1)))
        self.assertAlmostEqual(r['conjunto'], .985*m+.99, places=6)  # D1 C: soma
        self.assertEqual([o['rota'] for o in r['plano']], ['M']*m+['S'])
        self.assertGreater(r['conjunto'], r['simples']['conjunto'])


if __name__ == '__main__':
    unittest.main()
