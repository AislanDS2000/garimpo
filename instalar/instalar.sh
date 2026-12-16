#!/bin/sh
# Instala o garimpo num Raspberry Pi (Raspberry Pi OS bookworm). Rodar como root:
#   sudo sh instalar/instalar.sh            só o serviço de pesquisa
#   sudo sh instalar/instalar.sh --tela     também a tela da chuva de código (display SPI/HDMI no /dev/fb0)
set -e
ORIGEM="$(cd "$(dirname "$0")/.." && pwd)"
D=/opt/garimpo
apt-get install -y python3 python3-pil python3-numpy fonts-dejavu-core >/dev/null
install -d -o pi -g pi "$D"
cp -r "$ORIGEM"/. "$D"/
rm -rf "$D"/.git
chown -R pi:pi "$D"
install -d -m 700 -o pi -g pi /home/pi/.config/assistente /home/pi/.config/viko
install -m 644 "$ORIGEM"/instalar/garimpo.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now garimpo
if [ "$1" = "--tela" ]; then
  install -m 644 "$ORIGEM"/instalar/garimpo-tela.service /etc/systemd/system/
  systemctl daemon-reload
  systemctl enable --now garimpo-tela
fi
sleep 3
systemctl is-active garimpo
echo "Pronto. Coloque as chaves em /home/pi/.config/assistente/ (veja o README) e: sudo systemctl restart garimpo"
echo "Endereço do MCP: http://<ip-do-pi>:8765/mcp/\$(sudo cat /home/pi/.config/viko/mcp_segredo)"
