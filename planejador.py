#!/usr/bin/env python3
"""CLI local. Não executa tarefas."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3
import sys

from atualizar import atualizar, proteger, ESTADO, PROVEDORES
from contexto import extrair
from demo import cenario
from fontes import agora, benchmarks, consultar, estado, inventario, normalizar, dt
from motor import planejar
from esforco import importar_aa, consultar_aa
from validacao import ErroEntrada, ler_historico, validar_perfil
from estimativa import calibrar, eventos as eventos_call_logs


def carregar(path):
    try:
        texto = Path(path).read_text(encoding='utf8')
    except OSError:
        raise ErroEntrada(str(path), 'arquivo ausente ou sem permissão de leitura') from None
    except UnicodeDecodeError:
        raise ErroEntrada(str(path), 'o arquivo não é UTF-8') from None
    try:
        return json.loads(texto)
    except json.JSONDecodeError as e:
        raise ErroEntrada(str(path), f'JSON inválido na linha {e.lineno}, coluna {e.colno}') from None


def imprimir(obj):
    print(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False))


def preparar(inv,conexao,modelo,cliente,esforco):
    c=next((c for c in inv['conexoes'] if c['id']==conexao),None)
    if not c or modelo not in c['modelos'] or 'venice' in c['provedor'].lower():
        raise ValueError('conexão ou modelo ausente')
    m=c['modelos'][modelo]
    recursos={f'{conexao}-{j}': dict(conexao=conexao,conta='',janela=nome,unidade=q['unidade'],
                pendente=0,margem=0) for j,(nome,q) in enumerate(c['cotas'].items(),1)}
    rota=dict(id=conexao+'-'+modelo+'-'+cliente+'-'+esforco,conta='',provedor=c['provedor'],
              conexao=conexao,modelo=modelo,esforco=esforco,cliente=cliente,versao='',
              esforcos_catalogo=m.get('esforcos'),comprovados=[],prova='',valida_ate='',
              ferramentas=[],sem_excedente=False,limites_completos=False,
              recursos=list(recursos),custos={})
    return dict(projeto='',horizonte=480,minutos=60,recursos=recursos,rotas=[rota],fontes={},metricas={})


def argumentos():
    parser=argparse.ArgumentParser(description='Planejador local de modelos por projeto e cotas')
    subs=parser.add_subparsers(dest='cmd',required=True)
    for cmd,ajuda in [('demo','simulação reproduzível'),('mapa','extrair tarefas de documentos'),
                      ('preparar','gerar perfil pendente para uma rota'),('inventario','ler conexões, modelos e janelas'),('planejar','recomendar por tarefa'),
                      ('importar','normalizar retorno JSON offline'),('consultar','GET oficial usando op'),
                      ('calibrar','calibrar tokens do call_logs para %% de uma janela (somente leitura)')]:
        p=subs.add_parser(cmd,help=ajuda)
        if cmd in ('mapa','planejar'):
            p.add_argument('documentos',type=Path,nargs='+')
        if cmd=='preparar':
            for k in ('conexao','modelo','cliente','esforco'):
                p.add_argument('--'+k,required=True)
        if cmd=='calibrar':
            p.add_argument('--conexao',required=True,help='id pseudônimo do inventário')
            p.add_argument('--janela',required=True,help="janela do recurso, como '5h' ou 'session (5h)'")
            p.add_argument('--dias',type=int,default=7)
            p.add_argument('--banco',type=Path,default=Path.home()/'.omniroute/storage.sqlite')
        if cmd in ('inventario','planejar','preparar'):
            p.add_argument('--banco',type=Path,default=Path.home()/'.omniroute/storage.sqlite')
            p.add_argument('--offline',action='store_true',help='sem cliente local, op nem rede')
            p.add_argument('--perfil',type=Path)
        if cmd=='planejar':
            p.add_argument('--inventario',type=Path,help='inventário JSON gravado, somente offline')
            p.add_argument('--em',help='instante de replay com fuso, somente offline')
            p.add_argument('--historico',type=Path,help='eventos JSONL mínimos')
            p.add_argument('--benchmarks',type=Path,action='append',default=[])
            p.add_argument('--leitura',action='append',default=[],metavar='ID=JSON')
            p.add_argument('--usar',action='append',default=[],metavar='TERMO',
                           help='uso pontual: só rotas cujo id, cliente ou modelo contém o termo (repetível)')
        if cmd in ('importar','consultar'):
            tipos=list(PROVEDORES)+['aa']
            if cmd=='importar':
                tipos+=['claude','azure']
                p.add_argument('--em',help='instante original obrigatório para cota')
                p.add_argument('arquivo',help='JSON local ou - para stdin')
            else:
                p.add_argument('--ref',required=True,help='referência op://... autorizada')
            p.add_argument('--fonte',choices=tipos,required=True)
        elif cmd!='calibrar':
            p.add_argument('--json',action='store_true')
    args=parser.parse_args()
    if args.cmd=='planejar' and (args.inventario or args.em) and not args.offline:
        parser.error('replay exige --offline')
    return args


def mapa_texto(ts):
    if not ts:
        print('Nenhuma tarefa reconhecida nos documentos.')
    for t in ts:
        print(f"{t['id']} · {t['estado']} · {t['titulo']} ({', '.join(t['origem'])})")
        print("  Tipo",t['tipo'],'(inferido)' if t['tipo_inferido'] else '(declarado)',
              '· depende de',', '.join(t['depende']) or '—','· aceite',t['aceite'] or 'não encontrado',
              *(('· longa (libera xhigh)',) if t.get('longa') else ()))
        for motivo in t['motivos']:
            print(' ',motivo)


def resumo(inv,instante):
    cs=inv['conexoes']
    for c in cs:
        for q in c['cotas'].values():
            q['estado']=estado(q,instante)
        # COR-02: recalcula a cobertura depois de fundir o cache da API (fontes.inventario só viu o banco).
        if c.get('cobertura')!='excluída':
            c['cobertura']=dict(Counter(q['estado'] for q in c['cotas'].values())) if c['cotas'] else 'sem leitura'
    inv.setdefault('resumo',{}).update(com_cota=sum(bool(c['cotas']) for c in cs),
        com_leitura_valida=sum(any(q['estado']=='observado' for q in c['cotas'].values()) for c in cs),
        janelas=dict(Counter(q['estado'] for c in cs for q in c['cotas'].values())))
    inv['em']=instante


def cobertura(inv):
    return {c['id']:dict(provedor=c['provedor'],ativa=c['ativa'],atualizacao=c['atualizacao'],
              janelas={k:{campo:q.get(campo) for campo in ['estado','em','reset','validade','fonte']}
                        for k,q in c['cotas'].items()}) for c in inv['conexoes']}


def painel(inv):
    print('Inventário ·', inv['em'],inv['resumo'])
    print('API local ·',inv['api'],'· fontes diretas',inv['diretas'] or 'sem credenciais vinculadas')
    for c in inv['conexoes']:
        print(c['id'],c['provedor'],'ativa' if c['ativa'] else 'inativa',
              '·',len(c['modelos']),'modelos ·',c['atualizacao']['provedor'],
              '· API',c['atualizacao']['api'],c['atualizacao']['cache_em'] or '',
              '·',', '.join(c['impedimentos']) or 'sem bloqueio cadastral')
        for k,q in c['cotas'].items():
            if q['estado']=='observado':
                print(' ',k,q['saldo'],q['unidade'],'· cache de',q['em'],'· renova',q['reset'] or '?')
    print('Use --json para catálogos completos, horários e motivos por janela.')


def mostrar(r):
    if r.get('sintetico'):
        print('SIMULAÇÃO · probabilidades fictícias · sem rede')
    elif r.get('offline'):
        print('REPLAY OFFLINE · sem atualização')
    else:
        print('Consulta ·',r['em'],'· API local',r['api'],'· coletas',r['diretas'] or 'sem vínculo direto')
        print('Cache do gateway ·',r['resumo'])
    def nota(x):
        return f"{x['conjunto']:.4f}" if x['conjunto'] is not None else 'incompleto'
    print(f"Planejado {r['atendidas']}/{len(r['plano'])} · soma das notas {nota(r)} · regra simples {nota(r['simples'])}")
    print('Busca',r['busca'],'· comparação sob os mesmos limites · revalidar antes de usar')
    if r.get('usar_sem_correspondencia'):
        print('Aviso · --usar sem nenhuma rota correspondente:',', '.join(r['usar_sem_correspondencia']))
    if not r['exclusoes']:
        print('Sem rotas comprovadas. Vincule conta, cliente, esforço, recursos e evidências no perfil.')
    for k,v in r['exclusoes'].items():
        if v:
            print('Excluída',k,'·',', '.join(v))
    for nome,q in r['recursos'].items():
        print(nome,q['estado'].upper() if q['estado']=='estimado' else q['estado'],
              '· disponível',q['disponivel'],q['unidade'],'· lido em',q['em'],
              *(('· estimativa desconta',q['estimado'],'· vale até',q['validade']) if q['estado']=='estimado' else ()),
              '· previsão externa',round(q['externo'],3),'· reset',q['reset'])
    titulos={t['id']:t['titulo'] for t in r['tarefas']}
    for o in r['plano']:
        print(o['id'],titulos[o['id']],'·',o['inicio'] if o['rota'] else 'adiada')
        pz=(r.get('pisos') or {}).get(o['id']) or {}
        print('  Piso',f"{pz['piso']} ({pz['metrica']}; melhor {pz['melhor']} em {pz['rota_melhor']}, menos 8)"
              if 'piso' in pz else '· '+pz.get('motivo','não calculado'))
        if not o['rota']:
            print('  Dependências',o['pendencias'],'· restrições',o['falhas'],r['inadequadas'][o['id']])
        else:
            print(' ',o['rota'],o['conta'],o['provedor'],o['modelo'],o['esforco'],o['cliente'],o['versao'],
                  '· projeção' if o['projecao'] else '· agora',
                  '· esforço',o.get('esforco_origem','?'),
                  f"· consumo e tempo estimados ({o.get('fonte_fatores')})" if o.get('consumo_estimado') else '',
                  f"· {o.get('minutos')} min")
            ev=o['evidencia']
            print(f"  Índice {o['nota']:.3f} · {ev['fonte']} · confiança {ev['confianca']} · histórico {ev['amostras']}",
                  '· revalidar até',o['validade'])
            if o.get('subida_piso'):
                print('  Subida pelo piso ·',o['subida_piso'])
            if ev.get('prior_esforco'):
                print('  Nota ajustada do nível',ev['prior_esforco']['de'],'pelo prior ×',ev['prior_esforco']['fator'])
            if ev.get('atribuicao'):
                print(' ',ev['atribuicao'],ev.get('indice') or '')
            print('  Consome',o['consumo'],'· sobra',{k:v['depois'] for k,v in o['saldo'].items()})
            d=o.get('degrau')
            if d:
                s=d.get('subir')
                print('  Escada ·',d['quando']+':',
                      (f"{s['rota']} ({s['esforco']}), consome {s['consumo']}"+('' if s['cabe'] else ' · NÃO CABE na cota que sobra')
                       +(f" · só manual ({s['politica']})" if s.get('politica') else ''))
                      if s else d['sem_subir'])
                if d.get('trocar_modelo'):
                    print('  ',d['troca_quando']+':',d['trocar_modelo'])
            c=o.get('comando')
            if c:
                print('  Rodar ·',c['linha'],*(('·',c['nota']) if c['nota'] else ()))
            if o.get('executor'):
                e=o['executor']
                print('  Executor ·',e['conta'],e['modelo'],e['esforco'])
        for a in o['alternativas']:
            print('  Alternativa',a['rota'],'· índice conjunto',nota(a),'· muda',', '.join(a['mudam']) or 'nenhuma etapa posterior')
    print('Outros estados ·',dict(Counter(t['estado'] for t in r['tarefas'] if t['estado']!='pendente')))


def principal(a):
    if a.cmd=='demo':
        r=planejar(**cenario())
        r['sintetico']=True
        return imprimir(r) if a.json else mostrar(r)
    if a.cmd in ('importar','consultar'):
        if a.fonte=='aa':
            # Artificial Analysis: linhas por nível de esforço, com atribuição. 'importar' lê páginas já salvas.
            if a.cmd=='importar':
                raw=json.load(sys.stdin) if a.arquivo=='-' else carregar(a.arquivo)
                return imprimir(importar_aa(raw if isinstance(raw,list) else [raw],a.em))
            inicio=agora()
            paginas=[]
            def buscar_aa():
                paginas.extend(consultar_aa(a.ref))
                return importar_aa(paginas,inicio)
            v,st=proteger(ESTADO,'aa|'+a.ref,buscar_aa)
            if paginas and (paginas[-1].get('pagination') or {}).get('has_more'):
                print('Aviso · a lista da Artificial Analysis continua além das páginas lidas; resultado truncado',
                      file=sys.stderr)
            imprimir(v if v is not None else st)
            return int(v is None)
        if a.cmd=='importar':
            raw=json.load(sys.stdin) if a.arquivo=='-' else carregar(a.arquivo)
            if a.fonte!='benchmarks':
                dt(a.em)
            return imprimir(benchmarks(raw) if a.fonte=='benchmarks' else normalizar(a.fonte,raw,a.em))
        def buscar():
            raw=consultar(a.fonte,a.ref)
            return benchmarks(raw) if a.fonte=='benchmarks' else normalizar(a.fonte,raw,agora())
        v,st=proteger(ESTADO,a.fonte+'|'+a.ref,buscar)
        imprimir(v if v is not None else st)
        return int(v is None)
    if a.cmd=='calibrar':
        return imprimir(calibrar(a.banco,a.conexao,a.janela,dt(agora()),a.dias))
    if a.cmd in ('mapa','planejar'):
        ts=extrair(a.documentos)
        if a.cmd=='mapa':
            return imprimir(ts) if a.json else mapa_texto(ts)
    perfil=validar_perfil(carregar(a.perfil),str(a.perfil)) if a.perfil else {'rotas':[],'recursos':{}}
    inv=carregar(a.inventario) if getattr(a,'inventario',None) else inventario(a.banco,agora())
    att=atualizar(inv,perfil,offline=a.offline)
    instante=getattr(a,'em',None) or agora()
    resumo(inv,instante)
    inv.update(api=att['api'],diretas=att['fontes'],leituras=att['leituras'])
    if a.cmd=='preparar':
        return imprimir(preparar(inv,a.conexao,a.modelo,a.cliente,a.esforco))
    if a.cmd=='inventario':
        return imprimir(inv) if a.json else painel(inv)
    bench=att['bench']
    for p in a.benchmarks:
        dados=carregar(p)
        bench.extend(benchmarks(dados) if isinstance(dados,dict) else dados)
    hist=[]
    if a.historico:
        try:
            with a.historico.open(encoding='utf8') as f:
                hist=ler_historico(f,str(a.historico))
        except OSError:
            raise ErroEntrada(str(a.historico),'arquivo ausente ou sem permissão de leitura') from None
    for par in a.leitura:
        if '=' not in par:
            raise ErroEntrada('--leitura','use ID=arquivo.json')
        alias,nome=par.split('=',1)
        if not a.offline and alias in perfil.get('fontes',{}):
            raise ValueError('não substituir uma coleta real')
        inv['leituras'][alias]=carregar(nome)
    relatorio_call_logs={}
    if not a.inventario and any((x.get('estimativa') or {}).get('fonte')=='call_logs' for x in perfil['recursos'].values()):
        # Etapa 2 (f): consumo desde cada leitura, pelo call_logs (só colunas de resumo), como evento do histórico.
        evs,relatorio_call_logs=eventos_call_logs(perfil,inv,inv['leituras'],dt(instante),a.banco)
        hist=hist+evs
        for nome,rel in relatorio_call_logs.items():
            perfil['recursos'][nome]['estimativa']['calibracao_ok']=bool(rel.get('ok'))
    r=planejar(ts,perfil,inv,bench,hist,instante,inv['leituras'],forcar=a.usar or None)
    r['call_logs']=relatorio_call_logs
    r.update(api=inv['api'],diretas=inv['diretas'],cobertura=cobertura(inv),resumo=inv['resumo'],
             offline=a.offline,benchmarks_lidos=len(bench)+len(inv.get('arena',[])),fontes_locais=inv.get('fontes',{}))
    return imprimir(r) if a.json else mostrar(r)


if __name__=='__main__':
    try:
        sys.exit(principal(argumentos()) or 0)
    except ErroEntrada as e:
        sys.exit('Entrada inválida · '+str(e))
    except sqlite3.Error:
        sys.exit('Banco indisponível, ocupado ou com esquema incompatível. Nenhuma recomendação.')
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,OverflowError,OSError):
        sys.exit('Entrada inválida, ausente ou inconsistente. Confira caminhos, perfil, unidades e datas com fuso.')
