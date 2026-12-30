"""Faz o papel do Raspberry e do ESP32 com SMCR, para usar a página sem hardware."""
import random
import threading
import time

from .pinos import DAC, DIGITAIS


def _pino(nome, pino, tipo, modo, nivel=1, minimo=None, maximo=1):
    return {"nome": nome, "pino": pino, "tipo": tipo, "modo": modo, "xor_logic": 0,
            "nivel_acionamento_min": nivel if minimo is None else minimo,
            "nivel_acionamento_max": maximo, "tempo_min_pulso_ms": 0, "status_atual": 0}


class Simulador:
    """Ações: 32 liga 18 (120 ms), 33 em baixo liga 19 (300 ms), 34 acima de 2048 liga 23 (50 ms)."""

    erro_dac = None

    def __init__(self):
        self._trava = threading.RLock()
        self._acionado = {}
        self._dac = [0, 0, 0, 0]
        self.online = True
        self.config = {p["pino"]: p for p in [
            _pino("Sensor de porta", 32, 1, 1), _pino("Botão", 33, 1, 5, nivel=0),
            _pino("Presença", 25, 1, 9), _pino("Entrada no pino de boot", 5, 1, 5, nivel=0),
            _pino("Nível do tanque", 34, 192, 1, minimo=2048, maximo=4095),
            _pino("Temperatura", 35, 192, 1, minimo=2000, maximo=4095),
            _pino("Chave no DAC", 36, 1, 1),
            _pino("Relé 1", 18, 1, 3), _pino("Relé 2", 19, 1, 3), _pino("Buzzer", 23, 1, 3)]}
        self._saidas = {18: 0, 19: 0, 23: 0}
        self._pendentes = {}
        self._regras = [(18, 0.12, lambda: self._entrada(32) == 1),
                        (19, 0.30, lambda: self._entrada(33) == 0),
                        (23, 0.05, lambda: self._dac[DAC[34]] > 2048)]

    def _entrada(self, esp):
        if esp in DAC:
            return int(self._dac[DAC[esp]] > 2048)
        valor = self._acionado.get(DIGITAIS[esp])
        return int(self.config[esp]["modo"] == 5) if valor is None else valor

    def _avancar(self):
        agora = time.monotonic()
        for saida, atraso, regra in self._regras:
            alvo = int(regra())
            if alvo == self._saidas[saida]:
                self._pendentes.pop(saida, None)
            elif agora - self._pendentes.setdefault(saida, agora) >= atraso:
                self._saidas[saida] = alvo
                del self._pendentes[saida]

    def nivel(self, pi, valor):
        with self._trava:
            self._acionado[pi] = int(valor)

    def soltar(self, pi, pull_up=False):
        with self._trava:
            self._acionado.pop(pi, None)

    def ler(self, pi):
        with self._trava:
            self._avancar()
            esp = next(e for e, p in DIGITAIS.items() if p == pi)
            return self._saidas.get(esp, self._acionado.get(pi) or 0)

    def dac(self, canal, valor):
        with self._trava:
            self._dac[canal] = valor

    def fechar(self):
        pass

    def pinos(self):
        from .smcr import ErroSmcr
        if not self.online:
            raise ErroSmcr("SMCR simulado fora do ar")
        with self._trava:
            self._avancar()
            resposta = {}
            for esp, cfg in self.config.items():
                if cfg["tipo"] == 192:
                    bruto = self._dac[DAC[esp]]
                    valor = min(4095, max(0, bruto + random.randint(-25, 25))) if bruto else 0
                elif esp in self._saidas:
                    valor = self._saidas[esp]
                else:
                    valor = self._entrada(esp)
                resposta[esp] = {**cfg, "status_atual": valor}
            return resposta
