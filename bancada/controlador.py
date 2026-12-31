"""Regras da bancada: o que pode ser acionado, leitura do SMCR e registro de eventos."""
import logging
import threading
import time
from collections import deque

from .identificacao import identificar
from .pinos import BOOT, DAC, DIGITAIS, MAXIMO, TODOS, VREF
from .smcr import ErroSmcr

DIGITAL, ANALOGICO = 1, 192
MODOS_ENTRADA, MODOS_SAIDA = (1, 5, 9), (3, 12)
FALHAS_PARA_OFFLINE = 3
LIMITE_BLOQUEIO = 300

registro = logging.getLogger("bancada.registro")


class ErroComando(Exception):
    pass


def funcao(cfg):
    if cfg is None:
        return "nao_cadastrado"
    if cfg["modo"] in MODOS_SAIDA:
        return "saida"
    if cfg["tipo"] == ANALOGICO:
        return "analogica"
    if cfg["tipo"] == DIGITAL and cfg["modo"] in MODOS_ENTRADA:
        return "entrada"
    return "indefinido"


class Controlador:
    def __init__(self, hardware, smcr, tolerancia=250):
        self.hw, self.smcr, self.tolerancia = hardware, smcr, tolerancia
        self._trava = threading.RLock()
        self._parar = threading.Event()
        self._todos = {}
        self._acoes = []
        self._assinatura = None
        self.versao = 0
        self.lido_em = 0
        self.intervalo = 1
        self._reler = False
        self.teste = None
        self.avulso = False
        self.bordas = deque(maxlen=2000)
        self._cfg = {}
        self._funcoes = {}
        self._aplicado = {}
        self._fio = {}
        self._divergencias = {}
        self._comando = dict.fromkeys(TODOS, 0)
        self._ultimo = None
        self._bloqueado_ate = 0
        self._falhas = FALHAS_PARA_OFFLINE
        self._erro = "Aguardando o SMCR"
        self._eventos = deque(maxlen=200)
        self._num_evento = 0
        for pi in DIGITAIS.values():
            self.hw.soltar(pi)
        if self.hw.erro_dac:
            self._evento(self.hw.erro_dac, "erro")

    @property
    def online(self):
        return self._falhas < FALHAS_PARA_OFFLINE

    def iniciar(self):
        for alvo in (self._laco_smcr, self._laco_saidas):
            threading.Thread(target=alvo, daemon=True).start()

    def encerrar(self):
        self._parar.set()
        with self._trava:
            self.soltar_tudo()
            self.hw.fechar()

    def _laco_smcr(self):
        while not self._parar.is_set():
            self.atualizar_smcr()
            self._parar.wait(self.intervalo)

    def _laco_saidas(self):
        while not self._parar.wait(0.005):
            self.amostrar_saidas()

    @property
    def testando(self):
        return self.teste is not None and self.teste.ativo

    def registrar(self, texto, tipo="info"):
        registro.info("%-7s %s", tipo, texto)

    def _evento(self, texto, tipo="info"):
        if self.testando and tipo in ("comando", "saida"):
            return
        self.registrar(texto, tipo)
        self._num_evento += 1
        self._eventos.appendleft({"id": self._num_evento, "hora": time.strftime("%H:%M:%S"),
                                  "texto": texto, "tipo": tipo})

    def _estimulo(self, texto):
        """Registra o comando e zera o cronômetro que mede a resposta das saídas."""
        self._ultimo = (time.monotonic(), texto)
        self._evento(texto, "comando")

    # ---- leitura ----

    def atualizar_smcr(self):
        pedido_em = time.monotonic()
        reler, self._reler = self._reler, False
        try:
            novo = self.smcr.pinos(reler)
            acoes = self.smcr.acoes()
        except ErroSmcr as e:
            with self._trava:
                estava = self.online
                self._falhas += 1
                self._erro = str(e)
                if estava and not self.online:
                    self._evento(f"{e}. Pinos de boot soltos.", "erro")
                    for esp in BOOT & self._aplicado.keys():
                        self._soltar(esp)
            return
        with self._trava:
            if self.avulso:
                self._sair_avulso("Um SMCR respondeu: modo sem ESP32 desligado e pinos soltos")
            if not self.online:
                self._evento("SMCR conectado")
            self._falhas, self._erro = 0, None
            self.lido_em, self._todos, self._acoes = pedido_em, novo, acoes
            assinatura = repr([{k: v for k, v in c.items() if k != "status_atual"} for c in novo.values()] + acoes)
            if assinatura != self._assinatura:
                self._assinatura = assinatura
                self.versao += 1
                self._evento(f"Configuração identificada: {len(novo)} pinos e {len(acoes)} ações")
            self._cfg = {e: novo[e] for e in TODOS if e in novo}
            for esp in TODOS:
                f = funcao(self._cfg.get(esp))
                if f != self._funcoes.get(esp):
                    self._mudar_funcao(esp, f)
            self._conferir_saidas()

    def _mudar_funcao(self, esp, f):
        if esp in self._aplicado:
            self._evento(f"GPIO{esp} mudou de função no SMCR e foi solto", "aviso")
        self._funcoes[esp] = f
        self._soltar(esp)
        self._fio.pop(esp, None)
        self._divergencias.pop(esp, None)

    def _esperado(self, cfg):
        # Saída comum: o SMCR relê o nível físico e aplica XOR. Dreno aberto não é relido, e
        # guarda o estado lógico, invertido quando o nível de acionamento é 0.
        inverte = cfg.get("nivel_acionamento_min", 1) == 0 if cfg["modo"] == 12 else cfg.get("xor_logic", 0)
        return int(bool(cfg["status_atual"])) ^ int(bool(inverte))

    def _conferir_saidas(self):
        for esp, fio in self._fio.items():
            if self._funcoes.get(esp) == "saida":
                igual = fio == self._esperado(self._cfg[esp])
                self._divergencias[esp] = 0 if igual else self._divergencias.get(esp, 0) + 1

    def amostrar_saidas(self):
        with self._trava:
            if self.avulso:
                return
            for esp, f in self._funcoes.items():
                if f != "saida" or esp not in DIGITAIS:
                    continue
                valor = self.hw.ler(DIGITAIS[esp])
                anterior = self._fio.get(esp)
                self._fio[esp] = valor
                if anterior is None or anterior == valor:
                    continue
                self.bordas.append((time.monotonic(), esp, valor))
                texto = f"Saída GPIO{esp} foi para {'alto' if valor else 'baixo'}"
                if self._ultimo and time.monotonic() - self._ultimo[0] < 60:
                    ms = round((time.monotonic() - self._ultimo[0]) * 1000)
                    texto += f", {ms} ms depois de: {self._ultimo[1]}"
                self._evento(texto, "saida")

    # ---- comandos ----

    def _soltar(self, esp):
        self._comando[esp] += 1
        self._aplicado.pop(esp, None)
        if esp in DIGITAIS:
            modo = self._cfg.get(esp, {}).get("modo")
            # Dreno aberto só tem nível alto com um pull-up externo
            self.hw.soltar(DIGITAIS[esp], pull_up=modo == 12)
        elif not self.hw.erro_dac:
            try:
                self.hw.dac(DAC[esp], 0)
            except OSError as e:
                self._evento(f"GPIO{esp}: DAC não respondeu, a tensão pode ter ficado aplicada ({e})", "erro")

    def _escrever(self, esp, valor, texto):
        if esp in DIGITAIS:
            self.hw.nivel(DIGITAIS[esp], valor)
        else:
            bruto = valor if self._funcao(esp) == "analogica" else valor * MAXIMO
            try:
                self.hw.dac(DAC[esp], bruto)
            except OSError as e:
                raise ErroComando(f"Falha no DAC: {e}") from None
        self._aplicado[esp] = valor
        if self.avulso and esp in DIGITAIS:
            texto += f" (Raspberry GPIO{DIGITAIS[esp]}, pino leu {'alto' if self.hw.ler(DIGITAIS[esp]) else 'baixo'})"
        self._estimulo(f"GPIO{esp} em {texto}")

    def soltar_tudo(self):
        if self.testando:
            self.teste.cancelar()
        with self._trava:
            for esp in TODOS:
                self._soltar(esp)
            self._estimulo("Todos os pinos soltos")

    @property
    def bloqueado(self):
        return time.monotonic() < self._bloqueado_ate

    def bloquear(self, ativo):
        """Usado na gravação do firmware. Expira sozinho se quem bloqueou for interrompido."""
        with self._trava:
            if ativo and self.testando:
                raise ErroComando("Há um teste automático em andamento")
            if ativo and self.avulso:
                self._sair_avulso("Modo sem ESP32 desligado para a gravação do firmware")
            elif ativo:
                self.soltar_tudo()
            self._bloqueado_ate = time.monotonic() + LIMITE_BLOQUEIO if ativo else 0
            self._evento("Comandos bloqueados: gravação do firmware" if ativo else "Comandos liberados", "aviso")

    # ---- modo sem ESP32 ----

    def _funcao(self, esp):
        if self.avulso:
            return "analogica" if esp in DAC else "entrada"
        return self._funcoes.get(esp)

    def _sair_avulso(self, texto):
        self.soltar_tudo()
        self.avulso = False
        self._evento(texto, "aviso")

    def definir_avulso(self, ativo):
        """Libera todos os pinos sem consultar o SMCR. Só com o ESP32 desconectado."""
        with self._trava:
            if ativo == self.avulso:
                return
            if not ativo:
                self._sair_avulso("Modo sem ESP32 desligado")
                return
            if self.testando:
                raise ErroComando("Teste automático em andamento")
            if self.bloqueado:
                raise ErroComando("Gravação do firmware em andamento")
            if self.online:
                raise ErroComando("O SMCR está conectado: o modo sem ESP32 só pode ser usado com ele desligado")
            self.soltar_tudo()
            # Zeradas para o SMCR ser identificado do início quando voltar
            self._cfg, self._funcoes, self._fio, self._divergencias = {}, {}, {}, {}
            self.avulso = True
            self._evento("Modo sem ESP32 ligado: todos os pinos liberados", "aviso")

    def hw_avulso(self, operacao, *args):
        with self._trava:
            if not self.avulso:
                raise ErroComando("o modo sem ESP32 foi desligado")
            return getattr(self.hw, operacao)(*args)

    def testar_pinos(self, ms=300):
        from .testepinos import TestePinos
        with self._trava:
            if not self.avulso:
                raise ErroComando("Ligue o modo sem ESP32 antes")
            if self.testando:
                raise ErroComando("Já há um teste em andamento")
            if type(ms) is not int or not 50 <= ms <= 5000:
                raise ErroComando("O tempo em cada nível deve ser um inteiro de 50 a 5000 ms")
            self.soltar_tudo()
            self._evento(f"Teste dos pinos do Raspberry iniciado, {ms} ms em cada nível")
            self.teste = TestePinos(self, ms)
            self.teste.start()

    def comandar(self, esp, acao, valor=None):
        with self._trava:
            if esp not in TODOS:
                raise ErroComando(f"GPIO{esp} não está ligado na bancada")
            if self.testando:
                raise ErroComando("Teste automático em andamento")
            if acao == "solto":
                self._soltar(esp)
                self._estimulo(f"GPIO{esp} solto" if esp in DIGITAIS else f"GPIO{esp} em 0 V")
                return
            if self.bloqueado:
                raise ErroComando("Gravação do firmware em andamento")
            if not self.online and not self.avulso:
                raise ErroComando("SMCR fora do ar: sem confirmar a função do pino, só é possível soltar")
            f = self._funcao(esp)
            if f not in ("entrada", "analogica"):
                raise ErroComando(f"GPIO{esp} não está cadastrado como entrada no SMCR")
            if f == "analogica" and esp in DAC:
                if acao != "valor":
                    raise ErroComando("Pino analógico aceita só valor de 0 a 4095")
                if type(valor) is not int or not 0 <= valor <= MAXIMO:
                    raise ErroComando("Valor deve ser um inteiro de 0 a 4095")
                self._comando[esp] += 1
                self._escrever(esp, valor, f"{valor} ({valor / MAXIMO * VREF:.2f} V)".replace(".", ","))
            elif acao in ("alto", "baixo"):
                self._comando[esp] += 1
                self._escrever(esp, int(acao == "alto"), acao)
            elif acao == "pulso":
                self._pulso(esp, valor)
            else:
                raise ErroComando("Comando inválido para este pino")

    def _pulso(self, esp, ms):
        if type(ms) is not int or not 5 <= ms <= 60000:
            raise ErroComando("Duração do pulso deve ser um inteiro de 5 a 60000 ms")
        anterior = self._aplicado.get(esp)
        if self.avulso:
            ativo = int(anterior != 1)
        else:
            cfg = self._cfg[esp]
            ativo = 1 if cfg["tipo"] == ANALOGICO else \
                (int(cfg.get("nivel_acionamento_min", 1)) ^ int(cfg.get("xor_logic", 0))) & 1
        if anterior == ativo:
            raise ErroComando("O pino já está no nível de acionamento; mude o nível antes do pulso")
        self._comando[esp] += 1
        numero = self._comando[esp]
        self._escrever(esp, ativo, f"{'alto' if ativo else 'baixo'} por {ms} ms")
        temporizador = threading.Timer(ms / 1000, self._fim_pulso, (esp, numero, anterior))
        temporizador.daemon = True
        temporizador.start()

    def _fim_pulso(self, esp, numero, anterior):
        with self._trava:
            if self._comando[esp] != numero:
                return
            if anterior is None:
                self._soltar(esp)
                self._estimulo(f"GPIO{esp} solto (fim do pulso)")
            else:
                self._escrever(esp, anterior, f"{'alto' if anterior else 'baixo'} (fim do pulso)")

    # ---- identificação e teste automático ----

    def reidentificar(self):
        """Pede a releitura completa dos pinos e ações na próxima consulta ao SMCR."""
        self._reler = True

    def identificacao(self):
        with self._trava:
            return {**identificar(self._todos, self._acoes), "versao": self.versao}

    def iniciar_teste(self, externos=False):
        from .autoteste import AutoTeste
        with self._trava:
            if self.testando:
                raise ErroComando("Já há um teste automático em andamento")
            if self.bloqueado:
                raise ErroComando("Gravação do firmware em andamento")
            if not self.online:
                raise ErroComando("SMCR fora do ar")
            self.soltar_tudo()
            self._evento("Teste automático iniciado")
            self.teste = AutoTeste(self, externos)
            self.teste.start()

    # Operações usadas pelo teste, que já confere a função de cada pino
    def ligar_entrada(self, esp, valor):
        with self._trava:
            if self._funcoes.get(esp) not in ("entrada", "analogica"):
                raise ErroComando(f"GPIO{esp} deixou de ser entrada durante o teste")
            self._comando[esp] += 1
            self._escrever(esp, valor, "teste")

    def soltar_entrada(self, esp):
        with self._trava:
            self._soltar(esp)

    def fio(self, esp):
        with self._trava:
            return self._fio.get(esp)

    def status(self, gpio):
        with self._trava:
            return self._todos[gpio]["status_atual"] if gpio in self._todos else None

    def configuracao(self):
        with self._trava:
            return dict(self._todos), list(self._acoes)

    # ---- estado para a página ----

    def estado(self):
        with self._trava:
            pinos = []
            for esp in TODOS:
                cfg = self._cfg.get(esp)
                f = self._funcao(esp) or "nao_cadastrado"
                lido = cfg["status_atual"] if cfg else None
                p = {"esp": esp, "pi": DIGITAIS.get(esp), "canal": "ABCD"[DAC[esp]] if esp in DAC else None,
                     "boot": esp in BOOT, "funcao": f, "nome": cfg["nome"] if cfg else "",
                     "modo": cfg["modo"] if cfg else None, "aplicado": self._aplicado.get(esp),
                     "lido": lido, "fio": self._fio.get(esp), "alerta": False}
                if self.avulso:
                    if esp in DIGITAIS and not self.testando:
                        p["fio"] = self.hw.ler(DIGITAIS[esp])
                        p["alerta"] = p["aplicado"] is not None and p["fio"] != p["aplicado"]
                elif f == "saida" and esp in DIGITAIS:
                    p["alerta"] = self._divergencias.get(esp, 0) >= 3
                elif f == "analogica" and esp in DAC and p["aplicado"] is not None:
                    p["diferenca"] = lido - p["aplicado"]
                    p["alerta"] = abs(p["diferenca"]) > self.tolerancia
                elif f == "entrada" and p["aplicado"] is not None:
                    p["alerta"] = lido != p["aplicado"] ^ int(bool(cfg.get("xor_logic", 0)))
                pinos.append(p)
            return {"online": self.online, "avulso": self.avulso, "bloqueado": self.bloqueado, "erro": self._erro, "pinos": pinos,
                    "versao": self.versao, "teste": self.teste.estado() if self.teste else None,
                    "tolerancia": self.tolerancia, "eventos": list(self._eventos)[:60]}
