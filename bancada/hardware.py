"""Acesso físico: GPIOs do Raspberry e DAC MCP4728."""


class Raspberry:
    ENDERECO_DAC = 0x60

    def __init__(self):
        from gpiozero import DigitalOutputDevice, InputDevice
        from smbus2 import SMBus
        self._Saida, self._Entrada = DigitalOutputDevice, InputDevice
        self._disp = {}
        self._bus = None
        self.erro_dac = None
        try:
            self._bus = SMBus(1)
            for canal in range(4):
                self.dac(canal, 0)
        except OSError as e:
            self.erro_dac = f"DAC não respondeu no I2C ({e.strerror or e})"
            self._bus = None

    def _trocar(self, pi, criar):
        anterior = self._disp.pop(pi, None)
        if anterior:
            anterior.close()
        self._disp[pi] = criar()

    def nivel(self, pi, valor):
        d = self._disp.get(pi)
        if isinstance(d, self._Saida):
            d.value = valor
        else:
            self._trocar(pi, lambda: self._Saida(pi, initial_value=bool(valor)))

    def soltar(self, pi, pull_up=False):
        if pull_up:
            self._trocar(pi, lambda: self._Entrada(pi, pull_up=True))
        else:
            self._trocar(pi, lambda: self._Entrada(pi, pull_up=None, active_state=True))

    def puxar(self, pi, alto):
        """Entrada com pull-up ou pull-down interno, para saber se o pino está livre."""
        self._trocar(pi, lambda: self._Entrada(pi, pull_up=alto))

    def ler(self, pi):
        d = self._disp[pi]
        # Com pull_up=True o gpiozero inverte .value; aqui interessa o nível elétrico
        return int(d.value) ^ int(getattr(d, "pull_up", None) is True)

    def dac(self, canal, valor):
        if self._bus is None:
            raise OSError(self.erro_dac or "DAC indisponível")
        # Multi-Write do MCP4728: referência = VDD, ganho 1, saída ligada
        self._bus.write_i2c_block_data(self.ENDERECO_DAC, 0x40 | (canal << 1),
                                       [(valor >> 8) & 0x0F, valor & 0xFF])

    def fechar(self):
        for d in self._disp.values():
            d.close()
        self._disp.clear()
        if self._bus:
            self._bus.close()
            self._bus = None
