"""Planejamento em memória. Uma sessão serial, sem enviar ou executar tarefas."""
from datetime import timedelta
from fontes import PROVEDOR_DA_FONTE, dt, numero, estado
from validacao import ErroEntrada
from esforco import nivel, canonico, fator, dominadas, perfis, SEP, expandir as expandir_rotas
from politica import NIVEIS_CLIENTE, bloqueio, comando, degrau, nome_cliente, niveis as niveis_politica, proximo as proximo_nivel

RESERVADOS = {'base','esforco_base','consumo_estimado','fator_consumo','fator_tempo','fonte_fatores'}


def historico_util(rows, agora):
    eventos = {}
    for row in rows:
        if dt(row['em']) > agora:
            continue
        if not row.get('evento'):
            raise ErroEntrada('historico','evento sem identificador')
        campos = ('evento','em','tipo','rota','aceito','consumo','externo','projeto')
        dados = {k:row[k] for k in campos if k in row}
        if eventos.setdefault(row['evento'],dados)!=dados:
            raise ErroEntrada(f"historico.evento {str(row['evento'])[:80]}",'o mesmo evento aparece com dados diferentes')
    return list(eventos.values())


def recursos(perfil, conns, leituras, instante, hist):
    usados, origens, saida = set(),set(),{}
    agora = dt(instante)
    for nome,r in perfil['recursos'].items():
        chave = (r['conta'], r.get('dimensao',r['janela']))
        fonte = (r.get('arquivo',r.get('conexao')),r['janela'])
        if chave in usados or fonte in origens:
            raise ErroEntrada(f'perfil.recursos.{nome}','recurso duplicado (mesma conta e janela, ou mesma origem e janela de outro recurso); compartilhe o mesmo identificador')
        usados.add(chave)
        origens.add(fonte)
        if 'arquivo' in r:
            q = leituras.get(r['arquivo'],{}).get(r['janela'],{})
        else:
            q = conns.get(r['conexao'],{}).get('cotas',{}).get(r['janela'],{})
        st = estado(q,instante)
        s=perfil.get('fontes',{}).get(r.get('arquivo'))
        if s and (s.get('conta')!=r['conta'] or s['fonte']!=q.get('fonte') or
                  not conns.get(s.get('conexao'),{}).get('ativa') or
                  PROVEDOR_DA_FONTE.get(s['fonte'])!=conns[s['conexao']]['provedor']):
            st='vínculo divergente'
        if q.get('unidade')!=r['unidade'] or q.get('recarga') is True:
            st = 'desconhecido'
        if q.get('fonte')=='cheaper' and q.get('recarga') is not False:
            st = 'recarga não descartada'
        if q.get('fonte')=='azure':
            st = 'telemetria transitória'
        if r.get('conexao') and not conns.get(r['conexao'],{}).get('ativa'):
            st = 'conexão inativa ou ausente'
        # A demanda externa deve ser marcada explicitamente e não pode incluir este projeto.
        dias = 7
        ext = sum(numero(h['consumo'][nome]) for h in hist
                  if h.get('externo') is True and h.get('projeto') and h['projeto']!=perfil.get('projeto')
                  and h.get('tipo') not in ('reserva',) and nome in h.get('consumo',{})
                  and h['em'] and dt(h['em'])>agora-timedelta(days=dias))
        intervalo = numero(perfil.get('horizonte',480))
        if q.get('reset'):
            intervalo = max(0,(dt(q['reset'])-agora).total_seconds()/60)
        desconto = numero(r.get('pendente',0))+numero(r.get('margem',0))
        previsao = ext*intervalo/(dias*1440)
        validade, estimado = q.get('validade'), None
        if st=='observado':
            # Consumo registrado depois da leitura ainda não está no saldo, mesmo dentro dos 5 min.
            estimado = consumo_desde(nome, dt(q['em']), hist, agora)
        elif st=='vencido' and 'estimativa' in r:
            st, estimado, ate = estimar(nome, q, r['estimativa'], hist, agora)
            if st=='estimado':
                validade = ate.isoformat()
        utilizavel = st in ('observado','estimado')
        disponivel = max(0,q['saldo']-desconto-previsao-(estimado or 0)) if utilizavel else None
        saida[nome]=dict(**{k:q.get(k) for k in ('fonte','em','reset','saldo','unidade')},
                         validade=validade, conta=r['conta'], estado=st, disponivel=disponivel,externo=previsao,
                         desconto=desconto, taxa=ext/(dias*1440), estimado=estimado)
    return saida


