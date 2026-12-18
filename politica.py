"""Etapa 1.5c: política de recomendação (ESFORCO.md, seção D5), com as decisões do Mateus de 14/12/2026:
1A maximizar a qualidade conjunta dentro das cotas; 2 tabela de nível inicial por tipo; 3A escada anotada,
sem reservar cota na busca; 4A teto de xhigh/max só em tarefa [longa] ou com ganho medido; 5A pares líder e
executor só como rota composta declarada, com nota só do histórico próprio.

Toda restrição vira um motivo visível no plano, e `--usar` a dispensa. Só regula rotas com escolha de nível
(declaradas com 'esforcos' e os níveis criados a partir delas); uma rota de nível fixo fica como está.
"""
import re
import shlex

from esforco import NIVEIS, PRIOR, SEP, nivel

# tipo -> (começa em, sobe para). None = padrão do cliente (esforco_padrao da rota ou o nível declarado).
TABELA = {
    'revisao': ('high', 'xhigh'), 'correcao': ('high', 'xhigh'), 'design': ('high', 'xhigh'),
    'testes': (None, 'high'), 'mapa': ('medium', 'high'), 'docs': ('medium', 'high'), 'geral': (None, 'high'),
}
LONGA = ('xhigh', 'max')  # tarefa autônoma longa: começa em xhigh; max só com ganho medido
TETO = ('xhigh', 'max')
MINIMO = 3      # execuções próprias por nível para contar como medido
FALHA_ALTA = 0.5  # taxa de aceite abaixo disso no nível inicial: o plano começa no degrau de cima


def idx(n):
    return NIVEIS.index(n)


def padrao(r):
    return nivel(r.get('esforco_padrao')) or nivel(r.get('esforco_base') or r['esforco'])


def taxa(hist, r, tipo, n):
    """Aceites próprios da rota-base de r no nível n para o tipo: (taxa, amostras).
    O histórico da rota declarada conta para o nível dela; o de 'base#nivel', para aquele nível."""
    base = r.get('base') or r['id']
    nivel_base = nivel(r.get('esforco_base') or r['esforco'])
    ev = [h for h in hist if h.get('externo') is not True and h.get('tipo') == tipo and type(h.get('aceito')) is bool
          and ((h.get('rota') == base and n == nivel_base) or h.get('rota') == f'{base}{SEP}{n}')]
    return (sum(h['aceito'] for h in ev)/len(ev) if ev else None), len(ev)


def niveis(t, r, hist, detalhe=False):
    """(começa, sobe) para a tarefa t na rota r, já ajustados por [longa] e pelo histórico próprio.
    Com detalhe, devolve também o começo da tabela e se o histórico o subiu."""
    comeca, sobe = (LONGA if t.get('longa') else TABELA.get(t['tipo'], TABELA['geral']))
    comeca = comeca or padrao(r)
    if comeca is None:
        return (None, None, None, False) if detalhe else (None, None)
    tabela, subiu = comeca, False
    tx, n = taxa(hist, r, t['tipo'], comeca)
    # A falha frequente sobe o começo só até fora do teto: xhigh e max continuam exigindo [longa] ou ganho medido.
    if n >= MINIMO and tx < FALHA_ALTA and sobe and idx(sobe) > idx(comeca) and sobe not in TETO:
        comeca, sobe, subiu = sobe, proximo(sobe), True
    if sobe is None or idx(sobe) <= idx(comeca):
        sobe = proximo(comeca)
    return (comeca, sobe, tabela, subiu) if detalhe else (comeca, sobe)


def proximo(n):
    acima = [x for x in NIVEIS[idx(n)+1:] if x in PRIOR]
    return acima[0] if acima else None


def ganho_medido(t, r, hist, n, referencia):
    a, na = taxa(hist, r, t['tipo'], n)
    b, nb = taxa(hist, r, t['tipo'], referencia)
    return na >= MINIMO and nb >= MINIMO and a > b


def bloqueio(t, r, hist):
    """Motivo para não usar a rota r na tarefa t, ou None. Níveis fora da lista fechada não são regulados."""
    n = nivel(r['esforco'])
    if n is None or r.get('executor') or not (r.get('base') or r.get('esforcos')):
        # Rota de nível fixo (sem 'esforcos'): o nível foi escolhido por quem declarou; não há escolha a regular.
        return None
    comeca, _, tabela, subiu = niveis(t, r, hist, detalhe=True)
    if comeca is None:
        return None
    # Medido: o próprio histórico mostra taxa de aceite maior neste nível do que no começo da tabela.
    medido = ganho_medido(t, r, hist, n, tabela)
    if n in TETO and not medido:
        if not t.get('longa'):
            return 'teto: xhigh e max só em tarefa [longa] ou com ganho medido no histórico'
        if n == 'max':
            return 'teto: max só com ganho medido no histórico'
    if idx(n) > idx(comeca) and not medido:
        return f'acima do nível inicial do tipo ({comeca}); fica como degrau'
    return None


