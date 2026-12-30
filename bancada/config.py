"""Leitura da configuração. Senhas vêm do config.json (fora do git) ou de variáveis de ambiente."""
import json
import os
from dataclasses import dataclass, field


class ErroConfig(Exception):
    pass


@dataclass
class Config:
    web_host: str = "127.0.0.1"
    web_porta: int = 8090
    web_usuario: str = "bancada"
    web_senha: str = field(default="", repr=False)
    smcr_url: str = ""
    smcr_usuario: str = ""
    smcr_senha: str = field(default="", repr=False)
    tolerancia: int = 150

    def validar(self):
        if self.web_host not in ("127.0.0.1", "localhost", "::1") and not self.web_senha:
            raise ErroConfig("Para abrir a página na rede, defina web.senha no config.json "
                             "ou a variável BANCADA_SENHA.")


def carregar(caminho):
    dados = {}
    if os.path.exists(caminho):
        try:
            with open(caminho, encoding="utf-8") as f:
                dados = json.load(f)
        except json.JSONDecodeError as e:
            raise ErroConfig(f"{caminho} inválido: linha {e.lineno}, coluna {e.colno}") from None
    web, smcr = dados.get("web", {}), dados.get("smcr", {})
    return Config(
        web_host=web.get("host", "127.0.0.1"),
        web_porta=int(web.get("porta", 8090)),
        web_usuario=web.get("usuario", "bancada"),
        web_senha=os.environ.get("BANCADA_SENHA", web.get("senha", "")),
        smcr_url=smcr.get("url", "").rstrip("/"),
        smcr_usuario=smcr.get("usuario", ""),
        smcr_senha=os.environ.get("SMCR_SENHA", smcr.get("senha", "")),
        tolerancia=int(dados.get("tolerancia_analogica", 150)),
    )
