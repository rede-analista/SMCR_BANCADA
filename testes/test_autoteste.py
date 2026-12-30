import time
import unittest

from bancada.controlador import Controlador, ErroComando
from bancada.identificacao import identificar
from bancada.simulador import Simulador, _acao, _pino
from bancada.web import criar_app


class TesteIdentificacao(unittest.TestCase):
    def test_contagem_e_avisos(self):
        pinos = {p["pino"]: p for p in [
            _pino("a", 32, 1, 1), _pino("b", 12, 1, 5), _pino("c", 34, 1, 3), _pino("d", 26, 192, 1, maximo=4095),
            _pino("e", 200, 65534, 0), _pino("f", 1, 1, 3), _pino("g", 6, 1, 3), _pino("h", 33, 1, 4)]}
        r = identificar(pinos, [_acao(32, 99, 1), _acao(32, 12, 1, telegram=True)])
        self.assertEqual({t["nome"]: t["quantidade"] for t in r["totais"]},
                         {"Entrada digital": 2, "Entrada analógica": 1, "Saída digital": 3, "Pino remoto": 1,
                          "Modo não suportado": 1})
        av = {p["gpio"]: " ".join(p["avisos"]) for p in r["pinos"]}
        self.assertIn("boot", av[12])
        self.assertIn("só funciona como entrada", av[34])
        self.assertIn("ADC2", av[26])
        self.assertIn("serial", av[1])
        self.assertIn("flash", av[6])
        self.assertEqual((av[32], av[200]), ("", ""))
        self.assertEqual(r["acoes"][0]["avisos"], ["destino não cadastrado"])
        self.assertEqual(r["acoes"][1]["avisos"], ["destino não é saída"])
        self.assertTrue(r["acoes"][1]["externo"])


class TesteAutomatico(unittest.TestCase):
    def setUp(self):
        self.sim = Simulador()
        self.c = Controlador(self.sim, self.sim)
        self.c.intervalo = 0.1
        self.c.iniciar()
        self.addCleanup(self.c.encerrar)
        while not self.c.online:
            time.sleep(0.01)

    def limitar(self, pinos, acoes):
        """Reduz a configuração simulada para o teste ficar curto."""
        self.sim.config = {g: p for g, p in self.sim.config.items() if g in pinos}
        self.sim.lista_acoes = acoes
        versao = self.c.versao
        while self.c.versao == versao:
            time.sleep(0.01)

    def rodar(self, **k):
        self.c.iniciar_teste(**k)
        self.c.teste.join(60)
        return self.c.teste.estado()

    def falhas(self, e):
        return [(r["alvo"].split(" (")[0], r["item"]) for r in e["resultados"] if r["resultado"] == "falha"]

    def test_configuracao_completa_aprovada(self):
        e = self.rodar()
        self.assertEqual((e["conclusao"], self.falhas(e)), ("Aprovado", []))
        self.assertEqual(e["feitos"], e["total"])
        itens = {(r["alvo"], r["item"]): r["resultado"] for r in e["resultados"]}
        for alvo, item in (("GPIO32 → GPIO18", "Liga"), ("GPIO33 → GPIO19", "Liga com atraso"),
                           ("GPIO34 → GPIO23", "Pisca"), ("GPIO25 → GPIO22", "Pulso"),
                           ("GPIO35 → GPIO200", "Status"), ("GPIO33 (Botão)", "Pull-up")):
            self.assertEqual(itens[alvo, item], "ok")
        # A ação do GPIO36 envia Telegram: sem autorização, nada nele é acionado
        self.assertEqual(itens["GPIO36 → GPIO22", "Pulso com atraso"], "pulado")
        self.assertEqual((self.sim._acionado, self.sim._dac), ({}, [0, 0, 0, 0]))

    def test_externos_autorizados(self):
        self.limitar({36, 22}, [_acao(36, 22, 5, 400, 600, telegram=True)])
        e = self.rodar(externos=True)
        self.assertEqual(e["conclusao"], "Aprovado")
        self.assertEqual(e["contagem"]["pulado"], 0)

    def test_fio_solto(self):
        self.limitar({32, 18}, [])
        self.sim.fios_soltos = {32, 18}
        e = self.rodar()
        self.assertEqual(self.falhas(e), [("GPIO18", "Saída em alto"), ("GPIO32", "Nível alto")])
        self.assertTrue(e["conclusao"].startswith("Reprovado"))

    def test_tempo_da_acao_ignorado(self):
        self.limitar({25, 22}, [_acao(25, 22, 4, 1500)])
        self.sim.ignora_tempos = True
        self.assertEqual(self.falhas(self.rodar()), [("GPIO25 → GPIO22", "Pulso")])

    def test_xor(self):
        self.limitar({32, 18}, [_acao(32, 18, 1)])
        self.sim.config[32]["xor_logic"] = 1
        time.sleep(0.4)
        self.assertEqual(self.rodar()["conclusao"], "Aprovado")

    def test_bloqueios_e_cancelamento(self):
        cli = criar_app(self.c).test_client()
        self.assertEqual(cli.post("/api/autoteste", json={"acao": "x"}).status_code, 400)
        self.assertTrue(cli.post("/api/autoteste", json={"acao": "iniciar"}).json["teste"]["ativo"])
        with self.assertRaises(ErroComando):
            self.c.comandar(32, "alto")
        self.assertEqual(cli.post("/api/autoteste", json={"acao": "iniciar"}).status_code, 409)
        self.assertEqual(cli.post("/api/bloqueio", json={"ativo": True}).status_code, 409)
        cli.post("/api/soltar", json={})
        self.c.teste.join(5)
        self.assertEqual(self.c.teste.conclusao, "Interrompido: cancelado")
        self.assertEqual(self.sim._acionado, {})
        self.c.comandar(32, "alto")

    def test_smcr_cai_no_meio(self):
        self.c.iniciar_teste()
        time.sleep(0.5)
        self.sim.online = False
        self.c.teste.join(10)
        self.assertEqual(self.c.teste.conclusao, "Interrompido: o SMCR parou de responder")
        self.assertEqual(self.sim._acionado, {})


if __name__ == "__main__":
    unittest.main()
