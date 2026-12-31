"""Teste automático de todos os pinos e ações cadastrados no SMCR."""
import threading
import time

from .controlador import ErroComando
from .identificacao import ACOES, classe, tem_externo
from .pinos import DAC, DIGITAIS, MAXIMO, TODOS
from .smcr import ErroSmcr

# O SMCR lê os pinos a cada 500 ms e executa as ações a cada 100 ms
LIMITE_LEITURA = 3
ATRASO_LEITURA = 0.7
PONTOS_ANALOGICOS = (400, 1000, 2000, 3000, 3600)


class Interrompido(Exception):
    pass


class AutoTeste(threading.Thread):
    def __init__(self, controlador, externos=False):
        super().__init__(daemon=True)
        self.c, self.externos = controlador, externos
        self.ativo = True
        self.atual = "Preparando"
        self.resultados = []
        self.conclusao = None
        self.feitos = self.total = 0
        self._cancelado = threading.Event()
        self.pinos, self.acoes = controlador.configuracao()
        self.versao = controlador.versao
        # Pinos cujo acionamento avisa alguém ou aciona outro módulo
        self.com_aviso = {a["pino_origem"] for a in self.acoes if tem_externo(a)}

    def cancelar(self):
        self._cancelado.set()

    def estado(self):
        n = {r: sum(x["resultado"] == r for x in self.resultados) for r in ("ok", "falha", "pulado")}
        return {"ativo": self.ativo, "atual": self.atual, "feitos": self.feitos, "total": self.total,
                "conclusao": self.conclusao, "contagem": n, "resultados": list(self.resultados)}

    # ---- apoio ----

    def _registrar(self, alvo, item, resultado, detalhe=""):
        self.resultados.append({"alvo": alvo, "item": item, "resultado": resultado, "detalhe": detalhe})
        self.c.registrar(f"{alvo} | {item} | {resultado} | {detalhe}", "teste")

    def _verificar(self):
        if self._cancelado.is_set():
            raise Interrompido("cancelado")
        if not self.c.online:
            raise Interrompido("o SMCR parou de responder")
        if self.c.versao != self.versao:
            raise Interrompido("a configuração do SMCR mudou durante o teste")

    def _dormir(self, s):
        fim = time.monotonic() + s
        while True:
            self._verificar()
            falta = fim - time.monotonic()
            if falta <= 0:
                return
            time.sleep(min(falta, 0.02))

    def _esperar(self, condicao, limite):
        fim = time.monotonic() + limite
        while time.monotonic() < fim:
            self._dormir(0.01)
            if condicao():
                return True
        return False

    def _esperar_status(self, gpio, condicao, limite):
        inicio = time.monotonic()
        return self._esperar(lambda: self.c.lido_em > inicio and condicao(self.c.status(gpio)), limite)

    def _nome(self, g):
        nome = self.pinos[g].get("nome", "")
        return f"GPIO{g}" + (f" ({nome})" if nome else "")

    def _limite(self, g):
        return LIMITE_LEITURA + self.pinos[g].get("tempo_retencao", 0) / 1000

    def _xor(self, g):
        return int(bool(self.pinos[g].get("xor_logic", 0)))

    def _acionado(self, g):
        """Valor a aplicar no fio para o SMCR considerar a entrada acionada."""
        p = self.pinos[g]
        if classe(p) == "analogica":
            return (max(0, p["nivel_acionamento_min"]) + min(MAXIMO, p["nivel_acionamento_max"])) // 2
        return int(p["nivel_acionamento_min"]) ^ self._xor(g)

    def _repouso(self, g):
        p = self.pinos[g]
        if classe(p) != "analogica":
            return 1 - self._acionado(g)
        folga = self.c.tolerancia
        if p["nivel_acionamento_min"] > folga:
            return 0
        return MAXIMO if p["nivel_acionamento_max"] < MAXIMO - folga else None

    def _desligado(self, g):
        return int(self.pinos[g].get("nivel_acionamento_min", 1) == 0)

    # ---- execução ----

    def run(self):
        anterior, self.c.intervalo = self.c.intervalo, 0.3
        try:
            self._executar()
            falhas = sum(r["resultado"] == "falha" for r in self.resultados)
            self.conclusao = f"Reprovado: {falhas} falha(s)" if falhas else \
                "Aprovado" if any(r["resultado"] == "ok" for r in self.resultados) else "Nada foi testado"
        except Interrompido as e:
            self.conclusao = f"Interrompido: {e}"
        except (ErroComando, ErroSmcr) as e:
            self.conclusao = f"Interrompido: {e}"
        except Exception as e:
            self.conclusao = f"Interrompido por erro no programa: {type(e).__name__}"
        finally:
            for g in TODOS:
                self.c.soltar_entrada(g)
            self.c.intervalo = anterior
            self.atual = None
            self.ativo = False
            self.c._evento(f"Teste automático: {self.conclusao}",
                           "saida" if self.conclusao == "Aprovado" else "erro")

    def _executar(self):
        etapas, entradas, saidas = [], [], []
        for g, p in sorted(self.pinos.items()):
            c, alvo = classe(p), self._nome(g)
            if c == "remoto":
                self._registrar(alvo, "Pino remoto", "pulado", "não existe fisicamente nesta placa")
            elif c == "indefinido":
                self._registrar(alvo, "Configuração", "falha", f"modo {p['modo']} não é suportado pelo SMCR")
            elif c == "saida" and g in DAC:
                self._registrar(alvo, "Configuração", "falha", "este pino do ESP32 só funciona como entrada")
            elif g not in TODOS:
                self._registrar(alvo, "Pino", "pulado", "não está ligado na bancada")
            elif g in self.com_aviso and not self.externos:
                self._registrar(alvo, "Pino", "pulado", "tem ação que envia Telegram, assistente ou outro módulo")
            elif c == "saida":
                saidas.append(g)
                etapas.append((f"saída {alvo}", self._testar_saida, g))
            else:
                entradas.append(g)
                testar = self._testar_digital if c == "entrada" else self._testar_analogica
                etapas.append((f"entrada {alvo}", testar, g))
        vistos = set()
        for a in self.acoes:
            self._planejar_acao(a, entradas, saidas, vistos, etapas)
        self.total = len(etapas)

        self.atual = "colocando as entradas em repouso"
        for g in entradas:
            self._repousar(g)
        self._dormir(ATRASO_LEITURA + max((self.pinos[g].get("tempo_retencao", 0) for g in entradas), default=0) / 1000)
        for nome, funcao, alvo in etapas:
            self.atual = f"Testando {nome}"
            funcao(alvo)
            self.feitos += 1

    def _repousar(self, g):
        valor = self._repouso(g)
        if valor is None:
            self.c.soltar_entrada(g)
        else:
            self.c.ligar_entrada(g, valor)

    def _testar_digital(self, g):
        modo, limite, xor = self.pinos[g]["modo"], self._limite(g), self._xor(g)
        # A sequência termina no nível oposto ao do resistor interno, para o último passo provar algo
        sequencia = [1, 0] if modo == 5 else [0, 1]
        for nivel in sequencia:
            self.c.ligar_entrada(g, nivel)
            texto = "alto" if nivel else "baixo"
            if self._esperar_status(g, lambda v, n=nivel: v == n ^ xor, limite):
                self._registrar(self._nome(g), f"Nível {texto}", "ok")
            else:
                self._registrar(self._nome(g), f"Nível {texto}", "falha",
                                f"o SMCR leu {self.c.status(g)}, esperado {nivel ^ xor}")
        if modo in (5, 9) and g in DIGITAIS:
            nivel, nome = (1, "Pull-up") if modo == 5 else (0, "Pull-down")
            self.c.soltar_entrada(g)
            certo = self._esperar_status(g, lambda v: v == nivel ^ xor, limite)
            self._registrar(self._nome(g), nome, "ok" if certo else "falha",
                            "" if certo else "o pino solto não foi para o nível do resistor interno")
        self._repousar(g)
        self._esperar_status(g, lambda v: v == self._repouso(g) ^ xor, limite)

    def _testar_analogica(self, g):
        if g not in DAC:
            self._registrar(self._nome(g), "Analógico", "pulado", "sem DAC neste pino")
            return
        tol = self.c.tolerancia
        for valor in PONTOS_ANALOGICOS:
            self.c.ligar_entrada(g, valor)
            certo = self._esperar_status(g, lambda v, n=valor: abs(v - n) <= tol, self._limite(g))
            lido = self.c.status(g)
            self._registrar(self._nome(g), f"Valor {valor}", "ok" if certo else "falha",
                            f"leu {lido} (diferença {lido - valor:+d})")
        self._repousar(g)
        self._dormir(ATRASO_LEITURA)

    def _testar_saida(self, g):
        for nivel in (1 - self._desligado(g), self._desligado(g)):
            self.c.smcr.acionar_saida(g, nivel)
            certo = self._esperar(lambda n=nivel: self.c.fio(g) == n, 1)
            self._registrar(self._nome(g), f"Saída em {'alto' if nivel else 'baixo'}", "ok" if certo else "falha",
                            "" if certo else "o nível no fio não mudou: confira a ligação ou se outra ação controla o pino")

    # ---- ações ----

    def _planejar_acao(self, a, entradas, saidas, vistos, etapas):
        o, d, tipo = a["pino_origem"], a["pino_destino"], a["acao"]
        alvo, item = f"GPIO{o} → GPIO{d}", ACOES.get(tipo, f"Ação tipo {tipo}")
        motivo = None
        if tem_externo(a) and not self.externos or o in self.com_aviso and not self.externos:
            motivo = "a origem envia Telegram, assistente ou outro módulo"
        elif o not in entradas:
            motivo = "a origem não é uma entrada ligada na bancada"
        elif classe(self.pinos[o]) == "analogica" and o not in DAC:
            motivo = "a origem é analógica e não tem DAC"
        elif self._repouso(o) is None:
            motivo = "a faixa configurada mantém a origem sempre acionada"
        elif tipo == 65534:
            if d not in self.pinos or classe(self.pinos[d]) != "remoto":
                motivo = "o destino não é um pino remoto cadastrado"
            elif d in self.com_aviso and not self.externos:
                motivo = "o destino envia Telegram, assistente ou outro módulo"
        elif tipo not in (1, 2, 3, 4, 5):
            motivo = "tipo de ação sem teste automático"
        elif d not in saidas:
            motivo = "o destino não é uma saída ligada na bancada"
        elif (o, d) in vistos:
            motivo = "outra ação da mesma origem controla este destino"
        if motivo:
            self._registrar(alvo, item, "pulado", motivo)
            return
        vistos.add((o, d))
        etapas.append((f"ação {alvo}", self._testar_status if tipo == 65534 else self._testar_acao, a))

    def _testar_status(self, a):
        o, d = a["pino_origem"], a["pino_destino"]
        valor = self._acionado(o)
        analogica = classe(self.pinos[o]) == "analogica"
        esperado = valor if analogica else valor ^ self._xor(o)
        # O SMCR copia o valor só no acionamento: zera antes, para não aceitar uma cópia antiga
        self.c.smcr.acionar_saida(d, 0 if analogica else 1 - esperado)
        self.c.ligar_entrada(o, valor)
        folga = self.c.tolerancia if analogica else 0
        certo = self._esperar_status(d, lambda v: abs(v - esperado) <= folga, self._limite(o) + 1)
        self._registrar(f"GPIO{o} → GPIO{d}", ACOES[65534], "ok" if certo else "falha",
                        "" if certo else "o destino não recebeu o valor da origem")
        self._repousar(o)
        self._dormir(ATRASO_LEITURA)

    def _bordas(self, d, desde):
        """Mudanças da saída desde o instante dado: [(segundos, está ligada?)]."""
        return [(t - desde, v != self._desligado(d)) for t, g, v in list(self.c.bordas) if g == d and t >= desde]

    def _testar_acao(self, a):
        o, d, tipo = a["pino_origem"], a["pino_destino"], a["acao"]
        on, off = a["tempo_on"] / 1000, a["tempo_off"] / 1000
        alvo, item, limite = f"GPIO{o} → GPIO{d}", ACOES[tipo], self._limite(o)
        if not self._esperar(lambda: self.c.fio(d) == self._desligado(d), limite):
            self._registrar(alvo, item, "falha", "a saída já estava ligada com a origem em repouso")
            return
        inicio = time.monotonic()
        self.c.ligar_entrada(o, self._acionado(o))
        atraso = on if tipo in (2, 5) else 0
        duracao = {3: on, 4: on, 5: off}.get(tipo)
        problemas, medidas = [], []

        def conferir(nome, medido, esperado, folga):
            medidas.append(f"{nome} {medido * 1000:.0f} ms (configurado {esperado * 1000:.0f} ms)")
            if not esperado - max(0.15, esperado * 0.1) <= medido <= esperado + folga + max(0.25, esperado * 0.1):
                problemas.append(nome)

        if self._esperar(lambda: self._bordas(d, inicio), atraso + limite):
            conferir("acionou em", self._bordas(d, inicio)[0][0], atraso, ATRASO_LEITURA)
            if duracao is not None:
                duracao = max(duracao, 0.1)
                if self._esperar(lambda: len(self._bordas(d, inicio)) >= 2, duracao * 1.5 + 1):
                    b = self._bordas(d, inicio)
                    conferir("ficou ligada", b[1][0] - b[0][0], duracao, 0)
                    if tipo == 3:
                        if self._esperar(lambda: len(self._bordas(d, inicio)) >= 3, off * 1.5 + 1):
                            b = self._bordas(d, inicio)
                            conferir("ficou desligada", b[2][0] - b[1][0], max(off, 0.1), 0)
                        else:
                            problemas.append("não voltou a ligar")
                else:
                    problemas.append(f"não desligou depois de {duracao * 1000:.0f} ms")
        else:
            problemas.append("a saída não acionou")
        self._repousar(o)
        desligou = self._esperar(lambda: self.c.fio(d) == self._desligado(d), limite)
        if desligou and tipo == 3:
            # Continua desligada depois de a origem voltar ao repouso?
            self._dormir(ATRASO_LEITURA)
            marca = time.monotonic()
            desligou = not self._esperar(lambda: self._bordas(d, marca), max(off, 0.1) * 1.2 + 0.3)
        if not desligou:
            problemas.append("não desligou com a origem em repouso")
        self._registrar(alvo, item, "falha" if problemas else "ok",
                        "; ".join((["Problema: " + ", ".join(problemas)] if problemas else []) + medidas))
