"""Caso didático fechado. Usa a mesma função de planejamento do comando real."""
from pathlib import Path
from contexto import extrair
from fontes import leitura

AGORA = '2026-12-14T12:00:00Z'
FIM = '2026-12-14T18:00:00Z'


def cenario():
    ts = extrair([Path(__file__).parent/'exemplos/projeto.md'])
    tipos = ['mapa','correcao','testes','revisao']
    perfil = dict(recursos={}, rotas=[], minutos=60, horizonte=240, metricas={
        t:dict(fonte='simulacao',metrica=t,min=0,max=1,direcao='maior') for t in tipos})
    inv = {'conexoes':[]}
    bench = []
    for nome, cliente, esforco, custos, notas, saldos in [
        ('leve','Claude Code','medium',[1,1,1,1],[.96,.62,.82,.75],{'base':8}),
        ('forte','Codex','high',[1,3,2,2],[.98,.89,.94,.93],{'curta':3,'semana':8})]:
        prov = 'provedor-'+nome
        conta = 'conta-'+nome
        cid = 'conexao-'+nome
        modelo = 'ficticio/'+nome
        cotas = {k:leitura('sintetico',v,'un',AGORA,FIM) for k,v in saldos.items()}
        inv['conexoes'].append(dict(id=cid,provedor=prov,ativa=True,impedimentos=[],sincronizado=AGORA,
            simultaneas=None,modelos={modelo:dict(esforcos=[esforco],ferramentas=True)},cotas=cotas))
        for k in cotas:
            perfil['recursos'][k]=dict(conexao=cid,conta=conta,janela=k,unidade='un')
        perfil['rotas'].append(dict(id=nome,conta=conta,conexao=cid,provedor=prov,modelo=modelo,
            cliente=cliente,versao='demo',esforco=esforco,comprovados=[esforco],
            prova='simulação', valida_ate=FIM, sem_excedente=True, limites_completos=True,
            ferramentas=['shell'], recursos=list(saldos),
            custos={t:{k:x for k in saldos} for t,x in zip(tipos,custos)}))
        for tipo,v in zip(tipos,notas):
            bench.append(dict(fonte='simulacao',metrica=tipo,modelo=modelo,valor=v,
                              cliente=cliente,versao='demo',esforco=esforco,em=AGORA))
    perfil['recursos']['curta'].update(apos_reset=8,periodo_min=300)
    return dict(tarefas=ts,perfil=perfil,inv=inv,bench=bench,historico=[],instante=AGORA)
