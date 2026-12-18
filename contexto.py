"""Extrai evidências sem executar comandos do projeto ou percorrer o disco."""
from hashlib import sha256
import re
import unicodedata

# Etapa 2 (d): uma referência op:// é o caminho até o segredo, não o segredo, e "1Password" é o nome do cofre.
# Elas são neutralizadas ANTES do filtro, que continua pegando qualquer valor na mesma linha. No texto guardado,
# o caminho da referência é trocado por um marcador.
REF_OP = re.compile(r'op://(?:[\w.-]+(?:/[\w.-]+)*)?')  # sem espaços: um valor colado depois não é engolido
NOME_COFRE = re.compile(r'(?i)\b1password\b')
MARCA_OP = 'op://<referência>'
# Campos dos formatos de BACKLOG do Mateus (D5): "Pronto quando" é o critério de aceite.
CAMPO = re.compile(r'^(?:[-*+]\s+)?(?:\*\*)?\s*(pronto quando|aceite|depende(?: de)?|bloqueado)\s*:?\s*(?:\*\*)?\s*:?\s*(.*)$', re.I)
ID_NEGRITO = re.compile(r'^\*\*([A-Z][A-Z0-9_.-]{0,31}) · (.+?)\.?\*\*\s*(.*)$')
ID_PONTO = re.compile(r'^([A-Z][A-Z0-9_.-]{0,31}) · (.+)$')
NUMERADA = re.compile(r'^\d+[.)]\s+\*\*(.+?)\.?\*\*\s*(.*)$')
TITULO_TAREFA = re.compile(r'^(#+)\s+\[([ x!~-])\]\s+(.+)$', re.I)
FILA = 'fila|pendenc|tarefas|backlog|proximos passos|a fazer'
FEITO = 'feito|concluid'


def neutro(s):
    return NOME_COFRE.sub('cofre', REF_OP.sub('op-ref', s))


def sem_ref(s):
    return REF_OP.sub(MARCA_OP, s)


SEGREDO = re.compile(r'(?i)(?:sk-|ghp_|ci_live_|op://|bearer\s|api[_-]?key|senha|secret|passw(?:or)?d|authorization|AKIA[0-9A-Z]{16}|eyJ[\w-]{10,}\.|token\s*[:=]|[a-z\d_]{40}|https?://\S+\?)')


def simples(s):
    return unicodedata.normalize('NFKD',s.lower()).encode('ascii','ignore').decode()


def classe(s):
    for k, padrao in [('revisao','revis|audit'),('testes','test|regress'),('correcao','corrig|fix|bug'),
                      ('mapa','mapear|investig|diagnos'),('docs','docum|readme'),('design','arquitet|design')]:
        if re.search(padrao,simples(s)):
            return k
    return 'geral'


