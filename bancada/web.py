"""Página de controle manual e API."""
import hmac

from flask import Flask, Response, jsonify, render_template, request

from .controlador import ErroComando


def criar_app(controlador, usuario="", senha="", simulado=False):
    app = Flask(__name__)

    @app.before_request
    def exigir_senha():
        if not senha:
            return None
        a = request.authorization
        ok = a is not None and a.type == "basic" \
            and hmac.compare_digest((a.username or "").encode(), usuario.encode()) \
            and hmac.compare_digest((a.password or "").encode(), senha.encode())
        if not ok:
            return Response("Acesso restrito", 401, {"WWW-Authenticate": 'Basic realm="SMCR_BANCADA"'})
        return None

    @app.get("/")
    def pagina():
        return render_template("index.html", simulado=simulado)

    @app.get("/api/estado")
    def estado():
        return jsonify(controlador.estado())

    # Só aceita JSON: impede que um formulário de outro site acione os pinos
    @app.post("/api/pino/<int:esp>")
    def pino(esp):
        dados = request.get_json()
        if not isinstance(dados, dict):
            return jsonify(erro="Pedido inválido"), 400
        try:
            controlador.comandar(esp, dados.get("acao"), dados.get("valor"))
        except ErroComando as e:
            return jsonify(erro=str(e)), 409
        return jsonify(controlador.estado())

    @app.post("/api/soltar")
    def soltar():
        request.get_json()
        controlador.soltar_tudo()
        return jsonify(controlador.estado())

    @app.post("/api/bloqueio")
    def bloqueio():
        dados = request.get_json()
        if not isinstance(dados, dict) or type(dados.get("ativo")) is not bool:
            return jsonify(erro="Pedido inválido"), 400
        controlador.bloquear(dados["ativo"])
        return jsonify(controlador.estado())

    return app
