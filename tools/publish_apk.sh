#!/bin/bash
# Публикация новой версии приложения для скачивания и автообновления.
#   bash tools/publish_apk.sh путь/к/app-release.apk ["что нового, коротко"]
# Кладёт на сервер downloads/mirka.apk и downloads/mirka.json (номер версии, SHA-256, описание).
# Номер версии берётся из самого APK (aapt), поэтому перепутать нельзя. Подпись проверяется apksigner.
set -euo pipefail
APK="${1:?укажите путь к APK}"; NOTES="${2:-}"
HOST="root@31.56.48.61"; KEY="$HOME/.ssh/mirka_trial"; DIR="/root/TelegramBotMirkaProtected/downloads"
export JAVA_HOME="${JAVA_HOME:-$HOME/androidtools/jdk17}"; export PATH="$JAVA_HOME/bin:$PATH"  # apksigner запускается через java
BT="${ANDROID_BUILD_TOOLS:-$HOME/androidtools/sdk/build-tools/34.0.0}"
[ -f "$APK" ] || { echo "Нет файла $APK"; exit 1; }
"$BT/apksigner" verify "$APK" >/dev/null || { echo "Подпись APK не проходит проверку"; exit 1; }
BADGE=$("$BT/aapt" dump badging "$APK" | sed -n "/^package:/p")
CODE=$(sed -n "s/.*versionCode='\([0-9]*\)'.*/\1/p" <<<"$BADGE"); NAME=$(sed -n "s/.*versionName='\([^']*\)'.*/\1/p" <<<"$BADGE")
SUM=$(sha256sum "$APK" 2>/dev/null | cut -d' ' -f1 || shasum -a 256 "$APK" | cut -d' ' -f1)
JSON=$(mktemp); python3 - "$CODE" "$NAME" "$SUM" "$NOTES" > "$JSON" <<'PY'
import json, sys
print(json.dumps({"version_code": int(sys.argv[1]), "version_name": sys.argv[2], "sha256": sys.argv[3], "notes": sys.argv[4]}, ensure_ascii=False))
PY
SSH=(ssh -o BatchMode=yes -i "$KEY"); SCP=(scp -q -i "$KEY")
"${SSH[@]}" "$HOST" "mkdir -p $DIR"
"${SCP[@]}" "$APK" "$HOST:$DIR/mirka.apk.new"
"${SSH[@]}" "$HOST" "mv $DIR/mirka.apk.new $DIR/mirka.apk"   # подмена файла разом
"${SCP[@]}" "$JSON" "$HOST:$DIR/mirka.json"; rm -f "$JSON"
echo "Опубликовано: версия $NAME ($CODE), sha256 ${SUM:0:16}…"
