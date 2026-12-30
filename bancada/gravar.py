"""Grava o firmware SMCR no ESP32 pelo USB e confere se ele iniciou."""
import argparse
import os
import sys
import time

import requests

from .config import ErroConfig, carregar
from .gravacao import (ErroGravacao, Gravador, arquivo_irmao, avaliar_boot, esperar_rede,
                       ler_firmware, _imagem_esp32, _ler)
from .smcr import ClienteSmcr


class Bancada:
    """Se a página estiver rodando, solta os pinos e bloqueia os comandos durante a gravação."""

    def __init__(self, cfg):
        host = "127.0.0.1" if cfg.web_host in ("0.0.0.0", "localhost") else cfg.web_host
        self._url = f"http://{f'[{host}]' if ':' in host else host}:{cfg.web_porta}/api/bloqueio"
        self._auth = (cfg.web_usuario, cfg.web_senha) if cfg.web_senha else None
        self._ativa = False

    def __enter__(self):
        try:
            r = requests.post(self._url, json={"ativo": True}, auth=self._auth, timeout=5)
        except requests.ConnectionError:
            return self
        except requests.RequestException as e:
            raise ErroGravacao(f"A página da bancada não respondeu ({type(e).__name__})") from None
        if r.status_code != 200:
            raise ErroGravacao(f"A página da bancada recusou o bloqueio (HTTP {r.status_code})")
        self._ativa = True
        print("Pinos da bancada soltos e bloqueados")
        return self

    def __exit__(self, *_):
        if self._ativa:
            try:
                requests.post(self._url, json={"ativo": False}, auth=self._auth, timeout=5)
            except requests.RequestException:
                print("Aviso: não foi possível desbloquear a página; ela desbloqueia sozinha em 5 minutos")


def executar(args, cfg, criar_placa):
    firmware = ler_firmware(args.firmware)
    caminho_tabela = arquivo_irmao(args.firmware, "partitions")
    tabela = _ler(caminho_tabela) if args.inicial or os.path.exists(caminho_tabela) else None
    bootloader = _imagem_esp32(arquivo_irmao(args.firmware, "bootloader")) if args.inicial else None
    with Bancada(cfg):
        placa = criar_placa()
        try:
            try:
                Gravador(placa).gravar(firmware, tabela, bootloader, args.inicial, args.conferir)
            finally:
                placa.reiniciar()
                inicio = time.monotonic()
            if args.conferir:
                print("Só conferência: nada foi gravado")
                return
            log = placa.ouvir(args.segundos)
        finally:
            placa.fechar()
        problemas = avaliar_boot(log)
        if problemas:
            print("--- serial ---", log[-3000:], "--------------", sep="\n")
            raise ErroGravacao("Falha na inicialização: " + "; ".join(problemas))
        print("ESP32 iniciou sem panes na serial")
        if args.inicial:
            print("Primeira gravação: configure o Wi-Fi e envie as páginas do SMCR pelo modo AP")
        elif not cfg.smcr_url:
            print("smcr.url não configurado: a resposta pela rede não foi conferida")
        else:
            versao = esperar_rede(ClienteSmcr(cfg.smcr_url), firmware, inicio)
            print(f"SMCR respondeu na rede com a versão {versao}")


def main(argv=None):
    p = argparse.ArgumentParser(prog="bancada.gravar", description=__doc__)
    p.add_argument("firmware", help="arquivo terminado em firmware.bin")
    p.add_argument("--porta", help="porta USB; sem ela, procura sozinho")
    p.add_argument("--conferir", action="store_true", help="mostra o que seria gravado, sem gravar")
    p.add_argument("--inicial", action="store_true", help="ESP32 novo: grava também bootloader e partições")
    p.add_argument("--segundos", type=int, default=10, help="tempo ouvindo a serial após o reset")
    p.add_argument("--config", default="config.json")
    args = p.parse_args(argv)
    try:
        cfg = carregar(args.config)
        from .placa import Placa, achar_porta
        executar(args, cfg, lambda: Placa(args.porta or achar_porta()))
    except (ErroGravacao, ErroConfig) as e:
        print(f"REPROVADO: {e}", file=sys.stderr)
        return 1
    except (RuntimeError, OSError) as e:  # erros do esptool e da porta serial
        print(f"REPROVADO: falha na comunicação com o ESP32: {e}", file=sys.stderr)
        return 1
    print("OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