def extrair(paths):
    tarefas = {}
    for path in paths:
        if path.is_symlink() or path.suffix.lower() not in {'.md','.txt','.rst'} or path.stat().st_size>2_000_000:
            raise ValueError('forneça documentos locais pequenos')
        secoes = {}
        atual = None
        bloco = None    # tarefa de BACKLOG (título com checkbox, ID em negrito ou lista numerada) e seus campos
        coleta = None   # campo de várias linhas, como "Pronto quando:" seguido de sublista
        cerca = None
        backlog = re.search(r'backlog|tarefas', simples(path.stem)) is not None
        texto = path.read_text(encoding='utf-8')
        texto = re.sub(r'<!--.*?(?:-->|$)', lambda m: '\n'*m[0].count('\n'), texto, flags=re.S)
        for n, line in enumerate(texto.splitlines(),1):
            s = line.strip()
            recuo = len(line)-len(line.lstrip())
            if coleta and s and recuo > coleta['recuo'] and not s.startswith(('```','~~~')) and not SEGREDO.search(neutro(s)):
                coleta['partes'].append(re.sub(r'^(?:[-*+]|\d+[.)])\s+', '', s))
                continue
            if coleta:
                fechar(coleta)
                coleta = None
            if s.startswith(('```','~~~')):
                if cerca is None:
                    cerca = s[:3]
                elif s.startswith(cerca):
                    cerca = None
                atual = None
                continue
            if cerca:
                continue
            # Possível segredo: a linha inteira é descartada, como antes, mas deixa um registro
            # visível no mapa (sem nenhum texto da linha) em vez de sumir em silêncio.
            if SEGREDO.search(neutro(s)):
                atual = None
                oid = f'OMITIDA-{path.name}#{n}'
                tarefas[oid] = dict(id=oid, titulo='linha omitida por possível segredo', estado='omitida',
                                    tipo='geral', tipo_inferido=True, depende=[], aceite=None,
                                    origem=[f'{path.name}#{n}'], motivos=['revise a linha no documento'], requer=[])
                continue
            s = sem_ref(s)
            if h:=re.match(r'^(#+)\s+(.+)',s):
                nivel = len(h[1])
                secoes = {k:v for k,v in secoes.items() if k<nivel}
                atual = bloco = None
                if tt:=TITULO_TAREFA.match(s):
                    # "### [x] STT-01 · Título · P · ●●●": tarefa, não seção.
                    bloco = registrar(tarefas, path, n, ' '.join(secoes.values()), tt[2], tt[3], formato='titulo')
                    continue
                secoes[nivel] = simples(h[2])
                continue
            sec = ' '.join(secoes.values())
            if bloco and (c:=CAMPO.match(s)) and (recuo>0 or s.startswith(('-','*','+')) or bloco['formato']!='lista'):
                k = 'aceite' if simples(c[1]).startswith(('pronto','aceite')) else simples(c[1]).split()[0]
                if c[2].strip():
                    campo(bloco, k, c[2].strip().rstrip('.'))
                else:
                    coleta = dict(t=bloco, campo=k, recuo=recuo, partes=[])
                continue
            if atual and (m:=re.match(r'(?i)^(?:[-*] )?(aceite|depende|bloqueado):\s*(.+)',s)):
                campo(atual,m[1].lower(),m[2])
                continue
            if (backlog or re.search(FILA,sec)) and recuo==0 and (num:=NUMERADA.match(s)):
                # Lista numerada de fila: "1. **Título.**" e o "Pronto quando:" nas linhas recuadas seguintes.
                marcador = 'x' if re.search(FEITO,sec) else ' '
                bloco = registrar(tarefas, path, n, sec, marcador, '**'+num[1]+'**', formato='numerada')
                atual = None
                continue
            m = re.match(r'(?i)^(?:(?:[-*+] |\d+[.)] ))?(?:\[([ x!~-])\]|(TODO|FIXME|Pendente|Concluído|Bloqueado|Requisito|Sugestão):)\s*(.+)',s)
            if not m:
                atual = None
                if bloco and (recuo>0 or s.startswith(('- ','* ','+ '))):
                    continue  # corpo da tarefa de BACKLOG ("O quê", "Sessão", "Evidência"...)
                if s and recuo==0:
                    bloco = None
                if re.search('pendencias|proximos passos|requisitos|tarefas',sec) and s.startswith(('- ','* ')) and not bloco:
                    s = 'TODO: '+s[2:]
                    m = re.match(r'^(X)?(TODO): (.+)',s)
                else:
                    continue
            t = registrar(tarefas, path, n, sec, m[1] or m[2], m[3], formato='lista')
            bloco = t if ID_NEGRITO.match(m[3]) else None
            atual = t if tarefas.get(t['id']) is t else None
        if coleta:
            fechar(coleta)

    resolvidas = {i for i,t in tarefas.items() if t['estado']=='concluida'}
    ordem=[]
    pendentes = [t for t in tarefas.values() if t['estado']=='pendente']
    while pendentes:
        livres=[t for t in pendentes if set(t['depende'])<=resolvidas]
        if not livres:
            for t in pendentes:
                bloquear(t,'ciclo ou dependência indisponível: '+', '.join(sorted(set(t['depende'])-resolvidas)))
            break
        ordem.extend(livres)
        resolvidas.update(t['id'] for t in livres)
        pendentes=[t for t in pendentes if t not in livres]
    return ordem+[t for t in tarefas.values() if t['estado']!='pendente']


