"""Teste dos pinos do Raspberry sem o ESP32: cada pino é acionado e relido por ele mesmo."""
from .autoteste import PONTOS_ANALOGICOS, AutoTeste, Interrompido
from .pinos import DAC, DIGITAIS, MAXIMO, VREF

ACOMODAR = 0.02


class TestePinos(AutoTeste):
    def __init__(self, controlador, ms=300):
        super().__init__(controlador)
        self.segurar = ms / 1000

    def _verificar(self):
        if self._cancelado.is_set():
            raise Interrompido("cancelado")
        if not self.c.avulso:
            raise Interrompido("o modo sem ESP32 foi desligado")

    def _puxar_todos(self, alto):
        for pi in DIGITAIS.values():
            self.c.hw_avulso("puxar", pi, alto)
        self._dormir(ACOMODAR)
        return {esp: self.c.hw_avulso("ler", pi) for esp, pi in DIGITAIS.items()}

    def _executar(self):
        self.total = len(DIGITAIS) + len(DAC)
        self.atual = "Pinos em repouso"
        # Só aciona pino livre: forçar um que está em curto pode danificar o Raspberry
        em_baixo, em_alto = self._puxar_todos(False), self._puxar_todos(True)
        for esp, pi in DIGITAIS.items():
            alvo = self.atual = f"Raspberry GPIO{pi} (ESP32 GPIO{esp})"
            if (em_baixo[esp], em_alto[esp]) != (0, 1):
                self._registrar(alvo, "Repouso", "falha", "preso em " + ("alto" if em_baixo[esp] else "baixo")
                                + ": curto ou algo ligado no fio; não foi acionado")
            else:
                self._registrar(alvo, "Repouso", "ok", "livre")
                self._acionar(alvo, esp, pi, em_alto)
            self.feitos += 1
        for esp, canal in DAC.items():
            alvo = self.atual = f"DAC V{'ABCD'[canal]} (ESP32 GPIO{esp})"
            self._dac(alvo, canal)
            self.feitos += 1

    def _acionar(self, alvo, esp, pi, em_alto):
        for valor, nome in ((1, "Alto"), (0, "Baixo")):
            self.c.hw_avulso("nivel", pi, valor)
            self._dormir(max(self.segurar, ACOMODAR))
            lido = self.c.hw_avulso("ler", pi)
            self._registrar(alvo, nome, "ok" if lido == valor else "falha", f"pino leu {'alto' if lido else 'baixo'}")
        # Os outros estão com pull-up: se algum caiu junto, os fios estão encostados
        juntos = [f"GPIO{p}" for e, p in DIGITAIS.items()
                  if e != esp and em_alto[e] and not self.c.hw_avulso("ler", p)]
        self._registrar(alvo, "Curto com outro pino", "falha" if juntos else "ok",
                        "caiu junto: " + ", ".join(juntos) if juntos else "nenhum")
        self.c.hw_avulso("puxar", pi, True)
        self._dormir(ACOMODAR)

    def _dac(self, alvo, canal):
        if self.c.hw.erro_dac:
            self._registrar(alvo, "Valores", "pulado", self.c.hw.erro_dac)
            return
        for v in PONTOS_ANALOGICOS:
            tensao = f"{v} ({v / MAXIMO * VREF:.2f} V)".replace(".", ",")
            try:
                self.c.hw_avulso("dac", canal, v)
            except OSError as e:
                self._registrar(alvo, tensao, "falha", f"DAC não respondeu ({e})")
                return
            self._dormir(self.segurar)
            self._registrar(alvo, tensao, "ok", "aceito pelo DAC; a tensão não foi medida")
        self.c.hw_avulso("dac", canal, 0)
