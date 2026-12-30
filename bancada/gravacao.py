"""Regras da gravação: confere os arquivos, a tabela de partições e o que pode ser escrito.

Nada aqui apaga a flash inteira. Toda escrita passa por Gravador._autorizar, que só aceita
as áreas do programa; LittleFS e NVS (páginas, configuração e Wi-Fi) ficam de fora.
"""
import hashlib
import os
import re
import struct
import time
from dataclasses import dataclass

SETOR = 0x1000
END_BOOTLOADER, END_TABELA, TAM_TABELA = 0x1000, 0x8000, 0xC00
APP, DADOS = 0, 1
OTA_0, SUB_OTADATA = 0x10, 0x00
SUB_ARQUIVOS = (0x81, 0x82, 0x83)  # FAT, SPIFFS (usada pelo LittleFS no Arduino) e LittleFS

PANES = ("Guru Meditation", "abort() was called", "Brownout detector", "invalid header",
         "flash read err", "csum err", "No bootable app", "Stack canary", "assert failed")


class ErroGravacao(Exception):
    pass


@dataclass(frozen=True)
class Particao:
    nome: str
    tipo: int
    subtipo: int
    inicio: int
    tamanho: int

    @property
    def fim(self):
        return self.inicio + self.tamanho


def ler_tabela(dados):
    """Interpreta a tabela de partições e confere o MD5. Devolve [] se a área estiver vazia."""
    if dados[:32] == b"\xff" * 32:
        return []
    particoes = []
    for pos in range(0, len(dados) - 31, 32):
        item = dados[pos:pos + 32]
        if item[:2] == b"\xaa\x50":
            tipo, sub, inicio, tamanho = struct.unpack("<BBII", item[2:12])
            nome = item[12:28].split(b"\0")[0].decode("ascii", "replace")
            particoes.append(Particao(nome, tipo, sub, inicio, tamanho))
        elif item[:2] == b"\xeb\xeb":
            if hashlib.md5(dados[:pos]).digest() != item[16:]:
                raise ErroGravacao("Tabela de partições corrompida (MD5 não confere)")
            return particoes
        else:
            break
    raise ErroGravacao("Tabela de partições inválida")


def achar(particoes, tipo, *subtipos):
    return next((p for p in particoes if p.tipo == tipo and p.subtipo in subtipos), None)


def _ler(caminho):
    try:
        with open(caminho, "rb") as f:
            return f.read()
    except OSError as e:
        raise ErroGravacao(f"Não foi possível ler {caminho}: {e.strerror}") from None


def _conferir_soma(caminho, dados):
    lista = os.path.join(os.path.dirname(os.path.abspath(caminho)), "checksums.sha256")
    if not os.path.exists(lista):
        return
    for linha in _ler(lista).decode("utf-8", "replace").splitlines():
        partes = linha.split()
        if len(partes) == 2 and partes[1].lstrip("*") == os.path.basename(caminho):
            if partes[0] != hashlib.sha256(dados).hexdigest():
                raise ErroGravacao(f"{caminho} não confere com checksums.sha256")
            return


def _imagem_esp32(caminho):
    dados = _ler(caminho)
    if len(dados) < 64 or dados[0] != 0xE9:
        raise ErroGravacao(f"{caminho} não é uma imagem de ESP32")
    if struct.unpack_from("<H", dados, 12)[0] != 0:
        raise ErroGravacao(f"{caminho} é de outro modelo de ESP32")
    _conferir_soma(caminho, dados)
    return dados


def ler_firmware(caminho):
    dados = _imagem_esp32(caminho)
    if struct.unpack_from("<I", dados, 32)[0] != 0xABCD5432:
        raise ErroGravacao(f"{caminho} não é um aplicativo (seria o bootloader?)")
    if dados[23] == 1 and hashlib.sha256(dados[:-32]).digest() != dados[-32:]:
        raise ErroGravacao(f"{caminho} está corrompido ou incompleto")
    return dados


def arquivo_irmao(firmware, parte):
    """SMCR_v1_firmware.bin -> SMCR_v1_bootloader.bin; firmware.bin -> bootloader.bin"""
    pasta, nome = os.path.split(firmware)
    if not nome.endswith("firmware.bin"):
        raise ErroGravacao("O nome do arquivo deve terminar em firmware.bin")
    return os.path.join(pasta, nome[:-len("firmware.bin")] + parte + ".bin")


