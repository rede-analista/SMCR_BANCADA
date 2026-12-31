import argparse
import logging
import logging.handlers
import signal
import sys

from .config import ErroConfig, carregar
from .controlador import Controlador
from .web import criar_app

ARQUIVO_LOG = "bancada.log"


def main():
    p = argparse.ArgumentParser(prog="bancada", description="Bancada de testes do SMCR")
    p.add_argument("--simulado", action="store_true", help="roda sem Raspberry e sem ESP32")
    p.add_argument("--config", default="config.json")
    p.add_argument("--porta", type=int)
    args = p.parse_args()
    try:
        cfg = carregar(args.config)
        cfg.validar()
    except ErroConfig as e:
        sys.exit(f"Erro: {e}")
    if args.simulado:
        from .simulador import Simulador
        hardware = smcr = Simulador()
    else:
        from .smcr import ClienteSmcr
        try:
            from .hardware import Raspberry
            hardware = Raspberry()
        except Exception as e:
            sys.exit(f"Erro ao abrir os GPIOs: {e}\nFora do Raspberry, use --simulado.")
        smcr = ClienteSmcr(cfg.smcr_url, cfg.smcr_usuario, cfg.smcr_senha)
    registro = logging.getLogger("bancada.registro")
    registro.setLevel(logging.INFO)
    registro.propagate = False
    arquivo = logging.handlers.RotatingFileHandler(ARQUIVO_LOG, maxBytes=1_000_000, backupCount=5, encoding="utf-8")
    arquivo.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%Y-%m-%d %H:%M:%S"))
    registro.addHandler(arquivo)
    controlador = Controlador(hardware, smcr, cfg.tolerancia)
    controlador.iniciar()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    logging.getLogger("werkzeug").setLevel(logging.WARNING)
    porta = args.porta or cfg.web_porta
    print(f"Bancada em http://{cfg.web_host}:{porta}" + (" (modo simulado)" if args.simulado else ""), flush=True)
    try:
        criar_app(controlador, cfg.web_usuario, cfg.web_senha, args.simulado, ARQUIVO_LOG).run(cfg.web_host, porta, threaded=True)
    finally:
        controlador.encerrar()


if __name__ == "__main__":
    main()
