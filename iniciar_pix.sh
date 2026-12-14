#!/data/data/com.termux/files/usr/bin/bash
# Pix CMD — atalho para Android (Termux): bash iniciar_pix.sh
cd "$(dirname "$0")" || exit 1
if ! command -v python >/dev/null 2>&1; then
  echo "Python nao encontrado. Instalando..."
  pkg update -y && pkg install -y python
fi
if command -v termux-wake-lock >/dev/null 2>&1; then
  termux-wake-lock
  echo "Wake-lock ligado: o programa continua com a tela desligada."
  echo "Para desligar depois: termux-wake-unlock"
fi
exec python pix_cmd.py
