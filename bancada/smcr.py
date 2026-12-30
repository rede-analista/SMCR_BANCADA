"""Cliente da API web do firmware SMCR."""
import requests
from requests.auth import HTTPBasicAuth, HTTPDigestAuth


class ErroSmcr(Exception):
    pass


class ClienteSmcr:
    def __init__(self, url, usuario="", senha=""):
        self._url, self._usuario, self._senha = url, usuario, senha
        self._sessao = requests.Session()
        self._config, self._resumo, self._acoes = {}, None, []

    def _get(self, caminho):
        # Sem seguir redirecionamento, para a senha nunca ir a outro endereço
        return self._sessao.get(self._url + caminho, timeout=2, allow_redirects=False)

    def saude(self):
        """Versão e tempo ligado, em ms. Esta rota do SMCR não pede senha."""
        try:
            r = requests.post(self._url + "/api/healthcheck", timeout=2, allow_redirects=False)
            if r.status_code != 200:
                raise ErroSmcr(f"SMCR respondeu HTTP {r.status_code}")
            d = r.json()
            return {"versao": str(d["firmware"]), "uptime": int(d["uptime"])}
        except requests.RequestException as e:
            raise ErroSmcr(f"SMCR não respondeu ({type(e).__name__})") from None
        except (ValueError, KeyError, TypeError):
            raise ErroSmcr("Resposta inesperada do SMCR") from None

    def _json(self, caminho):
        if not self._url:
            raise ErroSmcr("Endereço do SMCR não configurado (smcr.url)")
        r = self._get(caminho)
        if r.status_code == 401 and self._usuario:
            digest = "digest" in r.headers.get("WWW-Authenticate", "").lower()
            self._sessao.auth = (HTTPDigestAuth if digest else HTTPBasicAuth)(self._usuario, self._senha)
            r = self._get(caminho)
        if r.status_code == 401:
            raise ErroSmcr("SMCR recusou o acesso: confira usuário e senha")
        if r.status_code != 200:
            raise ErroSmcr(f"SMCR respondeu HTTP {r.status_code}")
        return r.json()

    def pinos(self, reler=False):
        """Devolve {gpio: configuração e status} de todos os pinos cadastrados no SMCR.

        O status vem de /status/json. A rota /api/pins refaz a leitura dos pinos sem XOR nem
        retenção, o que pode disparar ações: só é consultada quando a configuração muda.
        """
        try:
            status = {int(p["gpio"]): p for p in self._json("/status/json")["pins"]}
            resumo = {g: tuple(p[c] for c in ("description", "tipo", "modo", "nivel_acionamento_min",
                                              "nivel_acionamento_max")) for g, p in status.items()}
            if reler or resumo != self._resumo:
                config = {int(p["pino"]): p for p in self._json("/api/pins")["pins"]}
                self._acoes = self._json("/api/actions")["actions"]
                self._config, self._resumo = config, resumo
            return {g: {**c, "status_atual": status[g]["status_atual"]}
                    for g, c in self._config.items() if g in status}
        except requests.RequestException as e:
            raise ErroSmcr(f"SMCR não respondeu ({type(e).__name__})") from None
        except (ValueError, KeyError, TypeError):
            raise ErroSmcr("Resposta inesperada do SMCR") from None

    def acoes(self):
        """Ações lidas junto com a configuração dos pinos."""
        return self._acoes

    def acionar_saida(self, esp, valor):
        """Escreve direto na saída, sem passar pelas ações."""
        try:
            r = requests.post(self._url + "/api/pin/set", timeout=2, allow_redirects=False,
                              data={"pin": esp, "value": valor, "from": "bancada"})
        except requests.RequestException as e:
            raise ErroSmcr(f"SMCR não respondeu ({type(e).__name__})") from None
        if r.status_code != 200:
            raise ErroSmcr(f"SMCR recusou acionar o GPIO{esp} (HTTP {r.status_code})")