def estimar(nome, q, est, hist, agora):
    """Regra A, passo 2: a última leitura menos o consumo registrado desde ela, menos uma margem.
    Só vale quando o perfil declara que todo consumo do recurso passa pelo histórico (registro_completo),
    porque uso fora do registro faria a estimativa sobrar cota. Margem e idade máxima vêm do perfil, sem padrão.
    Devolve (estado, desconto, válida até). Sem condições, a cota continua vencida, isto é, desconhecida."""
    try:
        if est.get('registro_completo') is not True:
            return 'vencido', None, None
        if est.get('fonte')=='call_logs' and est.get('calibracao_ok') is not True:
            # Etapa 2 (f): sem calibração válida do call_logs (ou com consumo fora do OmniRoute), não estima.
            return 'vencido', None, None
        em = dt(q['em'])
        margem = numero(est['margem'])
        ate = em+timedelta(minutes=numero(est['idade_max_min']))
        numero(q['saldo'])
        if em>agora or ate<=agora or q.get('reset') and dt(q['reset'])<=agora:
            return 'vencido', None, None
        if q.get('reset'):
            ate = min(ate, dt(q['reset']))
        if q['unidade']=='%' and numero(q['saldo'])>100:
            return 'desconhecido', None, None
        gasto = consumo_desde(nome, em, hist, agora)
    except (KeyError, ValueError, TypeError, AttributeError, OverflowError):
        return 'vencido', None, None
    return 'estimado', gasto+margem, ate


def consumo_desde(nome, em, hist, agora):
    """Consumo do recurso registrado a partir do instante da leitura, inclusive. O 'em' do evento é o fim
    do consumo. Reservas ficam de fora, como na previsão externa; não as repita em 'pendente'."""
    return sum(numero(h['consumo'][nome]) for h in hist
               if nome in (h.get('consumo') or {}) and h.get('tipo')!='reserva'
               and h.get('em') and em<=dt(h['em'])<=agora)


def no_catalogo(esforco,lista):
    """Literal ou canônico estrito. Apelidos de fornecedor ('ultra', 'standard', 'light') não casam com catálogo."""
    n=canonico(esforco)
    return esforco in lista or (n is not None and n in {canonico(x) for x in lista})


# Etapa 2 (c): o model_capabilities do OmniRoute guarda os modelos do Claude sob o provedor 'anthropic'.
PROVEDOR_CAPACIDADES={'claude':'anthropic'}


def capacidades(inv):
    """(provedor, modelo) -> níveis anunciados no model_capabilities, só listas."""
    return {(x.get('provedor'),x.get('modelo')):x['esforcos'] for x in inv.get('capacidades') or []
            if isinstance(x,dict) and isinstance(x.get('esforcos'),list)}


def catalogo_esforco(r,conns,caps):
    """(níveis, origem) do modelo da rota, nesta ordem: catálogo sincronizado da conexão, model_capabilities do
    mesmo modelo (provedor da conexão, ou 'anthropic' para 'claude') e, por último, os níveis que o cliente aceita.
    Uma lista vazia do catálogo vale: o modelo não tem níveis. Sem nada, (None, None)."""
    c=conns.get(r['conexao']) or {}
    m=(c.get('modelos') or {}).get(r['modelo']) or {}
    if m.get('esforcos') is not None:
        return m['esforcos'],'catálogo'
    for p in (c.get('provedor'),PROVEDOR_CAPACIDADES.get(c.get('provedor'))):
        if p and (p,r['modelo']) in caps:
            return caps[p,r['modelo']],'capacidades'
    nome=nome_cliente(r)
    if nome:
        return list(NIVEIS_CLIENTE[nome]),'cliente'
    return None,None


def origem_esforco(r,lista,origem):
    """comprovado (prova manual) > catálogo, capacidades ou cliente (fallback da Etapa 2) > sem base.
    O fallback só vale para níveis criados pela expansão: a rota declarada continua exigindo prova manual,
    porque o catálogo diz que o modelo suporta o nível, não que o cliente o repassa."""
    comprovados=r.get('comprovados') or []
    if r['esforco'] in comprovados or (canonico(r['esforco']) and canonico(r['esforco']) in {canonico(x) for x in comprovados}):
        return 'comprovado'
    if r.get('base') and lista and no_catalogo(r['esforco'],lista):
        return origem
    return 'sem base'


def contas_de(r):
    return {r['conta']} | ({r['executor'].get('conta')} if isinstance(r.get('executor'),dict) else set())


