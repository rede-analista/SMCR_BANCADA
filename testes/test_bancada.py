import json
import os
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from bancada.config import Config, ErroConfig, carregar
from bancada.controlador import Controlador, ErroComando
from bancada.pinos import BOOT, DAC, DIGITAIS
from bancada.simulador import Simulador
from bancada.smcr import ClienteSmcr, ErroSmcr
from bancada.web import criar_app


class Base(unittest.TestCase):
    def setUp(self):
        self.sim = Simulador()
        self.c = Controlador(self.sim, self.sim)
        self.c.atualizar_smcr()

    def pino(self, esp):
        self.c.atualizar_smcr()
        return next(p for p in self.c.estado()["pinos"] if p["esp"] == esp)


class TesteMapa(unittest.TestCase):
    def test_sem_conflito(self):
        usados = list(DIGITAIS.values())
        self.assertEqual(len(usados), len(set(usados)))
        # I2C, serial e ID do HAT ficam livres
        self.assertFalse(set(usados) & {0, 1, 2, 3, 14, 15})
        # Serial, flash e GPIO0 do ESP32 não são ligados
        self.assertFalse({*DIGITAIS, *DAC} & {0, 1, 3, 6, 7, 8, 9, 10, 11})
        self.assertTrue(BOOT <= DIGITAIS.keys())


class TesteComandos(Base):
    def test_alto_baixo_solto(self):
        self.c.comandar(32, "alto")
        self.assertEqual((self.pino(32)["aplicado"], self.pino(32)["lido"]), (1, 1))
        self.c.comandar(32, "baixo")
        self.assertEqual(self.pino(32)["lido"], 0)
        self.c.comandar(33, "solto")
        self.assertIsNone(self.pino(33)["aplicado"])
        self.assertEqual(self.pino(33)["lido"], 1)

    def test_nao_aciona_saida_nem_nao_cadastrado(self):
        for esp in (18, 13, 39, 1, 99):
            with self.assertRaises(ErroComando):
                self.c.comandar(esp, "alto")
        self.assertEqual(self.sim._acionado, {})

    def test_analogico(self):
        self.c.comandar(34, "valor", 3000)
        self.assertLessEqual(abs(self.pino(34)["diferenca"]), 25)
        for ruim in (-1, 4096, 1.5, "10", None, True):
            with self.assertRaises(ErroComando):
                self.c.comandar(34, "valor", ruim)
        with self.assertRaises(ErroComando):
            self.c.comandar(34, "alto")

    def test_digital_no_dac(self):
        self.c.comandar(36, "alto")
        self.assertEqual(self.sim._dac[DAC[36]], 4095)
        self.c.comandar(36, "solto")
        self.assertEqual(self.sim._dac[DAC[36]], 0)

    def test_pulso_volta_ao_anterior(self):
        self.c.comandar(33, "pulso", 40)
        self.assertEqual(self.pino(33)["aplicado"], 0)
        time.sleep(0.1)
        self.assertIsNone(self.pino(33)["aplicado"])
        self.c.comandar(32, "baixo")
        self.c.comandar(32, "pulso", 40)
        time.sleep(0.1)
        self.assertEqual(self.pino(32)["aplicado"], 0)

    def test_comando_novo_cancela_fim_do_pulso(self):
        self.c.comandar(32, "pulso", 40)
        self.c.comandar(32, "alto")
        time.sleep(0.1)
        self.assertEqual(self.pino(32)["aplicado"], 1)

    def test_solta_quando_vira_saida(self):
        self.c.comandar(32, "alto")
        self.sim.config[32]["modo"] = 3
        self.sim._saidas[32] = 0
        self.sim.lista_acoes = []
        self.c.atualizar_smcr()
        self.assertNotIn(DIGITAIS[32], self.sim._acionado)

    def test_offline_solta_boot_e_bloqueia(self):
        self.c.comandar(5, "baixo")
        self.c.comandar(32, "alto")
        self.sim.online = False
        for _ in range(3):
            self.c.atualizar_smcr()
        self.assertNotIn(DIGITAIS[5], self.sim._acionado)
        self.assertIn(DIGITAIS[32], self.sim._acionado)
        with self.assertRaises(ErroComando):
            self.c.comandar(32, "baixo")
        self.c.comandar(32, "solto")
        self.assertEqual(self.sim._acionado, {})

    def test_mede_resposta_da_saida(self):
        self.c.amostrar_saidas()
        self.c.comandar(32, "alto")
        self.c.amostrar_saidas()
        time.sleep(0.15)
        self.c.amostrar_saidas()
        self.assertIn("Saída GPIO18 foi para alto", self.c.estado()["eventos"][0]["texto"])
        self.c.comandar(32, "solto")
        self.c.amostrar_saidas()
        time.sleep(0.15)
        self.c.amostrar_saidas()
        self.assertIn("depois de: GPIO32 solto", self.c.estado()["eventos"][0]["texto"])

    def test_alerta_de_fiacao(self):
        self.c.amostrar_saidas()
        self.c._fio[18] = 1  # o SMCR informa 0
        for _ in range(3):
            self.c.atualizar_smcr()
        p = next(p for p in self.c.estado()["pinos"] if p["esp"] == 18)
        self.assertTrue(p["alerta"])


