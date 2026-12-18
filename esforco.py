"""Etapa 1.5a: o esforço como dimensão da rota (especificação: pesquisa/ESFORCO.md, seção d, aprovada em 14/12/2026).

- Rótulos de esforço normalizados por uma lista fechada; rótulo desconhecido não casa com nada.
- Prior ordinal aprovado pelo Mateus em 14/12/2026, mediana das fontes C1 a C5, relativo a medium.
- Importador da API gratuita da Artificial Analysis, com o esforço lido só do sufixo do nome.
- Expansão de uma rota declarada em uma rota por nível, com consumo estimado pelo prior.
"""
import json
import re
import subprocess
from urllib.request import Request, build_opener, ProxyHandler

from fontes import SemRedirect, data, numero, rotulo

NIVEIS = ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')

# Vocabulários de Anthropic, OpenAI/Codex, Gemini, OpenRouter e Artificial Analysis (ESFORCO.md, seção a).
# 'ultra' do Codex vira xhigh (multiagente); 'auto' e 'Reasoning' sem nível não são níveis.
_ROTULOS = {
    'none': 'none', 'non-reasoning': 'none', 'nao-raciocinio': 'none',
    'minimal': 'minimal', 'minimo': 'minimal',
    'low': 'low', 'light': 'low', 'baixo': 'low',
    'medium': 'medium', 'medio': 'medium', 'standard': 'medium',
    'high': 'high', 'alto': 'high',
    'xhigh': 'xhigh', 'x-high': 'xhigh', 'extra high': 'xhigh', 'extra-high': 'xhigh', 'extra_high': 'xhigh',
    'ultra': 'xhigh',
    'max': 'max', 'maximum': 'max', 'maximo': 'max',
}

# Qualidade e consumo relativos a medium (aprovado em 14/12/2026). Sem dado para none e minimal: sem prior.
PRIOR = {'low': (0.83, 0.65), 'medium': (1.0, 1.0), 'high': (1.11, 1.42), 'xhigh': (1.19, 2.58), 'max': (1.23, 4.46)}

FONTE_AA = 'Artificial Analysis'
ATRIBUICAO_AA = 'Dados de benchmark: Artificial Analysis (artificialanalysis.ai)'
URL_AA = 'https://artificialanalysis.ai/api/v2/language/models/free'


def nivel(s):
    """Nível canônico ou None. Nunca adivinha: só a lista fechada acima."""
    if not isinstance(s, str):
        return None
    return _ROTULOS.get(re.sub(r'\s+', ' ', s.strip().lower()))


def canonico(s):
    """Só os nomes canônicos, sem apelidos de fornecedor. Para listas de catálogo, onde 'ultra' do Codex
    (multiagente) ou 'standard' não podem virar outro nível."""
    if not isinstance(s, str):
        return None
    s = s.strip().lower()
    return s if s in NIVEIS else None


SEP = '#'  # separador dos níveis expandidos; rotulo() não aceita '#', então não colide com nome de modelo


def fator(qual, de, para):
    """Razão do prior (0 = qualidade, 1 = consumo) entre dois níveis, ou None sem prior para algum deles."""
    if de not in PRIOR or para not in PRIOR:
        return None
    return PRIOR[para][qual]/PRIOR[de][qual]


def variante_aa(nome):
    """'Claude Opus 5.5 (Max, Default Fallback)' -> ('Claude Opus 5.5', 'max', True).
    O terceiro valor indica "Default Fallback": NÃO é o nível padrão. Medido em 14/12, só aparece em modelos Claude,
    em todos os níveis dos recentes; inferência: corresponde às tentativas concluídas por um modelo de fallback depois de recusa
    (ESFORCO.md, C3). Fica registrado como ressalva da nota.
    Só lê o nível quando o primeiro item do sufixo está na lista fechada. Sem nível: (nome inteiro, None, False),
    porque sufixos como "(Jan '25)" ou "(32B)" são outro modelo, não esforço."""
    m = re.fullmatch(r'\s*(.+?)\s*\(([^()]*)\)\s*', nome or '')
    if not m:
        return (nome or '').strip(), None, False
    partes = [p.strip() for p in m.group(2).split(',')]
    fallback = any(p.lower() == 'default fallback' for p in partes[1:])
    if partes[0].lower() == 'reasoning':
        n = nivel(partes[1]) if len(partes) > 1 else None
        return m.group(1), n, fallback and n is not None
    n = nivel(partes[0])
    if n is None:
        return nome.strip(), None, False
    return m.group(1), n, fallback