def verificar_executor(r,conns,agora=None,perfil=None):
    """Rota composta (5A): o executor passa pelas mesmas checagens de conexão do líder (ativa, impedimentos,
    sincronização, concorrência, janelas por provedor) e precisa de modelo e nível no catálogo ou provados."""
    e=r.get('executor')
    if e is None:
        return []
    if not isinstance(e,dict) or not all(e.get(k) for k in ('conexao','conta','modelo','esforco')):
        return ['executor incompleto (conexao, conta, modelo, esforco)']
    c=conns.get(e['conexao'])
    if not c or not c['ativa'] or 'venice' in c['provedor'].lower():
        return ['conexão do executor inativa ou excluída']
    erros=['executor: '+x for x in c['impedimentos']]
    if agora is not None and (not c.get('sincronizado') or
                              not timedelta(0)<=agora-dt(c['sincronizado'])<=timedelta(hours=24)):
        erros.append('executor: catálogo sem sincronização recente')
    m=c['modelos'].get(e['modelo'])
    if not m or m.get('oculto'):
        return erros+['modelo do executor ausente ou oculto']
    if not no_catalogo(e['esforco'],m.get('esforcos') or []) and e['esforco'] not in (e.get('comprovados') or []):
        erros.append('esforço do executor sem prova nem catálogo')
    if c.get('simultaneas') is not None and (e.get('ocupadas') is None or numero(e['ocupadas'])>=c['simultaneas']):
        erros.append('executor: concorrência esgotada ou desconhecida')
    if perfil is not None and c['provedor'] in ('claude','codex'):
        nomes=[perfil['recursos'][k]['janela'].lower() for k in r['recursos']
               if k in perfil['recursos'] and perfil['recursos'][k]['conta']==e['conta']]
        if not all(any(x.startswith(p) for x in nomes) for p in [('session','5h'),('weekly','7d')]):
            erros.append('executor: faltam janela curta e semana')
    return erros


def verificar(r,c,perfil,limites,agora,caps=None):
    erros = []
    if not c or not c['ativa'] or c['provedor']!=r['provedor'] or 'venice' in r['provedor'].lower():
        return ['conexão inativa, excluída ou divergente']
    erros.extend(c['impedimentos'])
    if not c['sincronizado'] or not timedelta(0)<=agora-dt(c['sincronizado'])<=timedelta(hours=24):
        erros.append('catálogo sem sincronização recente')
    m = c['modelos'].get(r['modelo'])
    lista,origem = catalogo_esforco(r,{r['conexao']:c},caps or {})
    if not m or m.get('oculto'):
        erros.append('modelo ausente ou oculto')
    elif origem=='catálogo' and not no_catalogo(r['esforco'],lista):
        erros.append('esforço ausente no catálogo')
    elif origem=='capacidades' and not no_catalogo(r['esforco'],lista):
        erros.append('esforço ausente nas capacidades do modelo')
    if not all(r.get(k) for k in ('conta','cliente','versao','esforco','prova','valida_ate')) or (
        not isinstance(r.get('comprovados'),list) or dt(r['valida_ate'])<=agora):
        erros.append('falta prova vigente da conta, versão e esforço repassado')
    elif origem_esforco(r,lista,origem)=='sem base':
        # Etapa 1.5a, confiança graduada: a rota declarada exige prova manual do esforço; um nível expandido
        # passa também pelo catálogo, com a origem marcada no plano.
        erros.append('esforço sem prova' if not r.get('base') else 'esforço sem prova nem catálogo')
    if r.get('sem_excedente') is not True or r.get('limites_completos') is not True or not r.get('recursos'):
        erros.append('cobrança ou limites sem confirmação')
    if c.get('simultaneas') is not None and (
        r.get('ocupadas') is None or numero(r['ocupadas'])>=c['simultaneas']):
        erros.append('concorrência esgotada ou desconhecida')
    contas_rota = contas_de(r)
    for nome, recurso in perfil['recursos'].items():
        if recurso['conta'] in contas_rota and nome not in r['recursos'] and (
                'aplica' not in recurso or r.get('base',r['id']) in recurso['aplica']):
            erros.append('limite não contabilizado: '+nome)
    for k in r['recursos']:
        q = limites.get(k,{})
        if q.get('estado') not in ('observado','estimado') or q.get('conta') not in contas_rota:
            erros.append(f"{k} · {q.get('estado','ausente')} ou conta divergente")
    fontes={limites[k]['fonte'] for k in r['recursos'] if k in limites and limites[k]['unidade']=='USD'}
    necessaria={'cheaperinference':'cheaper','deepseek':'deepseek'}.get(r['provedor'])
    if necessaria and necessaria not in fontes:
        erros.append('falta saldo em USD do provedor')
    if r['provedor']=='openrouter':
        if not {'or-chave','or-conta'}<=fontes:
            erros.append('faltam teto da chave e saldo da conta')
    if r['provedor'] in ('openai','anthropic','azure-ai') and not fontes:
        erros.append('falta limite financeiro em USD')
    if r['provedor'] in ('claude','codex'):
        nomes = [perfil['recursos'][k]['janela'].lower() for k in r['recursos'] if k in perfil['recursos']]
        if not all(any(x.startswith(prefixos) for x in nomes) for prefixos in [('session','5h'),('weekly','7d')]):
            erros.append('faltam janela curta e semana')
    return erros


def referencia(b,r):
    """Nível a que a nota do benchmark se refere: o da linha, o padrão marcado pela fonte ou o padrão do cliente
    declarado na rota. Sem nenhum deles, None."""
    if b.get('esforco'):
        return nivel(b['esforco'])
    if b.get('padrao_esforco'):
        return nivel(b['padrao_esforco'])
    return nivel(r.get('esforco_padrao')) if r.get('esforco_padrao') else None


