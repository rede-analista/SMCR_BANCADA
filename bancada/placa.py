"""Conversa com o ESP32 pelo USB, usando a biblioteca do esptool (4.x)."""
import time
import zlib

from .gravacao import ErroGravacao

CONVERSORES = {0x10C4, 0x1A86, 0x0403}  # CP210x, CH340 e FTDI


def achar_porta():
    from serial.tools.list_ports import comports
    portas = [p.device for p in comports() if p.vid in CONVERSORES]
    if len(portas) != 1:
        achadas = ", ".join(portas) or "nenhuma"
        raise ErroGravacao(f"Informe a porta com --porta (encontradas: {achadas})")
    return portas[0]


class Placa:
    def __init__(self, porta, velocidade=460800):
        try:
            from esptool.cmds import detect_chip
        except ImportError:
            raise ErroGravacao("esptool não instalado: sudo apt install esptool") from None
        rom = detect_chip(porta, 115200)
        self.serial = rom._port
        try:
            if rom.CHIP_NAME != "ESP32":
                raise ErroGravacao(f"A placa é {rom.CHIP_NAME}, e o SMCR usa ESP32")
            self._esp = rom.run_stub()
            self._esp.change_baud(velocidade)
        except BaseException:
            self.serial.close()
            raise

    def ler(self, inicio, tamanho):
        return self._esp.read_flash(inicio, tamanho)

    def md5(self, inicio, tamanho):
        return self._esp.flash_md5sum(inicio, tamanho)

    def apagar(self, inicio, tamanho):
        self._esp.erase_region(inicio, tamanho)

    def escrever(self, inicio, dados):
        comprimido = zlib.compress(dados, 9)
        bloco = self._esp.FLASH_WRITE_SIZE
        self._esp.flash_defl_begin(len(dados), len(comprimido), inicio)
        for n, pos in enumerate(range(0, len(comprimido), bloco)):
            self._esp.flash_defl_block(comprimido[pos:pos + bloco], n, timeout=60)
        # O stub confirma antes de terminar: esta leitura espera a última escrita acabar
        self._esp.read_reg(self._esp.CHIP_DETECT_MAGIC_REG_ADDR, timeout=60)

    def reiniciar(self):
        self.serial.baudrate = 115200
        self.serial.reset_input_buffer()
        self._esp.hard_reset()

    def ouvir(self, segundos):
        self.serial.timeout = 0.2
        fim, log = time.monotonic() + segundos, b""
        while time.monotonic() < fim:
            log += self.serial.read(4096)
        return log.decode("utf-8", "replace")

    def fechar(self):
        self.serial.close()