def fechar(coleta):
    if coleta['partes']:
        campo(coleta['t'], coleta['campo'], '; '.join(p.rstrip(';.') for p in coleta['partes']))


def registrar(tarefas, path, n, sec, marcador_bruto, resto, formato):
    """Cria ou funde a tarefa da linha n. Devolve o objeto guardado (o antigo, numa fusão)."""
    marcador = simples(marcador_bruto)
    partes = [x.strip() for x in resto.split(' | ')]
    titulo = partes.pop(0)
    ident = None
    if neg:=ID_NEGRITO.match(titulo):          # "**S06 · Título** resto" ou "**STT-01 · Título**"
        ident, titulo = neg[1], neg[2]
    elif formato=='titulo' and (pt:=ID_PONTO.match(titulo)):   # "STT-01 · Título · P · ●●● · extras"
        ident, titulo = pt[1], pt[2].split(' · ')[0]
    elif titulo.startswith('**') and (b:=re.match(r'^\*\*(.+?)\.?\*\*\s*(.*)$', titulo)):
        titulo = b[1]
    if ident is None:
        tag = re.match(r'^([A-Z0-9][A-Z0-9_.-]{0,31}):\s+(.+)',titulo)
        ident,titulo = tag.groups() if tag else ('T-'+sha256(simples(titulo).encode()).hexdigest()[:10],titulo)
    estado = 'pendente'
    if marcador in ('x','concluido'):
        estado = 'concluida'
    elif marcador in ('todo','fixme','sugestao','-','~') or re.search('ideias|hipotes|sugest|proposta',sec):
        estado = 'inferencia'
    elif marcador in ('!','bloqueado') or 'bloquead' in sec:
        estado = 'bloqueada'
    if re.search('legado|arquivad|obsoleto|historico|cancelad',sec+' '+simples(path.stem)):
        estado = 'legado'
    t = dict(id=ident,titulo=titulo,estado=estado, tipo=classe(titulo), tipo_inferido=True,
             depende=[],aceite=None,origem=[f'{path.name}#{n}'], motivos=[],requer=[],
             longa='[longa]' in simples(titulo), formato=formato)  # [longa]: libera xhigh (Etapa 1.5c)
    for parte in partes:
        k,_,v=parte.partition(':')
        campo(t,simples(k.strip()),v.strip())
    if ident in tarefas:
        antigo=tarefas[ident]
        if estado=='legado' or antigo['estado']=='legado':
            if estado!='legado':
                tarefas[ident]=t
            tarefas[ident].setdefault('legado',[]).extend((t if estado=='legado' else antigo)['origem'])
        else:
            antigo['origem']+=t['origem']
            if any(antigo[k]!=t[k] for k in ('titulo','estado','depende','aceite','tipo','requer','longa')):
                bloquear(antigo,'evidências divergentes')
        return tarefas[ident]
    tarefas[ident]=t
    return t


def bloquear(t,motivo):
    t['estado']='bloqueada'
    t['motivos'].append(motivo)


def campo(t,k,v):
    if k=='depende':
        # Só identificadores: "depende de STT-01 e CONF-02" vira ['STT-01', 'CONF-02'].
        t[k]=[x for x in re.split(r'[\s,;]+',v.replace('`','')) if re.fullmatch(r'[A-Z0-9][A-Z0-9_.-]{0,31}|T-[0-9a-f]{10}',x)]
    elif k=='aceite':
        t[k]=v
    elif k=='tipo':
        t[k]=v
        t['tipo_inferido']=False
    elif k=='bloqueado' and t['estado']!='legado':
        bloquear(t,v)
    elif k=='requer':
        t[k]=v.replace(',',' ').split()
    elif k=='longa':
        t[k]=simples(v) in ('sim','s','true','1')
    elif k=='contexto':
        t[k]=int(v)
