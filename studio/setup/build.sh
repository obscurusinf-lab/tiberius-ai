#!/bin/sh
# Сборка Tiberius-Setup-*.exe: Python 3.12 (NuGet, без установки в систему) + код Тиберия + мастер. Нужны makensis, curl, unzip.
set -e
cd "$(dirname "$0")"
R=../..
rm -rf payload && mkdir -p payload/app/studio payload/python
[ -f python.nupkg ] || curl -sL -o python.nupkg https://www.nuget.org/api/v2/package/python/3.12.10
rm -rf _py && mkdir _py && (cd _py && unzip -q ../python.nupkg) && cp -r _py/tools/* payload/python/ && rm -rf _py
for f in bot.py app.py tiberius_app.pyw rollback.py rollback.bat РЕМОНТ.md README.md download-voice.bat; do [ -f "$R/$f" ] && cp "$R/$f" payload/app/; done
cp -r "$R/web" payload/app/
cp ../install.py ../install_gui.py ../manager.py ../ed25519_min.py ../gui.html ../catalog.json ../README.md ../install.bat ../install.sh payload/app/studio/
find payload -name __pycache__ -prune -exec rm -rf {} +
LC_ALL=C.UTF-8 LANG=C.UTF-8 makensis -V2 tiberius-studio.nsi
# Подпись кода (Authenticode). Включается, когда есть сертификат:
#   SIGN_PFX=путь/к/cert.pfx SIGN_PASS=пароль ./build.sh
# Облачный сертификат (SSL.com eSigner и т. п.) подписывает своей утилитой уже готовый .exe — тогда эти переменные не нужны.
V=$(sed -n 's/^!define VERSION "\(.*\)"/\1/p' tiberius-studio.nsi)
if [ -n "$SIGN_PFX" ]; then
  osslsigncode sign -pkcs12 "$SIGN_PFX" ${SIGN_PASS:+-pass "$SIGN_PASS"} -n "Tiberius" -i "https://t.me/" \
    -h sha256 -ts http://timestamp.sectigo.com -in "Tiberius-Setup-$V.exe" -out "Tiberius-Setup-$V.signed.exe"
  mv -f "Tiberius-Setup-$V.signed.exe" "Tiberius-Setup-$V.exe"
  osslsigncode verify -in "Tiberius-Setup-$V.exe" | tail -3
else
  echo "без подписи (нет SIGN_PFX) — Windows покажет «неизвестный издатель»"
fi
ls -la Tiberius-Setup-*.exe
