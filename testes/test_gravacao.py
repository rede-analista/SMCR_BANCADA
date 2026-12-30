import argparse
import hashlib
import io
import os
import struct
import tempfile
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from bancada import gravar
from bancada.config import Config
from bancada.controlador import Controlador, ErroComando
from bancada.gravacao import (ErroGravacao, Gravador, arquivo_irmao, avaliar_boot, esperar_rede,
                              ler_firmware, ler_tabela)
from bancada.simulador import Simulador
from bancada.smcr import ErroSmcr
from bancada.web import criar_app

PADRAO = [("nvs", 1, 2, 0x9000, 0x5000), ("otadata", 1, 0, 0xE000, 0x2000),
          ("app0", 0, 0x10, 0x10000, 0x140000), ("app1", 0, 0x11, 0x150000, 0x140000),
          ("spiffs", 1, 0x82, 0x290000, 0x160000), ("coredump", 1, 3, 0x3F0000, 0x10000)]
BOOT_BOM = "ets Jul 29 2019\r\nrst:0x1 (POWERON_RESET),boot:0x13\r\nentry 0x400805e4\r\n"


def tabela(itens=PADRAO):
    b = b"".join(b"\xaa\x50" + struct.pack("<BBII", t, s, i, n) + nome.encode().ljust(16, b"\0") + bytes(4)
                 for nome, t, s, i, n in itens)
    return (b + b"\xeb\xeb" + b"\xff" * 14 + hashlib.md5(b).digest()).ljust(0xC00, b"\xff")


def imagem(tamanho=5000, app=True, chip=0):
    b = bytearray(tamanho)
    b[0], b[23] = 0xE9, 1
    struct.pack_into("<H", b, 12, chip)
    if app:
        struct.pack_into("<I", b, 32, 0xABCD5432)
    b[200:206] = b"2.3.67"
    return bytes(b) + hashlib.sha256(b).digest()


