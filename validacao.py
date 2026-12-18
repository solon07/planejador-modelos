"""Etapa 2 (g): erros de entrada apontam o arquivo, o campo exato e a rota, sem ecoar valores.

A validação cobre a estrutura que, errada, derrubaria o plano mais adiante (tipos, datas com fuso, números,
referências entre rotas e recursos). Campos vazios continuam valendo: uma rota incompleta não é erro de entrada,
ela só fica excluída com o motivo no plano, como antes.
"""
from datetime import datetime
import json
import math

UNIDADES = ('%', 'USD', 'tokens', 'un', 'req')


class ErroEntrada(ValueError):
    """Entrada inválida com o caminho do campo. A mensagem nunca traz o valor do campo."""

    def __init__(self, onde, problema):
        self.onde, self.problema = onde, problema
        super().__init__(f'{onde}: {problema}')


def _data(v, onde):
    if not isinstance(v, str):
        raise ErroEntrada(onde, 'esperava data ISO com fuso, em texto')
    try:
        t = datetime.fromisoformat(v.replace('Z', '+00:00'))
    except ValueError:
        raise ErroEntrada(onde, 'data ISO inválida') from None
    if t.tzinfo is None:
        raise ErroEntrada(onde, 'data sem fuso (use, por exemplo, -03:00 ou Z)')


def _num(v, onde):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        raise ErroEntrada(onde, 'esperava número maior ou igual a zero')


def _tipo(v, tipo, onde, nome):
    if not isinstance(v, tipo):
        raise ErroEntrada(onde, f'esperava {nome}')


def _texto(d, k, onde, obrigatorio=True):
    if k not in d:
        if obrigatorio:
            raise ErroEntrada(f'{onde}.{k}', 'campo ausente')
        return
    _tipo(d[k], str, f'{onde}.{k}', 'texto')


def _rota_nome(r, i):
    rid = r.get('id') if isinstance(r, dict) else None
    return f'rotas[{i}]' + (f' (id {rid})' if isinstance(rid, str) and rid and len(rid) <= 120 else '')


