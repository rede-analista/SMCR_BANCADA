# SMCR_BANCADA — Bancada de testes do SMCR

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

Programa para um Raspberry Pi ligado a um ESP32 com o firmware SMCR. Pela página web você aciona as entradas do ESP32, acompanha as saídas e compara o que foi aplicado com o que o SMCR leu.

Faz parte do ecossistema SMCR:

| Projeto | Descrição |
|---------|-----------|
| [SMCR](https://github.com/rede-analista/SMCR) | Firmware ESP32 |
| [SMCR_CLOUD](https://github.com/rede-analista/SMCR_CLOUD) | Painel web de gerenciamento centralizado |
| [SMCR_HA](https://github.com/rede-analista/SMCR_HA) | Add-on para Home Assistant |
| **SMCR_BANCADA** | Este repositório — bancada de testes |

> **Situação:** testado no modo simulado e com GPIOs simulados. Ainda não foi testado com o Raspberry e o ESP32 ligados.

## Recursos

- **Entrada digital:** alto, baixo, solto e pulso com duração em ms.
- **Entrada analógica:** valor de 0 a 4095 ou em volts, pelo DAC MCP4728 (GPIO 34, 35, 36 e 39 do ESP32).
- **Saída:** nível medido no fio e estado informado pelo SMCR, com aviso quando não conferem.
- **Tempo de resposta:** cada mudança de saída mostra quantos ms passaram desde o último comando. A leitura é feita a cada 5 ms, aproximadamente.

A função de cada pino é lida do próprio SMCR (`/api/pins`). Só é possível acionar pinos cadastrados lá como entrada.

## Ligação

![Diagrama de conexões](docs/diagrama_bancada_esp32_raspberry.png)

[Versão em PDF](docs/diagrama_bancada_esp32_raspberry.pdf). O mapa usado pelo programa está em `bancada/pinos.py`.

- Use um ESP32 exclusivo da bancada, nunca um em uso.
- Coloque um resistor de 1 kΩ em série em cada sinal.
- Os pinos 2, 5, 12 e 15 do ESP32 definem a inicialização. Use **Soltar tudo** antes de reiniciar ou gravar o ESP32.
- Se o SMCR para de responder, os pinos de boot são soltos sozinhos e os demais ficam como estavam.

## Experimentar sem hardware

```bash
pip install -r requirements.txt
python3 -m bancada --simulado
```

Abra `http://127.0.0.1:8090`.

## Instalar no Raspberry Pi

No Raspberry Pi OS, ative o I2C em `sudo raspi-config` (Interface Options) e deixe o SPI desativado, porque os pinos dele são usados na bancada.

```bash
sudo apt install git python3-flask python3-requests python3-gpiozero python3-lgpio python3-smbus2
git clone https://github.com/rede-analista/SMCR_BANCADA.git
cd SMCR_BANCADA
cp config.exemplo.json config.json
chmod 600 config.json
```

Edite o `config.json`:

| Campo | Descrição |
|---|---|
| `web.host` | `127.0.0.1` só no próprio Pi; `0.0.0.0` para abrir na rede local |
| `web.porta` | Porta da página |
| `web.usuario`, `web.senha` | Acesso à página. A senha é obrigatória para abrir na rede |
| `smcr.url` | Endereço do ESP32, com a porta |
| `smcr.usuario`, `smcr.senha` | Só se a autenticação estiver ativa no SMCR |
| `tolerancia_analogica` | Diferença aceita entre o valor enviado e o lido, de 0 a 4095 |

```bash
python3 -m bancada
```

Para iniciar com o sistema, ajuste e instale `systemd/smcr-bancada.service`.

## Segurança

- O `config.json` está no `.gitignore`. **Nunca publique esse arquivo.**
- As senhas também podem vir das variáveis `BANCADA_SENHA` e `SMCR_SENHA`.
- A página usa HTTP sem criptografia: use só na rede local, sem expor à internet.

## Testes

```bash
python3 -m unittest
```

## Próximas etapas

- Gravar o firmware pelo USB, sem tocar no LittleFS
- Teste automático de entradas, saídas e OTA antes de cada release
