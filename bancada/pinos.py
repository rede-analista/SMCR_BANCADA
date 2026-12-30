"""Mapa de ligação da bancada. Ver docs/diagrama_bancada_esp32_raspberry.png."""

# GPIO do ESP32 -> GPIO do Raspberry (numeração BCM)
DIGITAIS = {
    2: 26, 4: 21, 5: 8, 12: 13, 13: 5, 14: 11, 15: 7, 16: 20, 17: 16, 18: 23,
    19: 24, 21: 12, 22: 25, 23: 18, 25: 22, 26: 10, 27: 9, 32: 17, 33: 27,
}

# GPIO do ESP32 -> canal do DAC MCP4728 (0=VA, 1=VB, 2=VC, 3=VD)
DAC = {36: 0, 39: 1, 34: 2, 35: 3}

# Definem o modo de inicialização do ESP32: precisam estar soltos durante o reset
BOOT = {2, 5, 12, 15}

TODOS = sorted([*DIGITAIS, *DAC])

VREF = 3.3
MAXIMO = 4095