def ajuste_esforco(b,r):
    """Fator de qualidade para usar a linha b na rota r, ou None se ela não serve.
    - Mesmo nível: 1.
    - Nível diferente, ambos com prior: razão do prior aprovado.
    - Linha sem nível conhecido: só serve à rota declarada (não expandida), como antes da 1.5a,
      e nunca a uma rota criada pela expansão, para que níveis baixos não herdem a nota do melhor nível."""
    if b.get('esforco') and b['esforco']==r['esforco']:
        return 1
    alvo=nivel(r['esforco'])
    ref=referencia(b,r)
    if b.get('esforco') and nivel(b['esforco']) is None:
        return None
    if ref is None:
        # Sem referência, a linha não pode servir a nenhum nível de uma rota que se expande em vários.
        return None if r.get('base') or r.get('esforcos') else 1
    if ref==alvo:
        return 1
    return fator(0,ref,alvo)


def escolher_benchmark(t,r,perfil,bench,agora):
    """(linha, fator de esforço) que dá a nota de referência da rota r no tipo de t, ou None."""
    regra = perfil.get('metricas',{}).get(t['tipo'])
    candidatos = []
    if regra and not r.get('executor'):  # 5A: par líder+executor só tem nota pelo histórico próprio
        for b in bench:
            if (b['modelo']!=r.get('modelo_benchmark',r['modelo']) or b['metrica']!=regra['metrica']
                    or b['fonte']!=regra['fonte'] or not b.get('em')):
                continue
            if not timedelta(0)<=agora-dt(b['em'])<=timedelta(days=numero(regra.get('dias',90))):
                continue
            if b.get('expira') and dt(b['expira'])<=agora:
                continue
            if any(b.get(k) and b[k]!=r[k] for k in ('cliente','versao')):
                continue
            escala = ajuste_esforco(b,r)
            if escala is None:
                continue
            if escala!=1 and regra.get('direcao')!='maior':
                continue  # o prior multiplica qualidade; não se aplica a métrica em que menor é melhor
            exato = escala==1 and bool(b.get('esforco'))
            direto = all(b.get(k) for k in ('cliente','versao')) and exato
            # Prioridade: direto, nível exato, sem ajuste, mais recente, sem fallback e, no empate, a nota menor.
            candidatos.append(((direto,exato,escala==1,dt(b['em']),not b.get('fallback'),-numero(b['valor'])),b,escala))
    if not candidatos:
        return None
    chave,b,escala = max(candidatos,key=lambda x:x[0])
    return chave,b,escala


def indice_cru(t,r,perfil,bench,agora):
    """Valor cru da métrica do tipo (já ajustado pelo prior de esforço, dentro da escala), ou None."""
    e=escolher_benchmark(t,r,perfil,bench,agora)
    if e is None:
        return None
    _,b,escala=e
    regra=perfil['metricas'][t['tipo']]
    return min(regra['max'],max(regra['min'],b['valor']*escala)) if escala!=1 else b['valor']


def avaliar(t,r,perfil,bench,hist,agora):
    tipo = t['tipo']
    local = [h for h in hist if h.get('externo') is not True and h.get('rota')==r['id']
             and h.get('tipo')==tipo and type(h.get('aceito')) is bool]
    n = len(local)
    sucessos = sum(h['aceito'] for h in local)
    regra = perfil.get('metricas',{}).get(tipo)
    escolha = escolher_benchmark(t,r,perfil,bench,agora)
    ev = dict(amostras=n,aceites=sucessos,fonte='histórico local',confianca='baixa')
    if escolha:
        chave,b,escala = escolha
        direto = chave[0]
        lo,hi = regra['min'],regra['max']
        if not lo<=numero(b['valor'])<=hi or hi<=lo or regra['direcao'] not in ['maior','menor']:
            raise ErroEntrada(f'perfil.metricas.{tipo}',f"escala incompatível: um valor de {b['fonte']}/{b['metrica']} fica fora de min e max")
        # O prior multiplica o valor cru da métrica, não a escala normalizada; o resultado fica dentro da escala.
        valor = min(hi,max(lo,b['valor']*escala)) if escala!=1 else b['valor']
        base = (valor-lo)/(hi-lo)
        if regra['direcao']=='menor':
            base=1-base
        peso = 4 if direto else 1
        if not direto:
            base *= .75
        nota = (sucessos+peso*base)/(n+peso)
        ev.update({k:b.get(k) for k in ('fonte','metrica','em','valor','cliente','esforco','versao','n','elo','confianca_origem','expira')})
        ev.update(direta=direto,lacunas=[k for k in ('cliente','versao','esforco','n') if not b.get(k)])
        if escala!=1:
            ev.update(prior_esforco=dict(de=referencia(b,r),fator=round(escala,4),valor_ajustado=round(valor,6)))
            ev['lacunas'].append('esforço estimado pelo prior')
        if b.get('atribuicao'):
            ev['atribuicao']=b['atribuicao']
        if b.get('indice'):
            ev['indice']=b['indice']
        if b.get('fallback'):
            ev['lacunas'].append('nota inclui tentativas concluídas por modelo de fallback')
    elif n:
        nota = (sucessos+1)/(n+2)
    else:
        return None,None,None
    if n>=10:
        ev['confianca']='moderada'
    custo = {}
    # Nível expandido: o consumo medido na rota declarada também conta, escalado pelo prior (recurso 'req' não escala).
    fbase = r.get('fator_consumo') if r.get('base') else None
    da_base = [h for h in hist if h.get('externo') is not True and h.get('rota')==r.get('base')
               and h.get('tipo')==tipo] if fbase else []
    for k in r['recursos']:
        amostras = [numero(h['consumo'][k]) for h in local if k in h.get('consumo',{})]
        unidade = perfil['recursos'].get(k,{}).get('unidade')
        amostras += [numero(h['consumo'][k])*(1 if unidade=='req' else fbase) for h in da_base if k in h.get('consumo',{})]
        estimativa = r.get('custos',{}).get(tipo,{}).get(k)
        if estimativa is not None:
            amostras.append(numero(estimativa))
        if not amostras or max(amostras)<=0:
            return None,ev,None
        custo[k]=max(amostras)
    return nota,ev,custo