class PlacaFalsa:
    """Flash de 4 MB em memória, com apagamento por setor como na real."""

    def __init__(self, tab=None):
        self.flash = bytearray(os.urandom(0x400000))
        self.flash[0x8000:0x8C00] = tabela() if tab is None else tab
        self.log, self.reinicios, self.fechada, self.corromper = BOOT_BOM, 0, False, False

    def ler(self, i, n):
        return bytes(self.flash[i:i + n])

    def md5(self, i, n):
        return hashlib.md5(self.flash[i:i + n]).hexdigest()

    def apagar(self, i, n):
        assert i % 4096 == n % 4096 == 0
        self.flash[i:i + n] = b"\xff" * n

    def escrever(self, i, d):
        self.apagar(i, -(-len(d) // 4096) * 4096)
        self.flash[i:i + len(d)] = d
        if self.corromper:
            self.flash[i + 10] ^= 1

    def reiniciar(self):
        self.reinicios += 1

    def ouvir(self, _):
        return self.log

    def fechar(self):
        self.fechada = True


class TesteGravador(unittest.TestCase):
    def setUp(self):
        self.p = PlacaFalsa()
        self.g = Gravador(self.p, avisar=lambda *_: None)

    def test_grava_so_programa(self):
        antes, fw = bytes(self.p.flash), imagem()
        self.g.gravar(fw, tabela())
        f = self.p.flash
        self.assertEqual(f[0x10000:0x10000 + len(fw)], fw)
        self.assertEqual(f[0xE000:0x10000], b"\xff" * 0x2000)
        self.assertEqual(f[:0xE000], antes[:0xE000])
        self.assertEqual(f[0x12000:], antes[0x12000:])

    def test_conferir_nao_grava(self):
        antes = bytes(self.p.flash)
        self.g.gravar(imagem(), tabela(), so_conferir=True)
        self.assertEqual(self.p.flash, antes)

    def test_autorizar_bloqueia_o_resto(self):
        self.g.gravar(imagem(), so_conferir=True)
        for i, n in ((0x290000, 1), (0x9000, 0x1000), (0x14F000, 0x1001), (0, 0x400000), (0x8000, 1),
                     (0x150000, 1), (0xDFFF, 2), (0x10000, 0)):
            with self.assertRaises(ErroGravacao):
                self.g._escrever(i, bytes(n), "x")

    def recusa(self, *a, **k):
        antes = bytes(self.p.flash)
        with self.assertRaises(ErroGravacao):
            self.g.gravar(*a, **k)
        self.assertEqual(self.p.flash, antes)

    def test_recusas(self):
        self.recusa(imagem(0x140000))
        outra = [*PADRAO]
        outra[4] = ("spiffs", 1, 0x82, 0x290000, 0x150000)
        self.recusa(imagem(), tabela(outra))
        self.recusa(imagem(), tabela(), imagem(app=False), inicial=True)
        self.p.flash[0x8000:0x8C00] = b"\xff" * 0xC00
        self.recusa(imagem())
        sobreposta = [*PADRAO]
        sobreposta[4] = ("spiffs", 1, 0x82, 0x140000, 0x1000)
        self.p.flash[0x8000:0x8C00] = tabela(sobreposta)
        self.recusa(imagem())
        self.p.flash[0x8005] ^= 1
        self.recusa(imagem())

    def test_inicial_em_placa_vazia(self):
        self.p.flash[0x8000:0x8C00] = b"\xff" * 0xC00
        antes = bytes(self.p.flash)
        fw, bl = imagem(), imagem(3000, app=False)
        self.g.gravar(fw, tabela(), bl, inicial=True)
        self.assertEqual(self.p.flash[0x1000:0x1000 + len(bl)], bl)
        self.assertEqual(len(ler_tabela(self.p.ler(0x8000, 0xC00))), 6)
        self.assertEqual(self.p.flash[0x9000:0xE000], antes[0x9000:0xE000])
        self.assertEqual(self.p.flash[0x290000:], antes[0x290000:])

    def test_detecta_gravacao_ruim(self):
        self.p.corromper = True
        with self.assertRaises(ErroGravacao):
            self.g.gravar(imagem())


class TesteArquivos(unittest.TestCase):
    def test_validacao(self):
        with tempfile.TemporaryDirectory() as d:
            c = os.path.join(d, "X_firmware.bin")

            def grava(b):
                with open(c, "wb") as f:
                    f.write(b)
            grava(imagem())
            self.assertEqual(ler_firmware(c), imagem())
            for ruim in (b"", b"x" * 100, imagem(app=False), imagem(chip=9), imagem()[:-1]):
                grava(ruim)
                with self.assertRaises(ErroGravacao):
                    ler_firmware(c)
            grava(imagem())
            with open(os.path.join(d, "checksums.sha256"), "w") as f:
                f.write("0" * 64 + "  X_firmware.bin\n")
            with self.assertRaises(ErroGravacao):
                ler_firmware(c)

    def test_irmaos(self):
        self.assertEqual(arquivo_irmao("a/S_v1_firmware.bin", "partitions"), "a/S_v1_partitions.bin")
        self.assertEqual(arquivo_irmao("firmware.bin", "bootloader"), "bootloader.bin")
        with self.assertRaises(ErroGravacao):
            arquivo_irmao("littlefs.bin", "bootloader")


class TesteBoot(unittest.TestCase):
    def test_log(self):
        self.assertEqual(avaliar_boot(BOOT_BOM), [])
        self.assertTrue(avaliar_boot(""))
        self.assertTrue(avaliar_boot(BOOT_BOM * 2))
        self.assertTrue(avaliar_boot(BOOT_BOM + "Guru Meditation Error"))

    def test_rede(self):
        smcr = mock.Mock()
        agora = time.monotonic()
        smcr.saude.side_effect = [ErroSmcr("fora"), {"versao": "2.3.67", "uptime": 500}]
        self.assertEqual(esperar_rede(smcr, imagem(), agora, pausa=0), "2.3.67")
        smcr.saude.side_effect = [{"versao": "9.9.9", "uptime": 500}]
        with self.assertRaises(ErroGravacao):
            esperar_rede(smcr, imagem(), agora, pausa=0)
        smcr.saude.side_effect = None
        smcr.saude.return_value = {"versao": "2.3.67", "uptime": 9_000_000}
        with self.assertRaisesRegex(ErroGravacao, "smcr.url"):
            esperar_rede(smcr, imagem(), time.monotonic(), limite=0.05, pausa=0.01)


class TesteFluxo(unittest.TestCase):
    def rodar(self, placa, **k):
        with tempfile.TemporaryDirectory() as d:
            for nome, b in (("firmware", imagem()), ("partitions", tabela()), ("bootloader", imagem(app=False))):
                with open(os.path.join(d, nome + ".bin"), "wb") as f:
                    f.write(b)
            args = argparse.Namespace(firmware=os.path.join(d, "firmware.bin"), inicial=False,
                                      conferir=False, segundos=0)
            vars(args).update(k)
            with redirect_stdout(io.StringIO()) as saida:
                gravar.executar(args, Config(web_porta=1), lambda: placa)
            return saida.getvalue()

    def test_completo(self):
        p = PlacaFalsa()
        saida = self.rodar(p)
        self.assertIn("spiffs intacta", saida)
        self.assertIn("nvs intacta", saida)
        self.assertTrue(p.fechada and p.reinicios == 1)

    def test_pane_reprova_e_erro_reinicia(self):
        p = PlacaFalsa()
        p.log += "Guru Meditation Error"
        with self.assertRaises(ErroGravacao):
            self.rodar(p)
        p = PlacaFalsa(b"\xff" * 0xC00)
        with self.assertRaises(ErroGravacao):
            self.rodar(p)
        self.assertTrue(p.fechada and p.reinicios == 1)


class TesteBloqueio(unittest.TestCase):
    def test_solta_e_bloqueia(self):
        sim = Simulador()
        c = Controlador(sim, sim)
        c.atualizar_smcr()
        c.comandar(32, "alto")
        cli = criar_app(c).test_client()
        self.assertEqual(cli.post("/api/bloqueio", json={"ativo": "sim"}).status_code, 400)
        self.assertTrue(cli.post("/api/bloqueio", json={"ativo": True}).json["bloqueado"])
        self.assertEqual(sim._acionado, {})
        with self.assertRaises(ErroComando):
            c.comandar(32, "alto")
        cli.post("/api/bloqueio", json={"ativo": False})
        c.comandar(32, "alto")


if __name__ == "__main__":
    unittest.main()