class TesteWeb(Base):
    def test_api_e_senha(self):
        cli = criar_app(self.c, "u", "segredo-de-teste").test_client()
        self.assertEqual(cli.get("/api/estado").status_code, 401)
        self.assertEqual(cli.get("/", auth=("u", "errada")).status_code, 401)
        ok = {"auth": ("u", "segredo-de-teste")}
        self.assertEqual(cli.post("/api/pino/32", json={"acao": "alto"}, **ok).status_code, 200)
        self.assertEqual(cli.post("/api/pino/18", json={"acao": "alto"}, **ok).status_code, 409)
        self.assertEqual(cli.post("/api/pino/32", data={"acao": "alto"}, **ok).status_code, 415)
        self.assertEqual(cli.post("/api/pino/32", json=[1], **ok).status_code, 400)
        self.assertNotIn(b"segredo-de-teste", cli.get("/", **ok).data + cli.get("/api/estado", **ok).data)


class TesteClienteSmcr(unittest.TestCase):
    def setUp(self):
        pedidos = self.pedidos = []

        class Falso(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get("Authorization", "").startswith("Digest "):
                    pedidos.append(self.path)
                    corpo = json.dumps({
                        "/status/json": {"pins": [{"gpio": 32, "description": "a", "tipo": 1, "modo": 1,
                                                   "nivel_acionamento_min": 1, "nivel_acionamento_max": 1,
                                                   "status_atual": 1}]},
                        "/api/pins": {"pins": [{"pino": 32, "tipo": 1, "modo": 1, "status_atual": 0}]},
                        "/api/actions": {"actions": []}}[self.path]).encode()
                    self.send_response(200)
                else:
                    corpo = b""
                    self.send_response(401)
                    self.send_header("WWW-Authenticate", 'Digest realm="x", qop="auth", nonce="1", opaque="2"')
                self.send_header("Content-Length", str(len(corpo)))
                self.end_headers()
                self.wfile.write(corpo)

            def log_message(self, *a):
                pass
        self.srv = HTTPServer(("127.0.0.1", 0), Falso)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.srv.server_port}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_digest(self):
        cli = ClienteSmcr(self.url, "u", "s")
        self.assertEqual(cli.pinos()[32]["status_atual"], 1)
        cli.pinos()
        # /api/pins altera a leitura do firmware: não pode entrar na consulta periódica
        self.assertEqual(self.pedidos.count("/api/pins"), 1)
        cli.pinos(reler=True)
        self.assertEqual(self.pedidos.count("/api/pins"), 2)
        with self.assertRaises(ErroSmcr):
            ClienteSmcr(self.url).pinos()

    def test_erro_nao_mostra_senha(self):
        with self.assertRaises(ErroSmcr) as e:
            ClienteSmcr("http://127.0.0.1:1", "u", "minha-senha").pinos()
        self.assertNotIn("minha-senha", str(e.exception))


class TesteConfig(unittest.TestCase):
    def test_senha_nao_aparece_e_rede_exige_senha(self):
        cfg = Config(web_host="0.0.0.0", web_senha="abc123", smcr_senha="xyz789")
        self.assertNotIn("abc123", repr(cfg))
        self.assertNotIn("xyz789", repr(cfg))
        cfg.validar()
        with self.assertRaises(ErroConfig):
            Config(web_host="0.0.0.0").validar()

    def test_carrega_exemplo(self):
        raiz = os.path.dirname(os.path.dirname(__file__))
        cfg = carregar(os.path.join(raiz, "config.exemplo.json"))
        cfg.validar()
        self.assertEqual((cfg.web_senha, cfg.smcr_senha), ("", ""))


if __name__ == "__main__":
    unittest.main()