def janela(k,inicio,fim,limites,perfil):
    q=limites[k]
    r=perfil['recursos'][k]
    reset=dt(q['reset']) if q['reset'] else None
    if not reset or fim<=reset:
        return 0,q['disponivel']
    if inicio<reset or not r.get('periodo_min') or 'apos_reset' not in r:
        return None,None
    periodo=timedelta(minutes=numero(r['periodo_min']))
    idx=(inicio-reset)//periodo
    if fim>reset+(idx+1)*periodo:
        return None,None
    teto=numero(r['apos_reset'])
    if q['unidade']=='%' and teto>100:
        raise ErroEntrada(f'perfil.recursos.{k}.apos_reset','percentual acima de 100')
    return idx+1,max(0,teto-q['taxa']*r['periodo_min']-numero(r.get('margem',0))-numero(r.get('pendente_futuro',0)))


def ranking(estado):
    """D1 C (15/12/2026): quantidade atendida, depois a SOMA das notas; o piso por tarefa já filtrou as rotas."""
    itens,uso,_,hora=estado
    notas=[o['nota'] for o in itens if o['rota']]
    return len(notas),sum(notas),-hora.timestamp(),-sum(o.get('pressao',0) for o in itens)


PISO_PONTOS=8  # decisão de 15/12/2026: até 8 pontos abaixo da melhor rota com cota, no índice cru do tipo


def fable(r):
    return 'fable' in (str(r.get('modelo',''))+' '+str(r.get('modelo_benchmark',''))).lower()


def piso_da_tarefa(t,rotas,exclusoes,conns,perfil,bench,agora,hist=(),limites=None):
    """Piso relativo da tarefa: (piso, info). Melhor = maior índice cru entre as rotas com cota disponível para a
    tarefa: sem exclusão, que atendem requisitos e contexto, com consumo conhecido que cabe no saldo disponível
    agora, fora o Fable, contando todos os níveis, inclusive os que a política barra.
    Sem métrica de 0 a 100 com 'maior' melhor, ou sem nenhuma rota com índice, não há piso, e o motivo aparece."""
    regra=perfil.get('metricas',{}).get(t['tipo'])
    if not regra:
        return None,dict(motivo='sem métrica para o tipo '+t['tipo'])
    if regra.get('direcao')!='maior' or numero(regra['max'])-numero(regra['min'])!=100:
        return None,dict(motivo='métrica fora da escala de 0 a 100 com maior melhor: piso de 8 pontos não se aplica')
    indices={}
    for k,r in rotas.items():
        if exclusoes[k] or fable(r) or not cabe(t,r,conns):
            continue
        custo=avaliar(t,r,perfil,bench,hist,agora)[2]
        if not custo or limites is not None and any(
                (limites.get(x) or {}).get('disponivel') is None or v>limites[x]['disponivel'] for x,v in custo.items()):
            continue  # sem consumo conhecido, ou sem saldo para esta tarefa agora: não é rota "com cota"
        x=indice_cru(t,r,perfil,bench,agora)
        if x is not None:
            indices[k]=x
    if not indices:
        return None,dict(motivo='nenhuma rota com cota tem índice na métrica '+regra['metrica'])
    melhor=max(indices,key=lambda k:(indices[k],k))
    piso=indices[melhor]-PISO_PONTOS
    return piso,dict(piso=round(piso,3),melhor=round(indices[melhor],3),rota_melhor=melhor,metrica=regra['metrica'])


