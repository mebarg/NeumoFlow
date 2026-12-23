"""Read MiniSpir calibration/IN87 without moving the syringe or writing the device."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.devices.mir import MiniSpirDriver
from app.devices.mir_conditions import read_conditions


# Función: Lee las condiciones del MiniSpir y crea un informe nuevo sin sobrescribir uno existente.
def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    log=args.output.with_suffix('.usb.jsonl')
    # Exclusive creation before USB access prevents accidental overwrites.
    with args.output.open('x',encoding='utf-8') as output:
        driver=MiniSpirDriver(record_path=log)
        try:
            driver.open()
            driver.prepare(lambda _:None)
            result=read_conditions(driver)
            json.dump(result,output,ensure_ascii=False,indent=2)
            print(json.dumps(result,ensure_ascii=False,indent=2))
        finally:
            driver.close()

if __name__=='__main__':main()