SEGURO = re.compile(r'^[A-Za-z0-9][\w.:@+/-]{0,120}$')
NIVEIS_CLIENTE = {'Claude Code': ('low', 'medium', 'high', 'xhigh', 'max'),
                  'Codex': ('low', 'medium', 'high', 'xhigh', 'max')}  # ESFORCO.md, seção a; `claude --help` em 14/12


def nome_cliente(r):
    """'Claude Code', 'Codex' ou None, pelo texto do cliente declarado na rota."""
    cliente = (r.get('cliente') or '').lower()
    return 'Claude Code' if 'claude code' in cliente else 'Codex' if 'codex' in cliente else None


def comando(r):
    """Trecho para rodar a tarefa no cliente, só impresso. Flags por execução, sem editar configuração.
    O nome do modelo precisa passar numa lista de caracteres segura e sai entre aspas de shell; senão, sem comando."""
    modelo = r.get('modelo_cliente') or r['modelo']
    n = nivel(r['esforco'])
    if r.get('executor') or n is None or not isinstance(modelo, str) or not SEGURO.match(modelo):
        return None
    nome = nome_cliente(r)
    if nome is None or n not in NIVEIS_CLIENTE[nome]:
        return None
    notas = []
    if not r.get('modelo_cliente') and '/' in modelo:
        notas.append('confira o nome do modelo no cliente: este é o id do gateway (use modelo_cliente)')
    if nome == 'Claude Code':
        if n == 'max':
            notas.append('max vale só para esta sessão')
        linha = f'claude --model {shlex.quote(modelo)} --effort {n}'
    else:
        linha = f'codex -m {shlex.quote(modelo)} -c model_reasoning_effort={n}'
    return dict(cliente=nome, linha=linha, nota='; '.join(notas) or None)


def degrau(t, item, r, rotas, custo_degrau, hist=(), excluida=lambda k: False):
    """Escada (3A): só com critério de aceite. Mostra o menor nível acima na mesma rota-base, se a cota dele cabe
    no que sobra depois desta tarefa (sem descontar as seguintes) e se a política o deixaria entrar sozinho; e a
    troca de modelo para quando ele tentou e errou: a alternativa de outro modelo com nota igual ou maior.
    Não reserva nada na busca."""
    if not t.get('aceite') or not item.get('rota'):
        return None
    n = nivel(r['esforco'])
    if n is None:
        return None
    base = r.get('base') or r['id']
    familia = {k: x for k, x in rotas.items() if (x.get('base') or k) == base and nivel(x['esforco']) in PRIOR}
    acima = sorted((k for k, x in familia.items() if idx(nivel(x['esforco'])) > idx(n)),
                   key=lambda k: idx(nivel(familia[k]['esforco'])))
    subir, sem_subir = None, 'sem nível acima nesta rota'
    for k in acima:
        if excluida(k):
            continue
        c = custo_degrau(rotas[k])
        if not c:
            sem_subir = 'nível acima sem evidência ou consumo conhecido'
            continue
        sobra = {x: v['depois'] for x, v in item['saldo'].items()}
        motivo = bloqueio(t, rotas[k], hist)
        # Degrau que a política não deixaria entrar sozinho aparece marcado: escalonamento manual depois de falha.
        subir = dict(rota=k, esforco=nivel(rotas[k]['esforco']), consumo=c,
                     cabe=all(x in sobra and c[x] <= sobra[x] for x in c), politica=motivo)
        break
    modelo, nota = r['modelo'], item.get('nota') or 0
    candidatas = [a for a in item.get('alternativas', []) if a['rota'] in rotas
                  and rotas[a['rota']]['modelo'] != modelo and (a.get('nota') or 0) >= nota]
    trocar = max(candidatas, key=lambda a: a['nota'])['rota'] if candidatas else None
    return dict(quando='se o critério de aceite falhar porque não tentou o suficiente',
                subir=subir, sem_subir=None if subir else sem_subir, trocar_modelo=trocar,
                troca_quando='se tentou e errou com o contexto certo: outro modelo com nota igual ou maior')
