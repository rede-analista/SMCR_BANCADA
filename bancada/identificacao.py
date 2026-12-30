"""Descreve o que está programado no SMCR: pinos, ações e possíveis problemas."""
from .pinos import BOOT, DAC, TODOS

DIGITAL, ANALOGICO, REMOTO_ANALOGICO, REMOTO = 1, 192, 65533, 65534
MODOS_ENTRADA, MODOS_SAIDA = (1, 5, 9), (3, 12)
MODOS = {0: "sem uso", 1: "entrada", 3: "saída", 4: "pull-up", 5: "entrada com pull-up", 8: "pull-down",
         9: "entrada com pull-down", 10: "dreno aberto", 12: "saída com dreno aberto", 192: "analógico"}
ACOES = {1: "Liga", 2: "Liga com atraso", 3: "Pisca", 4: "Pulso", 5: "Pulso com atraso",
         65534: "Status", 65535: "Sincronismo"}
ADC2 = {0, 2, 4, 12, 13, 14, 15, 25, 26, 27}
CLASSES = {"entrada": "Entrada digital", "analogica": "Entrada analógica", "saida": "Saída digital",
           "remoto": "Pino remoto", "indefinido": "Modo não suportado"}


def classe(p):
    if p["tipo"] in (REMOTO, REMOTO_ANALOGICO):
        return "remoto"
    if p["modo"] in MODOS_SAIDA:
        return "saida"
    if p["tipo"] == ANALOGICO:
        return "analogica"
    if p["tipo"] == DIGITAL and p["modo"] in MODOS_ENTRADA:
        return "entrada"
    return "indefinido"


def tem_externo(acao):
    """A ação avisa ou aciona algo fora da bancada?"""
    return bool(acao.get("telegram") or acao.get("assistente") or
                (acao.get("envia_modulo") and acao.get("pino_remoto")))


def _avisos(g, p, c):
    a = []
    if c == "remoto":
        return a
    if g in (1, 3):
        a.append("é da serial USB")
    elif 6 <= g <= 11:
        a.append("é da memória flash: o ESP32 pode travar")
    elif g > 39 or g in (20, 24, 28, 29, 30, 31, 37, 38):
        a.append("não existe no ESP32 da bancada")
    elif g not in TODOS:
        a.append("não está ligado na bancada")
    if g in BOOT:
        a.append("é pino de boot")
    if c == "saida" and 34 <= g <= 39:
        a.append("só funciona como entrada")
    if p["modo"] in (5, 9) and 34 <= g <= 39:
        a.append("não tem pull-up nem pull-down interno")
    if c == "analogica" and g in ADC2:
        a.append("não lê analógico com o Wi-Fi ligado (ADC2)")
    elif c == "analogica" and g in TODOS and g not in DAC:
        a.append("sem DAC neste pino: não dá para variar a tensão")
    return a


def identificar(pinos, acoes):
    totais = dict.fromkeys(CLASSES, 0)
    lista = []
    for g, p in sorted(pinos.items()):
        c = classe(p)
        totais[c] += 1
        detalhe = []
        if c != "remoto":
            detalhe.append(MODOS.get(p["modo"], f"modo {p['modo']}"))
        if c in ("entrada", "saida"):
            detalhe.append("aciona em " + ("baixo" if p.get("nivel_acionamento_min") == 0 else "alto"))
        elif c == "analogica":
            detalhe.append(f"aciona de {p.get('nivel_acionamento_min')} a {p.get('nivel_acionamento_max')}")
        if p.get("xor_logic"):
            detalhe.append("lógica invertida (XOR)")
        if p.get("tempo_retencao"):
            detalhe.append(f"retenção {p['tempo_retencao']} ms")
        lista.append({"gpio": g, "nome": p.get("nome", ""), "classe": c, "tipo": CLASSES[c],
                      "detalhe": ", ".join(detalhe), "avisos": _avisos(g, p, c), "ligado": g in TODOS})
    itens = []
    for a in acoes:
        o, d, avisos = a["pino_origem"], a["pino_destino"], []
        if o not in pinos:
            avisos.append("origem não cadastrada")
        if d not in pinos:
            avisos.append("destino não cadastrado")
        elif a["acao"] in (1, 2, 3, 4, 5) and classe(pinos[d]) != "saida":
            avisos.append("destino não é saída")
        tempos = {2: f"{a['tempo_on']} ms", 3: f"{a['tempo_on']}/{a['tempo_off']} ms", 4: f"{a['tempo_on']} ms",
                  5: f"atraso {a['tempo_on']} ms, duração {a['tempo_off']} ms"}.get(a["acao"], "")
        itens.append({"origem": o, "numero": a["numero_acao"], "destino": d, "tempos": tempos,
                      "acao": ACOES.get(a["acao"], f"tipo {a['acao']}"), "externo": tem_externo(a), "avisos": avisos})
    return {"totais": [{"nome": CLASSES[c], "quantidade": n} for c, n in totais.items() if n],
            "pinos": lista, "acoes": itens}