class Gravador:
    def __init__(self, placa, avisar=print):
        self.placa, self.avisar = placa, avisar
        self._permitidas = []

    def _autorizar(self, inicio, tamanho):
        # A flash é apagada em setores de 4 KB: vale a área arredondada
        ini, fim = inicio // SETOR * SETOR, -(-(inicio + tamanho) // SETOR) * SETOR
        if tamanho <= 0 or not any(a <= ini and fim <= b for a, b in self._permitidas):
            raise ErroGravacao(f"Escrita bloqueada em 0x{ini:x}-0x{fim:x}: fora da área do programa")

    def _escrever(self, inicio, dados, nome):
        self._autorizar(inicio, len(dados))
        self.avisar(f"Gravando {nome} em 0x{inicio:x} ({len(dados) // 1024} KB)")
        self.placa.escrever(inicio, dados)
        if self.placa.md5(inicio, len(dados)) != hashlib.md5(dados).hexdigest():
            raise ErroGravacao(f"{nome}: o conteúdo gravado não confere")

    def _apagar(self, p):
        self._autorizar(p.inicio, p.tamanho)
        self.placa.apagar(p.inicio, p.tamanho)

    def _destinos(self, particoes, firmware):
        app = achar(particoes, APP, OTA_0)
        otadata = achar(particoes, DADOS, SUB_OTADATA)
        if not app or not otadata:
            raise ErroGravacao("A tabela de partições não tem app0 e otadata")
        if len(firmware) > app.tamanho:
            raise ErroGravacao(f"O firmware ({len(firmware)} bytes) não cabe em {app.nome} ({app.tamanho} bytes)")
        self._permitidas = [(app.inicio, app.fim), (otadata.inicio, otadata.fim)]
        for p in particoes:
            if p not in (app, otadata) and any(p.inicio < b and a < p.fim for a, b in self._permitidas):
                raise ErroGravacao(f"A partição {p.nome} está sobreposta à área do programa")
        return app, otadata

    def gravar(self, firmware, tabela_nova=None, bootloader=None, inicial=False, so_conferir=False):
        atual = self.placa.ler(END_TABELA, TAM_TABELA)
        if inicial:
            return self._gravar_inicial(atual, firmware, tabela_nova, bootloader, so_conferir)
        particoes = ler_tabela(atual)
        if not particoes:
            raise ErroGravacao("ESP32 sem tabela de partições: use --inicial")
        if tabela_nova is not None and ler_tabela(tabela_nova.ljust(TAM_TABELA, b"\xff")) != particoes:
            raise ErroGravacao("A tabela de partições do ESP32 é diferente da usada nesta versão. Nada foi gravado.")
        app, otadata = self._destinos(particoes, firmware)
        protegidas = [p for p in particoes if p.tipo == DADOS and
                      (p.subtipo in SUB_ARQUIVOS or p.nome == "nvs")]
        self._plano(app, protegidas)
        if so_conferir:
            return
        antes = {p: self.placa.md5(p.inicio, p.tamanho) for p in protegidas}
        self._escrever(app.inicio, firmware, "firmware")
        # Sem otadata o ESP32 inicia pelo app0, mesmo que o último OTA tenha ficado no app1
        self._apagar(otadata)
        for p, soma in antes.items():
            if self.placa.md5(p.inicio, p.tamanho) != soma:
                raise ErroGravacao(f"ATENÇÃO: a partição {p.nome} mudou durante a gravação")
            self.avisar(f"Partição {p.nome} intacta (MD5 igual antes e depois)")

    def _gravar_inicial(self, atual, firmware, tabela_nova, bootloader, so_conferir):
        if tabela_nova is None or bootloader is None:
            raise ErroGravacao("A gravação inicial precisa do bootloader e da tabela de partições")
        try:
            existentes = ler_tabela(atual)
        except ErroGravacao:
            existentes = []
        arquivos = achar(existentes, DADOS, *SUB_ARQUIVOS)
        if arquivos:
            raise ErroGravacao(f"O ESP32 já tem a partição de arquivos {arquivos.nome}: "
                               "grave sem --inicial para preservá-la")
        particoes = ler_tabela(tabela_nova.ljust(TAM_TABELA, b"\xff"))
        app, otadata = self._destinos(particoes, firmware)
        self._permitidas += [(END_BOOTLOADER, END_TABELA), (END_TABELA, END_TABELA + SETOR)]
        self._plano(app, [], "bootloader, tabela de partições e ")
        if so_conferir:
            return
        self._escrever(END_BOOTLOADER, bootloader, "bootloader")
        self._escrever(END_TABELA, tabela_nova, "tabela de partições")
        self._escrever(app.inicio, firmware, "firmware")
        self._apagar(otadata)

    def _plano(self, app, protegidas, extra=""):
        self.avisar(f"Será gravado: {extra}{app.nome} (0x{app.inicio:x})")
        for p in protegidas:
            self.avisar(f"Protegida: {p.nome} (0x{p.inicio:x}-0x{p.fim:x})")


def avaliar_boot(log):
    """Analisa o que saiu na serial depois do reset. Devolve a lista de problemas."""
    problemas = [p for p in PANES if p in log]
    partidas = len(re.findall(r"rst:0x", log))
    if partidas == 0:
        problemas.append("o ESP32 não deu sinal na serial")
    elif partidas > 1:
        problemas.append(f"o ESP32 reiniciou {partidas - 1} vez(es) sozinho")
    return problemas


def esperar_rede(smcr, firmware, inicio, limite=60, pausa=1):
    """Espera o SMCR responder e confere se é mesmo a placa e a versão recém-gravadas."""
    from .smcr import ErroSmcr
    ultimo = "sem resposta"
    while time.monotonic() - inicio < limite:
        try:
            s = smcr.saude()
            if s["uptime"] / 1000 > time.monotonic() - inicio + 3:
                ultimo = "quem respondeu não foi reiniciado agora: confira smcr.url"
            elif not s["versao"] or s["versao"].encode() not in firmware:
                raise ErroGravacao(f"O SMCR informa a versão {s['versao']}, que não é a do arquivo gravado")
            else:
                return s["versao"]
        except ErroSmcr as e:
            ultimo = str(e)
        time.sleep(pausa)
    raise ErroGravacao(f"O SMCR não abriu na rede em {limite} s ({ultimo})")
