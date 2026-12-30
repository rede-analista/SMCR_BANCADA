"""Cliente da API web do firmware SMCR."""
import requests
from requests.auth import HTTPBasicAuth, HTTPDigestAuth


class ErroSmcr(Exception):
    pass


class ClienteSmcr:
    def __init__(self, url, usuario="", senha=""):
        self._url, self._usuario, self._senha = url, usuario, senha
        self._sessao = requests.Session()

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

    def pinos(self):
        """Devolve {gpio: configuração e status} dos pinos cadastrados no SMCR."""
        if not self._url:
            raise ErroSmcr("Endereço do SMCR não configurado (smcr.url)")
        try:
            r = self._get("/api/pins")
            if r.status_code == 401 and self._usuario:
                digest = "digest" in r.headers.get("WWW-Authenticate", "").lower()
                self._sessao.auth = (HTTPDigestAuth if digest else HTTPBasicAuth)(self._usuario, self._senha)
                r = self._get("/api/pins")
            if r.status_code == 401:
                raise ErroSmcr("SMCR recusou o acesso: confira usuário e senha")
            if r.status_code != 200:
                raise ErroSmcr(f"SMCR respondeu HTTP {r.status_code}")
            return {int(p["pino"]): p for p in r.json()["pins"]}
        except requests.RequestException as e:
            raise ErroSmcr(f"SMCR não respondeu ({type(e).__name__})") from None
        except (ValueError, KeyError, TypeError):
            raise ErroSmcr("Resposta inesperada do SMCR") from None
