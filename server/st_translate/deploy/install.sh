#!/bin/sh
# Установка сервиса перевода на сервер (Ubuntu 24.04). Запускать от root:
#   sh install.sh <путь к репозиторию screen-translator>
# Ничего не трогает за пределами: /opt/st-translate, /etc/st-translate.env, /etc/systemd/system/st-translate.*,
# пользователь st-translate, модели в /srv/models (только добавляет файлы, ничего не удаляет).
set -eu
REPO=$(cd "${1:?путь к репозиторию}" && pwd)
D=/opt/st-translate
id st-translate >/dev/null 2>&1 || useradd --system --no-create-home --shell /usr/sbin/nologin st-translate
mkdir -p $D /srv/models
rm -rf $D/repo && cp -r "$REPO" $D/repo
[ -x $D/venv/bin/python ] || python3 -m venv $D/venv
$D/venv/bin/pip install -q "ctranslate2>=4.5,<5" "sentencepiece>=0.2"
# Opus-MT CT2 int8: если на сервере нет — конвертировать (нужны transformers и torch, ставятся во временный venv)
if [ ! -f /srv/models/opus-mt-tc-big-en-ru/model.bin ]; then
  python3 -m venv /tmp/st-conv && /tmp/st-conv/bin/pip install -q ctranslate2 sentencepiece sacremoses transformers \
    && /tmp/st-conv/bin/pip install -q torch --index-url https://download.pytorch.org/whl/cpu \
    && /tmp/st-conv/bin/python "$REPO/tools/get_model.py" --out /srv/models && rm -rf /tmp/st-conv
fi
G=/srv/models/translategemma-4b-it.Q4_K_M.gguf
if [ ! -f $G ]; then
  # На GitHub модель разрезана на 2 части (лимит 2 ГБ на файл), как и в программе.
  GH=https://github.com/CrazyDex/screen-translator/releases/download/ai-model-1/translategemma-4b-it.Q4_K_M.gguf
  { curl -fL -o $G.001 $GH.001 && curl -fL -o $G.002 $GH.002 && cat $G.001 $G.002 > $G.tmp; rm -f $G.001 $G.002; } \
    || curl -fL -o $G.tmp https://huggingface.co/mradermacher/translategemma-4b-it-GGUF/resolve/main/translategemma-4b-it.Q4_K_M.gguf
  echo "81200d03e843d2ec1ece6eeafe7d13cb6e5211e1fcd336ade55790b683a08330  $G.tmp" | sha256sum -c - && mv $G.tmp $G
fi
# HTTPS прямо в сервисе: самоподписанный сертификат на 10 лет (программа сверяет его отпечаток).
mkdir -p /etc/st-translate
if [ ! -f /etc/st-translate/cert.pem ]; then
  openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:P-256 -nodes -days 3650 -subj "/CN=st-translate" \
    -keyout /etc/st-translate/key.pem -out /etc/st-translate/cert.pem 2>/dev/null
  chown -R root:st-translate /etc/st-translate; chmod 750 /etc/st-translate; chmod 640 /etc/st-translate/*.pem
fi
if [ ! -f /etc/st-translate.env ]; then
  umask 077
  printf 'ST_TOKEN=%s\nST_THREADS=6\nST_IDLE=600\nST_AI_IDLE=300\nST_TLS_CERT=/etc/st-translate/cert.pem\nST_TLS_KEY=/etc/st-translate/key.pem\n' "$(head -c 32 /dev/urandom | base64 | tr -d '/+=')" > /etc/st-translate.env
  chown root:st-translate /etc/st-translate.env; chmod 640 /etc/st-translate.env
fi
cp "$REPO/server/st_translate/deploy/st-translate.socket" "$REPO/server/st_translate/deploy/st-translate.service" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now st-translate.socket
echo "Готово. Токен: /etc/st-translate.env. Отпечаток сертификата:"
openssl x509 -in /etc/st-translate/cert.pem -noout -fingerprint -sha256
echo "Проверка: curl -sk https://localhost:8091/health"
echo "Снаружи порт 8091 закрыт UFW. Открыть: ufw allow 8091/tcp"
