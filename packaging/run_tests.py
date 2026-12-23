"""Run all test modules in fresh processes, releasing Qt/native resources.

Summary layout cases also need separate processes: repeated hidden desktop
hosts can crash Qt's icon callbacks on PySide6 6.11. No case is retried or
ignored after a failure; the build fails if any child fails.
"""
import argparse
import ast
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent


# Función: Separa módulos y casos de gráficos en procesos distintos para aislar los recursos de Qt.
def commands(pattern='test_*.py'):
    for path in sorted((ROOT/'tests').glob(pattern)):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        cases = [node.name for node in ast.walk(tree)
                 if isinstance(node,ast.FunctionDef) and node.name.startswith('test_')]
        # test_support.py contains shared helpers, not executable test cases.
        if not cases:
            continue
        base = [sys.executable,'-u','-m','unittest','discover','-s','tests','-p',path.name,'-v']
        if path.name=='test_summary_charts.py':
            for case in sorted(cases):
                yield [*base,'-k',case]
        else:
            yield base


# Función: Ejecuta todas las pruebas seleccionadas y devuelve un fallo si algún proceso no termina bien.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pattern',default='test_*.py')
    args = parser.parse_args()
    tasks = list(commands(args.pattern))
    if not tasks:
        parser.error('No se encontraron pruebas para el patrón indicado.')
    failed = []
    for index,command in enumerate(tasks,1):
        label = command[command.index('-p')+1]
        if '-k' in command:
            label += '::'+command[-1]
        print(f'[{index}/{len(tasks)}] {label}',flush=True)
        result = subprocess.run(command,cwd=ROOT)
        if result.returncode:
            failed.append((label,result.returncode))
    if failed:
        for label,code in failed:
            print(f'FALLO: {label} (código {code})',file=sys.stderr)
        return 1
    print(f'Comprobaciones terminadas: {len(tasks)} procesos sin fallos.',flush=True)
    return 0


if __name__=='__main__':
    sys.exit(main())
