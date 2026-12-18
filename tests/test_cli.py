import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from demo import cenario


class CLI(unittest.TestCase):
    def cli(self,*args):
        return subprocess.run([sys.executable,'planejador.py',*args],capture_output=True,text=True)

    def test_demo(self):
        r=self.cli('demo','--json')
        self.assertEqual(r.returncode,0,r.stderr)
        self.assertTrue(json.loads(r.stdout)['sintetico'])

    def test_replay(self):
        d=cenario()
        with tempfile.TemporaryDirectory() as folder:
            paths=[]
            for k in ['inv','perfil','bench']:
                p=Path(folder)/k
                p.write_text(json.dumps(d[k]))
                paths.append(p)
            args=['planejar','exemplos/projeto.md','--inventario',paths[0],'--perfil',paths[1],
                  '--benchmarks',paths[2],'--em',d['instante'],'--json']
            self.assertNotEqual(self.cli(*args).returncode,0)
            r=self.cli(*args,'--offline')
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(json.loads(r.stdout)['atendidas'],4)

    def test_sem_credenciais(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'plano.md'
            p.write_text('- [ ] A: Testar | senha: NAO_MOSTRAR')
            r=self.cli('mapa',p)
            self.assertNotIn('NAO_MOSTRAR',r.stdout+r.stderr)

    def test_indisponivel(self):
        r=self.cli('inventario','--banco','nao-existe','--offline')
        self.assertNotEqual(r.returncode,0)
        self.assertNotIn('Traceback',r.stderr)
