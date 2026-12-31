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

> **Situação:** testado no modo simulado e em um Raspberry Pi 3B sem o ESP32. Ainda não foi testado com o ESP32 ligado.

## Recursos

- **Entrada digital:** alto, baixo, solto e pulso com duração em ms.
- **Entrada analógica:** valor de 0 a 4095 ou em volts, pelo DAC MCP4728 (GPIO 34, 35, 36 e 39 do ESP32).
- **Saída:** nível medido no fio e estado informado pelo SMCR, com aviso quando não conferem.
- **Tempo de resposta:** cada mudança de saída mostra quantos ms passaram desde o último comando. A leitura é feita a cada 5 ms, aproximadamente.

- **Identificação:** mostra os pinos e as ações programados no SMCR, com a quantidade de cada tipo e avisos de configuração.
- **Teste automático:** testa todos os pinos e ações com um botão.
- **Modo sem ESP32:** aciona e testa os pinos do próprio Raspberry, antes de montar as ligações.
- **Log:** comandos e resultados dos testes ficam em `bancada.log`, que pode ser baixado pela página.
- **Gravação pelo USB:** grava o firmware sem tocar no LittleFS.

A página se monta sozinha com o que está cadastrado no SMCR e acompanha as mudanças. Só é possível acionar pinos cadastrados lá como entrada, exceto no modo sem ESP32.

## Teste automático

| O que | Como é testado |
|---|---|
| Entrada digital | Alto e baixo; com pull-up ou pull-down, também solta |
| Entrada analógica | Cinco valores, dentro de `tolerancia_analogica` |
| Saída | Acionada pela API do SMCR e conferida no fio |
| Ação | A origem é acionada e a saída é medida: atraso, tempo ligada, tempo desligada e desligamento |

- Pinos com ação que envia Telegram, assistente ou outro módulo são **pulados**, a menos que você marque a opção na página. Se o MQTT estiver ativo no SMCR, as mudanças de estado são publicadas durante o teste.
- As entradas ficam no nível de repouso durante o teste e são soltas no fim, também em caso de erro ou cancelamento.
- Os comandos manuais e a gravação ficam bloqueados enquanto o teste roda.
- O que não pode ser testado aparece como pulado, com o motivo.
- Os tempos têm folga, porque o SMCR lê os pinos a cada 500 ms e executa as ações a cada 100 ms.

## Modo sem ESP32

Libera todos os pinos sem consultar o SMCR, para conferir o Raspberry com multímetro ou LED. **Use só com o ESP32 desconectado:** ligado, um pino dele configurado como saída entraria em curto com o do Raspberry.

- Só liga com o SMCR fora do ar. Se um SMCR responder, o modo é desligado e os pinos são soltos.
- **Testar pinos do Raspberry** põe cada pino em alto e baixo e relê o nível, além de procurar curto com outro pino. Pino preso em um nível é reprovado sem ser acionado.
- A releitura é feita pelo próprio Raspberry: não prova que o sinal chega à outra ponta do fio.
- No DAC, o teste confirma só que ele aceitou os valores; a tensão precisa ser medida com multímetro.

O `bancada.log` guarda data e hora de cada comando e resultado, em até 6 arquivos de 1 MB. O download traz os dois mais recentes.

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
sudo apt install git python3-flask python3-requests python3-gpiozero python3-lgpio python3-smbus2 esptool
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

## Gravar o firmware pelo USB

Com o ESP32 no USB do Raspberry e os arquivos da versão na mesma pasta:

```bash
python3 -m bancada.gravar SMCR_v2.3.67_firmware.bin
```

O comando:

1. Confere o arquivo e, se existir, o `checksums.sha256`.
2. Solta e bloqueia os pinos na página da bancada.
3. Lê a tabela de partições do ESP32 e recusa se for diferente da usada na versão.
4. Grava só o `app0` e limpa o `otadata`, para o ESP32 iniciar pela versão gravada mesmo depois de um OTA.
5. Compara o MD5 do LittleFS e do NVS antes e depois.
6. Reinicia, procura panes na serial e confere a versão pela rede, se `smcr.url` estiver configurado.

Termina com `OK` ou `REPROVADO` e o motivo.

| Opção | Uso |
|---|---|
| `--conferir` | Mostra o que seria gravado, sem gravar (o ESP32 é reiniciado) |
| `--porta /dev/ttyUSB0` | Escolhe a porta, se houver mais de uma |
| `--inicial` | ESP32 novo, ainda sem partição de arquivos: grava também o bootloader e a tabela de partições |

**O LittleFS nunca é gravado nem apagado.** O programa não usa `erase_flash` nem `uploadfs`, e toda escrita fora da área do programa é bloqueada.

## Segurança

- O `config.json` está no `.gitignore`. **Nunca publique esse arquivo.**
- As senhas também podem vir das variáveis `BANCADA_SENHA` e `SMCR_SENHA`.
- A página usa HTTP sem criptografia: use só na rede local, sem expor à internet.

## Testes

```bash
python3 -m unittest
```

## Próximas etapas

- Teste do OTA e uso do teste automático antes de cada release