def cabe(t,r,conns):
    m=conns[r['conexao']]['modelos'].get(r['modelo']) or {}
    if not set(t['requer'])<=set(r.get('ferramentas',[])) or t['requer'] and m.get('ferramentas') is False:
        return False
    return not t.get('contexto',0)>min((x for x in (r.get('contexto'),m.get('contexto')) if x is not None),default=0)


def subida_pelo_piso(t,r,rotas,hist,piso,indice):
    """Decisão de 15/12/2026: quando o nível inicial da tabela fica abaixo do piso e o nível logo acima passa,
    o de cima é aceito, inclusive xhigh (exceção ao teto 4A). max continua exigindo ganho medido.
    Devolve o motivo, para aparecer no plano, ou None."""
    n=nivel(r['esforco'])
    if piso is None or indice is None or indice<piso or n is None or n=='max' or not (r.get('base') or r.get('esforcos')):
        return None
    comeca,_=niveis_politica(t,r,hist)
    if comeca is None or proximo_nivel(comeca)!=n:
        return None
    base=r.get('base') or r['id']
    inicial=[k for k,x in rotas.items() if (x.get('base') or k)==base and nivel(x['esforco'])==comeca]
    if not inicial:
        return None
    x=rotas[inicial[0]].get('_indice_piso')
    if x is None or x>=piso:
        return None
    return f'subiu de {comeca} para {n} pelo piso: {comeca} tem índice {x:.1f} < piso {piso:.1f}; {n} tem {indice:.1f}'