def importar_aa(paginas, em):
    """Converte páginas da API gratuita em linhas de benchmark. 'em' é o instante da consulta (as of):
    a API não traz data de avaliação por linha. A versão do índice fica em 'indice', não em 'versao',
    que no motor é a versão do cliente."""
    em = data(em)
    if not em:
        raise ValueError('instante da consulta ausente')
    linhas = []
    for pagina in paginas:
        versao = pagina.get('intelligence_index_version')
        for r in pagina.get('data', []):
            base, n, fallback = variante_aa(r.get('name'))
            c = r.get('artificial_analysis_intelligence_index_cost')
            c = c.get('cost_per_task') if isinstance(c, dict) else None
            custo = c.get('total_cost') if isinstance(c, dict) else None
            perf = r.get('performance_v3') if isinstance(r.get('performance_v3'), dict) else {}
            extras = dict(custo_tarefa=positivo(custo), tokens_s=positivo(perf.get('mean_output_tokens_per_second')),
                          ttft_s=positivo(perf.get('mean_time_to_first_token_seconds')))
            for k, v in (r.get('evaluations') or {}).items():
                if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0:
                    continue
                linhas.append(dict(fonte=FONTE_AA, metrica=rotulo(k.removeprefix('artificial_analysis_')),
                                   modelo=rotulo(base), esforco=n, fallback=fallback, valor=numero(v),
                                   cliente=None, versao=None, indice=f'v{versao}' if versao is not None else None,
                                   em=em, atribuicao=ATRIBUICAO_AA, **extras))
    return linhas


def positivo(x):
    return x if isinstance(x, (int, float)) and not isinstance(x, bool) and 0 < x < 1e9 else None


def _custo_da_linha(b):
    """custo_tarefa da linha; arquivos salvos antes da 1.5b trazem só custo_indice.cost_per_task.total_cost."""
    c = positivo(b.get('custo_tarefa'))
    if c is None and isinstance(b.get('custo_indice'), dict) and isinstance(b['custo_indice'].get('cost_per_task'), dict):
        c = positivo(b['custo_indice']['cost_per_task'].get('total_cost'))
    return c


def perfis(bench):
    """Por modelo e nível: custo por tarefa e tokens por segundo da Artificial Analysis (Etapa 1.5b, seção D3).
    Escolhe uma linha inteira por modelo e nível, nunca campo a campo, com a mesma preferência da nota:
    a versão de índice mais recente do modelo, depois a linha mais recente, sem fallback e, no empate,
    o custo maior (conservador). A ordem da lista não muda o resultado."""
    grupos = {}
    for b in bench:
        n = b.get('esforco')
        if b.get('fonte') != FONTE_AA or not isinstance(n, str) or n not in PRIOR or not isinstance(b.get('modelo'), str):
            continue
        em = data(b.get('em'))
        if not em:
            continue
        grupos.setdefault(b['modelo'], []).append((em, b))
    saida = {}
    for m, linhas in grupos.items():
        # Não misturar versões do índice: fica só a mais recente do modelo.
        ultimo = {}
        for em, b in linhas:
            k = str(b.get('indice'))
            ultimo[k] = max(ultimo.get(k, em), em)
        indice = max(ultimo, key=lambda k: (ultimo[k], k))
        escolhida = {}
        for em, b in linhas:
            if str(b.get('indice')) != indice:
                continue
            chave = (em, not b.get('fallback'), _custo_da_linha(b) or 0, positivo(b.get('tokens_s')) or 0)
            if b['esforco'] not in escolhida or chave > escolhida[b['esforco']][0]:
                escolhida[b['esforco']] = (chave, b)
        saida[m] = {n: dict(custo_tarefa=_custo_da_linha(b), tokens_s=positivo(b.get('tokens_s')))
                    for n, (_, b) in escolhida.items()}
    return saida


FAIXA = (1/50, 50)  # fator fora dessa faixa é dado implausível: volta ao prior


def fatores(modelo, de, para, dados=None, usar_aa=True):
    """(consumo, tempo, fonte) de um nível para outro do mesmo modelo.
    - Consumo: razão do custo por tarefa da AA para esse modelo; sem os dois níveis (ou com usar_aa falso),
      o prior aprovado. Subir de nível nunca reduz o consumo e descer nunca o aumenta (ruído da AA, como
      Gemini 4 Carbon low > medium em 14/12, vira 1).
    - Tempo: consumo × (tokens/s do nível de origem ÷ tokens/s do destino); sem velocidade, igual ao consumo.
      Estimativa: assume que o custo acompanha os tokens de saída.
    A fonte diz de onde vieram o consumo e a velocidade. Devolve None quando não há nem dado nem prior."""
    m = (dados or {}).get(modelo, {})
    a, b = m.get(de, {}), m.get(para, {})
    consumo = fonte_c = None
    if usar_aa and a.get('custo_tarefa') and b.get('custo_tarefa'):
        bruto = b['custo_tarefa']/a['custo_tarefa']
        if FAIXA[0] <= bruto <= FAIXA[1]:
            sobe = NIVEIS.index(para) > NIVEIS.index(de)
            consumo, fonte_c = (max(bruto, 1) if sobe else min(bruto, 1)), 'AA'
    if consumo is None:
        consumo, fonte_c = fator(1, de, para), 'prior'
        if consumo is None:
            return None
    tempo, fonte_t = consumo, 'mesma velocidade'
    if a.get('tokens_s') and b.get('tokens_s') and FAIXA[0] <= a['tokens_s']/b['tokens_s'] <= FAIXA[1]:
        tempo, fonte_t = consumo*a['tokens_s']/b['tokens_s'], 'velocidade AA'
    return consumo, tempo, f'consumo: {fonte_c}; tempo: {fonte_t}'