def validar_perfil(p, arquivo='perfil'):
    _tipo(p, dict, arquivo, 'um objeto JSON')
    recursos = p.get('recursos', {})
    _tipo(recursos, dict, f'{arquivo}.recursos', 'um objeto {nome: recurso}')
    _tipo(p.get('rotas', []), list, f'{arquivo}.rotas', 'uma lista de rotas')
    for k in ('horizonte', 'minutos'):
        if k in p:
            _num(p[k], f'{arquivo}.{k}')
    for nome, r in recursos.items():
        onde = f'{arquivo}.recursos.{nome}'
        _tipo(r, dict, onde, 'um objeto')
        _texto(r, 'conta', onde)
        _texto(r, 'janela', onde)
        _texto(r, 'unidade', onde)
        if r['unidade'] not in UNIDADES:
            raise ErroEntrada(f'{onde}.unidade', 'unidade fora da lista: ' + ', '.join(UNIDADES))
        if 'conexao' not in r and 'arquivo' not in r:
            raise ErroEntrada(onde, 'falta conexao ou arquivo (de onde vem a leitura)')
        for k in ('pendente', 'margem', 'apos_reset', 'periodo_min', 'pendente_futuro'):
            if k in r:
                _num(r[k], f'{onde}.{k}')
        if 'aplica' in r and not (isinstance(r['aplica'], list) and all(isinstance(x, str) for x in r['aplica'])):
            raise ErroEntrada(f'{onde}.aplica', 'esperava lista de ids de rota')
        if 'estimativa' in r:
            e = r['estimativa']
            _tipo(e, dict, f'{onde}.estimativa', 'um objeto {registro_completo, margem, idade_max_min}')
            for k in ('margem', 'idade_max_min'):
                if k not in e:
                    raise ErroEntrada(f'{onde}.estimativa.{k}', 'campo ausente (não há valor padrão)')
                _num(e[k], f'{onde}.estimativa.{k}')
            if not isinstance(e.get('registro_completo'), bool):
                raise ErroEntrada(f'{onde}.estimativa.registro_completo', 'esperava true ou false')
            if e.get('fonte', 'historico') not in ('historico', 'call_logs'):
                raise ErroEntrada(f'{onde}.estimativa.fonte', 'esperava "historico" ou "call_logs"')
    for i, r in enumerate(p.get('rotas', [])):
        onde = f'{arquivo}.' + _rota_nome(r, i)
        _tipo(r, dict, onde, 'um objeto')
        for k in ('id', 'conta', 'conexao', 'provedor', 'modelo', 'esforco'):
            _texto(r, k, onde)
        for k in ('cliente', 'versao', 'prova', 'modelo_benchmark', 'modelo_cliente', 'esforco_padrao'):
            _texto(r, k, onde, obrigatorio=False)
        if r.get('valida_ate'):
            _data(r['valida_ate'], f'{onde}.valida_ate')
        for k in ('sem_excedente', 'limites_completos'):
            if k in r and not isinstance(r[k], bool):
                raise ErroEntrada(f'{onde}.{k}', 'esperava true ou false')
        for k in ('comprovados', 'ferramentas', 'recursos'):
            if k in r and not (isinstance(r[k], list) and all(isinstance(x, str) for x in r[k])):
                raise ErroEntrada(f'{onde}.{k}', 'esperava lista de textos')
        for x in r.get('recursos', []):
            if x not in recursos:
                raise ErroEntrada(f'{onde}.recursos', f'recurso {x!r} não existe em recursos' if len(x) <= 80
                                  else 'recurso inexistente em recursos')
        if 'esforcos' in r and r['esforcos'] is not None and r['esforcos'] != 'catalogo' and not (
                isinstance(r['esforcos'], list) and all(isinstance(x, str) for x in r['esforcos'])):
            raise ErroEntrada(f'{onde}.esforcos', 'esperava "catalogo" ou lista de níveis')
        custos = r.get('custos', {})
        _tipo(custos, dict, f'{onde}.custos', 'um objeto {tipo: {recurso: consumo}}')
        for tipo, c in custos.items():
            _tipo(c, dict, f'{onde}.custos.{tipo}', 'um objeto {recurso: consumo}')
            for x, v in c.items():
                _num(v, f'{onde}.custos.{tipo}.{x}')
        if 'executor' in r and r['executor'] is not None:
            e = r['executor']
            _tipo(e, dict, f'{onde}.executor', 'um objeto {conexao, conta, modelo, esforco}')
    for tipo, m in (p.get('metricas') or {}).items():
        onde = f'{arquivo}.metricas.{tipo}'
        _tipo(m, dict, onde, 'um objeto {fonte, metrica, min, max, direcao}')
        for k in ('fonte', 'metrica'):
            _texto(m, k, onde)
        for k in ('min', 'max'):
            if k not in m:
                raise ErroEntrada(f'{onde}.{k}', 'campo ausente')
            if isinstance(m[k], bool) or not isinstance(m[k], (int, float)):
                raise ErroEntrada(f'{onde}.{k}', 'esperava número')
        if m['max'] <= m['min']:
            raise ErroEntrada(f'{onde}.max', 'max precisa ser maior que min')
        if m.get('direcao') not in ('maior', 'menor'):
            raise ErroEntrada(f'{onde}.direcao', 'esperava "maior" ou "menor"')
        if 'dias' in m:
            _num(m['dias'], f'{onde}.dias')
    for alias, s in (p.get('fontes') or {}).items():
        onde = f'{arquivo}.fontes.{alias}'
        _tipo(s, dict, onde, 'um objeto {fonte, conexao, conta, ref}')
        _texto(s, 'fonte', onde)
        if 'ref' in s and not (isinstance(s['ref'], str) and s['ref'].startswith('op://')):
            raise ErroEntrada(f'{onde}.ref', 'esperava referência op://cofre/item/campo (nunca o valor)')
    return p


def ler_historico(linhas, arquivo='historico'):
    """JSONL de eventos. Uma linha ruim vira erro com o número da linha e o campo."""
    saida = []
    for n, linha in enumerate(linhas, 1):
        if not linha.strip():
            continue
        onde = f'{arquivo} linha {n}'
        try:
            ev = json.loads(linha)
        except ValueError:
            raise ErroEntrada(onde, 'JSON inválido') from None
        _tipo(ev, dict, onde, 'um objeto por linha')
        if not isinstance(ev.get('evento'), str) or not ev['evento']:
            raise ErroEntrada(f'{onde}.evento', 'identificador ausente ou vazio')
        _data(ev.get('em'), f'{onde}.em')
        if 'aceito' in ev and ev['aceito'] is not None and not isinstance(ev['aceito'], bool):
            raise ErroEntrada(f'{onde}.aceito', 'esperava true ou false')
        consumo = ev.get('consumo', {})
        _tipo(consumo, dict, f'{onde}.consumo', 'um objeto {recurso: consumo}')
        for k, v in consumo.items():
            _num(v, f'{onde}.consumo.{k}')
        saida.append(ev)
    return saida
