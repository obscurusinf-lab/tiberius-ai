#!/usr/bin/env bash
# Сервер студии для доступа к Tiberius из интернета. Ставится на чистый VPS с Ubuntu/Debian одной командой:
#
#   curl -fsSL https://your-server.example/tiberius-updates/relay/install.sh | sudo bash
#   (свой домен, уже направленный на этот сервер:  … | sudo DOMAIN=ai.studio.ru bash)
#
# Что делает: Python-ретранслятор (relay.py, только стандартная библиотека) + Caddy (HTTPS-сертификат сам).
# Сервер ничего не хранит и не считает — только передаёт трафик между людьми и компьютером студии.
# Повторный запуск безопасен: ключ сохраняется, обновляются relay.py и настройки.
set -euo pipefail
BASE="${BASE:-https://your-server.example/tiberius-updates/relay}"
CADDY_VER="2.10.2"
DIR=/opt/tiberius-relay

say() { printf '\n\033[1m%s\033[0m\n' "$*"; }
die() { printf '\n\033[31mОшибка: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" = 0 ] || die "запустите через sudo"
command -v apt-get >/dev/null || die "нужен Ubuntu или Debian"

say "1/6 Пакеты"
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq python3 curl ca-certificates tar >/dev/null

say "2/6 Порты 80 и 443"
if ss -ltnp 2>/dev/null | grep -E ':(80|443)\s' | grep -qv caddy; then
  ss -ltnp | grep -E ':(80|443)\s' || true
  die "порты 80/443 заняты другой программой (nginx/apache?). Нужен чистый сервер или освободите порты."
fi

say "3/6 Caddy (HTTPS)"
if ! [ -x /usr/local/bin/caddy ] || ! /usr/local/bin/caddy version | grep -q "v$CADDY_VER"; then
  case "$(uname -m)" in x86_64) A=amd64 ;; aarch64|arm64) A=arm64 ;; *) die "неизвестная архитектура $(uname -m)" ;; esac
  T=$(mktemp -d)
  if curl -fsSL --retry 3 -o "$T/c.tgz" "https://github.com/caddyserver/caddy/releases/download/v$CADDY_VER/caddy_${CADDY_VER}_linux_$A.tar.gz"; then
    tar xzf "$T/c.tgz" -C "$T" caddy && install -m 755 "$T/caddy" /usr/local/bin/caddy
  elif apt-get install -y -qq caddy >/dev/null 2>&1; then
    systemctl disable --now caddy >/dev/null 2>&1 || true
    ln -sf "$(command -v caddy)" /usr/local/bin/caddy
  else
    die "не скачался Caddy ни с GitHub, ни из apt"
  fi
  rm -rf "$T"
fi
/usr/local/bin/caddy version

say "4/6 Ретранслятор"
mkdir -p "$DIR"
if curl -fsSL --retry 3 -o "$DIR/relay.py.new" "$BASE/relay.py" && python3 -m py_compile "$DIR/relay.py.new"; then
  mv -f "$DIR/relay.py.new" "$DIR/relay.py"
fi
[ -s "$DIR/relay.py" ] || die "не скачался relay.py с $BASE"
[ -s "$DIR/key" ] || (tr -dc 'a-z0-9' </dev/urandom | head -c 32 >"$DIR/key")
chmod 600 "$DIR/key"
KEY=$(cat "$DIR/key")

IP=$(curl -fsS4 --max-time 10 https://api.ipify.org || curl -fsS4 --max-time 10 https://ifconfig.me || hostname -I | awk '{print $1}')
DOMAIN="${DOMAIN:-$(echo "$IP" | tr . -).sslip.io}"
echo "адрес: https://$DOMAIN"

HASH=$(/usr/local/bin/caddy hash-password --plaintext "$KEY")
cat >"$DIR/Caddyfile" <<EOF
{
	admin off
}
$DOMAIN {
	encode gzip
	handle_path /tiberius-app-tunnel* {
		basic_auth {
			studio $HASH
		}
		reverse_proxy 127.0.0.1:8083 {
			flush_interval -1
			transport http {
				response_header_timeout 15m
			}
		}
	}
	handle {
		reverse_proxy 127.0.0.1:8082 {
			flush_interval -1
			transport http {
				response_header_timeout 15m
			}
		}
	}
}
EOF
/usr/local/bin/caddy validate --config "$DIR/Caddyfile" --adapter caddyfile >/dev/null

say "5/6 Службы"
cat >/etc/systemd/system/tiberius-relay.service <<EOF
[Unit]
Description=Tiberius relay (studio)
After=network-online.target
[Service]
ExecStart=/usr/bin/python3 -u $DIR/relay.py
DynamicUser=yes
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
EOF
cat >/etc/systemd/system/tiberius-caddy.service <<EOF
[Unit]
Description=Caddy for Tiberius relay
After=network-online.target
[Service]
ExecStart=/usr/local/bin/caddy run --config $DIR/Caddyfile --adapter caddyfile
Environment=XDG_DATA_HOME=/var/lib/tiberius-caddy XDG_CONFIG_HOME=/var/lib/tiberius-caddy
StateDirectory=tiberius-caddy
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
RestartSec=3
[Install]
WantedBy=multi-user.target
EOF
systemctl daemon-reload
systemctl enable --now tiberius-relay >/dev/null
systemctl enable tiberius-caddy >/dev/null
systemctl restart tiberius-relay tiberius-caddy
if command -v ufw >/dev/null && ufw status | grep -q "Status: active"; then ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null; fi

say "6/6 Проверка (сертификат получается до минуты)"
ok=""
for i in $(seq 1 30); do
  if curl -fsS --max-time 5 -u "studio:$KEY" "https://$DOMAIN/tiberius-app-tunnel/ping" >/dev/null 2>&1; then ok=1; break; fi
  sleep 3
done
[ -n "$ok" ] || { journalctl -u tiberius-caddy -n 20 --no-pager || true; die "HTTPS не поднялся. Проверьте, что $DOMAIN указывает на этот сервер и порты 80/443 открыты у хостинга."; }

cat <<EOF

================================================================
  Готово. Введите в менеджере Tiberius (компьютер студии) →
  «Из интернета»:

    Адрес сервера:  https://$DOMAIN
    Ключ:           $KEY

  Ключ — только для компьютера студии, людям его не давать.
  Людям — адрес https://$DOMAIN/ и их логин/пароль из «Люди».
================================================================
EOF
