#!/usr/bin/env python3
"""Wrapper de statusline do Claude Code (Etapa 2, b). Grava só a projeção de rate_limits em .estado/ e repassa o
mesmo stdin ao comando de statusline que já existia, se houver: `statusline.py -- <comando anterior> [args]`.
Nunca imprime nada próprio e nunca falha por causa da coleta."""
import sys

from coletores import capturar_statusline, repassar


def principal(argv):
    bruto = sys.stdin.buffer.read(8_000_000)
    capturar_statusline(bruto)
    seguinte = argv[argv.index('--')+1:] if '--' in argv else []
    return repassar(bruto, seguinte)


if __name__ == '__main__':
    sys.exit(principal(sys.argv[1:]))