def consultar_aa(ref, paginas_max=4):
    """GET da API gratuita (100 requisições por dia). A chave vem só do 1Password, em memória."""
    if not ref.startswith('op://') or '\n' in ref:
        raise ValueError('use referência op')
    chave = subprocess.run(['op', 'read', ref], capture_output=True, stdin=subprocess.DEVNULL, timeout=10,
                           check=True, start_new_session=True).stdout.decode().strip()
    if not chave or any(c.isspace() for c in chave):
        raise ValueError('credencial inválida')
    abrir = build_opener(ProxyHandler({}), SemRedirect()).open
    paginas = []
    for p in range(1, paginas_max+1):
        req = Request(f'{URL_AA}?page={p}', headers={'x-api-key': chave, 'Accept': 'application/json'})
        with abrir(req, timeout=30) as r:
            pagina = json.loads(r.read(12_000_000))
        paginas.append(pagina)
        if not (pagina.get('pagination') or {}).get('has_more'):
            break
    return paginas


def expandir(rotas, conns, unidades=None, dados=None, niveis_de=None):
    """Rota com 'esforcos' (lista ou 'catalogo') vira uma rota por nível. O consumo por tipo é escalado pelo
    prior a partir do nível declarado e marcado como estimado. A rota do nível declarado mantém o id original;
    as outras ganham '#nivel'. Níveis sem prior, ou rota com nível declarado fora da lista, não são criados.
    Recurso em 'req' não é escalado: o esforço muda tokens, não se assume menos requisições.
    O consumo medido da rota declarada também é escalado, em motor.avaliar."""
    saida = []
    for r in rotas:
        pedido = r.get('esforcos')
        if not pedido or r.get('executor'):
            saida.append(r)
            continue
        base = nivel(r['esforco'])
        ler = nivel
        if pedido == 'catalogo':
            # Etapa 2 (c): sem níveis no catálogo sincronizado, vale o fallback (capacidades do modelo, depois a
            # lista do cliente), com a origem marcada na verificação. Sempre só nomes canônicos.
            if niveis_de is not None:
                lista, _ = niveis_de(r)
            else:
                lista = ((conns.get(r['conexao'], {}).get('modelos') or {}).get(r['modelo']) or {}).get('esforcos')
            pedido, ler = lista or [], canonico
        niveis = []
        for x in pedido:
            n = ler(x)
            if n and n not in niveis:
                niveis.append(n)
        saida.append(r)
        modelo = r.get('modelo_benchmark', r['modelo'])
        custos_aa = (dados or {}).get(modelo, {})
        # Só usa a AA se a base e todos os níveis criados têm custo nela; senão o prior em todos, sem misturar.
        usar_aa = all(custos_aa.get(n, {}).get('custo_tarefa') for n in set(niveis) | {base} if n in PRIOR)
        for n in niveis:
            fs = fatores(modelo, base, n, dados, usar_aa) if n != base else None
            if fs is None:
                continue
            f, tempo, fonte = fs
            custos = {tipo: {k: numero(v)*(1 if (unidades or {}).get(k) == 'req' else f) for k, v in c.items()}
                      for tipo, c in r.get('custos', {}).items()}
            saida.append(dict(r, id=f"{r['id']}{SEP}{n}", base=r['id'], esforco=n, esforco_base=r['esforco'],
                              esforcos=None, custos=custos, consumo_estimado=True, fator_consumo=f,
                              fator_tempo=tempo, fonte_fatores=fonte))
    return saida


def dominadas(opcoes, rotas):
    """Também exige tempo não maior: um nível mais lento não elimina um mais rápido."""
    def tempo(k):
        return rotas[k].get('fator_tempo', 1)
    return _dominadas(opcoes, rotas, tempo)


def _dominadas(opcoes, rotas, tempo):
    """Entre níveis da mesma rota-base, descarta o que outro bate em nota sem gastar mais em nenhum recurso.
    Rotas-base diferentes nunca se eliminam aqui: cotas diferentes não se comparam."""
    def base(k):
        return rotas[k].get('base') or k
    fora = set()
    for k, nota, ev, custo in opcoes:
        for k2, nota2, ev2, custo2 in opcoes:
            if k2 == k or base(k2) != base(k) or set(custo2) != set(custo):
                continue
            if (ev or {}).get('amostras') and not (ev2 or {}).get('amostras'):
                continue  # evidência medida não cai diante de uma estimada
            if nota2 >= nota and tempo(k2) <= tempo(k) and all(custo2[x] <= custo[x] for x in custo) and (
                    nota2 > nota or tempo(k2) < tempo(k) or any(custo2[x] < custo[x] for x in custo)):
                fora.add(k)
                break
    return [o for o in opcoes if o[0] not in fora], fora
