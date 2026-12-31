"""Faz o papel do Raspberry e do ESP32 com SMCR, para usar a página sem hardware."""
import random
import threading
import time

from .pinos import DAC, DIGITAIS

ATRASO = 0.05


def _pino(nome, pino, tipo, modo, nivel=1, minimo=None, maximo=1):
    return {"nome": nome, "pino": pino, "tipo": tipo, "modo": modo, "xor_logic": 0,
            "tempo_retencao": 0, "nivel_acionamento_min": nivel if minimo is None else minimo,
            "nivel_acionamento_max": maximo, "tempo_min_pulso_ms": 0}


def _acao(origem, destino, acao, on=0, off=0, **extra):
    return {"pino_origem": origem, "numero_acao": 1, "pino_destino": destino, "acao": acao, "tempo_on": on,
            "tempo_off": off, "pino_remoto": 0, "envia_modulo": "", "telegram": False, "assistente": False, **extra}


class Simulador:
    erro_dac = None

    def __init__(self):
        self._trava = threading.RLock()
        self._acionado = {}
        self._pull = {}
        self.presos = {}   # defeito: GPIO do Raspberry -> nível fixo
        self.curtos = []   # defeito: pares de GPIOs do Raspberry encostados
        self._dac = [0, 0, 0, 0]
        self.online = True
        self.fios_soltos = set()   # defeito: GPIOs do ESP32 sem contato
        self.ignora_tempos = False  # defeito: ações usam sempre 500 ms
        self.config = {p["pino"]: p for p in [
            _pino("Sensor de porta", 32, 1, 1), _pino("Botão", 33, 1, 5, nivel=0),
            _pino("Presença", 25, 1, 9), _pino("Entrada no pino de boot", 5, 1, 5, nivel=0),
            _pino("Nível do tanque", 34, 192, 1, minimo=2048, maximo=4095),
            _pino("Temperatura", 35, 192, 1, minimo=2000, maximo=4095),
            _pino("Chave no DAC", 36, 1, 1),
            _pino("Relé 1", 18, 1, 3), _pino("Relé 2", 19, 1, 3, nivel=0), _pino("Buzzer", 23, 1, 3),
            _pino("LED", 22, 1, 3), _pino("Sirene externa", 200, 65534, 0)]}
        self.lista_acoes = [_acao(32, 18, 1), _acao(33, 19, 2, 1000), _acao(34, 23, 3, 500, 700),
                            _acao(25, 22, 4, 800), _acao(35, 200, 65534), _acao(36, 22, 5, 400, 600, telegram=True)]
        self._saidas = {g: int(p["nivel_acionamento_min"] == 0) for g, p in self.config.items() if p["modo"] == 3}
        self._inicio = {}

    def _bruto(self, esp):
        if esp in DAC:
            return 0 if esp in self.fios_soltos else self._dac[DAC[esp]]
        valor = None if esp in self.fios_soltos else self._acionado.get(DIGITAIS[esp])
        return int(self.config[esp]["modo"] == 5) if valor is None else valor

    def _status(self, esp):
        p = self.config[esp]
        if p["tipo"] == 65534:
            return p.get("remoto", 0)
        if p["modo"] == 3:
            return self._saidas[esp] ^ p["xor_logic"]
        if p["tipo"] == 192:
            return self._bruto(esp)
        return int(self._bruto(esp) > 2048 if esp in DAC else self._bruto(esp)) ^ p["xor_logic"]

    def _avancar(self):
        agora = time.monotonic()
        for i, a in enumerate(self.lista_acoes):
            o, d = self.config[a["pino_origem"]], self.config[a["pino_destino"]]
            v = self._status(a["pino_origem"])
            ativo = o["nivel_acionamento_min"] <= v <= o["nivel_acionamento_max"] if o["tipo"] == 192 \
                else v == o["nivel_acionamento_min"]
            if a["acao"] == 65534:
                if not ativo:
                    self._inicio.pop(i, None)
                elif i not in self._inicio:
                    self._inicio[i] = agora
                    d["remoto"] = v
                continue
            desligado = int(d["nivel_acionamento_min"] == 0)
            if not ativo:
                if self._inicio.pop(i, None) is not None:
                    self._saidas[a["pino_destino"]] = desligado
                continue
            t = agora - self._inicio.setdefault(i, agora) - ATRASO
            on, off = (0.5, 0.5) if self.ignora_tempos else (a["tempo_on"] / 1000, a["tempo_off"] / 1000)
            ligada = t >= 0 and {1: True, 2: t >= on, 3: t % ((on + off) or 1) < on, 4: t < on,
                                 5: on <= t < on + off}[a["acao"]]
            self._saidas[a["pino_destino"]] = int(ligada) ^ desligado

    def nivel(self, pi, valor):
        with self._trava:
            self._acionado[pi] = int(valor)

    def soltar(self, pi, pull_up=False):
        with self._trava:
            self._acionado.pop(pi, None)
            self._pull.pop(pi, None)

    def puxar(self, pi, alto):
        with self._trava:
            self._acionado.pop(pi, None)
            self._pull[pi] = int(alto)

    def ler(self, pi):
        with self._trava:
            if pi in self.presos:
                return self.presos[pi]
            if pi in self._acionado:
                return self._acionado[pi]
            if pi in self._pull:
                ligados = [self._acionado[x] for par in self.curtos if pi in par for x in par if x in self._acionado]
                return ligados[0] if ligados else self._pull[pi]
            self._avancar()
            esp = next(e for e, p in DIGITAIS.items() if p == pi)
            return 0 if esp in self.fios_soltos else self._saidas.get(esp, self._acionado.get(pi) or 0)

    def dac(self, canal, valor):
        with self._trava:
            self._dac[canal] = valor

    def fechar(self):
        pass

    def pinos(self, reler=False):
        from .smcr import ErroSmcr
        if not self.online:
            raise ErroSmcr("SMCR simulado fora do ar")
        with self._trava:
            self._avancar()
            resposta = {}
            for esp, cfg in self.config.items():
                valor = self._status(esp)
                if cfg["tipo"] == 192 and valor:
                    valor = min(4095, max(0, valor + random.randint(-25, 25)))
                resposta[esp] = {**{k: v for k, v in cfg.items() if k != "remoto"}, "status_atual": valor}
            return resposta

    def acoes(self):
        return self.lista_acoes

    def acionar_saida(self, esp, valor):
        with self._trava:
            if self.config[esp]["tipo"] == 65534:
                self.config[esp]["remoto"] = valor
            else:
                self._saidas[esp] = valor
