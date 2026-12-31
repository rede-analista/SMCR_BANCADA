import os
import tempfile
import unittest

from bancada.controlador import Controlador, ErroComando
from bancada.pinos import DAC, DIGITAIS
from bancada.simulador import Simulador
from bancada.web import criar_app


class TesteAvulso(unittest.TestCase):
    def setUp(self):
        self.sim = Simulador()
        self.sim.online = False
        self.c = Controlador(self.sim, self.sim)
        self.c.atualizar_smcr()

    def rodar(self):
        self.c.testar_pinos(50)
        self.c.teste.join(30)
        return self.c.teste.estado()

    def test_so_liga_sem_smcr(self):
        with self.assertRaises(ErroComando):
            self.c.comandar(13, "alto")
        self.sim.online = True
        self.c.atualizar_smcr()
        with self.assertRaises(ErroComando):
            self.c.definir_avulso(True)

    def test_aciona_qualquer_pino(self):
        self.c.definir_avulso(True)
        for esp, pi in DIGITAIS.items():
            self.c.comandar(esp, "alto")
            self.assertEqual(self.sim._acionado[pi], 1)
        self.c.comandar(34, "valor", 2000)
        self.assertEqual(self.sim._dac[DAC[34]], 2000)
        self.c.comandar(13, "solto")
        self.c.comandar(13, "pulso", 40)
        self.assertEqual(next(p for p in self.c.estado()["pinos"] if p["esp"] == 13)["fio"], 1)
        self.c.definir_avulso(False)
        self.assertEqual(self.sim._acionado, {})
        self.assertEqual(self.sim._dac, [0, 0, 0, 0])
        with self.assertRaises(ErroComando):
            self.c.comandar(13, "alto")

    def test_smcr_que_responde_desliga_o_modo(self):
        self.c.definir_avulso(True)
        self.c.comandar(18, "alto")
        self.sim.online = True
        self.c.atualizar_smcr()
        self.assertFalse(self.c.avulso)
        self.assertEqual(self.sim._acionado, {})
        with self.assertRaises(ErroComando):
            self.c.comandar(18, "alto")
        self.c.comandar(32, "alto")

    def test_smcr_que_responde_interrompe_o_teste(self):
        self.c.definir_avulso(True)
        self.c.testar_pinos(200)
        self.sim.online = True
        self.c.atualizar_smcr()
        self.c.teste.join(5)
        self.assertIn("Interrompido", self.c.teste.conclusao)
        self.assertEqual(self.sim._acionado, {})

    def test_pinos_aprovados(self):
        with self.assertRaises(ErroComando):
            self.c.testar_pinos()
        self.c.definir_avulso(True)
        for ruim in (10, 6000, 1.5, "300", True):
            with self.assertRaises(ErroComando):
                self.c.testar_pinos(ruim)
        r = self.rodar()
        self.assertEqual(r["conclusao"], "Aprovado")
        self.assertEqual(r["contagem"]["ok"], len(DIGITAIS) * 4 + len(DAC) * 5)
        self.assertEqual(self.sim._acionado, {})
        self.assertEqual(self.sim._dac, [0, 0, 0, 0])

    def test_defeitos(self):
        self.sim.presos = {26: 0, 21: 1}
        self.sim.curtos = [(17, 27)]
        self.sim.erro_dac = "sem DAC"
        self.c.definir_avulso(True)
        acionados, nivel = set(), self.sim.nivel
        self.sim.nivel = lambda pi, v: (acionados.add(pi), nivel(pi, v))
        r = self.rodar()
        falhas = {(x["alvo"].split(" (")[0], x["item"]) for x in r["resultados"] if x["resultado"] == "falha"}
        self.assertEqual(falhas, {("Raspberry GPIO26", "Repouso"), ("Raspberry GPIO21", "Repouso"),
                                  ("Raspberry GPIO17", "Curto com outro pino"),
                                  ("Raspberry GPIO27", "Curto com outro pino")})
        self.assertFalse(acionados & {26, 21})
        self.assertEqual(r["contagem"]["pulado"], len(DAC))

    def test_web_e_log(self):
        with tempfile.TemporaryDirectory() as d:
            log = os.path.join(d, "b.log")
            cli = criar_app(self.c, log=log).test_client()
            self.assertIn(b"Nenhum registro", cli.get("/api/log").data)
            with open(log, "w", encoding="utf-8") as f:
                f.write("linha\n")
            r = cli.get("/api/log")
            self.assertEqual(r.data, b"linha\n")
            self.assertEqual(cli.post("/api/avulso", json={"ativo": 1}).status_code, 400)
            self.assertTrue(cli.post("/api/avulso", json={"ativo": True}).get_json()["avulso"])
            self.assertEqual(cli.post("/api/autoteste", json={"acao": "pinos", "ms": 50}).status_code, 200)
            self.assertEqual(cli.post("/api/pino/13", json={"acao": "alto"}).status_code, 409)
            cli.post("/api/autoteste", json={"acao": "cancelar"})
            self.c.teste.join(5)
            with self.assertLogs("bancada.registro", "INFO") as reg:
                cli.post("/api/pino/13", json={"acao": "alto"})
            self.assertIn("GPIO13 em alto (Raspberry GPIO5, pino leu alto)", reg.output[0])


if __name__ == "__main__":
    unittest.main()