def planejar(tarefas, perfil, inv, bench, historico, instante, leituras=None, forcar=None):
    agora=dt(instante)
    hist=historico_util(historico,agora)
    bench=bench+inv.get('arena',[])
    conns={c['id']:c for c in inv['conexoes']}
    limites=recursos(perfil,conns,leituras or {},instante,hist)
    declaradas=perfil['rotas']
    if len({r['id'] for r in declaradas})!=len(declaradas) or not all(r['id'] for r in declaradas) or any(
            SEP in r['id'] or RESERVADOS & set(r) for r in declaradas):
        raise ErroEntrada('perfil.rotas','id repetido ou vazio, "#" no id ou campo reservado ('+', '.join(sorted(RESERVADOS))+')')
    caps=capacidades(inv)
    todas=expandir_rotas(declaradas,conns,{k:v.get('unidade') for k,v in perfil['recursos'].items()},perfis(bench),
                         niveis_de=lambda r:catalogo_esforco(r,conns,caps))
    rotas={r['id']:r for r in todas}
    todas_rotas=dict(rotas)  # antes do --usar: o degrau e a troca de modelo podem apontar para fora do filtro
    if len(rotas)!=len(todas):
        raise ErroEntrada('perfil.rotas','um nível expandido colide com o id de outra rota')
    contas={}
    for recurso in perfil['recursos'].values():
        cid=recurso.get('conexao')
        if cid and contas.setdefault(cid,recurso['conta'])!=recurso['conta']:
            raise ErroEntrada('perfil.recursos','dois recursos da mesma conexão com contas diferentes')
    for r in rotas.values():
        if contas.setdefault(r['conexao'],r['conta'])!=r['conta']:
            raise ErroEntrada(f"perfil.rotas (id {r['id']}).conta",'a conexão desta rota já está ligada a outra conta')
        e=r.get('executor')
        if isinstance(e,dict) and e.get('conexao') and contas.setdefault(e['conexao'],e.get('conta'))!=e.get('conta'):
            raise ErroEntrada(f"perfil.rotas (id {r['id']}).executor.conta",'a conexão do executor já está ligada a outra conta')
    sem_correspondencia=[]
    if forcar is not None:
        # Uso pontual, depois das validações do perfil inteiro: só as rotas cujo id, cliente ou modelo contém um termo.
        termos=[x.strip().lower() for x in forcar]
        if not termos or not all(termos):
            raise ErroEntrada('--usar','termo vazio')
        sem_correspondencia=[x for x in termos if not any(
            x in str(r.get(c,'')).lower() for r in rotas.values() for c in ('id','cliente','modelo'))]
        rotas={k:r for k,r in rotas.items() if any(
            x in str(r.get(c,'')).lower() for x in termos for c in ('id','cliente','modelo'))}
    exclusoes={k:verificar(r,conns.get(r['conexao']),perfil,limites,agora,caps)+verificar_executor(r,conns,agora,perfil) for k,r in rotas.items()}
    vigentes=[t for t in tarefas if t['estado']=='pendente']
    prontos={t['id'] for t in tarefas if t['estado']=='concluida'}
    inicio=([],{},prontos,agora)
    estados=[inicio]
    guloso=inicio
    fim=agora+timedelta(minutes=numero(perfil.get('horizonte',480)))
    limite=2048
    podado=False
    motivos={}
    pisos={}
    for t in vigentes:
        duracao=timedelta(minutes=numero(t.get('minutos',perfil.get('minutos',60))))
        if not duracao:
            raise ErroEntrada(f"tarefa {t['id']}",'duração nula (minutos da tarefa ou do perfil)')
        opcoes=[]
        rejeicoes=motivos[t['id']]={}
        piso,pisos[t['id']]=piso_da_tarefa(t,rotas,exclusoes,conns,perfil,bench,agora,hist,limites)
        for k,r in rotas.items():
            r.pop('_indice_piso',None)
            if not exclusoes[k] and piso is not None:
                r['_indice_piso']=indice_cru(t,r,perfil,bench,agora)
        subidas={}
        for k,r in rotas.items():
            if exclusoes[k]:
                continue
            indice=r.get('_indice_piso')
            if forcar is None:
                motivo=bloqueio(t,r,hist)
                if motivo:
                    subida=subida_pelo_piso(t,r,rotas,hist,piso,indice)
                    if not subida:
                        rejeicoes[k]=motivo
                        continue
                    subidas[k]=subida
                if piso is not None and indice is None:
                    rejeicoes[k]='sem índice na métrica do tipo para conferir o piso'
                    continue
                if piso is not None and indice<piso:
                    rejeicoes[k]=f"abaixo do piso: índice {indice:.1f} < {piso:.1f} (melhor {pisos[t['id']]['melhor']:.1f}, {pisos[t['id']]['rota_melhor']})"
                    continue
            if not cabe(t,r,conns):
                m=conns[r['conexao']]['modelos'][r['modelo']]
                rejeicoes[k]=('ferramenta ou requisito ausente' if not set(t['requer'])<=set(r.get('ferramentas',[]))
                              or t['requer'] and m.get('ferramentas') is False else 'contexto insuficiente')
                continue
            nota,ev,custo=avaliar(t,r,perfil,bench,hist,agora)
            if not custo:
                rejeicoes[k]='consumo desconhecido' if ev else 'sem evidência comparável'
                continue
            opcoes.append((k,nota,ev,custo))
        opcoes,podadas=dominadas(opcoes,rotas)
        for k in podadas:
            rejeicoes[k]='dominada por outro nível da mesma rota'

        def expandir(e,simples=False):
            itens,usos,feitos,hora=e
            possiveis=[]
            faltam=set(t['depende'])-feitos
            falhas={}
            if not faltam:
                for k,nota,ev,custo in opcoes:
                    horarios={hora}
                    for nome in custo:
                        reset=limites[nome]['reset']
                        if reset and hora<dt(reset)<fim:
                            horarios.add(dt(reset))
                    for h in sorted(horarios):
                        termino=h+duracao*rotas[k].get('fator_tempo',1)
                        if termino>fim:
                            falhas.setdefault(k,'fora do horizonte')
                            break
                        saldo={}
                        novo=usos.copy()
                        pressao=0
                        for nome,x in custo.items():
                            idx,teto=janela(nome,h,termino,limites,perfil)
                            anterior=novo.get((nome,idx),0)
                            if teto is None or anterior+x>teto:
                                falhas[k]=f'{nome} sem capacidade ou renovação segura'
                                break
                            novo[nome,idx]=anterior+x
                            saldo[nome]=dict(janela=idx,antes=teto-anterior,depois=teto-anterior-x)
                            pressao+=x/teto
                        else:
                            r=rotas[k]
                            validades=[dt(r['valida_ate']),dt(conns[r['conexao']]['sincronizado'])+timedelta(hours=24)]
                            ex=r.get('executor')
                            if ex:
                                validades.append(dt(conns[ex['conexao']]['sincronizado'])+timedelta(hours=24))
                            for nome in custo:
                                validades.append(dt(limites[nome]['validade']))
                                if limites[nome]['reset']:
                                    validades.append(dt(limites[nome]['reset']))
                            info={x:r[x] for x in ('conta','provedor','conexao','modelo','esforco','cliente','versao')}
                            info.update(esforco_origem=origem_esforco(r,*catalogo_esforco(r,conns,caps)),
                                        consumo_estimado=bool(r.get('consumo_estimado')),base=r.get('base'),
                                        minutos=round((termino-h).total_seconds()/60,1),fonte_fatores=r.get('fonte_fatores'),
                                        executor={x:ex[x] for x in ('conta','conexao','modelo','esforco')} if ex else None)
                            item=dict(id=t['id'],rota=k,inicio=h.isoformat(),nota=nota,evidencia=ev,
                                      consumo=custo,saldo=saldo,pressao=pressao,projecao=h>agora,
                                      validade=min(validades).isoformat(),subida_piso=subidas.get(k),
                                      indice_piso=rotas[k].get('_indice_piso'),**info)
                            possiveis.append((itens+[item],novo,feitos|{t['id']},termino))
                            if simples:
                                break
            if simples and possiveis:
                return [max(possiveis,key=lambda a:(-dt(a[0][-1]['inicio']).timestamp(),a[0][-1]['nota']))]
            adiada=dict(id=t['id'],rota=None,pendencias=sorted(faltam),falhas=falhas)
            return possiveis+[(itens+[adiada],usos,feitos,hora)]

        guloso=expandir(guloso,True)[0]
        # Estados com as mesmas tarefas feitas, a mesma hora e exatamente o mesmo consumo têm o mesmo
        # futuro. Fundi-los antes do corte evita que o beam descarte o prefixo que poupa cota.
        # Com o objetivo soma (D1 C), aditivo, um representante por chave basta para a fusão ser exata.
        # Rotas fundidas na mesma etapa viram 'equivalentes' do item mantido, para seguirem como alternativas.
        grupos={}
        for e in estados:
            for novo in expandir(e):
                chave=(frozenset(novo[2]),novo[3],frozenset(novo[1].items()))
                rk=ranking(novo)
                g=grupos.setdefault(chave,{})
                atual=g.get('ranking')
                if atual is None or rk>atual[0]:
                    if atual is not None:
                        equivalente(novo,atual[1])
                    g['ranking']=(rk,novo)
                else:
                    equivalente(atual[1],novo)
        novos=list({id(x[1]):x[1] for g in grupos.values() for x in g.values()}.values())
        podado |= len(novos)>limite
        estados=sorted(novos,key=ranking,reverse=True)[:limite]
    estados.append(guloso)
    estados.sort(key=ranking,reverse=True)
    melhor=estados[0]
    plano=[]
    por_id={t['id']:t for t in tarefas}
    def excluida(k):
        if k not in exclusoes:
            rr=todas_rotas[k]
            exclusoes_extra.setdefault(k,verificar(rr,conns.get(rr['conexao']),perfil,limites,agora,caps)+verificar_executor(rr,conns,agora,perfil))
            return bool(exclusoes_extra[k])
        return bool(exclusoes[k])
    exclusoes_extra={}
    for j,item in enumerate(melhor[0]):
        alternativas={}
        for outro in estados[1:]:
            if any(a['rota']!=b['rota'] or a.get('inicio')!=b.get('inicio')
                   for a,b in zip(melhor[0][:j],outro[0][:j])):
                continue
            alt=outro[0][j]
            k=alt['rota']
            if k and k!=item['rota'] and k not in alternativas:
                mudam=[a['id'] for a,b in zip(melhor[0][j+1:],outro[0][j+1:]) if a['rota']!=b['rota']]
                alternativas[k]=dict(rota=k,nota=alt['nota'],consumo=alt['consumo'],mudam=mudam,
                                     atendidas=ranking(outro)[0],conjunto=conjunto(outro))
        for eq in item.get('equivalentes',[]):
            if eq['rota']!=item['rota'] and eq['rota'] not in alternativas:
                base=conjunto(melhor)
                alternativas[eq['rota']]=dict(rota=eq['rota'],nota=eq['nota'],consumo=eq['consumo'],mudam=[],
                    atendidas=ranking(melhor)[0],
                    conjunto=base-item['nota']+eq['nota'] if base is not None else None)
        item={k:v for k,v in item.items() if k!='equivalentes'}
        item=dict(item,alternativas=list(alternativas.values()))
        if item.get('rota'):
            r=rotas[item['rota']]
            t=por_id[item['id']]
            item['comando']=comando(r)
            item['degrau']=degrau(t,item,r,todas_rotas,lambda rr,t=t:avaliar(t,rr,perfil,bench,hist,agora)[2],hist,excluida)
        plano.append(item)
    return dict(em=instante,plano=plano,atendidas=ranking(melhor)[0],conjunto=conjunto(melhor),
                simples=dict(atendidas=ranking(guloso)[0],conjunto=conjunto(guloso),rotas=[o['rota'] for o in guloso[0]]),
                busca='aproximada' if podado else 'exaustiva na ordem e horários considerados',
                recursos=limites,exclusoes=exclusoes,inadequadas=motivos,pisos=pisos,tarefas=tarefas,
                sem_perfil=[c['id'] for c in conns.values() if not any(r['conexao']==c['id'] for r in declaradas)],
                usar_sem_correspondencia=sem_correspondencia)


def equivalente(mantido,descartado):
    """Guarda a rota do estado descartado como alternativa de mesmo futuro do item mantido."""
    a,b=mantido[0][-1],descartado[0][-1]
    if a.get('rota') and b.get('rota') and a['rota']!=b['rota'] and a['id']==b['id']:
        lista=a.setdefault('equivalentes',[])
        if all(x['rota']!=b['rota'] for x in lista):
            lista.append(dict(rota=b['rota'],nota=b['nota'],consumo=b['consumo']))


def conjunto(e):
    return ranking(e)[1] if e[0] and all(t['rota'] for t in e[0]) else None
